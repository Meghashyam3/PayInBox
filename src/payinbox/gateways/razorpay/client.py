# SPDX-License-Identifier: Apache-2.0
import re
import time
from collections.abc import Callable

import httpx
import structlog

from payinbox.config import Settings
from payinbox.domain.models import EntityKind
from payinbox.domain.reconcile import RemoteSnapshot
from payinbox.gateways.base import (
    GatewayAuthError,
    GatewayNotFound,
    GatewayProtocolError,
    GatewayRateLimited,
    GatewayUnavailable,
)

COMMON = {"id": str, "status": str, "amount": int, "currency": str, "created_at": int}
PAYMENT = {
    **COMMON,
    "order_id": str,
    "captured": bool,
    "refund_status": str,
    "amount_refunded": int,
}
REFUND = {**COMMON, "payment_id": str}


def parse(kind: EntityKind, key: str, data: dict[str, object]) -> RemoteSnapshot:
    payment = kind == EntityKind.PAYMENT
    fields = PAYMENT if payment else REFUND
    required = {"id", "status", "amount", "currency"}
    if not payment:
        required.add("payment_id")
    if data.get("id") != key or data.get("entity", kind) != kind:
        raise GatewayProtocolError
    for name, expected in {**fields, "method": str}.items():
        value = data.get(name)
        if value is None and name not in required:
            continue
        if type(value) is not expected:
            raise GatewayProtocolError
    evidence = {k: v for k, v in data.items() if k in fields}

    def string(name: str) -> str | None:
        v = data.get(name)
        return v if isinstance(v, str) else None

    amount = data["amount"]
    if not isinstance(amount, int) or amount < 0:
        raise GatewayProtocolError
    refunded = data.get("amount_refunded")
    captured = data.get("captured")
    return RemoteSnapshot(
        kind,
        key,
        str(data["status"]),
        amount,
        str(data["currency"]),
        string("order_id"),
        refunded if payment and isinstance(refunded, int) else None,
        captured if payment and isinstance(captured, bool) else None,
        evidence,
        string("payment_id") if not payment else None,
        string("method"),
    )


class RazorpayClient:
    def __init__(
        self,
        settings: Settings,
        capture: Callable[[str, int, dict[str, object], str | None], None] | None = None,
    ):
        self.settings = settings
        self.capture = capture

    def fetch_payment(self, id: str) -> RemoteSnapshot:
        return self.fetch(EntityKind.PAYMENT, id)

    def fetch_refund(self, id: str) -> RemoteSnapshot:
        return self.fetch(EntityKind.REFUND, id)

    def fetch(self, kind: EntityKind, key: str) -> RemoteSnapshot:
        if not re.fullmatch(r"[A-Za-z0-9_]{1,64}", key):
            raise ValueError("Invalid gateway identifier")
        start = time.monotonic()
        status = 0
        try:
            with httpx.Client(
                auth=self.settings.gateway_auth(),
                base_url=self.settings.razorpay_api_base_url,
                timeout=self.settings.razorpay_http_timeout_seconds,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = client.get(f"/v1/{kind}s/{key}")
                status = response.status_code
        except httpx.HTTPError:
            raise GatewayUnavailable from None
        finally:
            structlog.get_logger().info(
                "gateway_request",
                endpoint=kind.value,
                status_class=f"{status // 100}xx" if status else "network",
                duration_ms=int((time.monotonic() - start) * 1000),
            )
        try:
            obj = response.json()
        except (ValueError, RecursionError):
            obj = None
        data = obj if isinstance(obj, dict) else {}
        retry = response.headers.get("Retry-After")
        if self.capture:
            self.capture(key, status, data, retry)
        if status == 200:
            return parse(kind, key, data)
        err = data.get("error")
        if status == 404 or (
            status == 400
            and isinstance(err, dict)
            and err.get("code") == "BAD_REQUEST_ERROR"
            and isinstance(err.get("description"), str)
            and "does not exist" in err["description"].lower()
        ):
            raise GatewayNotFound
        if status in (401, 403):
            raise GatewayAuthError
        if status == 429:
            raise GatewayRateLimited(
                int(retry) if retry and re.fullmatch("[0-9]{1,12}", retry) else None
            )
        if 500 <= status < 600:
            raise GatewayUnavailable
        raise GatewayProtocolError

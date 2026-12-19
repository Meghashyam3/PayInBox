# SPDX-License-Identifier: Apache-2.0
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import datetime

from payinbox.domain.models import DomainEvent
from payinbox.domain.reconcile import RemoteSnapshot
from payinbox.gateways.base import MissingEventIdError, SignatureError, VerifiedRequest
from payinbox.security import verify_signature

from .client import RazorpayClient


def event_type(payload: dict[str, object]) -> str:
    value = payload.get("event")
    return value if isinstance(value, str) and len(value) <= 200 else "unknown"


class RazorpayAdapter:
    name = "razorpay"

    def fetch_payment(self, id: str) -> RemoteSnapshot:
        if self.client is None:
            raise RuntimeError("Gateway client required")
        return self.client.fetch_payment(id)

    def fetch_refund(self, id: str) -> RemoteSnapshot:
        if self.client is None:
            raise RuntimeError("Gateway client required")
        return self.client.fetch_refund(id)

    def __init__(self, secrets: Sequence[bytes], client: RazorpayClient | None = None):
        self.client = client
        self.secrets = tuple(secrets)

    def verify(self, headers: Mapping[str, str], raw_body: bytes) -> VerifiedRequest:
        def header(name: str) -> str:
            return next((headers[k] for k in headers if k.lower() == name), "")

        if not verify_signature(self.secrets, raw_body, header("x-razorpay-signature")):
            raise SignatureError
        eid = header("x-razorpay-event-id")
        if not eid.strip() or len(eid) > 255 or any(unicodedata.category(c) == "Cc" for c in eid):
            raise MissingEventIdError
        return VerifiedRequest(eid)

    def supported_event_types(self) -> frozenset[str]:
        return frozenset(
            [
                "payment.authorized",
                "payment.captured",
                "payment.failed",
                "order.paid",
                "refund.created",
                "refund.processed",
                "refund.failed",
            ]
        )

    def parse(self, payload: dict[str, object], received_at: datetime) -> list[DomainEvent]:
        from .parsing import parse_event

        return (
            parse_event(payload, received_at)
            if event_type(payload) in self.supported_event_types()
            else []
        )

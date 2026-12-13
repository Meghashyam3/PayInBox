# SPDX-License-Identifier: Apache-2.0
from datetime import UTC, datetime

import structlog

from payinbox.domain.models import DomainEvent, EntityKind
from payinbox.gateways.base import ParseError


def money(value: object) -> int:
    if type(value) is not int or value < 0:
        raise ParseError("Invalid minor units")
    return value


def optional_money(data: dict[str, object], key: str) -> int | None:
    return money(data[key]) if key in data else None


def string(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def required(data: dict[str, object], name: str, key: str = "id") -> str:
    value = string(data.get(key))
    if value is None:
        raise ParseError(f"Missing {name}.{key}")
    return value


def parse_event(payload: dict[str, object], received_at: datetime) -> list[DomainEvent]:
    name = str(payload["event"])
    kind, _, target = name.partition(".")
    raw = payload.get("payload")

    def entity(key: str) -> dict[str, object]:
        wrapper = raw.get(key) if isinstance(raw, dict) else None
        obj = wrapper.get("entity") if isinstance(wrapper, dict) else None
        return obj if isinstance(obj, dict) else {}

    stamp = payload.get("created_at")
    when = received_at
    if type(stamp) is int:
        try:
            when = datetime.fromtimestamp(stamp, UTC)
        except (ValueError, OverflowError, OSError):
            pass
    p = entity("payment")
    status = string(p.get("status"))
    flag = p.get("captured")
    captured = flag if isinstance(flag, bool) else None
    events = []
    if kind == "payment" or p:
        direct = kind == "payment"
        pid = required(p, "payment")
        if direct and status and status != target:
            structlog.get_logger().warning("status_mismatch", event_kind=name)
        events.append(
            DomainEvent(
                "razorpay",
                EntityKind.PAYMENT,
                pid,
                name if direct else "payment.observed",
                target if direct else status or "unknown",
                "event_kind" if direct else "snapshot",
                when,
                status,
                optional_money(p, "amount"),
                string(p.get("currency")),
                string(p.get("order_id")) or string(entity("order").get("id")),
                method=string(p.get("method")),
                amount_refunded_minor=optional_money(p, "amount_refunded"),
                captured=captured,
            )
        )
    if kind != "payment":
        obj = entity(kind)
        events.append(
            DomainEvent(
                "razorpay",
                EntityKind(kind),
                required(obj, kind),
                name,
                "pending" if target == "created" else target,
                "event_kind",
                when,
                string(obj.get("status")),
                optional_money(obj, "amount"),
                string(obj.get("currency")),
                payment_id=required(obj, kind, "payment_id")
                if kind == "refund"
                else string(p.get("id")),
                captured=captured,
            )
        )
    return events

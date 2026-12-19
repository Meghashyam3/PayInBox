# SPDX-License-Identifier: Apache-2.0
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from .models import DomainEvent, EntityKind


class Relation(StrEnum):
    EQUAL = "equal"
    REMOTE_AHEAD = "remote_ahead"
    REMOTE_BEHIND = "remote_behind"
    INCONSISTENT = "inconsistent"
    UNKNOWN_STATUS = "unknown_status"


@dataclass(frozen=True)
class RemoteSnapshot:
    entity_kind: EntityKind
    entity_id: str
    status: str
    amount_minor: int
    currency: str
    order_id: str | None
    amount_refunded_minor: int | None
    captured: bool | None
    evidence: dict[str, object]
    payment_id: str | None = None
    method: str | None = None


RANK = {"created": 0, "failed": 1, "authorized": 2, "captured": 3, "refunded": 4}


def compare(entity_kind: EntityKind, local_state: str, remote_status: str) -> Relation:
    if entity_kind == EntityKind.PAYMENT:
        if remote_status not in RANK:
            return Relation.UNKNOWN_STATUS
        delta = RANK[remote_status] - RANK[local_state]
        if not delta:
            return Relation.EQUAL
        return Relation.REMOTE_AHEAD if delta > 0 else Relation.REMOTE_BEHIND
    if entity_kind != EntityKind.REFUND:
        raise ValueError("Unsupported entity")
    if remote_status not in {"pending", "processed", "failed"}:
        return Relation.UNKNOWN_STATUS
    if local_state == remote_status:
        return Relation.EQUAL
    if local_state == "pending":
        return Relation.REMOTE_AHEAD
    if remote_status == "pending":
        return Relation.REMOTE_BEHIND
    return Relation.INCONSISTENT


def is_reconcilable(entity_kind: EntityKind, state: str | None) -> bool:
    return (entity_kind == EntityKind.PAYMENT and state in {"failed", "authorized"}) or (
        entity_kind == EntityKind.REFUND and state == "pending"
    )


def snapshot_to_event(snapshot: RemoteSnapshot, occurred_at: datetime) -> DomainEvent:
    s = snapshot
    return DomainEvent(
        "razorpay",
        s.entity_kind,
        s.entity_id,
        f"{s.entity_kind}.reconciled",
        s.status,
        "snapshot",
        occurred_at,
        s.status,
        s.amount_minor,
        s.currency,
        s.order_id,
        s.payment_id,
        s.method,
        s.amount_refunded_minor,
        s.captured,
    )

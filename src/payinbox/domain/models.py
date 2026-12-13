# SPDX-License-Identifier: Apache-2.0
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class EntityKind(StrEnum):
    PAYMENT = "payment"
    REFUND = "refund"
    ORDER = "order"


class Outcome(StrEnum):
    APPLIED = "applied"
    IGNORED = "ignored"


class ReasonCode(StrEnum):
    FIRST_SEEN = "first_seen"
    ADVANCED = "advanced"
    DUPLICATE_STATE = "duplicate_state"
    STALE_REGRESSION = "stale_regression"
    CONFLICTING_TERMINAL = "conflicting_terminal"
    AMOUNT_MISMATCH = "amount_mismatch"
    UNKNOWN_STATUS = "unknown_status"
    NOT_PROGRESS = "not_progress"


@dataclass(frozen=True)
class DomainEvent:
    gateway: str
    entity_kind: EntityKind
    entity_id: str
    event_kind: str
    target_state: str
    status_source: str
    occurred_at: datetime
    snapshot_status: str | None = None
    amount_minor: int | None = None
    currency: str | None = None
    order_id: str | None = None
    payment_id: str | None = None
    method: str | None = None
    amount_refunded_minor: int | None = None
    captured: bool | None = None


@dataclass(frozen=True)
class Attributes:
    amount_minor: int | None = None
    currency: str | None = None
    order_id: str | None = None
    method: str | None = None
    amount_refunded_minor: int = 0
    payment_id: str | None = None
    last_event_at: datetime | None = None


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    new_state: str | None
    reason: ReasonCode

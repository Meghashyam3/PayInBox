# SPDX-License-Identifier: Apache-2.0
from .models import Attributes, Decision, DomainEvent, EntityKind, Outcome
from .models import ReasonCode as R

RANK = {"failed": 1, "authorized": 2, "captured": 3, "refunded": 4}
STATES = {
    EntityKind.PAYMENT: set(RANK),
    EntityKind.REFUND: {"pending", "processed", "failed"},
    EntityKind.ORDER: {"paid"},
}


def decide(
    entity_kind: EntityKind,
    current_state: str | None,
    current_attrs: Attributes,
    event: DomainEvent,
) -> Decision:
    def ignore(reason: R) -> Decision:
        return Decision(Outcome.IGNORED, current_state, reason)

    target = event.target_state
    if target not in STATES[entity_kind]:
        return ignore(
            R.NOT_PROGRESS
            if entity_kind == EntityKind.PAYMENT and target == "created"
            else R.UNKNOWN_STATUS
        )
    a = current_attrs
    limit = a.amount_minor if a.amount_minor is not None else event.amount_minor
    if entity_kind != EntityKind.ORDER and (
        (
            a.amount_minor is not None
            and event.amount_minor is not None
            and a.amount_minor != event.amount_minor
        )
        or (a.currency is not None and event.currency is not None and a.currency != event.currency)
        or (
            entity_kind == EntityKind.PAYMENT
            and limit is not None
            and (event.amount_refunded_minor or 0) > limit
        )
    ):
        return ignore(R.AMOUNT_MISMATCH)
    if current_state is None:
        return Decision(Outcome.APPLIED, target, R.FIRST_SEEN)
    if target == current_state:
        return ignore(R.DUPLICATE_STATE)
    if entity_kind == EntityKind.PAYMENT:
        if RANK[target] < RANK[current_state]:
            return ignore(R.STALE_REGRESSION)
    elif current_state != "pending":
        return ignore(R.STALE_REGRESSION if target == "pending" else R.CONFLICTING_TERMINAL)
    return Decision(Outcome.APPLIED, target, R.ADVANCED)


def merge_attributes(
    entity_kind: EntityKind, current_attrs: Attributes, event: DomainEvent
) -> Attributes:
    a = current_attrs
    amount = a.amount_minor if a.amount_minor is not None else event.amount_minor
    refunded = a.amount_refunded_minor
    candidate = event.amount_refunded_minor or 0
    if entity_kind == EntityKind.PAYMENT and amount is not None and candidate <= amount:
        refunded = max(refunded, candidate)
    return Attributes(
        amount,
        a.currency or event.currency,
        a.order_id or event.order_id,
        a.method or event.method,
        refunded,
        a.payment_id or event.payment_id,
        max(a.last_event_at or event.occurred_at, event.occurred_at),
    )


def envelope_type(entity_kind: EntityKind, new_state: str) -> str:
    if entity_kind == EntityKind.REFUND and new_state == "pending":
        return "refund.created"
    return f"{entity_kind}.{new_state}"

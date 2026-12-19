# SPDX-License-Identifier: Apache-2.0
from collections.abc import Callable
from datetime import datetime, timedelta
from enum import StrEnum
from uuid import UUID

import structlog
from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from payinbox.config import Settings
from payinbox.db.repositories import (
    deliveries,
    entities,
    inbox,
    orders,
    payments,
    refunds,
    transitions,
)
from payinbox.domain.envelope import build_envelope
from payinbox.domain.models import Attributes, Decision, DomainEvent, EntityKind, Outcome
from payinbox.domain.state_machine import decide, merge_attributes
from payinbox.gateways.base import GatewayAdapter, ParseError

log = structlog.get_logger()
LOCK_ORDER = (EntityKind.PAYMENT, EntityKind.REFUND, EntityKind.ORDER)
REPOS = {EntityKind.PAYMENT: payments, EntityKind.REFUND: refunds, EntityKind.ORDER: orders}


class ProcessResult(StrEnum):
    IDLE = "idle"
    PROCESSED = "processed"
    FAILED = "failed"
    RETRY = "retry"
    IGNORED = "ignored"


def apply_event(
    session: Session,
    key: UUID,
    gateway_id: str,
    event: DomainEvent,
    uuid_factory: Callable[[], UUID],
) -> None:
    kind = event.entity_kind
    repo = REPOS[kind]
    row = repo.upsert_and_lock(session, event)
    before = row["status" if kind == EntityKind.ORDER else "state"]
    current = entities.attributes(row)
    if current.order_id and event.order_id and current.order_id != event.order_id:
        log.warning("order_mismatch", entity_kind=kind)
    decision = decide(kind, before, current, event)
    attrs = merge_attributes(kind, current, event)
    persist_decision(
        session, row["id"], before, event, attrs, decision, uuid_factory, key, gateway_id
    )


def persist_decision(
    session: Session,
    entity_id: UUID,
    before: str | None,
    event: DomainEvent,
    attrs: Attributes,
    decision: Decision,
    uuid_factory: Callable[[], UUID],
    key: UUID | None = None,
    gateway_id: str | None = None,
    finding_id: UUID | None = None,
) -> None:
    kind = event.entity_kind
    repo = REPOS[kind]
    transition = transitions.write_transition(
        session, kind, entity_id, key, before, decision, finding_id
    )
    if finding_id is None or decision.outcome == Outcome.APPLIED:
        repo.update_after_decision(session, entity_id, attrs, decision)
    log.info(
        "decision_made",
        entity_kind=kind,
        outcome=decision.outcome,
        reason_code=decision.reason,
        from_state=before,
        to_state=decision.new_state,
        inbox_event_id=str(key),
    )
    if decision.outcome == Outcome.APPLIED:
        if decision.new_state is None:
            raise ValueError("Applied transition requires a destination state")
        envelope_id = uuid_factory()
        payload = build_envelope(
            envelope_id,
            kind,
            event.entity_id,
            before,
            decision.new_state,
            event,
            attrs,
            "reconciliation" if finding_id else "webhook",
            gateway_id,
        )
        deliveries.insert_delivery(session, transition, envelope_id, payload)
        log.info("delivery_queued", envelope_id=str(envelope_id))


def process_next_event(
    session_factory: sessionmaker[Session],
    adapter: GatewayAdapter,
    settings: Settings,
    clock: Callable[[], datetime],
    uuid_factory: Callable[[], UUID],
) -> ProcessResult:
    key = None
    try:
        with session_factory.begin() as session:
            row = inbox.claim_next_pending(session)
            if row is None:
                return ProcessResult.IDLE
            key = row["id"]
            attempts = row["attempts"]
            log.info("event_claimed", inbox_event_id=str(key))
            events = adapter.parse(row["payload"], row["received_at"])
            if not events:
                inbox.mark_ignored(session, key, clock())
                return ProcessResult.IGNORED
            for event in sorted(events, key=lambda e: LOCK_ORDER.index(e.entity_kind)):
                apply_event(session, key, row["gateway_event_id"], event, uuid_factory)
            inbox.mark_processed(session, key, clock())
        return ProcessResult.PROCESSED
    except Exception as exc:
        if key is None:
            raise
        transient = isinstance(exc, OperationalError) or (
            isinstance(exc, DBAPIError)
            and getattr(exc.orig, "sqlstate", None) in {"40001", "40P01"}
        )
        reason = "parse_error" if isinstance(exc, ParseError) else "processing_error"
        with session_factory.begin() as recovery:
            if transient and attempts + 1 < settings.processing_max_attempts:
                delay = min(60, 2 ** (attempts + 1))
                inbox.schedule_retry(recovery, key, attempts, clock() + timedelta(seconds=delay))
                return ProcessResult.RETRY
            if transient:
                reason = "max_attempts"
            inbox.mark_failed(recovery, key, attempts, reason, reason.replace("_", " "))
        log.error("event_failed", inbox_event_id=str(key), reason=reason)
        return ProcessResult.FAILED

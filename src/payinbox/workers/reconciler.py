# SPDX-License-Identifier: Apache-2.0
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from threading import Event
from uuid import UUID, uuid4

import structlog
from sqlalchemy import RowMapping, select, text
from sqlalchemy.orm import Session, sessionmaker

from payinbox.config import Settings
from payinbox.db.models import Payment, Refund
from payinbox.db.repositories import entities, findings, payments, refunds, runs
from payinbox.domain.models import EntityKind, Outcome
from payinbox.domain.reconcile import (
    Relation,
    RemoteSnapshot,
    compare,
    is_reconcilable,
    snapshot_to_event,
)
from payinbox.domain.state_machine import decide, merge_attributes
from payinbox.gateways.base import (
    GatewayAdapter,
    GatewayAuthError,
    GatewayNotFound,
    GatewayProtocolError,
    GatewayRateLimited,
    GatewayUnavailable,
)

from .forwarder import Clock
from .processor import persist_decision

LOCK_KEY = 0x504159494E424F58
log = structlog.get_logger()


@dataclass(frozen=True)
class RunResult:
    outcome: str
    run_id: UUID | None
    counts: dict[str, int]
    abort_reason: str | None = None


def status_for(reason: str | None) -> str:
    return "aborted" if reason in ("gateway_auth", "rate_limited") else "completed"


def exhausted(calls: int, budget: int) -> bool:
    return calls >= budget


def select_batch(
    s: Session, settings: Settings, now: datetime
) -> list[tuple[EntityKind, RowMapping]]:
    args = (
        now,
        settings.reconcile_stale_after_seconds,
        settings.reconcile_interval_seconds,
        settings.reconcile_max_age_seconds,
    )
    size = settings.reconcile_batch_size
    batch = [(EntityKind.PAYMENT, row) for row in payments.select_reconcilable(s, *args, size)]
    batch.extend(
        (EntityKind.REFUND, row) for row in refunds.select_reconcilable(s, *args, size - len(batch))
    )
    return batch


def record(
    s: Session,
    kind: EntityKind,
    entity_id: UUID,
    snapshot: RemoteSnapshot | None,
    run_id: UUID,
    now: datetime,
    ids: Callable[[], UUID],
) -> str | None:
    table = Payment.__table__ if kind == EntityKind.PAYMENT else Refund.__table__
    row = s.execute(select(table).where(table.c.id == entity_id).with_for_update()).mappings().one()
    state = row["state"]
    s.execute(table.update().where(table.c.id == entity_id).values(last_reconciled_at=now))
    if not is_reconcilable(kind, state):
        return None
    key = ids()

    def finding(name: str) -> None:
        findings.insert(
            s,
            id=key,
            run_id=run_id,
            entity_type=kind.value,
            entity_id=entity_id,
            finding_type=name,
            local_state=state,
            gateway_state=snapshot.status if snapshot else None,
            action="applied_transition" if name == "repaired" else "none",
            evidence=snapshot.evidence if snapshot else {},
            created_at=now,
        )

    if snapshot is None:
        finding("not_found")
        return "not_found"
    relation = compare(kind, state, snapshot.status)
    if relation == Relation.EQUAL:
        return None
    if relation == Relation.UNKNOWN_STATUS:
        finding("error")
        return "error"
    if relation != Relation.REMOTE_AHEAD:
        finding("conflict")
        return "conflict"
    event = snapshot_to_event(snapshot, now)
    current = entities.attributes(row)
    decision = decide(kind, state, current, event)
    attrs = merge_attributes(kind, current, event)
    name = "repaired" if decision.outcome == Outcome.APPLIED else "conflict"
    finding(name)
    persist_decision(s, entity_id, state, event, attrs, decision, ids, finding_id=key)
    return name


def run_reconciliation(
    settings: Settings,
    session_factory: sessionmaker[Session],
    adapter: GatewayAdapter,
    clock: Clock,
    uuid_factory: Callable[[], UUID] = uuid4,
    trigger: str = "manual",
    stop: Event | None = None,
) -> RunResult:
    counts = dict(examined=0, repaired=0, conflicts=0, errors=0, api_calls=0)
    with session_factory() as session:
        engine = session.get_bind()
    with engine.engine.connect() as conn:
        acquired = conn.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_KEY})
        if not acquired:
            log.info("reconcile_skipped_lock_held")
            return RunResult("skipped_lock_held", None, counts)
        try:
            conn.commit()
            # Reuse the dedicated connection so even a one-connection pool can progress.
            factory = sessionmaker(conn)
            run_id = uuid_factory()
            now = clock.now()
            with factory.begin() as s:
                runs.create(s, run_id, trigger, now)
                batch = select_batch(s, settings, now)
            logger = log.bind(run_id=str(run_id))
            logger.info("reconcile_started", trigger=trigger)
            reason = None
            try:
                for kind, row in batch:
                    if stop and stop.is_set():
                        break
                    if exhausted(counts["api_calls"], settings.reconcile_max_api_calls_per_run):
                        reason = "budget_exhausted"
                        break
                    counts["examined"] += 1
                    remote_id = row[f"gateway_{kind}_id"]
                    try:
                        counts["api_calls"] += 1
                        snapshot = (
                            adapter.fetch_payment(remote_id)
                            if kind == EntityKind.PAYMENT
                            else adapter.fetch_refund(remote_id)
                        )
                    except GatewayNotFound:
                        snapshot = None
                    except GatewayRateLimited:
                        reason = "rate_limited"
                        logger.warning("gateway_rate_limited")
                        break
                    except GatewayAuthError:
                        reason = "gateway_auth"
                        logger.error("gateway_error", reason=reason)
                        break
                    except (GatewayProtocolError, GatewayUnavailable, ValueError) as exc:
                        if isinstance(exc, ValueError):
                            counts["api_calls"] -= 1
                        counts["errors"] += 1
                        logger.warning("gateway_error", reason=type(exc).__name__)
                        continue
                    with factory.begin() as s:
                        result = record(
                            s, kind, row["id"], snapshot, run_id, clock.now(), uuid_factory
                        )
                    logger.info("reconcile_entity_checked", entity_type=kind.value, result=result)
                    if result:
                        counts[
                            {"conflict": "conflicts", "repaired": "repaired"}.get(result, "errors")
                        ] += 1
                        if result in ("conflict", "repaired"):
                            logger.info("finding_" + result)
            except Exception:
                with factory.begin() as s:
                    runs.finish(s, run_id, clock.now(), "aborted", None, counts)
                raise
            status = status_for(reason)
            with factory.begin() as s:
                runs.finish(s, run_id, clock.now(), status, reason, counts)
            logger.info("reconcile_finished", status=status, **counts)
            return RunResult(status, run_id, counts, reason)
        finally:
            try:
                conn.rollback()
                conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
                conn.commit()
            except Exception:
                conn.invalidate()
                raise

# SPDX-License-Identifier: Apache-2.0
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from payinbox.db.models import InboxEvent


@dataclass(frozen=True)
class InsertResult:
    inserted: bool
    id: UUID | None


def insert_event(
    session: Session,
    *,
    gateway: str,
    gateway_event_id: str,
    event_type: str,
    raw_body: str,
    payload: dict[str, object] | None,
    status: str,
    reason: str | None,
) -> InsertResult:
    table = InboxEvent.__table__
    statement = (
        insert(table)
        .values(
            gateway=gateway,
            gateway_event_id=gateway_event_id,
            event_type=event_type,
            raw_body=raw_body,
            payload=payload,
            status=status,
            reason=reason,
        )
        .on_conflict_do_nothing(index_elements=["gateway", "gateway_event_id"])
        .returning(table.c.id)
    )
    row_id = session.scalar(statement)
    return InsertResult(row_id is not None, row_id)


table = InboxEvent.__table__


def claim_next_pending(session: Session) -> sa.RowMapping | None:
    query = (
        sa.select(table)
        .where(table.c.status == "pending", table.c.next_attempt_at <= sa.func.now())
        .order_by(table.c.received_at, table.c.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    return session.execute(query).mappings().first()


def mark_processed(session: Session, key: UUID, now: datetime) -> None:
    session.execute(
        table.update()
        .where(table.c.id == key)
        .values(status="processed", processed_at=now, error=None, reason=None)
    )


def mark_ignored(session: Session, key: UUID, now: datetime) -> None:
    session.execute(
        table.update()
        .where(table.c.id == key)
        .values(status="ignored", processed_at=now, reason="unsupported_event_type")
    )


def mark_failed(session: Session, key: UUID, attempts: int, reason: str, error: str) -> None:
    session.execute(
        table.update()
        .where(table.c.id == key, table.c.status == "pending", table.c.attempts == attempts)
        .values(status="failed", reason=reason, error=error[:2000], attempts=attempts + 1)
    )


def schedule_retry(session: Session, key: UUID, attempts: int, when: datetime) -> None:
    session.execute(
        table.update()
        .where(table.c.id == key, table.c.status == "pending", table.c.attempts == attempts)
        .values(attempts=attempts + 1, next_attempt_at=when, error="Transient database error")
    )

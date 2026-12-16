# SPDX-License-Identifier: Apache-2.0
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

import structlog
from sqlalchemy import Update, func, or_, select
from sqlalchemy.orm import Session

from payinbox.db.models import Delivery, DeliveryAttempt
from payinbox.domain.delivery import NextStep


def insert_delivery(
    session: Session, transition_id: UUID, envelope_id: UUID, payload: dict[str, object]
) -> None:
    session.execute(
        Delivery.__table__.insert().values(
            transition_id=transition_id, envelope_id=envelope_id, payload=payload
        )
    )


table = Delivery.__table__


@dataclass(frozen=True)
class Claim:
    id: UUID
    lease_token: UUID
    envelope_id: UUID
    payload: dict[str, object]
    attempts: int


def claim_due(session: Session, now: datetime, lease_seconds: int, batch: int) -> list[Claim]:
    c = table.c
    due = (
        select(c.id)
        .where(
            c.status == "pending",
            c.next_attempt_at <= now,
            or_(c.locked_until.is_(None), c.locked_until < now),
        )
        .order_by(c.next_attempt_at, c.id)
        .limit(batch)
        .with_for_update(skip_locked=True)
    )
    stmt = (
        table.update()
        .where(c.id.in_(due))
        .values(
            locked_until=now + timedelta(seconds=lease_seconds), lease_token=func.gen_random_uuid()
        )
        .returning(c.id, c.lease_token, c.envelope_id, c.payload, c.attempts)
    )
    return [Claim(*row) for row in session.execute(stmt)]


def fenced(delivery_id: UUID, lease_token: UUID) -> Update:
    return table.update().where(table.c.id == delivery_id, table.c.lease_token == lease_token)


def record_result(
    session: Session,
    delivery_id: UUID,
    lease_token: UUID,
    *,
    step: NextStep,
    now: datetime,
    attempted_at: datetime,
    outcome: str,
    status_code: int | None,
    duration_ms: int,
    snippet: str | None,
    error: str | None,
    next_at: datetime | None,
) -> bool:
    stmt = fenced(delivery_id, lease_token).values(
        status=step.status,
        attempts=table.c.attempts + 1,
        attempt_seq=table.c.attempt_seq + 1,
        last_error=error[:2000] if error else None,
        locked_until=None,
        lease_token=None,
        dead_reason=step.dead_reason,
        delivered_at=now if step.status == "succeeded" else None,
        next_attempt_at=next_at or table.c.next_attempt_at,
    )
    number = session.scalar(stmt.returning(table.c.attempt_seq))
    if number is None:
        session.rollback()
        structlog.get_logger().warning("lease_lost", delivery_id=str(delivery_id))
        return False
    session.execute(
        DeliveryAttempt.__table__.insert().values(
            delivery_id=delivery_id,
            attempt_number=number,
            attempted_at=attempted_at,
            status_code=status_code,
            duration_ms=duration_ms,
            response_snippet=snippet,
            error=error,
            outcome=outcome,
        )
    )
    return True

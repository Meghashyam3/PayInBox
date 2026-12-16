# SPDX-License-Identifier: Apache-2.0
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Table, and_, func, select, tuple_
from sqlalchemy.orm import Session

from payinbox.db.models import (
    Delivery,
    DeliveryAttempt,
    InboxEvent,
    Payment,
    Refund,
    StateTransition,
)

events = InboxEvent.__table__
payments = Payment.__table__
refunds = Refund.__table__
deliveries = Delivery.__table__
transitions = StateTransition.__table__
attempts = DeliveryAttempt.__table__


class Missing(Exception):
    pass


class Conflict(Exception):
    pass


class BadCursor(Exception):
    pass


def filters(table: Table, params: dict[str, Any]) -> list[Any]:
    c = table.c
    terms = []
    for key, value in params.items():
        if value is None:
            continue
        if key == "received_from":
            terms.append(c.received_at >= value)
        elif key == "received_to":
            terms.append(c.received_at <= value)
        else:
            terms.append(c[key] == value)
    return terms


def page(
    s: Session,
    table: Table,
    params: dict[str, Any],
    limit: int,
    anchor: tuple[datetime, UUID] | None,
) -> list[dict[str, Any]]:
    c = table.c
    ts = c.received_at if table is events else c.created_at
    terms = filters(table, params)
    if anchor:
        if not s.scalar(select(c.id).where(c.id == anchor[1], ts == anchor[0])):
            raise BadCursor
        terms.append(tuple_(ts, c.id) < anchor)
    columns = [
        col for col in c if col.name not in {"raw_body", "payload", "locked_until", "lease_token"}
    ]
    q = select(*columns).where(*terms).order_by(ts.desc(), c.id.desc()).limit(limit + 1)
    return [dict(row) for row in s.execute(q).mappings()]


def detail(s: Session, table: Table, key: UUID) -> dict[str, Any]:
    row = s.execute(select(table).where(table.c.id == key)).mappings().first()
    if row is None:
        raise Missing
    data = dict(row)
    if table is deliveries:
        data["envelope"] = data.pop("payload")
        q = (
            select(attempts)
            .where(attempts.c.delivery_id == key)
            .order_by(attempts.c.attempt_number)
        )
        data["attempts_log"] = s.execute(q).mappings().all()
    else:
        t = transitions.c
        condition = (
            t.inbox_event_id == key
            if table is events
            else and_(
                t.entity_type == ("payment" if table is payments else "refund"), t.entity_id == key
            )
        )
        history = select(transitions).where(condition).order_by(t.decided_at, t.id)
        data["transitions"] = s.execute(history).mappings().all()
    return data


def reset(now: datetime) -> dict[str, Any]:
    return dict(
        status="pending",
        replay_count=events.c.replay_count + 1,
        next_attempt_at=now,
        attempts=0,
        error=None,
        processed_at=None,
    )


def replay(s: Session, table: Table, key: UUID, now: datetime) -> dict[str, Any]:
    status = s.scalar(select(table.c.status).where(table.c.id == key).with_for_update())
    if status is None:
        raise Missing
    if table is events and status in ("processed", "failed"):
        values = reset(now)
    elif table is deliveries and status == "dead":
        values = dict(
            status="pending",
            attempts=0,
            dead_reason=None,
            next_attempt_at=now,
            locked_until=None,
            lease_token=None,
            delivered_at=None,
        )
    else:
        raise Conflict
    stmt = table.update().where(table.c.id == key).values(**values).returning(*table.c)
    return dict(s.execute(stmt).mappings().one())


def replay_range(
    s: Session, params: dict[str, Any], dry: bool, maximum: int, now: datetime
) -> dict[str, Any]:
    c = events.c
    conditions = [c.status.in_(("processed", "failed")), *filters(events, params)]
    matched = s.scalar(select(func.count()).select_from(events).where(*conditions))
    q = select(c.id).where(*conditions).order_by(c.received_at, c.id)
    sample = list(s.scalars(q.limit(50)))
    queued = 0
    if not dry:
        keys = list(s.scalars(q.limit(maximum).with_for_update(skip_locked=True)))
        if keys:
            s.execute(events.update().where(c.id.in_(keys)).values(**reset(now)))
            queued = len(keys)
    return dict(dry_run=dry, matched=matched, queued=queued, sample_ids=sample)

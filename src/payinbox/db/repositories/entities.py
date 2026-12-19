# SPDX-License-Identifier: Apache-2.0
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from payinbox.db.models import Payment
from payinbox.domain.models import Attributes, Decision, DomainEvent, Outcome


def upsert_and_lock(
    session: Session, table: sa.Table, key: str, event: DomainEvent
) -> sa.RowMapping:
    values: dict[str, str | None] = {"gateway": event.gateway, key: event.entity_id}
    if key == "gateway_refund_id":
        values["gateway_payment_id"] = event.payment_id
    session.execute(
        insert(table).values(**values).on_conflict_do_nothing(index_elements=["gateway", key])
    )
    return (
        session.execute(
            sa.select(table)
            .where(table.c.gateway == event.gateway, table.c[key] == event.entity_id)
            .with_for_update()
        )
        .mappings()
        .one()
    )


def attributes(row: sa.RowMapping) -> Attributes:
    return Attributes(
        row.get("amount_minor"),
        row.get("currency"),
        row.get("gateway_order_id"),
        row.get("method"),
        row.get("amount_refunded_minor", 0),
        row.get("gateway_payment_id"),
        row["last_event_at"],
    )


def update_after_decision(
    session: Session, table: sa.Table, entity_id: UUID, attrs: Attributes, decision: Decision
) -> None:
    values: dict[str, Any] = {"updated_at": sa.func.now(), "last_event_at": attrs.last_event_at}
    if decision.outcome == Outcome.APPLIED:
        values["version"] = table.c.version + 1
        if table.name == "orders":
            values.update(status=decision.new_state, paid_at=attrs.last_event_at)
        else:
            values["state"] = decision.new_state
    if table.name != "orders":
        values.update(amount_minor=attrs.amount_minor, currency=attrs.currency)
    if table.name == "payments":
        values.update(
            gateway_order_id=attrs.order_id,
            method=attrs.method,
            amount_refunded_minor=attrs.amount_refunded_minor,
        )
    if table.name == "refunds":
        p = Payment.__table__
        linked = (
            sa.select(p.c.id)
            .where(p.c.gateway == table.c.gateway, p.c.gateway_payment_id == attrs.payment_id)
            .scalar_subquery()
        )
        values["payment_id"] = sa.func.coalesce(table.c.payment_id, linked)
    session.execute(table.update().where(table.c.id == entity_id).values(**values))


def candidates(
    session: Session,
    table: sa.Table,
    now: datetime,
    stale_after_s: int,
    interval_s: int,
    max_age_s: int,
    limit: int,
) -> list[sa.RowMapping]:
    c = table.c
    states = ("failed", "authorized") if table.name == "payments" else ("pending",)
    stmt = (
        sa.select(table)
        .where(
            c.state.in_(states),
            c.updated_at < now - timedelta(seconds=stale_after_s),
            c.created_at > now - timedelta(seconds=max_age_s),
            sa.or_(
                c.last_reconciled_at.is_(None),
                c.last_reconciled_at < now - timedelta(seconds=interval_s),
            ),
        )
        .order_by(c.last_reconciled_at.nulls_first(), c.created_at, c.id)
        .limit(limit)
    )
    return list(session.execute(stmt).mappings())

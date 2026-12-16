# SPDX-License-Identifier: Apache-2.0
"""Frozen definitions for revisions 0002 and 0003."""

from datetime import datetime
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


def identity() -> sa.Column[UUID]:
    return sa.Column("id", sa.Uuid(), primary_key=True, server_default=sa.text("gen_random_uuid()"))


def stamp(name: str, default: bool = False) -> sa.Column[datetime]:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        nullable=not default,
        server_default=sa.func.now() if default else None,
    )


def required(name: str) -> sa.Column[str]:
    return sa.Column(name, sa.Text, nullable=False)


def entity(metadata: sa.MetaData, kind: str) -> sa.Table:
    key = f"gateway_{kind}_id"
    table = sa.Table(
        kind + "s",
        metadata,
        identity(),
        required("gateway"),
        required(key),
        sa.UniqueConstraint("gateway", key),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        stamp("last_event_at"),
        stamp("created_at", True),
        stamp("updated_at", True),
    )
    if kind == "order":
        table.append_column(sa.Column("status", sa.Text))
        table.append_column(stamp("paid_at"))
        table.append_constraint(sa.CheckConstraint("status IS NULL OR status = 'paid'"))
        return table
    table.append_column(sa.Column("state", sa.Text))
    table.append_column(sa.Column("amount_minor", sa.BigInteger))
    table.append_column(sa.Column("currency", sa.CHAR(3)))
    table.append_column(stamp("last_reconciled_at"))
    table.append_constraint(sa.CheckConstraint("amount_minor IS NULL OR amount_minor >= 0"))
    if kind == "payment":
        table.append_column(sa.Column("gateway_order_id", sa.Text))
        table.append_column(sa.Column("method", sa.Text))
        table.append_column(
            sa.Column("amount_refunded_minor", sa.BigInteger, nullable=False, server_default="0")
        )
        table.append_constraint(sa.CheckConstraint("amount_refunded_minor >= 0"))
        table.append_constraint(
            sa.CheckConstraint(
                "state IS NULL OR state IN ('failed','authorized','captured','refunded')"
            )
        )
        sa.Index("ix_payment_order", table.c.gateway, table.c.gateway_order_id)
        predicate: sa.ColumnElement[bool] = table.c.state.in_(["failed", "authorized"])
    else:
        table.append_column(required("gateway_payment_id"))
        table.append_column(sa.Column("payment_id", sa.Uuid, sa.ForeignKey("payments.id")))
        table.append_constraint(
            sa.CheckConstraint("state IS NULL OR state IN ('pending','processed','failed')")
        )
        sa.Index("ix_refund_payment", table.c.gateway, table.c.gateway_payment_id)
        predicate = table.c.state == "pending"
    sa.Index(
        f"ix_{kind}_reconcile",
        table.c.last_reconciled_at.nulls_first(),
        table.c.created_at,
        postgresql_where=predicate,
    )
    return table


def transitions(metadata: sa.MetaData) -> sa.Table:
    return sa.Table(
        "state_transitions",
        metadata,
        identity(),
        required("entity_type"),
        sa.Column("entity_id", sa.Uuid, nullable=False),
        sa.Column("inbox_event_id", sa.Uuid, sa.ForeignKey("inbox_events.id")),
        sa.Column("finding_id", sa.Uuid),
        required("source"),
        sa.Column("from_state", sa.Text),
        sa.Column("to_state", sa.Text),
        required("outcome"),
        required("reason_code"),
        stamp("decided_at", True),
        sa.CheckConstraint("outcome IN ('applied','ignored')"),
        sa.CheckConstraint("source IN ('webhook','reconciliation')"),
        sa.CheckConstraint(
            "(source = 'webhook' AND inbox_event_id IS NOT NULL) OR "
            "(source = 'reconciliation' AND finding_id IS NOT NULL)"
        ),
        sa.Index(
            "uq_applied_webhook",
            "inbox_event_id",
            "entity_type",
            "entity_id",
            unique=True,
            postgresql_where=sa.text("outcome = 'applied' AND source = 'webhook'"),
        ),
        sa.Index("ix_transition_entity", "entity_type", "entity_id", "decided_at"),
        sa.Index("ix_transition_inbox", "inbox_event_id"),
    )


def deliveries(metadata: sa.MetaData) -> sa.Table:
    return sa.Table(
        "deliveries",
        metadata,
        identity(),
        sa.Column(
            "transition_id",
            sa.Uuid,
            sa.ForeignKey("state_transitions.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column(
            "envelope_id",
            sa.Uuid,
            nullable=False,
            unique=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("attempt_seq", sa.Integer, nullable=False, server_default="0"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        stamp("next_attempt_at", True),
        stamp("locked_until"),
        sa.Column("lease_token", sa.Uuid),
        sa.Column("dead_reason", sa.Text),
        sa.Column("last_error", sa.Text),
        stamp("created_at", True),
        stamp("delivered_at"),
        sa.CheckConstraint("status IN ('pending','succeeded','dead')"),
        sa.CheckConstraint("attempts >= 0"),
        sa.Index(
            "ix_delivery_pending", "next_attempt_at", postgresql_where=sa.text("status = 'pending'")
        ),
        sa.Index("ix_delivery_status", "status", "created_at"),
    )


def attempts(metadata: sa.MetaData) -> sa.Table:
    return sa.Table(
        "delivery_attempts",
        metadata,
        identity(),
        sa.Column(
            "delivery_id",
            sa.Uuid,
            sa.ForeignKey("deliveries.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("attempt_number", sa.Integer, nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status_code", sa.Integer),
        sa.Column("duration_ms", sa.Integer),
        sa.Column("response_snippet", sa.Text),
        sa.Column("error", sa.Text),
        required("outcome"),
        sa.UniqueConstraint("delivery_id", "attempt_number"),
        sa.Index("ix_delivery_attempt", "delivery_id", "attempt_number"),
    )

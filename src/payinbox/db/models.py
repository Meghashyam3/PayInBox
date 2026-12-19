# SPDX-License-Identifier: Apache-2.0
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase

from payinbox.db import schema_v2 as schema
from payinbox.db import schema_v3


class Base(DeclarativeBase):
    pass


class InboxEvent(Base):
    __table__ = sa.Table(
        "inbox_events",
        Base.metadata,
        sa.Column("id", sa.Uuid, primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("gateway", sa.Text, nullable=False),
        sa.Column("gateway_event_id", sa.Text, nullable=False),
        sa.Column("event_type", sa.Text, nullable=False),
        sa.Column("raw_body", sa.Text, nullable=False),
        sa.Column("reason", sa.Text, nullable=True),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("payload", JSONB(none_as_null=True)),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("replay_count", sa.Integer, nullable=False, server_default="0"),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "next_attempt_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
        sa.Column("redacted_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("gateway", "gateway_event_id"),
        sa.CheckConstraint("status IN ('pending','processed','ignored','failed')"),
        sa.CheckConstraint("attempts >= 0 AND replay_count >= 0"),
        sa.Index(
            "ix_inbox_pending", "next_attempt_at", postgresql_where=sa.text("status = 'pending'")
        ),
        sa.Index("ix_inbox_status", "status", "received_at"),
        sa.Index("ix_inbox_type", "event_type", "received_at"),
        sa.Index("ix_inbox_received", "received_at"),
    )


class Payment(Base):
    __table__ = schema.entity(Base.metadata, "payment")


class Refund(Base):
    __table__ = schema.entity(Base.metadata, "refund")


class Order(Base):
    __table__ = schema.entity(Base.metadata, "order")


class StateTransition(Base):
    __table__ = schema.transitions(Base.metadata)


class Delivery(Base):
    __table__ = schema.deliveries(Base.metadata)


class DeliveryAttempt(Base):
    __table__ = schema.attempts(Base.metadata)


class ReconciliationRun(Base):
    __table__ = schema_v3.runs(Base.metadata)


class Finding(Base):
    __table__ = schema_v3.findings(Base.metadata)


StateTransition.__table__.c.finding_id.append_foreign_key(
    sa.ForeignKey("findings.id", name="fk_transition_finding")
)

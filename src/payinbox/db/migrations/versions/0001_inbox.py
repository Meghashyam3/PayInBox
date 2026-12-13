# SPDX-License-Identifier: Apache-2.0
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None


def upgrade() -> None:
    op.create_table(
        "inbox_events",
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
    )
    op.create_index(
        "ix_inbox_pending",
        "inbox_events",
        ["next_attempt_at"],
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index("ix_inbox_status", "inbox_events", ["status", "received_at"])
    op.create_index("ix_inbox_type", "inbox_events", ["event_type", "received_at"])
    op.create_index("ix_inbox_received", "inbox_events", ["received_at"])


def downgrade() -> None:
    op.drop_table("inbox_events")

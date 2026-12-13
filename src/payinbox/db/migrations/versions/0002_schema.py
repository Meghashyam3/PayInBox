# SPDX-License-Identifier: Apache-2.0
import sqlalchemy as sa
from alembic import op

from payinbox.db import schema_v2 as schema

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    meta = sa.MetaData()
    sa.Table("inbox_events", meta, sa.Column("id", sa.Uuid, primary_key=True))
    for table in [
        schema.entity(meta, "payment"),
        schema.entity(meta, "refund"),
        schema.entity(meta, "order"),
        schema.transitions(meta),
    ]:
        table.create(op.get_bind())


def downgrade() -> None:
    for name in ["state_transitions", "orders", "refunds", "payments"]:
        op.drop_table(name)

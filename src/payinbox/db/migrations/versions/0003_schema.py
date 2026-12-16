# SPDX-License-Identifier: Apache-2.0
import sqlalchemy as sa
from alembic import op

from payinbox.db import schema_v2 as schema

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    meta = sa.MetaData()
    sa.Table("state_transitions", meta, sa.Column("id", sa.Uuid, primary_key=True))
    # Includes the lifetime attempt_seq counter from the pre-release revision.
    for table in [schema.deliveries(meta), schema.attempts(meta)]:
        table.create(op.get_bind())


def downgrade() -> None:
    for name in ["delivery_attempts", "deliveries"]:
        op.drop_table(name)

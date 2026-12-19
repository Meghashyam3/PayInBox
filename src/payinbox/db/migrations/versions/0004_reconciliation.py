# SPDX-License-Identifier: Apache-2.0
import sqlalchemy as sa
from alembic import op

from payinbox.db import schema_v3

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    meta = sa.MetaData()
    schema_v3.runs(meta).create(op.get_bind())
    schema_v3.findings(meta).create(op.get_bind())
    op.create_foreign_key(
        "fk_transition_finding", "state_transitions", "findings", ["finding_id"], ["id"]
    )


def downgrade() -> None:
    op.drop_constraint("fk_transition_finding", "state_transitions", type_="foreignkey")
    op.drop_table("findings")
    op.drop_table("reconciliation_runs")

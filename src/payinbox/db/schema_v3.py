# SPDX-License-Identifier: Apache-2.0
"""Frozen revision 0004 definitions."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from .schema_v2 import identity, required, stamp


def runs(meta: sa.MetaData) -> sa.Table:
    return sa.Table(
        "reconciliation_runs",
        meta,
        identity(),
        required("trigger"),
        stamp("started_at", True),
        stamp("finished_at"),
        required("status"),
        *[
            sa.Column(n, sa.Integer, nullable=False, server_default="0")
            for n in ("examined", "repaired", "conflicts", "errors", "api_calls")
        ],
        sa.Column("abort_reason", sa.Text),
        sa.CheckConstraint("trigger IN ('schedule','manual')"),
        sa.CheckConstraint("status IN ('running','completed','aborted')"),
    )


def findings(meta: sa.MetaData) -> sa.Table:
    return sa.Table(
        "findings",
        meta,
        identity(),
        sa.Column("run_id", sa.Uuid, sa.ForeignKey("reconciliation_runs.id"), nullable=False),
        required("entity_type"),
        sa.Column("entity_id", sa.Uuid, nullable=False),
        required("finding_type"),
        sa.Column("local_state", sa.Text),
        sa.Column("gateway_state", sa.Text),
        required("action"),
        sa.Column("evidence", JSONB, nullable=False),
        stamp("created_at", True),
        sa.CheckConstraint("entity_type IN ('payment','refund')"),
        sa.CheckConstraint("finding_type IN ('repaired','conflict','not_found','error')"),
        sa.CheckConstraint("action IN ('applied_transition','none')"),
        sa.Index("ix_findings_run", "run_id"),
        sa.Index("ix_findings_type_created", "finding_type", "created_at"),
    )

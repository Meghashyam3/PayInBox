# SPDX-License-Identifier: Apache-2.0
from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from payinbox.db.models import ReconciliationRun

table = ReconciliationRun.__table__


def create(s: Session, key: UUID, trigger: str, now: datetime) -> None:
    s.execute(table.insert().values(id=key, trigger=trigger, started_at=now, status="running"))


def finish(
    s: Session, key: UUID, now: datetime, status: str, reason: str | None, counts: dict[str, int]
) -> None:
    s.execute(
        table.update()
        .where(table.c.id == key)
        .values(finished_at=now, status=status, abort_reason=reason, **counts)
    )

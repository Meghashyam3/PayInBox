# SPDX-License-Identifier: Apache-2.0
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from payinbox.db.models import Finding

from .admin import page

table = Finding.__table__


def insert(s: Session, **values: Any) -> None:
    s.execute(table.insert().values(**values))


def list_findings(
    s: Session, params: dict[str, Any], limit: int, anchor: tuple[datetime, UUID] | None
) -> list[dict[str, Any]]:
    return page(s, table, params, limit, anchor)

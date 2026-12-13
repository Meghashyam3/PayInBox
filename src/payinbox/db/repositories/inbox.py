# SPDX-License-Identifier: Apache-2.0
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from payinbox.db.models import InboxEvent


@dataclass(frozen=True)
class InsertResult:
    inserted: bool
    id: UUID | None


def insert_event(
    session: Session,
    *,
    gateway: str,
    gateway_event_id: str,
    event_type: str,
    raw_body: str,
    payload: dict[str, object] | None,
    status: str,
    reason: str | None,
) -> InsertResult:
    table = InboxEvent.__table__
    statement = (
        insert(table)
        .values(
            gateway=gateway,
            gateway_event_id=gateway_event_id,
            event_type=event_type,
            raw_body=raw_body,
            payload=payload,
            status=status,
            reason=reason,
        )
        .on_conflict_do_nothing(index_elements=["gateway", "gateway_event_id"])
        .returning(table.c.id)
    )
    row_id = session.scalar(statement)
    return InsertResult(row_id is not None, row_id)

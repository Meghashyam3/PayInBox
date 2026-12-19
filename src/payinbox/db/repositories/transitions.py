# SPDX-License-Identifier: Apache-2.0
from uuid import UUID

from sqlalchemy.orm import Session

from payinbox.db.models import StateTransition
from payinbox.domain.models import Decision, EntityKind


def write_transition(
    session: Session,
    kind: EntityKind,
    entity_id: UUID,
    inbox_id: UUID | None,
    before: str | None,
    d: Decision,
    finding_id: UUID | None = None,
) -> UUID:
    t = StateTransition.__table__
    result: UUID = session.execute(
        t.insert()
        .values(
            entity_type=kind,
            entity_id=entity_id,
            inbox_event_id=inbox_id,
            source="reconciliation" if finding_id else "webhook",
            finding_id=finding_id,
            from_state=before,
            to_state=d.new_state,
            outcome=d.outcome,
            reason_code=d.reason,
        )
        .returning(t.c.id)
    ).scalar_one()
    return result

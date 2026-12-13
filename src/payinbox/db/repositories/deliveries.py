# SPDX-License-Identifier: Apache-2.0
from uuid import UUID

from sqlalchemy.orm import Session

from payinbox.db.models import Delivery


def insert_delivery(
    session: Session, transition_id: UUID, envelope_id: UUID, payload: dict[str, object]
) -> None:
    session.execute(
        Delivery.__table__.insert().values(
            transition_id=transition_id, envelope_id=envelope_id, payload=payload
        )
    )

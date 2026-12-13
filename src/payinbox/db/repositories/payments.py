# SPDX-License-Identifier: Apache-2.0
from uuid import UUID

from sqlalchemy import RowMapping
from sqlalchemy.orm import Session

from payinbox.db.models import Payment
from payinbox.db.repositories import entities
from payinbox.domain.models import Attributes, Decision, DomainEvent


def upsert_and_lock(session: Session, event: DomainEvent) -> RowMapping:
    return entities.upsert_and_lock(session, Payment.__table__, "gateway_payment_id", event)


def update_after_decision(
    session: Session, entity_id: UUID, attrs: Attributes, decision: Decision
) -> None:
    entities.update_after_decision(session, Payment.__table__, entity_id, attrs, decision)

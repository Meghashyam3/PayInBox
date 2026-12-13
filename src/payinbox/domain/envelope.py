# SPDX-License-Identifier: Apache-2.0
from datetime import UTC
from uuid import UUID

from .models import Attributes, DomainEvent, EntityKind
from .state_machine import envelope_type


def build_envelope(
    envelope_id: UUID,
    entity_kind: EntityKind,
    entity_id: str,
    previous_state: str | None,
    new_state: str,
    event: DomainEvent,
    attrs: Attributes,
    source: str,
    gateway_event_id: str | None,
) -> dict[str, object]:
    result: dict[str, object] = {
        "id": str(envelope_id),
        "type": envelope_type(entity_kind, new_state),
        "gateway": event.gateway,
        "gateway_event_id": None if source == "reconciliation" else gateway_event_id,
        "source": source,
        "occurred_at": event.occurred_at.astimezone(UTC).isoformat().replace("+00:00", "Z"),
    }
    if entity_kind == EntityKind.ORDER:
        result["order"] = {
            "id": entity_id,
            "status_before": previous_state,
            "status_after": new_state,
        }
    else:
        data: dict[str, object] = {
            "id": entity_id,
            "state_before": previous_state,
            "state_after": new_state,
            "amount": attrs.amount_minor,
            "currency": attrs.currency,
        }
        if entity_kind == EntityKind.PAYMENT:
            data.update(order_id=attrs.order_id, method=attrs.method)
        else:
            data.update(
                payment_id=attrs.payment_id,
                auto_refund=None if event.captured is None else not event.captured,
            )
        result[entity_kind.value] = data
    return result

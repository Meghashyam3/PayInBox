# SPDX-License-Identifier: Apache-2.0
from typing import Any, Literal
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AwareDatetime
from sqlalchemy import Table

from payinbox.api import schemas as m
from payinbox.api.deps import authorize
from payinbox.api.pagination import Limit, decode_cursor, encode_cursor
from payinbox.db.repositories import admin as db
from payinbox.db.repositories import findings

errors: dict[int | str, dict[str, Any]] = {
    code: {"model": m.Error} for code in (401, 404, 409, 422, 500)
}
router = APIRouter(prefix="/admin", dependencies=[Depends(authorize)], responses=errors)


def listing(
    request: Request, table: Table, limit: int, cursor: str | None, **params: Any
) -> dict[str, Any]:
    anchor = decode_cursor(cursor) if cursor is not None else None
    try:
        with request.app.state.sessions() as s:
            rows = (
                findings.list_findings(s, params, limit, anchor)
                if table is findings.table
                else db.page(s, table, params, limit, anchor)
            )
    except db.BadCursor:
        raise HTTPException(422, "cursor") from None
    token = None
    if len(rows) > limit:
        row = rows[limit - 1]
        token = encode_cursor(row["received_at" if table is db.events else "created_at"], row["id"])
    return {"items": rows[:limit], "next_cursor": token}


def get(request: Request, table: Table, key: UUID, replay: bool = False) -> dict[str, Any]:
    try:
        with request.app.state.sessions.begin() as s:
            if not replay:
                return db.detail(s, table, key)
            result = db.replay(s, table, key, request.app.state.clock())
        structlog.get_logger().info("replay_requested", resource=table.name, id=str(key), queued=1)
        return result
    except db.Missing:
        raise HTTPException(404) from None
    except db.Conflict:
        raise HTTPException(409) from None


@router.post("/replay", operation_id="replayRange", response_model=m.ReplayResult)
def replay_range(request: Request, body: m.ReplayRequest) -> dict[str, Any]:
    params = body.model_dump(exclude={"dry_run", "max_events"}, exclude_none=True)
    with request.app.state.sessions.begin() as s:
        result = db.replay_range(
            s, params, body.dry_run, body.max_events, request.app.state.clock()
        )
    structlog.get_logger().info(
        "replay_requested", matched=result["matched"], queued=result["queued"]
    )
    return result


@router.get("/events", operation_id="listEvents", response_model=m.Page[m.InboxEvent])
def list_events(
    request: Request,
    limit: Limit = 50,
    cursor: str | None = None,
    status: Literal["pending", "processed", "ignored", "failed"] | None = None,
    event_type: str | None = None,
    gateway_event_id: str | None = None,
    received_from: AwareDatetime | None = None,
    received_to: AwareDatetime | None = None,
) -> dict[str, Any]:
    return listing(
        request,
        db.events,
        limit,
        cursor,
        status=status,
        event_type=event_type,
        gateway_event_id=gateway_event_id,
        received_from=received_from,
        received_to=received_to,
    )


@router.get(
    "/events/{id}",
    operation_id="getEvent",
    response_model=m.InboxEventDetail,
    response_model_exclude_unset=True,
)
def get_events(request: Request, id: UUID) -> dict[str, Any]:
    return get(request, db.events, id)


@router.post("/events/{id}/replay", operation_id="replayEvent", response_model=m.InboxEvent)
def replay_events(request: Request, id: UUID) -> dict[str, Any]:
    return get(request, db.events, id, True)


@router.get("/payments", operation_id="listPayments", response_model=m.Page[m.Payment])
def list_payments(
    request: Request,
    limit: Limit = 50,
    cursor: str | None = None,
    state: str | None = None,
    gateway_order_id: str | None = None,
    gateway_payment_id: str | None = None,
) -> dict[str, Any]:
    return listing(
        request,
        db.payments,
        limit,
        cursor,
        state=state,
        gateway_order_id=gateway_order_id,
        gateway_payment_id=gateway_payment_id,
    )


@router.get(
    "/payments/{id}",
    operation_id="getPayment",
    response_model=m.PaymentDetail,
    response_model_exclude_unset=True,
)
def get_payments(request: Request, id: UUID) -> dict[str, Any]:
    return get(request, db.payments, id)


@router.get("/refunds", operation_id="listRefunds", response_model=m.Page[m.Refund])
def list_refunds(
    request: Request,
    limit: Limit = 50,
    cursor: str | None = None,
    state: str | None = None,
    gateway_payment_id: str | None = None,
    gateway_refund_id: str | None = None,
) -> dict[str, Any]:
    return listing(
        request,
        db.refunds,
        limit,
        cursor,
        state=state,
        gateway_payment_id=gateway_payment_id,
        gateway_refund_id=gateway_refund_id,
    )


@router.get(
    "/refunds/{id}",
    operation_id="getRefund",
    response_model=m.RefundDetail,
    response_model_exclude_unset=True,
)
def get_refunds(request: Request, id: UUID) -> dict[str, Any]:
    return get(request, db.refunds, id)


@router.get("/deliveries", operation_id="listDeliveries", response_model=m.Page[m.Delivery])
def list_deliveries(
    request: Request,
    limit: Limit = 50,
    cursor: str | None = None,
    status: Literal["pending", "succeeded", "dead"] | None = None,
) -> dict[str, Any]:
    return listing(request, db.deliveries, limit, cursor, status=status)


@router.get(
    "/deliveries/{id}",
    operation_id="getDelivery",
    response_model=m.DeliveryDetail,
    response_model_exclude_unset=True,
)
def get_deliveries(request: Request, id: UUID) -> dict[str, Any]:
    return get(request, db.deliveries, id)


@router.post("/deliveries/{id}/replay", operation_id="replayDelivery", response_model=m.Delivery)
def replay_deliveries(request: Request, id: UUID) -> dict[str, Any]:
    return get(request, db.deliveries, id, True)


@router.get("/findings", operation_id="listFindings", response_model=m.Page[m.Finding])
def list_findings(
    request: Request,
    limit: Limit = 50,
    cursor: str | None = None,
    finding_type: Literal["repaired", "conflict", "not_found", "error"] | None = None,
    run_id: UUID | None = None,
) -> dict[str, Any]:
    return listing(request, findings.table, limit, cursor, finding_type=finding_type, run_id=run_id)

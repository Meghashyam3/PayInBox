# SPDX-License-Identifier: Apache-2.0
import json
from dataclasses import dataclass

import structlog
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError, TimeoutError
from sqlalchemy.orm import Session, sessionmaker

from payinbox.config import Settings
from payinbox.db.repositories.inbox import insert_event
from payinbox.gateways.base import MissingEventIdError, SignatureError
from payinbox.gateways.razorpay.adapter import RazorpayAdapter, event_type

log = structlog.get_logger()
router = APIRouter()


def error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


@dataclass(frozen=True)
class Decision:
    payload: dict[str, object] | None
    kind: str
    status: str
    reason: str | None


def invalid_number(token: str) -> None:
    raise ValueError


def classify(raw: bytes, adapter: RazorpayAdapter) -> Decision:
    try:
        obj = json.loads(raw.decode("utf8"), parse_constant=invalid_number)
    except (ValueError, RecursionError):
        return Decision(None, "unknown", "failed", "invalid_json")
    if not isinstance(obj, dict):
        return Decision(None, "unknown", "failed", "invalid_payload_shape")
    try:
        encoded = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode()
        if b"\\u0000" in encoded:
            raise ValueError
    except (ValueError, RecursionError):
        return Decision(None, "unknown", "failed", "unstorable_payload")
    kind = event_type(obj)
    if kind in adapter.supported_event_types():
        return Decision(obj, kind, "pending", None)
    return Decision(obj, kind, "ignored", "unsupported_event_type")


def store(factory: sessionmaker[Session], eid: str, raw: bytes, d: Decision) -> str:
    with factory.begin() as session:
        result = insert_event(
            session,
            gateway="razorpay",
            gateway_event_id=eid,
            event_type=d.kind,
            raw_body=raw.decode("utf8", "replace").replace("\0", "\ufffd"),
            payload=d.payload,
            status=d.status,
            reason=d.reason,
        )
    if not result.inserted:
        return "duplicate"
    return {"pending": "accepted", "ignored": "ignored", "failed": "stored_invalid"}[d.status]


def oversized() -> JSONResponse:
    log.warning("webhook_rejected_size", status=413)
    return error(413, "payload_too_large", "Payload too large")


@router.post(
    "/webhooks/razorpay",
    operation_id="receiveRazorpayWebhook",
    responses={code: {"description": "Webhook response"} for code in (200, 400, 401, 413, 503)},
    openapi_extra={
        "parameters": [
            {"name": name, "in": "header", "required": True, "schema": {"type": "string"}}
            for name in ("X-Razorpay-Signature", "x-razorpay-event-id")
        ],
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": {"type": "object", "additionalProperties": True}}
            },
        },
    },
)
async def ingest(request: Request) -> JSONResponse:
    settings: Settings = request.app.state.settings
    adapter: RazorpayAdapter = request.app.state.adapter
    limit = settings.max_body_bytes
    length = request.headers.get("content-length")
    if length and length.isdecimal() and int(length) > limit:
        return oversized()
    buffer = bytearray()
    async for chunk in request.stream():
        if len(buffer) + len(chunk) > limit:
            return oversized()
        buffer.extend(chunk)
    raw = bytes(buffer)
    del buffer
    try:
        eid = adapter.verify(request.headers, raw).gateway_event_id
    except SignatureError:
        log.warning("webhook_rejected_signature", status=401)
        return error(401, "invalid_signature", "Signature verification failed")
    except MissingEventIdError:
        log.warning("webhook_rejected_event_id", status=400)
        return error(400, "missing_event_id", "Missing or invalid event ID")
    d = classify(raw, adapter)
    logger = log.bind(gateway_event_id=eid, event_type=d.kind)
    try:
        outcome = await run_in_threadpool(store, request.app.state.sessions, eid, raw, d)
    except (DBAPIError, TimeoutError):
        logger.error("webhook_storage_error", status=503)
        return error(503, "unavailable", "Storage unavailable")
    except Exception:
        logger.error("webhook_storage_error", status=500)
        return error(500, "internal_error", "Internal server error")
    logger.info("webhook_" + outcome, status=outcome)
    return JSONResponse({"status": outcome})

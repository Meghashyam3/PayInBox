# SPDX-License-Identifier: Apache-2.0
from datetime import UTC
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from pydantic.json_schema import SkipJsonSchema

Stamp = Annotated[AwareDatetime, AfterValidator(lambda v: v.astimezone(UTC))]


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None


class ErrorBody(BaseModel):
    code: Literal[
        "invalid_signature",
        "missing_event_id",
        "payload_too_large",
        "unauthorized",
        "not_found",
        "validation_error",
        "conflict",
        "unavailable",
        "internal_error",
    ]
    message: str


class Error(BaseModel):
    error: ErrorBody


class InboxEvent(BaseModel):
    id: UUID
    gateway: str
    gateway_event_id: str
    event_type: str
    status: Literal["pending", "processed", "ignored", "failed"]
    reason: str | None = None
    error: str | None = None
    attempts: int
    replay_count: int
    received_at: Stamp
    processed_at: Stamp | None = None
    redacted_at: Stamp | None = None


class Transition(BaseModel):
    id: UUID
    entity_type: Literal["payment", "refund", "order"]
    entity_id: UUID
    inbox_event_id: UUID | None = None
    finding_id: UUID | None = None
    source: Literal["webhook", "reconciliation"]
    from_state: str | None = None
    to_state: str | None = None
    outcome: Literal["applied", "ignored"]
    reason_code: str
    decided_at: Stamp


class InboxEventDetail(InboxEvent):
    transitions: list[Transition] = Field(default_factory=list)


class Payment(BaseModel):
    id: UUID
    gateway: str
    gateway_payment_id: str
    gateway_order_id: str | None = None
    state: str | None = None
    amount_minor: int | None = Field(None, ge=0)
    currency: str | None = Field(None, min_length=3, max_length=3)
    amount_refunded_minor: int = Field(0, ge=0)
    method: str | None = None
    version: int
    last_event_at: Stamp | None = None
    last_reconciled_at: Stamp | None = None
    created_at: Stamp
    updated_at: Stamp


class PaymentDetail(Payment):
    transitions: list[Transition] = Field(default_factory=list)


class Refund(BaseModel):
    id: UUID
    gateway: str
    gateway_refund_id: str
    gateway_payment_id: str
    payment_id: UUID | None = None
    state: str | None = None
    amount_minor: int | None = Field(None, ge=0)
    currency: str | None = None
    version: int
    last_event_at: Stamp | None = None
    created_at: Stamp
    updated_at: Stamp


class RefundDetail(Refund):
    transitions: list[Transition] = Field(default_factory=list)


class Delivery(BaseModel):
    id: UUID
    transition_id: UUID
    envelope_id: UUID
    status: Literal["pending", "succeeded", "dead"]
    attempts: int
    next_attempt_at: Stamp
    dead_reason: str | None = None
    last_error: str | None = None
    created_at: Stamp
    delivered_at: Stamp | None = None


class DeliveryAttempt(BaseModel):
    attempt_number: int
    attempted_at: Stamp
    status_code: int | None = None
    duration_ms: int
    response_snippet: str | None = Field(None, max_length=1024)
    error: str | None = None
    outcome: Literal["success", "retryable_failure", "permanent_failure"]


class PaymentObject(BaseModel):
    id: str = Field(default_factory=str)
    order_id: str | None = None
    state_before: str | None = None
    state_after: str | None = None
    amount: int | None = None
    currency: str | None = None
    method: str | None = None


class RefundObject(BaseModel):
    id: str = Field(default_factory=str)
    payment_id: str = Field(default_factory=str)
    auto_refund: bool | None = None
    state_before: str | None = None
    state_after: str | None = None
    amount: int | None = None
    currency: str | None = None


class OrderObject(BaseModel):
    id: str = Field(default_factory=str)
    status_before: str | None = None
    status_after: str | None = None


class Envelope(BaseModel):
    id: UUID
    type: Literal[
        "payment.authorized",
        "payment.captured",
        "payment.failed",
        "payment.refunded",
        "order.paid",
        "refund.created",
        "refund.processed",
        "refund.failed",
    ]
    gateway: Literal["razorpay"]
    gateway_event_id: str | None
    source: Literal["webhook", "reconciliation"]
    occurred_at: Stamp
    payment: PaymentObject | SkipJsonSchema[None] = None
    refund: RefundObject | SkipJsonSchema[None] = None
    order: OrderObject | SkipJsonSchema[None] = None


class DeliveryDetail(Delivery):
    envelope: Envelope | SkipJsonSchema[None] = None
    attempts_log: list[DeliveryAttempt] = Field(default_factory=list)


class ReplayRequest(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def no_nulls(cls, value: object) -> object:
        if isinstance(value, dict) and None in value.values():
            raise ValueError("null is invalid")
        return value

    model_config = ConfigDict(extra="forbid")
    status: Literal["processed", "failed"] | SkipJsonSchema[None] = None
    event_type: str | SkipJsonSchema[None] = None
    received_from: Stamp | SkipJsonSchema[None] = None
    received_to: Stamp | SkipJsonSchema[None] = None
    dry_run: bool = True
    max_events: int = Field(1000, ge=1, le=10000)


class ReplayResult(BaseModel):
    dry_run: bool
    matched: int
    queued: int
    sample_ids: list[UUID] = Field(default_factory=list, max_length=50)


class Finding(BaseModel):
    id: UUID
    run_id: UUID
    entity_type: Literal["payment", "refund"]
    entity_id: UUID
    finding_type: Literal["repaired", "conflict", "not_found", "error"]
    local_state: str | None = None
    gateway_state: str | None = None
    action: Literal["applied_transition", "none"]
    evidence: dict[str, object] = Field(default_factory=dict)
    created_at: Stamp

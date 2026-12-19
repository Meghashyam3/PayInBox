# SPDX-License-Identifier: Apache-2.0
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from payinbox.domain.models import DomainEvent
from payinbox.domain.reconcile import RemoteSnapshot


class SignatureError(Exception):
    pass


class MissingEventIdError(Exception):
    pass


@dataclass(frozen=True)
class VerifiedRequest:
    gateway_event_id: str


class GatewayAdapter(Protocol):
    name: str

    def fetch_payment(self, id: str) -> RemoteSnapshot: ...
    def fetch_refund(self, id: str) -> RemoteSnapshot: ...

    def verify(self, headers: Mapping[str, str], raw_body: bytes) -> VerifiedRequest: ...
    def supported_event_types(self) -> frozenset[str]: ...

    def parse(self, payload: dict[str, object], received_at: datetime) -> list[DomainEvent]: ...


class ParseError(ValueError):
    pass


class GatewayProtocolError(Exception):
    pass


class GatewayUnavailable(Exception):
    pass


class GatewayAuthError(Exception):
    pass


class GatewayNotFound(Exception):
    pass


class GatewayRateLimited(Exception):
    def __init__(self, retry_after_seconds: int | None = None):
        self.retry_after_seconds = retry_after_seconds
        super().__init__("Gateway rate limited")

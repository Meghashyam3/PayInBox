# SPDX-License-Identifier: Apache-2.0
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol


class SignatureError(Exception):
    pass


class MissingEventIdError(Exception):
    pass


@dataclass(frozen=True)
class VerifiedRequest:
    gateway_event_id: str


class GatewayAdapter(Protocol):
    name: str

    def verify(self, headers: Mapping[str, str], raw_body: bytes) -> VerifiedRequest: ...
    def supported_event_types(self) -> frozenset[str]: ...

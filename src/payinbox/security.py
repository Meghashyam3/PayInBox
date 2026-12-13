# SPDX-License-Identifier: Apache-2.0
import hmac
from collections.abc import Sequence


def compute_hmac_hex(secret: bytes, body: bytes) -> str:
    return hmac.digest(secret, body, "sha256").hex()


def verify_signature(secrets: Sequence[bytes], body: bytes, received: str | None) -> bool:
    if not received:
        return False
    candidate = received.strip().lower().encode()
    valid = False
    for secret in secrets:
        valid |= hmac.compare_digest(compute_hmac_hex(secret, body).encode(), candidate)
    return valid

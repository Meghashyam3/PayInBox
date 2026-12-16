# SPDX-License-Identifier: Apache-2.0
import base64
import json
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import HTTPException, Query

Limit = Annotated[int, Query(ge=1, le=200)]


def encode_cursor(timestamp: datetime, key: UUID) -> str:
    data = json.dumps(
        {"t": timestamp.astimezone(UTC).isoformat(), "id": str(key)}, separators=(",", ":")
    )
    return base64.urlsafe_b64encode(data.encode()).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        if len(cursor) > 256:
            raise ValueError
        obj = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        ts = datetime.fromisoformat(obj["t"])
        uid = UUID(obj["id"])
        if ts.tzinfo is None or encode_cursor(ts, uid) != cursor:
            raise ValueError
        return ts, uid
    except (TypeError, ValueError, KeyError, AttributeError, OverflowError):
        raise HTTPException(422, "cursor") from None

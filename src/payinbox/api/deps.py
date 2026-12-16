# SPDX-License-Identifier: Apache-2.0
import structlog
from fastapi import HTTPException, Request

from payinbox.security import verify_bearer


def authorize(request: Request) -> None:
    headers = request.headers.getlist("authorization")
    try:
        key = request.app.state.settings.require_admin()
    except ValueError:
        key = b""
    if len(headers) != 1 or not key or not verify_bearer(headers[0], key):
        structlog.get_logger().warning("admin_unauthorised")
        raise HTTPException(401, headers={"WWW-Authenticate": "Bearer"})

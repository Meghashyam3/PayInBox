# SPDX-License-Identifier: Apache-2.0
from datetime import UTC, datetime

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from payinbox.api import admin
from payinbox.api.deps import authorize
from payinbox.api.webhooks import error, router
from payinbox.config import Settings
from payinbox.db.session import sessions
from payinbox.gateways.razorpay.adapter import RazorpayAdapter
from payinbox.logging import configure_logging


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings)
    app = FastAPI(openapi_url=None)
    app.state.settings = settings
    app.state.sessions = sessions(settings)
    app.state.adapter = RazorpayAdapter(
        [s.get_secret_value().encode() for s in settings.razorpay_webhook_secrets]
    )
    app.state.clock = lambda: datetime.now(UTC)
    app.include_router(router)
    app.include_router(admin.router)

    @app.middleware("http")
    async def audit(request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not request.url.path.startswith("/admin/"):
            return await call_next(request)
        try:
            response = await call_next(request)
        except Exception:
            response = error(500, "internal_error", "Internal server error")
        structlog.get_logger().info(
            "admin_request",
            method=request.method,
            route=getattr(request.scope.get("route"), "path", "unknown"),
            status=response.status_code,
        )
        return response

    @app.exception_handler(HTTPException)
    def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        if request.url.path.startswith("/admin/"):
            code, message = {
                401: ("unauthorized", "Authentication required"),
                404: ("not_found", "Resource not found"),
                409: ("conflict", "Replay unavailable"),
                500: ("internal_error", "Internal server error"),
            }.get(exc.status_code, ("validation_error", "Invalid request"))
            if exc.status_code == 422 and exc.detail == "cursor":
                message = "Invalid parameter: cursor"
            response = error(exc.status_code, code, message)
            response.headers.update(exc.headers or {})
            return response
        return error(
            exc.status_code,
            "not_found" if exc.status_code == 404 else "validation_error",
            "Request rejected",
        )

    @app.exception_handler(RequestValidationError)
    def validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        if request.url.path.startswith("/admin/"):
            # FastAPI parses JSON before running router dependencies.
            if any(item["type"] == "json_invalid" for item in exc.errors()):
                try:
                    authorize(request)
                except HTTPException as denied:
                    return http_error(request, denied)
            fields = sorted(
                {
                    str(e["loc"][-1])
                    if e["loc"] and e["type"] not in ("extra_forbidden", "json_invalid")
                    else "body"
                    for e in exc.errors()
                }
            )
            return error(422, "validation_error", "Invalid parameters: " + ", ".join(fields))
        return error(422, "validation_error", "Invalid request")

    @app.exception_handler(Exception)
    def unexpected(request: Request, exc: Exception) -> JSONResponse:
        return error(500, "internal_error", "Internal server error")

    @app.get("/health", operation_id="health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app

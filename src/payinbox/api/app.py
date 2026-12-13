# SPDX-License-Identifier: Apache-2.0
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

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
    app.include_router(router)

    @app.exception_handler(HTTPException)
    def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        return error(
            exc.status_code,
            "not_found" if exc.status_code == 404 else "validation_error",
            "Request rejected",
        )

    @app.exception_handler(RequestValidationError)
    def validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        return error(422, "validation_error", "Invalid request")

    @app.exception_handler(Exception)
    def unexpected(request: Request, exc: Exception) -> JSONResponse:
        return error(500, "internal_error", "Internal server error")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app

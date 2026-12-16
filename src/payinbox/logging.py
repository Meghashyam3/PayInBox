# SPDX-License-Identifier: Apache-2.0
import logging
import re

import structlog
from structlog.typing import EventDict, WrappedLogger

from payinbox.config import Settings

SENSITIVE = re.compile(
    "secret|signature|authorization|api_key|password|token|raw_body|payload|email|contact|card|vpa",
    re.I,
)


def clean(value: object) -> object:
    if isinstance(value, dict):
        return {
            k: "[redacted]" if SENSITIVE.search(str(k).replace("-", "_")) else clean(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [clean(item) for item in value]
    return value


def redact(logger: WrappedLogger, method: str, event: EventDict) -> EventDict:
    result = clean(event)
    if not isinstance(result, dict):
        raise TypeError("Expected a redacted event mapping")
    return result


def configure_logging(settings: Settings) -> None:
    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelName(settings.log_level)
        ),
        processors=[
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.add_log_level,
            redact,
            structlog.dev.ConsoleRenderer()
            if settings.environment == "development" and settings.log_format == "console"
            else structlog.processors.JSONRenderer(),
        ],
    )

# SPDX-License-Identifier: Apache-2.0
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from payinbox.config import Settings


def engine_for(settings: Settings) -> Engine:
    return create_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": settings.db_connect_timeout_seconds},
    )


def sessions(settings: Settings) -> sessionmaker[Session]:
    return sessionmaker(engine_for(settings))

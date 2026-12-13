# SPDX-License-Identifier: Apache-2.0
from alembic import context

from payinbox.config import Settings
from payinbox.db.models import Base
from payinbox.db.session import engine_for

engine = engine_for(Settings())
try:
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
finally:
    engine.dispose()

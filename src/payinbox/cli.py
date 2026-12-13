# SPDX-License-Identifier: Apache-2.0
import typer
import uvicorn

from payinbox import __version__
from payinbox.api.app import create_app
from payinbox.config import Settings

app = typer.Typer()


@app.command()
def version() -> None:
    typer.echo(__version__)


@app.command()
def serve() -> None:
    settings = Settings()
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level=settings.log_level.lower(),
        access_log=False,
    )


@app.command()
def migrate(downgrade_to: str | None = None) -> None:
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "db" / "migrations"))
    if downgrade_to is None:
        command.upgrade(config, "head")
    else:
        command.downgrade(config, downgrade_to)


@app.command()
def worker() -> None:
    from payinbox.logging import configure_logging
    from payinbox.workers.runner import run_worker

    settings = Settings()
    configure_logging(settings)
    run_worker(settings)

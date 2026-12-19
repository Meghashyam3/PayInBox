# SPDX-License-Identifier: Apache-2.0
import typer
import uvicorn
from pydantic import ValidationError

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
    try:
        settings.require_admin()
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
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

    try:
        settings = Settings()
        settings.require_forwarding()
        if settings.reconcile_enabled:
            settings.gateway_auth()
    except ValidationError as exc:
        for error in exc.errors(include_input=False):
            field = str(error["loc"][0]).upper() if error["loc"] else ""
            if field and not field.startswith("PAYINBOX_"):
                field = "PAYINBOX_" + field
            typer.echo(f"{field} {error['msg']}".strip(), err=True)
        raise typer.Exit(2) from None
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    configure_logging(settings)
    run_worker(settings)


@app.command()
def reconcile(once: bool = False) -> None:
    import json
    import sys
    from contextlib import redirect_stdout
    from dataclasses import asdict

    from payinbox.db.session import sessions
    from payinbox.gateways.razorpay.adapter import RazorpayAdapter
    from payinbox.gateways.razorpay.client import RazorpayClient
    from payinbox.logging import configure_logging
    from payinbox.workers.reconciler import run_reconciliation
    from payinbox.workers.runner import SystemClock

    if not once:
        raise typer.BadParameter("--once required")
    try:
        settings = Settings()
        settings.gateway_auth()
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    with redirect_stdout(sys.stderr):
        configure_logging(settings)
        result = run_reconciliation(
            settings,
            sessions(settings),
            RazorpayAdapter([], RazorpayClient(settings)),
            SystemClock(),
        )
    typer.echo(json.dumps(asdict(result), default=str))
    raise typer.Exit({"completed": 0, "aborted": 1, "skipped_lock_held": 3}[result.outcome])

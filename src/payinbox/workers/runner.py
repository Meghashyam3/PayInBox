# SPDX-License-Identifier: Apache-2.0
import signal
from datetime import UTC, datetime
from threading import Event, Thread
from uuid import uuid4

import structlog
from sqlalchemy.exc import SQLAlchemyError

from payinbox.config import Settings
from payinbox.db.session import sessions
from payinbox.gateways.razorpay.adapter import RazorpayAdapter

from .processor import ProcessResult, process_next_event


def run_loop(settings: Settings, stop: Event) -> None:
    factory = sessions(settings)
    adapter = RazorpayAdapter(
        [s.get_secret_value().encode() for s in settings.razorpay_webhook_secrets]
    )
    while not stop.is_set():
        try:
            result = process_next_event(
                factory, adapter, settings, lambda: datetime.now(UTC), uuid4
            )
        except SQLAlchemyError:
            structlog.get_logger().error("event_failed", reason="database_unavailable")
            result = ProcessResult.IDLE
        if result == ProcessResult.IDLE:
            stop.wait(settings.worker_poll_interval_seconds)


def run_worker(settings: Settings) -> None:
    stop = Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    thread = Thread(target=run_loop, args=(settings, stop), daemon=True)
    thread.start()
    while thread.is_alive() and not stop.wait(0.1):
        pass
    if not stop.is_set():
        raise RuntimeError("Processor stopped unexpectedly")
    thread.join(settings.shutdown_grace_seconds)

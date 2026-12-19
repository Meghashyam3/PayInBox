# SPDX-License-Identifier: Apache-2.0
import signal
from datetime import UTC, datetime
from random import Random
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

import structlog
from sqlalchemy.exc import SQLAlchemyError

from payinbox.config import Settings
from payinbox.db.session import sessions
from payinbox.gateways.razorpay.adapter import RazorpayAdapter
from payinbox.gateways.razorpay.client import RazorpayClient
from payinbox.security import SystemResolver
from payinbox.workers.forwarder import forward_batch

from .processor import ProcessResult, process_next_event
from .reconciler import run_reconciliation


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
    run_threads(settings, stop)


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


def forward_loop(settings: Settings, stop: Event) -> None:
    factory = sessions(settings)
    rng = Random()  # Retry timing jitter only.  # nosec B311
    while not stop.is_set():
        try:
            if forward_batch(factory, settings, SystemClock(), rng, SystemResolver(), stop=stop):
                continue
        except SQLAlchemyError:
            structlog.get_logger().error("delivery_failed", reason="database_unavailable")
        stop.wait(settings.worker_poll_interval_seconds)


def run_threads(settings: Settings, stop: Event) -> None:
    threads = [
        Thread(target=loop, args=(settings, stop), daemon=True) for loop in (run_loop, forward_loop)
    ]
    if settings.reconcile_enabled:
        threads.append(Thread(target=reconcile_loop, args=(settings, stop), daemon=True))
    for thread in threads:
        thread.start()
    while not stop.wait(0.1):
        if not all(thread.is_alive() for thread in threads):
            stop.set()
            raise RuntimeError("Worker stopped unexpectedly")
    deadline = monotonic() + settings.shutdown_grace_seconds
    for thread in threads:
        thread.join(max(0.0, deadline - monotonic()))
    structlog.get_logger().info("shutdown", grace_expired=any(t.is_alive() for t in threads))


def reconcile_loop(settings: Settings, stop: Event) -> None:
    factory = sessions(settings)
    adapter = RazorpayAdapter([], RazorpayClient(settings))
    while not stop.is_set():
        try:
            run_reconciliation(settings, factory, adapter, SystemClock(), uuid4, "schedule", stop)
        except Exception as exc:
            structlog.get_logger().error("gateway_error", reason=type(exc).__name__)
        stop.wait(settings.reconcile_interval_seconds)

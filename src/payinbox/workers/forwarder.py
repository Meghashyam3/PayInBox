# SPDX-License-Identifier: Apache-2.0
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from threading import Event
from typing import Protocol
from uuid import UUID

import httpx
import structlog
from sqlalchemy.orm import Session, sessionmaker

from payinbox import __version__
from payinbox.config import Settings
from payinbox.db.repositories.deliveries import Claim, claim_due, fenced, record_result
from payinbox.domain.backoff import RandomSource, next_delay
from payinbox.domain.delivery import classify_result, decide_after_attempt
from payinbox.security import Resolver, TargetNotAllowed, sign_envelope, validate_target


class Clock(Protocol):
    def now(self) -> datetime: ...


@dataclass(frozen=True)
class DeliveryResult:
    delivery_id: UUID
    status: str


@dataclass(frozen=True)
class Response:
    code: int | None = None
    snippet: str | None = None
    error: str | None = None


def authority(host: str, port: int, scheme: str) -> str:
    name = f"[{host}]" if ":" in host else host
    return name if port == (443 if scheme == "https" else 80) else f"{name}:{port}"


def send(
    item: Claim, settings: Settings, at: datetime, resolver: Resolver, client: httpx.Client
) -> Response:
    key = settings.require_forwarding()
    try:
        t = validate_target(
            settings.forward_url,
            allow_private=settings.allow_private_targets,
            allow_insecure=settings.allow_insecure_targets,
            resolver=resolver,
        )
        timestamp = int(at.timestamp())
        body = json.dumps(
            item.payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False
        ).encode()
        host = t.host.encode("idna").decode()
        headers = {
            "Content-Type": "application/json",
            "User-Agent": f"payinbox/{__version__}",
            "X-PayInbox-Event-Id": str(item.envelope_id),
            "X-PayInbox-Timestamp": str(timestamp),
            "X-PayInbox-Signature": sign_envelope(key, timestamp, body),
            "Host": authority(host, t.port, t.scheme),
            "Accept-Encoding": "identity",
        }
        ip = authority(t.ip, t.port, t.scheme)
        url = f"{t.scheme}://{ip}{t.path_and_query}"
        timeout = httpx.Timeout(
            settings.forward_read_timeout_seconds, connect=settings.forward_connect_timeout_seconds
        )
        with client.stream(
            "POST",
            url,
            headers=headers,
            content=body,
            extensions={"sni_hostname": host},
            timeout=timeout,
            follow_redirects=False,
        ) as r:
            raw = (
                r.content[:1024] if r.is_stream_consumed else next(r.iter_raw(chunk_size=1024), b"")
            )
            return Response(r.status_code, raw.decode(errors="replace").replace("\x00", "\ufffd"))
    except TargetNotAllowed:
        structlog.get_logger().warning("target_rejected", delivery_id=str(item.id))
        return Response(error="target_not_allowed")
    except httpx.TimeoutException:
        return Response(error="timeout")
    except (httpx.NetworkError, httpx.RemoteProtocolError, OSError):
        return Response(error="network")
    except Exception as exc:
        return Response(error="network: " + type(exc).__name__)


def forward_batch(
    session_factory: sessionmaker[Session],
    settings: Settings,
    clock: Clock,
    rng: RandomSource,
    resolver: Resolver,
    http_client_factory: Callable[..., httpx.Client] = httpx.Client,
    stop: Event | None = None,
) -> list[DeliveryResult]:
    if stop and stop.is_set():
        return []
    with session_factory.begin() as session:
        claimed_at = clock.now()
        items = claim_due(session, claimed_at, settings.lease_seconds, settings.worker_batch_size)
    if not items:
        return []
    results = []
    with http_client_factory(
        verify=True,
        trust_env=False,
        follow_redirects=False,
        limits=httpx.Limits(max_keepalive_connections=0),
    ) as client:
        for item in items:
            # A slow earlier request may consume the lease for the rest of this batch.
            if (stop and stop.is_set()) or clock.now() >= claimed_at + timedelta(
                seconds=settings.lease_seconds
            ):
                with session_factory.begin() as session:
                    session.execute(
                        fenced(item.id, item.lease_token).values(
                            locked_until=None, lease_token=None
                        )
                    )
                continue
            log = structlog.get_logger().bind(delivery_id=str(item.id))
            log.info("delivery_claimed")
            at = clock.now()
            start = time.monotonic()
            client.cookies.clear()
            result = send(item, settings, at, resolver, client)
            elapsed = int((time.monotonic() - start) * 1000)
            now = clock.now()
            classification = classify_result(result.code, result.error)
            step = decide_after_attempt(
                item.attempts + 1, settings.forward_max_attempts, classification
            )
            next_at = None
            if step.retry:
                delay = next_delay(
                    item.attempts + 1,
                    settings.forward_base_delay_seconds,
                    settings.forward_backoff_factor,
                    settings.forward_max_delay_seconds,
                    rng,
                )
                next_at = now + timedelta(seconds=delay)
            outcome = classification.outcome.value
            error = result.error or (None if step.status == "succeeded" else f"HTTP {result.code}")
            log.info(
                "delivery_attempt", status_code=result.code, duration_ms=elapsed, outcome=outcome
            )
            with session_factory.begin() as session:
                if not record_result(
                    session,
                    item.id,
                    item.lease_token,
                    step=step,
                    now=now,
                    attempted_at=at,
                    outcome=outcome,
                    status_code=result.code,
                    duration_ms=elapsed,
                    snippet=result.snippet,
                    error=error,
                    next_at=next_at,
                ):
                    continue
            results.append(DeliveryResult(item.id, step.status))
            if next_at:
                log.info("delivery_retry_scheduled", next_attempt_at=next_at.isoformat())
            elif step.dead_reason:
                log.warning("delivery_dead", dead_reason=step.dead_reason)
            else:
                log.info("delivery_succeeded")
    return results

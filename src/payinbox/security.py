# SPDX-License-Identifier: Apache-2.0
import hmac
import socket
from collections.abc import Sequence
from dataclasses import dataclass
from ipaddress import IPv6Address, ip_address
from typing import Protocol
from urllib.parse import urlsplit


def compute_hmac_hex(secret: bytes, body: bytes) -> str:
    return hmac.digest(secret, body, "sha256").hex()


def verify_signature(secrets: Sequence[bytes], body: bytes, received: str | None) -> bool:
    if not received:
        return False
    candidate = received.strip().lower().encode()
    valid = False
    for secret in secrets:
        valid |= hmac.compare_digest(compute_hmac_hex(secret, body).encode(), candidate)
    return valid


def sign_envelope(secret: bytes, timestamp: int, body: bytes) -> str:
    return compute_hmac_hex(secret, f"{timestamp}.".encode() + body)


class Resolver(Protocol):
    def resolve(self, host: str, port: int) -> list[str]: ...


class SystemResolver:
    def resolve(self, host: str, port: int) -> list[str]:
        return [str(row[4][0]) for row in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]


class TargetNotAllowed(ValueError):
    pass


@dataclass(frozen=True)
class ValidatedTarget:
    scheme: str
    host: str
    port: int
    path_and_query: str
    ip: str


def checked_ip(value: str, private: bool) -> str:
    addr = ip_address(value)
    if isinstance(addr, IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    if "%" in value or (
        not private and (not addr.is_global or addr.is_multicast or addr.is_reserved)
    ):
        raise TargetNotAllowed("public addresses required")
    return str(addr)


def parse_target(url: str, allow_insecure: bool, allow_private: bool) -> tuple[str, str, int, str]:
    try:
        u = urlsplit(url)
        host = u.hostname
        port = u.port
    except ValueError:
        raise TargetNotAllowed("invalid target") from None
    if u.scheme != "https" and not (allow_insecure and u.scheme == "http"):
        raise TargetNotAllowed("https required")
    if (
        not host
        or u.username is not None
        or port == 0
        or any(c in url for c in "\\\r\n\t #")
        or "%" in host
    ):
        raise TargetNotAllowed("invalid host or URL")
    try:
        ip_address(host)
    except ValueError:
        pass
    else:
        checked_ip(host, allow_private)
    return (
        u.scheme,
        host,
        port or (443 if u.scheme == "https" else 80),
        (u.path or "/") + ("?" + u.query if u.query else ""),
    )


def validate_target(
    url: str, *, allow_insecure: bool, allow_private: bool, resolver: Resolver
) -> ValidatedTarget:
    scheme, host, port, path = parse_target(url, allow_insecure, allow_private)
    answers = resolver.resolve(host, port)
    try:
        ips = [checked_ip(a, allow_private) for a in answers]
    except ValueError:
        raise TargetNotAllowed("valid public addresses required") from None
    if not ips:
        raise TargetNotAllowed("empty resolution")
    return ValidatedTarget(scheme, host, port, path, ips[0])


def verify_bearer(authorization_header: str | None, key: bytes) -> bool:
    parts = (authorization_header or "").split()
    return (
        len(parts) == 2
        and parts[0].lower() == "bearer"
        and hmac.compare_digest(parts[1].encode(), key)
    )

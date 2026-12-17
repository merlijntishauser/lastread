"""The addresses a reader gives this computer to send things to: their own
server, a webhook. What goes there carries a token and what they read, so
it goes over https, or stays on this computer."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

PORTS = {"https": 443, "http": 80}


def loopback(host: str) -> bool:
    """Whether this is the computer itself: nothing sent there crosses a network."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def safe(url: str) -> bool:
    """Whether a token can be sent there: https, or plain http to this computer itself."""
    where = _origin(url)
    return where is not None and (where[0] == "https" or loopback(where[1]))


def same_server(one: str, other: str) -> bool:
    """Whether both addresses lead to the same place: scheme, host and port."""
    where = _origin(one)
    return where is not None and where == _origin(other)


def _origin(url: str) -> tuple[str, str, int] | None:
    """(scheme, host, port), or None for what is not a web address."""
    try:
        u = urlparse(url.strip())
        if u.scheme not in PORTS or not u.hostname:
            return None
        return u.scheme, u.hostname, u.port or PORTS[u.scheme]
    except ValueError:  # a port or an IPv6 address that is none
        return None

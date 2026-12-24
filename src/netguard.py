"""Address rules for the fetcher (SDD 6.2 steps 3, 4 and 8; SDD 6.3).

Plain functions that decide whether a URL may be fetched and which checked
address to connect to. Nothing here opens a connection: the only network-shaped
call is the injected ``resolver`` in ``resolve_public``.
"""

import ipaddress
import re
import socket
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict

DEFAULT_PORTS = {"http": 80, "https": 443}

# One DNS label: ASCII letters, digits, hyphen and underscore, 1 to 63 characters.
_LABEL = re.compile(r"[a-z0-9_-]{1,63}")
_MAX_HOST_LENGTH = 253

_SHARED_ADDRESS_SPACE = ipaddress.ip_network("100.64.0.0/10")
_NAT64_PREFIXES = (ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))

Resolver = Callable[..., Any]


class Target(BaseModel):
    model_config = ConfigDict(frozen=True)

    scheme: str  # "http" or "https"
    host: str  # lower case
    port: int  # 80 or 443
    path_and_query: str  # starts with "/"


def _strip_trailing_dot(host: str) -> str:
    return host[:-1] if host.endswith(".") else host


def _looks_like_ip(host: str) -> bool:
    """True for any spelling of an IP address, including the short forms a resolver accepts."""
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    # A real host name never ends in an all-digit label ("127.1", "2130706433").
    if host.rsplit(".", 1)[-1].isdigit():
        return True
    # Hex and octal forms such as "0x7f.1" or "0177.0.0.1" (parsing only, no lookup).
    try:
        socket.inet_aton(host)
        return True
    except OSError:
        return False


def parse_target(url: str) -> Target:
    """Split a URL into the parts the fetcher needs, or raise ValueError with a short reason."""
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in url):
        raise ValueError("URL contains spaces or control characters")
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise ValueError("URL is not valid") from exc

    scheme = parts.scheme.lower()
    if scheme not in DEFAULT_PORTS:
        raise ValueError("scheme must be http or https")
    if "@" in parts.netloc:
        raise ValueError("user name or password is not allowed")

    host = _strip_trailing_dot((parts.hostname or "").lower())
    if parts.netloc.startswith("["):
        raise ValueError("host is an IP address")
    if not host:
        raise ValueError("host is empty")
    if _looks_like_ip(host):
        raise ValueError("host is an IP address")
    if (
        not host.isascii()
        or len(host) > _MAX_HOST_LENGTH
        or not all(_LABEL.fullmatch(label) for label in host.split("."))
    ):
        raise ValueError("host is not a valid name")

    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("port is not valid") from exc
    default_port = DEFAULT_PORTS[scheme]
    if port is not None and port != default_port:
        raise ValueError(f"port must be {default_port} for {scheme}")

    path = parts.path or "/"
    if not path.startswith("/"):
        raise ValueError("URL is not valid")
    path_and_query = f"{path}?{parts.query}" if parts.query else path
    return Target(scheme=scheme, host=host, port=default_port, path_and_query=path_and_query)


def host_allowed(host: str, allowed_hosts: list[str]) -> bool:
    """Exact, case-ignoring match against the approved hosts. No wildcard, no sub-domains."""
    wanted = _strip_trailing_dot(host.lower())
    if not wanted:
        return False
    return any(wanted == _strip_trailing_dot(allowed.lower()) for allowed in allowed_hosts)


def _public_v4(addr: ipaddress.IPv4Address) -> bool:
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or addr in _SHARED_ADDRESS_SPACE
        or not addr.is_global
    )


def _embedded_ipv4(addr: ipaddress.IPv6Address) -> list[ipaddress.IPv4Address]:
    """IPv4 addresses carried inside an IPv6 address (6to4, Teredo, NAT64, IPv4-compatible)."""
    found: list[ipaddress.IPv4Address] = []
    if addr.sixtofour is not None:
        found.append(addr.sixtofour)
    if addr.teredo is not None:
        found.extend(addr.teredo)
    low32 = ipaddress.IPv4Address(int(addr) & 0xFFFFFFFF)
    if any(addr in prefix for prefix in _NAT64_PREFIXES):
        found.append(low32)
    if int(addr) >> 32 == 0:  # ::a.b.c.d, the old IPv4-compatible form
        found.append(low32)
    return found


def _public_v6(addr: ipaddress.IPv6Address) -> bool:
    if addr.scope_id is not None:
        return False
    if addr.ipv4_mapped is not None:
        return _public_v4(addr.ipv4_mapped)
    if not all(_public_v4(v4) for v4 in _embedded_ipv4(addr)):
        return False
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_site_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or not addr.is_global
    )


def is_public_ip(ip: str) -> bool:
    """True only for an address on the public internet. Text that is not an IP address is False."""
    if not isinstance(ip, str):
        return False
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv4Address):
        return _public_v4(addr)
    return _public_v6(addr)


def resolve_public(host: str, port: int, resolver: Resolver = socket.getaddrinfo) -> str:
    """Look the host up and return one checked address. Every address returned must be public."""
    try:
        results = resolver(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as exc:
        raise ValueError("host lookup failed") from exc
    if not results:
        raise ValueError("host lookup returned no address")

    first_v4: str | None = None
    first_v6: str | None = None
    for family, _type, _proto, _canonname, sockaddr in results:
        ip = sockaddr[0] if family in (socket.AF_INET, socket.AF_INET6) else None
        if not isinstance(ip, str) or not is_public_ip(ip):
            raise ValueError("host resolves to an address that is not public")
        addr = ipaddress.ip_address(ip)
        if addr.version == 4 and first_v4 is None:
            first_v4 = str(addr)
        elif addr.version == 6 and first_v6 is None:
            first_v6 = str(addr)
    chosen = first_v4 or first_v6
    if chosen is None:
        raise ValueError("host lookup returned no address")
    return chosen


def pinned_url(target: Target, ip: str) -> str:
    """The URL to request: the checked address in place of the host name."""
    addr = ipaddress.ip_address(ip)
    where = f"[{addr}]" if addr.version == 6 else str(addr)
    return f"{target.scheme}://{where}{target.path_and_query}"

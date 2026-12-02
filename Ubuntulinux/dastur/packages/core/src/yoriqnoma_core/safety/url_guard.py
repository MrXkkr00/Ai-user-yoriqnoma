"""SSRF protection (TZ SEC-10, CLAUDE.md rule 6).

Every external URL goes through ``check_url``. Only http/https; every DNS answer of the
host is checked; IP literals in any notation (decimal, octal, hex, short forms, IPv6,
IPv4-mapped IPv6) are caught. ``allow_private=True`` is for the local app only (the
studied site may run on 127.0.0.1); the server never passes it.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from collections.abc import Callable
from urllib.parse import urlsplit

PRIVATE_NETWORKS = [
    ipaddress.ip_network(n)
    for n in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "::1/128",
        "::/128",
        "fc00::/7",
    )
]
# Blocked even for the local app: cloud metadata, multicast, reserved.
ALWAYS_BLOCKED = [
    ipaddress.ip_network(n)
    for n in ("169.254.0.0/16", "224.0.0.0/4", "240.0.0.0/4", "fe80::/10", "ff00::/8")
]

Resolver = Callable[[str], list[str]]


# «Internetdan uzish» of the local app: while the switch says no, only this computer and
# private networks can be reached. Programs that set no switch are not limited.
def _always() -> bool:
    return True


_internet_switch: Callable[[], bool] = _always


def set_internet_switch(switch: Callable[[], bool]) -> None:
    global _internet_switch
    _internet_switch = switch


def internet_allowed() -> bool:
    return _internet_switch()


class UrlBlocked(ValueError):
    """The URL may not be fetched."""


def _system_resolver(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return sorted({str(info[4][0]) for info in infos})


def parse_ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """IP in any notation browsers and C libraries accept, or None for a host name."""
    candidate = host.strip("[]")
    try:
        return ipaddress.ip_address(candidate)
    except ValueError:
        pass
    if re.fullmatch(r"[0-9a-fA-Fx.]+", candidate) and re.search(r"\d", candidate):
        try:
            return ipaddress.IPv4Address(socket.inet_aton(candidate))
        except OSError:
            return None
    return None


def is_private(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """This computer or a private network, not the internet."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip.version == net.version and ip in net for net in PRIVATE_NETWORKS)


def check_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, allow_private: bool) -> None:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    for net in ALWAYS_BLOCKED:
        if ip.version == net.version and ip in net:
            raise UrlBlocked(f"taqiqlangan manzil: {ip} ({net})")
    if not internet_allowed() and not is_private(ip):
        raise UrlBlocked(f"internetdan uzilgan: {ip}")
    if allow_private:
        return
    for net in PRIVATE_NETWORKS:
        if ip.version == net.version and ip in net:
            raise UrlBlocked(f"ichki tarmoq manzili: {ip} ({net})")


def check_url(url: str, *, allow_private: bool, resolver: Resolver | None = None) -> str:
    """Return the URL if it may be fetched, otherwise raise ``UrlBlocked``."""
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in {"http", "https"}:
        raise UrlBlocked(f"faqat http va https ruxsat etilgan: {parts.scheme or '-'}")
    host = parts.hostname
    if not host:
        raise UrlBlocked("URL'da host yo'q")
    if parts.username or parts.password:
        raise UrlBlocked("URL ichida login/parol bo'lmasligi kerak")
    literal = parse_ip_literal(host)
    if literal is not None:
        check_ip(literal, allow_private=allow_private)
        return url.strip()
    if host.lower() in {"localhost", "localhost.localdomain"} or host.lower().endswith(
        ".localhost"
    ):
        if not allow_private:
            raise UrlBlocked(f"ichki host: {host}")
    try:
        addresses = (resolver or _system_resolver)(host)
    except OSError as exc:
        raise UrlBlocked(f"host topilmadi: {host} ({exc})") from exc
    if not addresses:
        raise UrlBlocked(f"host topilmadi: {host}")
    for address in addresses:
        check_ip(ipaddress.ip_address(address), allow_private=allow_private)
    return url.strip()


def hash_route(fragment: str) -> str | None:
    """A client-side route kept in the fragment: «#/fan/1» or «#!/fan/1» -> «/fan/1»."""
    route = fragment[1:] if fragment.startswith("!") else fragment
    return route if route.startswith("/") else None


def route_of(url: str) -> str:
    """The page's path, with a hash route when the site routes in the fragment.

    «https://site.uz/#/fan/1» -> «/#/fan/1»: single-page sites that route with ``#/``
    keep every page at «/», so without the fragment they would look like one page.
    A plain anchor («#top») is not a route and is dropped.
    """
    parts = urlsplit(url)
    path = parts.path or "/"
    route = hash_route(parts.fragment)
    return f"{path}#{route}" if route is not None else path


def route_variants(path: str) -> list[str]:
    """«/#/admin» -> [«/#/admin», «/admin»]: rules written for paths apply to hash routes."""
    head, sep, route = path.partition("#")
    return [path, route] if sep and route.startswith("/") else [path]


def site_root(base_url: str) -> str:
    """The site's address without path or query, for joining a path to.

    The user may give a deep entry page ("https://site.uz/home?version=1"); a path of the
    site is joined to the root, never to that page, or the address would be nonsense.
    """
    parts = urlsplit(base_url.strip())
    return f"{parts.scheme}://{parts.netloc}"


def same_origin(url: str, base_url: str) -> bool:
    a, b = urlsplit(url), urlsplit(base_url)
    return (a.scheme, a.hostname, a.port or _default_port(a.scheme)) == (
        b.scheme,
        b.hostname,
        b.port or _default_port(b.scheme),
    )


def _default_port(scheme: str) -> int:
    return 443 if scheme == "https" else 80


class HostGuard:
    """Per-request SSRF check for the browser (TZ SEC-10).

    Every request the page makes (the site itself, redirects, images from other domains,
    websockets) is checked: its host is resolved and every answer must be allowed.
    Answers are cached for ``ttl_s`` seconds per host; ``data:``, ``blob:`` and
    ``about:`` URLs never touch the network and pass. Resolution runs in a thread so
    the page's event loop is not blocked.
    """

    INLINE = frozenset({"data", "blob", "about"})
    SOCKETS = {"ws": "http", "wss": "https"}

    def __init__(
        self, *, allow_private: bool, resolver: Resolver | None = None, ttl_s: float = 60.0
    ) -> None:
        self.allow_private = allow_private
        self.resolver = resolver
        self.ttl_s = ttl_s
        self._cache: dict[str, tuple[float, str | None]] = {}

    async def check(self, url: str) -> str | None:
        """None if the request may go out, otherwise the reason it is blocked."""
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme in self.INLINE:
            return None
        scheme = self.SOCKETS.get(scheme, scheme)
        host = (parts.hostname or "").lower()
        key = f"{scheme}://{host} {internet_allowed()}"  # a changed switch is seen at once
        cached = self._cache.get(key)
        now = time.monotonic()
        if cached is not None and now - cached[0] < self.ttl_s:
            return cached[1]
        probe = f"{scheme}://{parts.netloc.rsplit('@', 1)[-1]}/"
        try:
            await asyncio.to_thread(
                check_url, probe, allow_private=self.allow_private, resolver=self.resolver
            )
            reason: str | None = None
        except UrlBlocked as exc:
            reason = str(exc)
        self._cache[key] = (now, reason)
        return reason

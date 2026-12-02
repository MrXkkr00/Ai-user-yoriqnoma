"""«Internetdan uzish» (TZ FR-L14): may this program talk to the internet?

Off by default, and off again every time the program is started or opened anew in a
browser: only this computer and the private network can be reached. The user unticks the
box at the top of the page to study a site on the internet. The state is one
file (``var/internet.on``), so the web process, the worker and a running job all see a
change at once; a missing file means «cut off».

Two layers: every page request of the browser goes through ``url_guard`` (it asks the
switch here), and an audit hook refuses the program's own connections.
"""

from __future__ import annotations

import ipaddress
import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings

from yoriqnoma_core.safety import url_guard
from yoriqnoma_core.safety.url_guard import UrlBlocked, is_private, parse_ip_literal

OFF_HINT = (
    "Dastur internetdan uzilgan. Sayt internetda bo'lsa, sahifa tepasidagi «Internetdan uzish» "
    "belgisini olib tashlang va qayta urining."
)
_hook_installed = False


class InternetOff(ConnectionError):
    """A connection to the internet while the program is cut off."""


def flag() -> Path:
    return Path(settings.VAR_DIR) / "internet.on"


def online() -> bool:
    return flag().exists()


def set_online(value: bool) -> None:
    if value:
        flag().parent.mkdir(parents=True, exist_ok=True)
        flag().touch()
    else:
        flag().unlink(missing_ok=True)


def _public(host: str) -> bool:
    literal = parse_ip_literal(host.split("%")[0])
    if literal is not None:
        return not is_private(literal)
    if host.lower() in {"", "localhost"}:
        return False
    try:
        found = {str(i[4][0]) for i in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)}
    except OSError:
        return False  # nothing to connect to
    return any(not is_private(ipaddress.ip_address(a.split("%")[0])) for a in found)


def _audit(event: str, args: tuple[object, ...]) -> None:
    if event not in {"socket.connect", "socket.sendto"} or len(args) < 2:
        return
    address = args[1]
    if isinstance(address, tuple) and address and not online() and _public(str(address[0])):
        raise InternetOff(f"internetdan uzilgan: {address[0]}")


def install() -> None:
    """Called once in every process of the local app (``SettingsAppConfig.ready``)."""
    global _hook_installed
    url_guard.set_internet_switch(online)
    if not _hook_installed:
        sys.addaudithook(_audit)
        _hook_installed = True


def problem(url: str) -> str | None:
    """Why a site cannot be opened now because of the switch, in words for the user."""
    if url_guard.internet_allowed():
        return None
    try:
        url_guard.check_url(url, allow_private=True)
    except UrlBlocked as exc:
        host = urlsplit(url).hostname or url
        return f"«{host}» ochilmadi ({exc}). {OFF_HINT}"
    return None

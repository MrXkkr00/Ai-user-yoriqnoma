"""«Internetdan uzish» (TZ FR-L14): cut off by default, one box at the top of the page."""

from __future__ import annotations

import socket
from collections.abc import Iterator
from typing import Any

import pytest

from projects.models import Project
from projects.services import _new_version
from runs.services import RunError, start_run
from yoriqnoma_core.provision.base import classify_role
from yoriqnoma_core.safety import url_guard
from yoriqnoma_core.safety.url_guard import HostGuard, UrlBlocked, check_url
from yoriqnoma_local import net

pytestmark = pytest.mark.django_db
PUBLIC = "http://93.184.216.34/"


@pytest.fixture
def guarded() -> Iterator[None]:
    url_guard.set_internet_switch(net.online)
    yield
    url_guard.set_internet_switch(lambda: True)


def test_box_is_ticked_by_default_and_remembers(client: Any) -> None:
    page = client.get("/").content.decode()
    assert "Internetdan uzish" in page and "checked" in page
    assert not net.online()
    answer = client.post("/internet/", {}).content.decode()  # unticked
    assert net.online() and "checked" not in answer
    assert "checked" not in client.get("/settings/").content.decode().split("</form>")[0]
    answer = client.post("/internet/", {"off": "1"}).content.decode()
    assert not net.online() and "checked" in answer
    assert client.get("/internet/").status_code == 405


async def test_only_private_addresses_while_cut_off(guarded: None) -> None:
    for url in ("http://127.0.0.1:8800/", "http://192.168.1.5/", "http://10.0.0.7:81/"):
        assert check_url(url, allow_private=True) == url
    with pytest.raises(UrlBlocked, match="internetdan uzilgan"):
        check_url(PUBLIC, allow_private=True)
    guard = HostGuard(allow_private=True)
    assert "internetdan uzilgan" in str(await guard.check(PUBLIC))
    net.set_online(True)  # a running job sees the change at once, not after the cache ends
    assert await guard.check(PUBLIC) is None
    net.set_online(False)
    assert await guard.check(PUBLIC) is not None
    # the server's rule is the same as before: private networks stay shut
    with pytest.raises(UrlBlocked):
        check_url("http://127.0.0.1/", allow_private=False)


def test_the_programs_own_connections_are_refused_too(guarded: None) -> None:
    with socket.socket() as sock:
        with pytest.raises(net.InternetOff):
            net._audit("socket.connect", (sock, ("93.184.216.34", 80)))
        net._audit("socket.connect", (sock, ("127.0.0.1", 11434)))
        net._audit("socket.connect", (sock, ("localhost", 11434)))
        net._audit("socket.connect", (sock, ("::1", 11434, 0, 0)))
        net._audit("open", ("93.184.216.34", "r"))
        net.set_online(True)
        net._audit("socket.connect", (sock, ("93.184.216.34", 80)))


def test_site_on_the_internet_is_explained_to_the_user(client: Any, guarded: None) -> None:
    from projects.admin_access import roles_blueprint

    project = Project.objects.create(name="I", slug="i", mode="account", base_url=PUBLIC)
    html = client.post(f"/projects/{project.pk}/scan/", follow=True).content.decode()
    assert "belgisini olib tashlang" in html
    project.refresh_from_db()
    assert project.check_state != "running"
    roles = [classify_role("Menejer", "manager", "t", "role")]
    _new_version(project, roles_blueprint(project, roles), "discovered")
    with pytest.raises(RunError, match="Internetdan uzish"):
        start_run(project, "full", "manager")
    assert net.problem("http://127.0.0.1:8800/") is None
    net.set_online(True)
    assert net.problem(PUBLIC) is None


def test_settings_refuse_an_ollama_on_the_internet(client: Any, guarded: None) -> None:
    data = {"ollama_host": PUBLIC, "ollama_model": "m", "num_ctx": 24576, "language": "uz"}
    assert "internetdan uzilgan" in client.post("/settings/", data).content.decode()

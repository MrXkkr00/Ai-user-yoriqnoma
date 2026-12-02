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
OPEN = {"Sec-Fetch-Mode": "navigate"}  # what a browser says when a person opens a page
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
    data = {"ollama_host": PUBLIC, "num_ctx": 24576, "language": "uz"}
    assert "internetdan uzilgan" in client.post("/settings/", data).content.decode()


def test_every_new_entry_starts_cut_off(client: Any) -> None:
    from django.test import Client

    client.get("/", headers=OPEN)
    client.post("/internet/", {})
    client.get("/settings/", headers=OPEN)
    assert net.online()  # the same visit: the user's choice stays
    Client().get("/")  # a health check
    Client().get("/favicon.ico")
    Client().get("/system-status/", headers={"Sec-Fetch-Mode": "cors"})
    assert net.online()
    Client().get("/", headers=OPEN)  # the browser was closed and the program opened again
    assert not net.online()


def test_entry_does_not_cut_a_running_job(client: Any) -> None:
    from django.test import Client

    project = Project.objects.create(name="R", slug="r", mode="account", base_url=PUBLIC)
    net.set_online(True)
    Project.objects.filter(pk=project.pk).update(check_state="running")
    Client().get("/", headers=OPEN)
    assert net.online()
    Project.objects.filter(pk=project.pk).update(check_state="done")
    Client().get("/", headers=OPEN)
    assert not net.online()


def test_a_job_that_died_with_the_computer_does_not_keep_the_internet_on() -> None:
    from datetime import timedelta

    from django.test import Client
    from django.utils import timezone

    from projects.admin_access import roles_blueprint
    from runs.models import Run
    from yoriqnoma_local import middleware

    project = Project.objects.create(name="D", slug="d", mode="account", base_url=PUBLIC)
    version = _new_version(project, roles_blueprint(project, []), "discovered")
    run = Run.objects.create(
        project=project, blueprint=version, output="full", status="running", run_dir="x"
    )
    old = middleware.PROCESS_STARTED - timedelta(days=20)
    Run.objects.filter(pk=run.pk).update(started_at=old, created_at=old)
    net.set_online(True)
    Client().get("/", headers=OPEN)
    assert not net.online()
    Run.objects.filter(pk=run.pk).update(started_at=timezone.now())
    net.set_online(True)
    Client().get("/", headers=OPEN)
    assert net.online()  # this one is really running


def test_start_of_the_program_cuts_the_internet(
    monkeypatch: pytest.MonkeyPatch, settings: Any
) -> None:
    project = Project.objects.create(
        name="C", slug="c", mode="account", base_url=PUBLIC, check_state="running"
    )
    from django.core import management

    from yoriqnoma_local import launcher

    net.set_online(True)
    monkeypatch.setattr(management, "call_command", lambda *a, **k: None)
    monkeypatch.setattr("yoriqnoma_local.health.all_checks", lambda host: [])
    monkeypatch.setattr(launcher, "serve", lambda port: None)
    monkeypatch.setattr(launcher, "already_running", lambda port: False)
    launcher.main(["--no-browser", "--no-worker"])
    assert not net.online()
    project.refresh_from_db()
    assert project.check_state == "failed" and "qayta bosing" in project.check_error
    assert run_status(project) == []


def run_status(project: Project) -> list[str]:
    return list(project.runs.values_list("status", flat=True))


def test_start_ends_jobs_that_died_with_the_program() -> None:
    from projects.admin_access import roles_blueprint
    from runs.models import Run
    from yoriqnoma_local import launcher

    project = Project.objects.create(name="Q", slug="q", mode="account", base_url=PUBLIC)
    version = _new_version(project, roles_blueprint(project, []), "discovered")
    for status in ("running", "waiting_input", "queued", "done"):
        Run.objects.create(
            project=project, blueprint=version, output="full", status=status, run_dir="x"
        )
    launcher.stop_dead_work()
    assert sorted(run_status(project)) == ["done", "failed", "failed", "queued"]
    assert "Davom ettirish" in Run.objects.filter(status="failed")[0].error


def test_second_start_leaves_the_running_program_alone(
    monkeypatch: pytest.MonkeyPatch, settings: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    from yoriqnoma_local import launcher

    net.set_online(True)
    monkeypatch.setattr(launcher, "already_running", lambda port: True)
    monkeypatch.setattr(launcher, "serve", lambda port: pytest.fail("started twice"))
    launcher.main(["--no-browser"])
    assert net.online() and "allaqachon ishlayapti" in capsys.readouterr().out

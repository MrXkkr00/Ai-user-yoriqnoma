"""Runs go one after another; the chat changes one result only."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from django.test import Client

from projects.models import Project
from projects.services import create_project, scan_project
from runs import chat, services, tasks
from runs.models import Run, RunMessage
from runs.services import start_run
from yoriqnoma_core.render.style import ManualStyle, load_style, save_style
from yoriqnoma_core.writer.edit import EditOutcome
from yoriqnoma_schemas import Manual, load_json

DEMO_SHOP = Path(__file__).resolve().parents[2] / "fixtures" / "demo_shop"
EXAMPLES = Path(__file__).resolve().parents[3] / "docs" / "schemas" / "examples"
pytestmark = pytest.mark.django_db


@pytest.fixture
def project() -> Project:
    p = create_project(name="Demo", source_dir=str(DEMO_SHOP), base_url="http://127.0.0.1:8800")
    scan_project(p)
    return p


def done_run(project: Project, role: str = "customer") -> Run:
    run = start_run(project, "full", role, formats=["html"], enqueue=False)
    run_dir = Path(run.run_dir)
    (run_dir / "capture").mkdir(parents=True, exist_ok=True)
    for name, target in (("manual", "manual.json"), ("capture", "capture/capture.json")):
        source = next(EXAMPLES.glob(f"{name}*.json"))
        (run_dir / target).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    Run.objects.filter(pk=run.pk).update(status="done")
    run.refresh_from_db()
    return run


def test_runs_go_one_after_another_the_oldest_first(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[int] = []

    def work(run_id: int) -> None:
        order.append(run_id)
        assert Run.objects.filter(status="running").count() == 0
        if len(order) == 1:  # a run that is added meanwhile waits for its turn
            extra.append(start_run(project, "full", "courier", enqueue=False).pk)
            tasks.run_queue()  # another worker comes: this one is busy, it goes away
            assert order == [run_id]
        Run.objects.filter(pk=run_id).update(status="done")

    extra: list[int] = []
    monkeypatch.setattr(services, "execute_run", work)
    first = start_run(project, "full", "customer", enqueue=False)
    second = start_run(project, "full", "manager", enqueue=False)
    tasks.run_queue()
    assert order == [first.pk, second.pk, *extra]


def test_several_roles_make_several_runs(
    client: Client, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tasks, "execute_run_task", lambda pk: None)
    answer = client.post(
        f"/projects/{project.pk}/runs/new/", {"output": "full", "roles": ["customer", "manager"]}
    )
    runs = list(Run.objects.order_by("pk"))
    assert answer.status_code == 302 and [r.role for r in runs] == ["customer", "manager"]
    html = client.get(f"/runs/{runs[1].pk}/").content.decode()
    assert "Oldinda 1 ta ish bor" in html


class FakeEditor:
    """Stands for the model: gives the first article a new title."""

    fail = False
    seen: list[tuple[str, list[str]]] = []

    def __init__(self, run_dir: Path, provider: Any, ignore: Any) -> None:
        self.run_dir = run_dir

    async def apply(self, manual: Manual, request: str, history: list[str]) -> EditOutcome:
        FakeEditor.seen.append((request, history))
        if request == "savol":
            return EditOutcome(manual, "Javob.")
        manual = manual.model_copy(deep=True)
        next(a for s in manual.sections for a in s.articles).title = request
        save_style(self.run_dir, ManualStyle(1.1))
        return EditOutcome(manual, "Bajarildi.", ["nomi o'zgardi"])


class FakeModel:
    def check(self) -> None:
        return None


@pytest.fixture
def editor(monkeypatch: pytest.MonkeyPatch) -> list[set[str]]:
    rendered: list[set[str]] = []
    FakeEditor.seen = []
    monkeypatch.setattr(chat, "Editor", FakeEditor)
    monkeypatch.setattr(services, "provider_for", lambda run: FakeModel())
    monkeypatch.setattr(chat, "run_render", lambda run_dir, formats: rendered.append(formats))
    return rendered


def title(run: Run) -> str:
    manual = load_json(Path(run.run_dir) / "manual.json", Manual)
    return next(a.title for s in manual.sections for a in s.articles)


def test_the_chat_changes_only_its_own_result(
    client: Client, project: Project, editor: list[set[str]]
) -> None:
    run, other = done_run(project), done_run(project, "manager")
    old = title(run)
    url = f"/runs/{run.pk}/chat/"
    html = client.post(url, {"text": "Birinchi nom"}).content.decode()
    assert "Birinchi nom" in html and "nomi o&#x27;zgardi" in html
    assert title(run) == "Birinchi nom" and title(other) == old
    assert editor == [{"html"}] and not other.messages.exists()
    client.post(url, {"text": "Ikkinchi nom"})
    assert FakeEditor.seen[-1] == ("Ikkinchi nom", ["Birinchi nom"])  # earlier requests hold
    client.post(url, {"text": "savol"})  # only a question: no new version, no new files
    assert len(editor) == 2 and len(chat.versions(run)) == 2

    client.post(url, {"kind": "undo"})
    assert title(run) == "Birinchi nom"
    html = client.post(url, {"kind": "undo"}).content.decode()
    assert title(run) == old and "Oxirgisini qaytarish" not in html
    assert load_style(Path(run.run_dir)) == ManualStyle()
    assert "Qaytariladigan" in client.post(url, {"kind": "undo"}).content.decode()


def test_a_failed_request_leaves_the_result_as_it_was(
    client: Client, project: Project, editor: list[set[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    run = done_run(project)
    old = title(run)

    def broken(run_dir: Path, formats: set[str]) -> None:
        raise RuntimeError("PDF uchun rasm ochilmadi")

    monkeypatch.setattr(chat, "run_render", broken)
    html = client.post(f"/runs/{run.pk}/chat/", {"text": "Yangi nom"}).content.decode()
    assert "Bajarilmadi: PDF uchun rasm" in html and title(run) == old
    assert not chat.versions(run) and not chat.busy(run)


def test_when_the_chat_is_not_open(client: Client, project: Project) -> None:
    run = start_run(project, "full", "customer", enqueue=False)
    assert 'id="chat"' not in client.get(f"/runs/{run.pk}/").content.decode()
    with pytest.raises(chat.ChatError, match="tayyor"):
        chat.ask(run, "nomini o'zgartir")
    ready = done_run(project)
    html = client.get(f"/runs/{ready.pk}/").content.decode()
    # the list of files is renewed by itself; the chat in the same block must not inherit that
    assert 'id="chat"' in html and 'hx-disinherit="*"' in html
    with pytest.raises(chat.ChatError, match="yozing"):
        chat.ask(ready, "   ")
    RunMessage.objects.create(run=ready, author="user", text="x", state="running")
    with pytest.raises(chat.ChatError, match="kuting"):
        chat.ask(ready, "yana")
    with pytest.raises(services.DeleteBlocked, match="Chat"):
        services.delete_run(ready)


def test_what_was_made_on_the_site_is_shown(client: Client, project: Project) -> None:
    run = done_run(project)
    made = [
        {"flow_id": "a", "marker": "Sinov 1", "place": "/t", "title": "Vazifalar"},
        {"flow_id": "b", "marker": "Sinov 2", "place": "/x", "title": "Yozuvlar"},
        {"flow_id": "c", "marker": "Sinov 3", "place": "/x", "title": "Boshqa"},
    ]
    states = [("deleted", ""), ("left", "o'chirish tugmasi topilmadi"), ("none", "")]
    for item, (state, note) in zip(made, states, strict=True):
        item.update({"state": state, "note": note})
    (Path(run.run_dir) / "made.json").write_text(json.dumps(made), encoding="utf-8")
    services.note_made(run)
    run.refresh_from_db()
    assert run.stats["made"]["made"] == 2 and run.stats["made"]["deleted"] == 1
    html = client.get(f"/runs/{run.pk}/").content.decode()
    assert "2 ta yozuv yaratildi" in html and "Sinov 2" in html and "Sinov 3" not in html
    assert "Tozalashni qayta urinish" in html

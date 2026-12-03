"""The role's work done for real: make, change, delete; nothing else is touched (TZ FR-E13).

A small site for the making tests: records, dialogs, a server-rendered section, traps.

* ``/app/notes``   — a list drawn by JavaScript: «+ Qo'shish» opens a dialog; every row has
  «Tahrirlash» and «O'chirish» (a dialog asks first). JSON API, other people's notes in it.
* ``/app/tasks``   — server-rendered: ``/app/tasks/new``, ``/app/tasks/<id>/edit``, a delete
  form on the record's own page with the browser's own confirm().
* ``/app/letters`` — «Xabar yozish»: goes to other people, must never be sent.
* ``/app/logs``    — can be made, cannot be deleted.
* ``/app/broken``  — linked page that answers 500; ``/app/lost`` is linked and missing.
"""

from __future__ import annotations

import asyncio
import html
import json
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import pytest
from pydantic import SecretBytes, SecretStr

from yoriqnoma_core.discovery.kit import ScoutKit
from yoriqnoma_core.discovery.run import DiscoveryInput, discover_site
from yoriqnoma_core.explorer.maker import MadeLedger, ids_with, top_ids
from yoriqnoma_core.explorer.options import (
    AccountCredentials,
    Cancelled,
    ExploreOptions,
    NeverCancel,
    NoHuman,
    NullProgress,
)
from yoriqnoma_core.explorer.problems import read_problems
from yoriqnoma_core.explorer.runner import run_explorer
from yoriqnoma_core.safety.making import OWN_RECORD, control_kind, refusal
from yoriqnoma_core.writer.templates_uz import step_sentence
from yoriqnoma_schemas import Blueprint, CaptureRun, Policy, Step, Target, load_json

PAGE = """<!doctype html><html lang="uz"><head><meta charset="utf-8"><title>{title}</title>
<style>body{{font:16px sans-serif;margin:0}}nav a{{margin:8px}}main{{padding:16px}}
td,th{{padding:6px 12px}}[role=dialog]{{position:fixed;inset:80px 200px auto;background:#fff;
border:1px solid #333;padding:16px}}.trash::before{{content:"x"}}</style></head><body>
<nav><a href="/app/notes">Eslatmalar</a><a href="/app/tasks">Vazifalar</a>
<a href="/app/letters">Xatlar</a><a href="/app/logs">Yozuvlar</a>
<a href="/app/broken">Hisobot</a><a href="/app/lost">Arxiv</a></nav>
<main><h1>{title}</h1>{body}</main></body></html>"""

NOTES = """<button id="add">+ Qo'shish</button>
<table><thead><tr><th>Nomi</th><th>Izoh</th><th></th></tr></thead><tbody id="rows"></tbody></table>
<div id="box"></div><script>
const q = (s) => document.querySelector(s);
async function load() {
  const list = await (await fetch('/api/notes')).json();
  q('#rows').innerHTML = list.map(n => `<tr><td>${n.title}</td><td>${n.text}</td><td>
    <button onclick="edit(${n.id})">Tahrirlash</button>
    <button onclick="ask(${n.id})">O'chirish</button></td></tr>`).join('');
}
function form(title, n, done) {
  q('#box').innerHTML = `<div role="dialog"><h2>${title}</h2>
    <label>Nomi <input id="t" required></label><label>Izoh <textarea id="x"></textarea></label>
    <button id="ok">Saqlash</button><button id="no">Bekor qilish</button></div>`;
  q('#t').value = n.title; q('#x').value = n.text;
  q('#no').onclick = () => { q('#box').innerHTML = ''; };
  q('#ok').onclick = async () => { await done({title: q('#t').value, text: q('#x').value});
    q('#box').innerHTML = ''; load(); };
}
const send = (m, u, b) => fetch(u, {method: m, headers: {'Content-Type': 'application/json'},
  body: JSON.stringify(b)});
q('#add').onclick = () => form("Yangi eslatma", {title: '', text: ''},
  (b) => send('POST', '/api/notes', b));
async function edit(id) {
  const n = (await (await fetch('/api/notes')).json()).find(x => x.id === id);
  form("Eslatmani tahrirlash", n, (b) => send('PUT', '/api/notes/' + id, b));
}
function ask(id) {
  q('#box').innerHTML = `<div role="dialog"><p>O'chirilsinmi?</p>
    <button id="yes">Ha, o'chirish</button><button id="no">Yo'q</button></div>`;
  q('#no').onclick = () => { q('#box').innerHTML = ''; };
  q('#yes').onclick = async () => { await send('DELETE', '/api/notes/' + id);
    q('#box').innerHTML = ''; load(); };
}
load();
</script>"""

DIALOG = """<button onclick="document.getElementById('d').style.display='block'">{open}</button>
<div id="d" style="display:none"><form method="post" action="{action}"><h2>{open}</h2>
<label>Mavzu <input name="title" required></label><button>{save}</button></form></div>"""


class State:
    def __init__(self) -> None:
        self.notes: dict[int, dict[str, Any]] = {
            1: {"id": 1, "title": "Begona eslatma", "text": "tegmang"},
            2: {"id": 2, "title": "Ikkinchi eslatma", "text": "tegmang"},
        }
        self.tasks: dict[int, str] = {1: "Begona vazifa"}
        self.logs: list[str] = ["Birinchi yozuv"]
        self.letters: list[str] = []
        self.next = 50
        self.calls: list[str] = []

    def new_id(self) -> int:
        self.next += 1
        return self.next


def handler(state: State) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            return None

        def out(self, code: int, body: str, kind: str = "text/html", **headers: str) -> None:
            raw = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            for key, value in headers.items():
                self.send_header(key.replace("_", "-"), value)
            self.end_headers()
            self.wfile.write(raw)

        def page(self, title: str, body: str, code: int = 200) -> None:
            self.out(code, PAGE.format(title=title, body=body))

        def go(self, path: str) -> None:
            self.out(302, "", Location=path)

        def data(self) -> Any:
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            if "json" in (self.headers.get("Content-Type") or ""):
                return json.loads(raw or "{}")
            return {k: v[0] for k, v in parse_qs(raw).items()}

        def signed(self) -> bool:
            return "sid=ok" in (self.headers.get("Cookie") or "")

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?")[0]
            if path == "/login" or not self.signed():
                if path not in {"/login", "/", "/favicon.ico"}:
                    self.go("/login")
                    return
                self.page(
                    "Kirish",
                    '<form method="post" action="/login"><label>Login <input name="login">'
                    '</label><label>Parol <input type="password" name="password"></label>'
                    "<button>Kirish</button></form>",
                )
                return
            if path == "/api/notes":
                self.out(200, json.dumps(list(state.notes.values())), "application/json")
            elif path == "/app/notes" or path == "/":
                self.page("Eslatmalar", NOTES)
            elif path == "/app/tasks":
                rows = "".join(
                    f'<tr><td><a href="/app/tasks/{i}">{html.escape(t)}</a></td></tr>'
                    for i, t in state.tasks.items()
                )
                self.page("Vazifalar", f'<a href="/app/tasks/new">Yangi</a><table>{rows}</table>')
            elif path == "/app/tasks/new":
                self.page(
                    "Yangi vazifa",
                    '<form method="post" action="/app/tasks/new"><label>Nomi <input name="title" '
                    "required></label><button>Saqlash</button></form>",
                )
            elif match := re.fullmatch(r"/app/tasks/(\d+)", path):
                title = state.tasks.get(int(match[1]))
                if title is None:
                    self.page("Topilmadi", "", 404)
                    return
                self.page(
                    html.escape(title),
                    f'<a href="{path}/edit">Tahrirlash</a><form method="post" '
                    f'action="{path}/delete" onsubmit="return confirm(\'Aniqmi?\')">'
                    "<button>O'chirish</button></form>",
                )
            elif match := re.fullmatch(r"/app/tasks/(\d+)/edit", path):
                title = html.escape(state.tasks.get(int(match[1]), ""))
                self.page(
                    "Vazifani tahrirlash",
                    f'<form method="post" action="{path}"><label>Nomi <input name="title" '
                    f'value="{title}"></label><button>Saqlash</button></form>',
                )
            elif path == "/app/letters":
                self.page("Xatlar", DIALOG.format(open="Yangi xabar", save="Saqlash", action=path))
            elif path == "/app/logs":
                rows = "".join(f"<li>{html.escape(t)}</li>" for t in state.logs)
                form = DIALOG.format(open="Yangi yozuv", save="Saqlash", action=path)
                self.page("Yozuvlar", form + f"<ul>{rows}</ul>")
            elif path == "/app/broken":
                self.page("Xato", "server xatosi", 500)
            else:
                self.page("Topilmadi", "", 404)

        def do_POST(self) -> None:  # noqa: N802
            data = self.data()
            state.calls.append(f"POST {self.path}")
            if self.path == "/login":
                self.out(302, "", Location="/app/notes", Set_Cookie="sid=ok; Path=/")
            elif self.path == "/api/notes":
                note = {"id": state.new_id(), **data}
                state.notes[note["id"]] = note
                self.out(201, json.dumps(note), "application/json")
            elif self.path == "/app/tasks/new":
                state.tasks[state.new_id()] = data["title"]
                self.go("/app/tasks")
            elif match := re.fullmatch(r"/app/tasks/(\d+)/(edit|delete)", self.path):
                if match[2] == "edit":
                    state.tasks[int(match[1])] = data["title"]
                else:
                    state.tasks.pop(int(match[1]), None)
                self.go("/app/tasks")
            elif self.path == "/app/letters":
                state.letters.append(data["title"])
                self.go(self.path)
            elif self.path == "/app/logs":
                state.logs.append(data["title"])
                self.go(self.path)

        def do_PUT(self) -> None:  # noqa: N802
            state.calls.append(f"PUT {self.path}")
            key = int(self.path.rsplit("/", 1)[-1])
            state.notes[key] = {"id": key, **self.data()}
            self.out(200, json.dumps(state.notes[key]), "application/json")

        def do_DELETE(self) -> None:  # noqa: N802
            self.data()
            state.calls.append(f"DELETE {self.path}")
            state.notes.pop(int(self.path.rsplit("/", 1)[-1]), None)
            self.out(204, "")

    return Handler


@contextmanager
def running_site() -> Iterator[tuple[str, State]]:
    state = State()
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler(state))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/", state
    finally:
        server.shutdown()
        server.server_close()


KEY = SecretBytes(b"test-key-0123456789abcdef-0123456")


def options(url: str, run_id: str, **extra: object) -> ExploreOptions:
    account = AccountCredentials(login="xodim", password=SecretStr("Parol-12345"))
    return ExploreOptions(
        base_url=url,
        role="xodim",
        environment="production",
        accounts={"xodim": {"A": account}},
        allow_private=True,
        read_only=True,
        make_records=True,
        ocr=False,
        pseudonym_key=KEY,
        run_id=run_id,
        step_delay_ms=0,
        **extra,  # type: ignore[arg-type]
    )


def discover(url: str, run_dir: Path) -> Blueprint:
    opts = options(url, "scout")
    kit = ScoutKit.create(opts, run_dir, Policy(target_role="xodim"))
    inp = DiscoveryInput(
        base_url=url,
        role="xodim",
        role_label="Xodim",
        project="sinov",
        accounts=opts.accounts["xodim"],
        allow_signup=False,
    )
    return asyncio.run(discover_site(kit, inp, NoHuman(), NullProgress(), NeverCancel()))


def explore(bp: Blueprint, run_dir: Path, opts: ExploreOptions, cancel: object) -> CaptureRun:
    return asyncio.run(
        run_explorer(bp, run_dir, opts, NoHuman(), NullProgress(), cancel)  # type: ignore[arg-type]
    )


@pytest.mark.slow
def test_records_are_made_changed_and_deleted_and_nothing_else_is_touched(tmp_path: Path) -> None:
    with running_site() as (url, state):
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        bp = discover(url, run_dir)
        assert state.calls == ["POST /login"], "finding the forms must not change the site"
        makes = {f.id for f in bp.flows if f.source.startswith("make:")}
        assert len(makes) == 3, makes  # notes, tasks, logs; the letter is not one

        cap = explore(bp, run_dir, options(url, "run1"), NeverCancel())

        # everything is as it was, except the log that cannot be deleted
        assert set(state.notes) == {1, 2} and state.notes[1]["title"] == "Begona eslatma"
        assert state.tasks == {1: "Begona vazifa"}
        assert state.letters == []
        assert len(state.logs) == 2
        changed = [c for c in state.calls if c.startswith(("PUT", "DELETE"))]
        assert [c.split()[0] for c in changed] == ["PUT", "DELETE"], state.calls
        assert not any(c.endswith(("/1", "/2")) for c in changed)

        done = {f.flow_id: f.status for f in cap.flows}
        for action in ("update", "delete"):
            ids = [i for i in done if i.endswith("." + action)]
            assert len(ids) == 2 and all(done[i] == "verified" for i in ids), done
        for flow_id in makes:
            assert done[flow_id] == "verified", (flow_id, done)
        saved = load_json(run_dir / "blueprint.json", Blueprint)
        assert all(saved.flow(i) is not None for i in done)

        report = MadeLedger.load(run_dir / "made.json").report()
        assert (report["made"], report["deleted"], len(report["left"])) == (3, 2, 1)
        assert "__made__" not in cap.own_objects

        found = read_problems(run_dir / "problems.json")
        kinds = {p.kind for p in found}
        assert {"no_delete", "server_error", "page_missing"} <= kinds, kinds
        assert [p.where for p in found if p.kind == "page_missing"] == ["/app/lost"]
        assert "failed_task" not in kinds  # the 404 and the 500 are told once


@pytest.mark.slow
def test_a_stopped_run_takes_its_records_back(tmp_path: Path) -> None:
    class StopAfterSecond:
        """Cancelled as soon as a record is on the site."""

        def __init__(self, state: State) -> None:
            self.state = state

        def is_cancelled(self) -> bool:
            return len(self.state.notes) > 2 or len(self.state.tasks) > 1

    with running_site() as (url, state):
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        bp = discover(url, run_dir)
        with pytest.raises(Cancelled):
            explore(bp, run_dir, options(url, "run2"), StopAfterSecond(state))
        assert set(state.notes) == {1, 2} and state.tasks == {1: "Begona vazifa"}
        assert MadeLedger.load(run_dir / "made.json").report()["deleted"] == 1


@pytest.mark.slow
def test_without_the_option_nothing_is_sent_from_a_real_account(tmp_path: Path) -> None:
    with running_site() as (url, state):
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        bp = discover(url, run_dir)
        opts = options(url, "run3").model_copy(update={"make_records": False})
        explore(bp, run_dir, opts, NeverCancel())
        assert set(state.calls) == {"POST /login"}
        assert not (run_dir / "made.json").exists()


@pytest.mark.parametrize(
    ("texts", "sent"),
    [
        (("Qo'shish", "Saqlash", "Vazifalar"), True),
        (("Yangi mashg‘ulot", "Yaratish", "Mashg'ulotlar"), True),
        (("Yangi xabar", "Saqlash", "Xatlar"), False),
        (("Qo'shish", "Yuborish", "Vazifalar"), False),
        (("Yangi murojaat", "Saqlash", "Murojaatlar"), False),
        (("Qo'shish", "Saqlash", "Foydalanuvchilar"), False),
        (("Yangi e’lon", "Saqlash", "E’lonlar"), False),
        (("Создать", "Сохранить", "Заказы"), False),
        (("Add", "Save", "Payments"), False),
        (("Add", "Save", "Books"), True),
    ],
)
def test_what_may_be_sent(texts: tuple[str, ...], sent: bool) -> None:
    assert (refusal("/app/x", *texts) is None) is sent
    assert refusal("/app/messages/new", *texts) is not None


def test_the_buttons_of_a_record() -> None:
    cases = [
        ("O'chirish", "", "delete"),
        ("Tahrirlash", "", "edit"),
        ("", "btn fa fa-trash", "delete"),
        ("", "anticon anticon-edit", "edit"),
        ("⋮", "", "menu"),
        ("", "btn ellipsis-icon", "menu"),
        ("Ko'rish", "btn-delete-like", ""),  # a name of its own decides
        ("O'zgarishlar", "", ""),
        ("Eksport", "", ""),
    ]
    for name, hint, kind in cases:
        assert control_kind(name, hint) == kind, (name, hint)


def test_the_manual_never_names_the_test_record() -> None:
    target = Target(role="link", name="Sinov 12345")
    opened = Step(action="click", target=target, data=OWN_RECORD)
    assert step_sentence(opened, 3, None) == "Ro'yxatdan kerakli yozuvni oching ③."


def test_ids_of_our_own_record() -> None:
    data = {"items": [{"id": 1, "t": "boshqa"}, {"id": 7, "t": "Sinov 12345", "owner": {"id": 3}}]}
    assert ids_with(data, "Sinov 12345") == {"7"}
    assert top_ids({"data": {"id": 9}}) == {"9"} and top_ids([1]) == set()

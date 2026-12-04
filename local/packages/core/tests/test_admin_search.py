"""The admin panel is found by the tool itself (mode 1, no panel address given).

The site is a single page with ``#/`` routes. At ``/admin/`` there is another panel that
cannot give a role, so the search must go on. The real one is ``#/boshqaruv``: no role to
choose, «Talaba qo'shish» opens a dialog; a student can be deleted, a teacher cannot.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretBytes, SecretStr

from yoriqnoma_core.explorer.options import ExploreOptions
from yoriqnoma_core.provision.base import AdminCredentials
from yoriqnoma_core.provision.form_admin import implied_role, score
from yoriqnoma_core.provision.guard import ProvisionGuard, body_values
from yoriqnoma_core.provision.provisioner import Provisioner, admin_paths
from yoriqnoma_core.safety.url_guard import HostGuard

PAGE = """<!doctype html><html lang="uz"><head><meta charset="utf-8"><title>Sayt</title></head>
<body><div id="app"></div><script>
const $ = (s) => document.querySelector(s);
const api = async (m, u, b) => { const r = await fetch('/api/' + u, {method: m,
  body: b && JSON.stringify(b), headers: {'X-T': localStorage.t || ''}});
  if (!r.ok) throw new Error(await r.text()); return r.json(); };
async function draw() {
  const route = location.hash.slice(1) || '/';
  if (route === '/kirish') {
    $('#app').innerHTML = `<h1>Kirish</h1><form id="f"><label>Login<input name="username"></label>
      <label>Parol<input type="password" name="password"></label><button>Kirish</button></form>`;
    $('#f').onsubmit = async (e) => { e.preventDefault();
      const d = Object.fromEntries(new FormData(e.target));
      localStorage.t = (await api('POST', 'login', d)).token; location.hash = '#/'; };
  } else if (route === '/boshqaruv' && localStorage.t) {
    const d = await api('GET', 'students');
    $('#app').innerHTML = `<h1>Panel</h1><section><button id="add">+ Talaba qo'shish</button>
      <table><tr><th>Talaba</th></tr>${d.students.map(u =>
        `<tr onclick="location.hash='#/boshqaruv/k/${u}'"><td>${u}</td></tr>`).join('')}</table>
      </section><section><table>${d.teachers.map(u =>
        `<tr><td>${u}</td><td><button>Login / parol</button></td></tr>`).join('')}</table>
      <form id="t"><input name="fullName" placeholder="Ism"><input name="username">
      <input name="password"><button>+ O'qituvchi qo'shish</button></form></section>
      <button id="bell" aria-label="Bildirishnomalar: 4 ta yangi">!</button>
      <div id="box"></div>`;
    $('#bell').onclick = () => { $('#box').innerHTML = '<p>Xabarlar yo&#39;q</p>'; };
    $('#add').onclick = () => {
      $('#box').innerHTML = `<h2>Talaba</h2><form id="n"><label>Ism<input name="fullName"></label>
        <label>Login<input name="username" required></label><label>Parol<input name="password">
        </label><button>Qo'shish</button></form>`;
      $('#n').onsubmit = async (e) => { e.preventDefault();
        await api('POST', 'admin/create', Object.fromEntries(new FormData(e.target))); draw(); };
    };
  } else if (route.startsWith('/boshqaruv/k/') && localStorage.t) {
    const u = route.split('/').pop();
    $('#app').innerHTML = `<h1>${u}</h1><button id="del">Hisobni o‘chirish</button>`;
    $('#del').onclick = async () => { if (!confirm('Aniqmi?')) return;
      await api('POST', 'admin/delete', {username: u}); location.hash = '#/boshqaruv'; };
  } else {
    $('#app').innerHTML = localStorage.t
      ? '<a href="#/fanlar">Fanlar</a> <a href="#/boshqaruv">Boshqaruv paneli</a>'
      : '<a href="#/kirish">Kirish</a>';
  }
}
addEventListener('hashchange', draw); draw();
</script></body></html>"""
DJANGO = """<!doctype html><title>Django</title>{}"""


class Site:
    def __init__(self) -> None:
        self.students = ["ali", "vali"]
        self.teachers = ["ustoz"]
        self.calls: list[str] = []


@contextmanager
def running_site() -> Iterator[tuple[str, Site]]:
    site = Site()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            return None

        def out(self, code: int, body: str, kind: str = "text/html", **extra: str) -> None:
            raw = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            for key, value in extra.items():
                self.send_header(key.replace("_", "-"), value)
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?")[0]
            if path == "/":
                self.out(200, PAGE)
            elif path == "/admin/login/":
                inner = (
                    '<form id="login-form" method="post"><input id="id_username" name="username">'
                    '<input id="id_password" type="password" name="password">'
                    '<input type="submit"></form>'
                )
                self.out(200, DJANGO.format(inner))
            elif path == "/admin/":
                link = '<div id="content-main"><a href="/admin/core/user/">User</a></div>'
                self.out(200, DJANGO.format('<div id="user-tools">x</div>' + link))
            elif path == "/admin/core/user/add/":
                self.out(200, DJANGO.format("<form><input name=username></form>"))
            elif path == "/admin/core/user/":
                self.out(200, DJANGO.format(""))
            elif path == "/api/students":
                data = {"students": site.students, "teachers": site.teachers}
                self.out(200, json.dumps(data), "application/json")
            else:
                self.out(404, "yo'q")

        def do_POST(self) -> None:  # noqa: N802
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            site.calls.append(self.path.split("?")[0])
            if self.path.startswith("/admin/login/"):
                self.out(302, "", Location="/admin/")
                return
            data = json.loads(raw or "{}")
            if self.path == "/api/login":
                ok = data == {"username": "admin", "password": "Parol-1"}
                self.out(200 if ok else 400, json.dumps({"token": "t"}), "application/json")
                return
            if self.path == "/api/admin/create":
                site.students.append(data["username"])
            elif self.path == "/api/admin/delete":
                site.students.remove(data["username"])
            self.out(200, "{}", "application/json")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/", site
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.slow
@pytest.mark.parametrize("admin_url", ["", "#/boshqaruv"])
def test_the_panel_is_found_and_everything_is_taken_back(tmp_path: Path, admin_url: str) -> None:
    with running_site() as (url, site):
        opts = ExploreOptions(
            base_url=url,
            role="guest",
            allow_private=True,
            run_id="search",
            pseudonym_key=SecretBytes(b"k" * 32),
        )
        given = url + admin_url if admin_url else ""
        creds = AdminCredentials("admin", SecretStr("Parol-1"), given)
        prov = Provisioner(opts, creds, tmp_path / "p.json")

        async def go() -> None:
            await prov.start()
            try:
                roles = {r.label: r for r in await prov.list_roles()}
                assert roles["Talaba"].kind == "role"
                assert roles["O'qituvchi"].kind == "excluded"
                assert "o'chirish" in roles["O'qituvchi"].reason
                role = await prov.find_role(roles["Talaba"].id, "Talaba")
                made = await prov.create_accounts(role, ("A",))
                assert site.students[-1] == made["A"].login and len(site.students) == 3
                report = await prov.cleanup({})
                assert report.clean and report.users_removed == 1
            finally:
                await prov.close()

        asyncio.run(go())
        assert site.students == ["ali", "vali"] and site.teachers == ["ustoz"]
        assert not any("role" in c for c in site.calls)
        assert not prov.guard.log


def test_addresses_and_names() -> None:
    def paths(given: str) -> list[str]:
        return admin_paths(AdminCredentials("a", SecretStr("b"), given))

    assert paths("https://s.uz/#/admin")[0] == "/#/admin"
    assert paths("/admin/users")[0] == "/admin/users"
    assert paths("")[0] == "/admin/"
    assert score("/#/admin", "") > 0 and score("/x", "Boshqaruv paneli") > 0
    assert score("/admin/users", "Foydalanuvchilar") > score("/admin", "") > score("/news", "") == 0
    assert implied_role("＋ O‘qituvchi qo‘shish") == "O'qituvchi"
    assert implied_role("Qo'shish", "Talaba qo'shish") == "Talaba"
    assert implied_role("Yangi foydalanuvchi") == ""
    assert implied_role("Bildirishnomalar: 4 ta yangi") == ""  # a count, not a role


def test_which_buttons_open_a_new_user_form() -> None:
    from yoriqnoma_core.provision.form_admin import OPEN_TEXT
    from yoriqnoma_core.text_uz import normalize_uz

    def opens(name: str) -> bool:
        return bool(OPEN_TEXT.search(normalize_uz(name)))

    for name in ("+ Talaba qo'shish", "＋ O‘qituvchi qo‘shish", "Yangi talaba", "Add user"):
        assert opens(name), name
    for name in ("Bildirishnomalar: 4 ta yangi", "Yangiliklar", "Renew", "Fanlar"):
        assert not opens(name), name


def test_only_the_test_user_may_be_sent_and_deleted() -> None:
    base = "http://127.0.0.1:8800/"
    guard = ProvisionGuard(base, HostGuard(allow_private=True), signed_in=True)
    mine, other = '{"username": "talaba_a_1"}', '{"username": "ali"}'

    def may(method: str, path: str, body: str) -> bool:
        return guard.decide(method, base + path, "fetch", body)[0]

    assert not may("POST", "api/admin/create", mine)  # nothing is being made now
    guard.creating = "talaba_a_1"
    assert may("POST", "api/admin/create", mine)
    assert not may("POST", "api/admin/create", other)
    for path in ("api/admin/role", "api/admin/settings", "api/admin/reset", "api/admin/delete"):
        assert not may("POST", path, mine), path
    guard.creating, guard.deleting = "", "talaba_a_1"
    assert not may("POST", "api/admin/delete", mine)  # not made by the tool
    guard.allow("login", "talaba_a_1")
    assert may("POST", "api/admin/delete", mine) and may("DELETE", "api/u/talaba_a_1", "")
    assert not may("POST", "api/admin/delete", other)
    assert not may("POST", "api/admin/delete", '{"users": ["talaba_a_1", "ali"]}')
    assert not may("POST", "api/admin/assign", mine)
    guard.deleting, guard.creating, guard.hold = "", "talaba_a_1", True
    assert not may("POST", "api/admin/create", mine)  # a button is only being looked at
    assert body_values("a=1&b=ali") == {"1", "ali"}
    from yoriqnoma_core.provision.guard import TELEMETRY

    assert TELEMETRY.search("/cdn-cgi/rum") and TELEMETRY.search("/api/collect")
    assert not TELEMETRY.search("/api/admin/create") and not TELEMETRY.search("/collections/")

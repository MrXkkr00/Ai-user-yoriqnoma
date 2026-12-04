"""A plain admin panel with a "new user" form and a users list (no Django admin).

Heuristics, no LLM:

* login: the password form on the admin page (or the site's login page it sends to);
* the panel: the site is looked through as the signed-in admin, the likeliest links first
  (``/admin``, ``#/admin``, «Boshqaruv paneli», «Foydalanuvchilar»), together with the usual
  places and the admin-like routes named in the site's own scripts;
* the create form: a form with a password field and an email or login field, on a page or
  behind a button («+ Qo'shish»). Its role select gives the roles; without one the button
  names the role («Talaba qo'shish»), if a user of that role can be deleted again;
* create: the form is filled with the tool's own test identity and sent; the new id is
  learned by ``ProvisionGuard`` from the answer;
* delete: the row with the test user's email, its delete button and the confirmation.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass
from heapq import heappop, heappush
from typing import Any

from playwright.async_api import Dialog, Page
from playwright.async_api import Error as PlaywrightError

from yoriqnoma_core.discovery.forms import FORMS_JS, data_kind, to_form
from yoriqnoma_core.discovery.js_routes import routes_from_js
from yoriqnoma_core.discovery.urls import clean_url
from yoriqnoma_core.explorer.datagen import Identity
from yoriqnoma_core.explorer.making_js import OPENERS
from yoriqnoma_core.explorer.ready import wait_ready
from yoriqnoma_core.provision.base import (
    ADMIN_ANSWER_TIMEOUT_MS,
    AdminCredentials,
    CreatedUser,
    ProvisionError,
    RoleCandidate,
    classify_role,
    role_id,
    settle,
)
from yoriqnoma_core.provision.guard import USERISH, ProvisionGuard
from yoriqnoma_core.safety.url_guard import route_of, same_origin, site_root
from yoriqnoma_core.text_uz import normalize_uz

ROLE_FIELD = re.compile(r"(^|_)(role|rol|type|user_?type|account_?type|kind|group)s?$", re.I)
USERS_TEXT = re.compile(r"(foydalanuvchi|users?|пользовател|xodim|accounts?)", re.I)
ADMIN_TEXT = re.compile(r"(admin|panel|boshqaruv|dashboard|управлен|backend|cabinet|kabinet)", re.I)
LOGIN_TEXT = re.compile(r"(kirish|login|log in|sign in|войти|вход|kiriş)", re.I)
DELETE_TEXT = ("o'chirish", "ochirish", "delete", "remove", "удалить", "o'chir")
LINKS_JS = r"""
() => Array.from(document.querySelectorAll('a[href]')).map(a => [a.getAttribute('href'),
  (a.innerText || '').trim().slice(0, 60)])
"""
ROW_BUTTON_JS = r"""
([email, words]) => {
  const rows = Array.from(document.querySelectorAll('tr, li, [role=row], .row, .card'));
  const row = rows.filter(r => (r.innerText || '').includes(email))
    .sort((a, b) => (a.innerText || '').length - (b.innerText || '').length)[0];
  if (!row) return 'no-row';
  const norm = (s) => (s || '').toLowerCase().replace(/[‘’`ʻʼ]/g, "'");
  const button = Array.from(row.querySelectorAll('button, a, input[type=submit]'))
    .find(b => words.some(w => norm(b.innerText || b.value || b.getAttribute('aria-label'))
      .includes(w)));
  if (!button) return 'no-button';
  button.setAttribute('data-yq-delete', '1');
  return 'ok';
}
"""


LOGOUT_TEXT = re.compile(r"(log-?out|sign-?out|chiqish|выход|выйти)", re.I)
# «+ Qo'shish», «Talaba qo'shish», «Yangi talaba»; «yangi» or «new» only at the start, so
# «Bildirishnomalar: 4 ta yangi» (a count of news) is no such button
OPEN_TEXT = re.compile(
    r"(^|\W)(qo'sh\w*|yarat\w*|add|create|добав\w*|созда\w*)(\W|$)|^[+＋]|^(yangi|new)(?!\w)"
)
ROLE_NOISE = re.compile(
    r"(?<![\w'])(qo'sh\w*|yarat\w*|yangi|saqla\w*|add|create|new|save|submit|yubor\w*|"
    r"foydalanuvchi\w*|users?|hisob\w*|accounts?|добав\w*|созда\w*|пользовател\w*)(?![\w'])|[+＋]"
)
PASSWORD_NAME = re.compile(r"passw|parol|pwd", re.I)
LOGIN_NAME = re.compile(r"email|login|user_?name", re.I)
MAX_PAGES = 30
# the row the new user will stand in: does it (or the page it opens) have a delete button?
DELETABLE_JS = r"""
([index, opener, words]) => {
  const norm = (s) => (s || '').toLowerCase().replace(/[‘’`ʻʼ]/g, "'");
  const start = opener ? document.querySelector(opener) : document.querySelectorAll('form')[index];
  let box = start;
  while (box && box !== document.body && !box.querySelector('tr td, [role=row]'))
    box = box.parentElement;
  if (!box) return 'no-rows';
  const rows = [...box.querySelectorAll('tr, [role=row]')].filter(r => r.querySelector('td, a'));
  if (!rows.length) return 'no-rows';
  for (const row of rows)
    for (const b of row.querySelectorAll('button, a, input[type=submit]'))
      if (words.some(w => norm(b.innerText || b.value || b.getAttribute('aria-label')).includes(w)))
        return 'yes';
  const cell = rows[0].querySelector('td a[href]') || rows[0].querySelector('td');
  if (!cell) return 'no';
  cell.setAttribute('data-yq-row', '1');
  return 'open';
}
"""
PAGE_DELETE_JS = r"""
([login, words]) => {
  const norm = (s) => (s || '').toLowerCase().replace(/[‘’`ʻʼ]/g, "'");
  if (login && !(document.body.innerText || '').includes(login)) return 'no-row';
  const found = [...document.querySelectorAll('button, a, input[type=submit]')].filter(b =>
    b.getClientRects().length &&
    words.some(w => norm(b.innerText || b.value || b.getAttribute('aria-label')).includes(w)));
  if (login && found.length > 1) return 'several';
  if (found.length) found[0].setAttribute('data-yq-delete', '1');
  return found.length ? 'ok' : 'no-button';
}
"""
SCRIPTS_JS = """async () => Promise.all([...document.scripts].map(s => s.src)
  .filter(u => u.startsWith(location.origin)).slice(0, 25)
  .map(u => fetch(u).then(r => r.ok ? r.text() : '').catch(() => '')))"""
OPTIONS_JS = """(form, name) => Array.from(form.querySelectorAll(`[name="${name}"]`))
  .flatMap(el => el.tagName === 'SELECT'
    ? Array.from(el.options).filter(o => o.value).map(o => [o.value, o.text.trim()])
    : [[el.value, (el.closest('label') || {}).innerText || el.value]])"""
SUBMIT = "button[type=submit], input[type=submit], button:not([type])"


def score(path: str, text: str) -> int:
    """How likely a link leads to the place where users are added (0: not at all)."""
    words = [w for w in re.split(r"[/#!_.?=&-]+", path) if w]
    points = 0
    if any(USERISH.match(w) for w in words) or USERS_TEXT.search(text):
        points += 3
    if ADMIN_TEXT.search(text) or any(ADMIN_TEXT.search(w) for w in words):
        points += 2
    if len(text) > 60 or sum(c.isdigit() for c in path) > 3:
        points -= 2  # a record or a piece of news, not a menu item
    return max(points, 0)


@dataclass
class CreateForm:
    """A "new user" form: where it is, the button that opens it, the role it is for."""

    url: str
    index: int
    raw: dict[str, Any]
    opener: str = ""  # css of the button
    role: str = ""  # «Talaba qo'shish» makes a Talaba: the form has no role to choose


def signature(raw: dict[str, Any]) -> tuple[Any, ...]:
    """What a form is, whatever its place among the page's forms."""
    names = tuple(str(f.get("name", "")) for f in raw.get("fields", []))
    return names, str(raw.get("submit", ""))


def role_fields(raw: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        f
        for f in raw.get("fields", [])
        if f.get("type") in {"select", "radio"} and ROLE_FIELD.search(str(f.get("name", "")))
    ]


def implied_role(*texts: str) -> str:
    """The role a button names: «＋ O'qituvchi qo'shish» -> «O'qituvchi»."""
    for text in texts:
        name = ROLE_NOISE.sub(" ", normalize_uz(text))
        name = re.sub(r"\s+", " ", name).strip(" .:-—«»")
        if 3 <= len(name) <= 40 and not re.search(r"\d", name):
            return name[:1].upper() + name[1:]
    return ""


class FormAdminAdapter:
    name = "form-admin"

    def __init__(self, base_url: str, admin_paths: list[str], guard: ProvisionGuard) -> None:
        self.base_url = base_url
        self.admin_paths = admin_paths or ["/admin"]
        self.admin_path = self.admin_paths[0]
        self.guard = guard
        self.forms: list[CreateForm] = []

    def url(self, path: str) -> str:
        return site_root(self.base_url) + path

    async def _forms(self, page: Page) -> list[dict[str, Any]]:
        await settle(page)
        await wait_ready(page, timeout_s=8, weak_timeout_s=3)
        forms: list[dict[str, Any]] = await page.evaluate(FORMS_JS)
        return forms

    @staticmethod
    def _is_create_form(raw: dict[str, Any]) -> bool:
        fields = raw.get("fields", [])
        passwords = [
            f
            for f in fields
            if f.get("type") == "password" or PASSWORD_NAME.search(str(f.get("name", "")))
        ]
        logins = [
            f
            for f in fields
            if f.get("type") == "email" or LOGIN_NAME.search(str(f.get("name", "")))
        ]
        filled = any(f.get("filled") for f in logins)  # an account that is being changed
        return len(passwords) == 1 and bool(logins) and len(fields) >= 3 and not filled

    @classmethod
    def _login_form(cls, forms: list[dict[str, Any]]) -> dict[str, Any] | None:
        return next(
            (
                f
                for f in forms
                if [x.get("type") for x in f["fields"]].count("password") == 1
                and len(f["fields"]) <= 3
            ),
            None,
        )

    async def _open(self, page: Page, url: str) -> bool:
        try:
            response = await page.goto(url)
        except PlaywrightError:
            return False
        return response is None or response.status < 400  # None: only the fragment changed

    async def detect(self, page: Page) -> bool:
        return True  # the generic fallback; login() and _find_forms() decide for real

    async def login(self, page: Page, creds: AdminCredentials) -> None:
        for path in self.admin_paths:
            if await self._open(page, self.url(path)) and await self._try_login(page, creds):
                break
        else:  # no login form anywhere: an earlier way may have signed in already
            await self._open(page, self.url("/"))
        self.guard.signed_in = True
        await self._find_forms(page)

    async def _try_login(self, page: Page, creds: AdminCredentials) -> bool:
        form = None
        for _ in range(4):  # SPAs check the session first and only then show or redirect
            form = self._login_form(await self._forms(page))
            if form is not None:
                break
            await page.wait_for_timeout(400)
        if form is None:  # the site's own "Kirish" link or button
            entry = page.locator("a, button").filter(has_text=LOGIN_TEXT)
            for i in range(min(await entry.count(), 3)):
                try:
                    if await entry.nth(i).is_visible():
                        await entry.nth(i).click(timeout=4000)
                        form = self._login_form(await self._forms(page))
                        break
                except PlaywrightError:
                    continue
        if form is None:
            return False
        box = page.locator("form").nth(form["index"])
        for field in form["fields"]:
            target = box.locator(f'[name="{field["name"]}"], [id="{field["name"]}"]').first
            if field["type"] == "password":
                await target.fill(creds.password.get_secret_value())
            elif field["type"] in {"email", "text", "tel"}:
                await target.fill(creds.login)
        async with page.expect_response(
            lambda r: r.request.method in {"POST", "PUT"}, timeout=ADMIN_ANSWER_TIMEOUT_MS
        ) as answer:
            await box.locator(SUBMIT).first.click()
        if (await answer.value).status >= 400:
            raise ProvisionError("Admin login yoki paroli noto'g'ri (sayt kirishni rad etdi)")
        for _ in range(5):
            if self._login_form(await self._forms(page)) is None:
                return True
            await page.wait_for_timeout(500)
        raise ProvisionError("Admin login yoki paroli noto'g'ri (kirish sahifasi yopilmadi)")

    # --- looking for the panel ----------------------------------------------------

    async def _links(self, page: Page) -> list[tuple[str, str]]:
        raw: list[list[str]] = await page.evaluate(LINKS_JS)
        out = []
        for href, text in raw:
            url = clean_url(href or "", page.url)
            if url and same_origin(url, self.base_url) and not LOGOUT_TEXT.search(f"{url} {text}"):
                out.append((route_of(url), text or ""))
        return out

    async def _script_routes(self, page: Page) -> list[str]:
        """Admin-like routes named in the site's own scripts (a menu may hide them)."""
        texts: list[str] = await page.evaluate(SCRIPTS_JS)
        routes = {r for t in texts for r in routes_from_js(t)}
        return sorted(r for r in routes if ":" not in r and score(r, "") >= 2)

    async def _find_forms(self, page: Page) -> None:
        """Look through the site as the signed-in admin, the likeliest pages first."""
        queue: list[tuple[int, int, int, str]] = []
        known: set[str] = set()

        def add(path: str, points: int, depth: int) -> None:
            key = path.rstrip("/") or "/"
            if key not in known and depth <= 3:
                known.add(key)
                heappush(queue, (depth - points, len(known), depth, path))

        await self._forms(page)
        add(route_of(page.url) if same_origin(page.url, self.base_url) else "/", 8, 0)
        for target, text in await self._links(page):  # where the site itself sends an admin
            if score(target, text):
                add(target, score(target, text) + 3, 1)
        for i, path in enumerate(self.admin_paths):
            add(path, 7 if i == 0 else 3, 0)
        with contextlib.suppress(PlaywrightError):
            for route in await self._script_routes(page):
                add(route, score(route, "") + 2, 1)
        opened = 0
        while queue and opened < MAX_PAGES:
            _, _, depth, path = heappop(queue)
            if not await self._open(page, self.url(path)):
                continue
            opened += 1
            try:
                await self._collect(page, path)
                if any(role_fields(f.raw) for f in self.forms):
                    break  # a form with a role to choose: nothing better can come
                for target, text in await self._links(page):
                    if score(target, text):
                        add(target, score(target, text), depth + 1)
            except PlaywrightError:
                continue
        with_role = [f for f in self.forms if role_fields(f.raw)]
        self.forms = with_role[:1] or self.forms
        if not self.forms:
            raise ProvisionError(
                f"saytda foydalanuvchi qo'shiladigan admin panel topilmadi ({opened} ta sahifa "
                "ko'rib chiqildi)"
            )

    async def _collect(self, page: Page, path: str) -> None:
        url = self.url(path)
        for raw in await self._forms(page):
            if self._is_create_form(raw):
                self._keep(CreateForm(url, raw["index"], raw), str(raw.get("submit", "")))
        openers: list[dict[str, Any]] = await page.evaluate(OPENERS)
        wanted = [o for o in openers if OPEN_TEXT.search(normalize_uz(o["name"].strip()))][:6]
        if not wanted:
            return
        self.guard.hold = True  # the button is only looked at: it must not write anything
        try:
            for opener in wanted:
                if not await self._reopen(page, url):
                    return
                try:
                    there = {signature(raw) for raw in await self._forms(page)}
                    await page.locator(opener["css"]).first.click(timeout=4000)
                    forms = await self._forms(page)
                except PlaywrightError:
                    continue
                for raw in forms:  # only a form the click has brought: the rest was there
                    if self._is_create_form(raw) and signature(raw) not in there:
                        form = CreateForm(url, raw["index"], raw, opener["css"])
                        self._keep(form, opener["name"])
                        break
        finally:
            self.guard.hold = False
        await self._reopen(page, url)

    async def _reopen(self, page: Page, url: str) -> bool:
        """The page afresh: a dialog left open by an earlier step is gone."""
        if not await self._open(page, url):
            return False
        await page.reload()
        await self._forms(page)
        return True

    def _keep(self, form: CreateForm, said: str) -> None:
        form.role = implied_role(said, str(form.raw.get("submit", ""))) or "Foydalanuvchi"
        if not any(f.role == form.role for f in self.forms) or role_fields(form.raw):
            self.forms.append(form)

    async def _show(self, page: Page, form: CreateForm) -> None:
        if not await self._reopen(page, form.url):
            raise ProvisionError("admin panel sahifasi ochilmadi")
        if form.opener:
            await page.locator(form.opener).first.click()
            await self._forms(page)

    async def roles(self, page: Page) -> list[RoleCandidate]:
        out: list[RoleCandidate] = []
        for form in self.forms:
            source = f"admin forma: {route_of(form.url)}"
            fields = role_fields(form.raw)
            if not fields:
                role = classify_role(form.role, role_id(form.role), source, "")
                if role.kind == "role" and not await self._can_delete(page, form):
                    role.kind = "excluded"
                    role.reason = (
                        "bu panelda o'chirish tugmasi topilmadi: test foydalanuvchi saytda "
                        "qolib ketardi (2-rejimda login bilan ishlating)"
                    )
                out.append(role)
                continue
            await self._show(page, form)
            box = page.locator("form").nth(form.index)
            for field in fields:
                for value, label in await box.evaluate(OPTIONS_JS, field["name"]):
                    out.append(classify_role(str(label), str(value), source, str(field["name"])))
        if not out:
            raise ProvisionError("Admin formasida rol tanlash maydoni topilmadi")
        return out

    async def _can_delete(self, page: Page, form: CreateForm) -> bool:
        """Can a user made here be taken back? Nothing is pressed but a row."""
        words = [normalize_uz(w) for w in DELETE_TEXT]
        if not await self._reopen(page, form.url):
            return False
        self.guard.hold = True
        try:
            state = await page.evaluate(DELETABLE_JS, [form.index, form.opener, words])
            if state != "open":
                return bool(state == "yes")
            before = page.url
            await page.locator("[data-yq-row]").first.click(timeout=4000)
            await self._forms(page)
            if page.url == before:
                return False
            return bool(await page.evaluate(PAGE_DELETE_JS, ["", words]) == "ok")
        except PlaywrightError:
            return False
        finally:
            self.guard.hold = False

    def _form_for(self, role: RoleCandidate) -> CreateForm:
        if role.field:
            return next(f for f in self.forms if role_fields(f.raw))
        return next((f for f in self.forms if role_id(f.role) == role.id), self.forms[0])

    async def create_user(
        self, page: Page, role: RoleCandidate, identity: Identity, alias: str
    ) -> CreatedUser:
        chosen = self._form_for(role)
        await self._show(page, chosen)
        form = page.locator("form").nth(chosen.index)
        values = {
            "fake:email": identity.email,
            "fake:password": identity.password,
            "fake:full_name": identity.full_name,
            "fake:first_name": identity.first_name,
            "fake:last_name": identity.last_name,
            "fake:phone_uz": identity.phone,
            "fake:username": (identity.username or identity.email)[-24:].strip("_."),
        }
        spec = to_form(chosen.raw, route_of(chosen.url), "admin_user_form")
        logins: dict[str, str] = {}
        for field in spec.fields:
            target = form.locator(f'[name="{field.name}"]')
            if role.field and field.name == role.field:
                if field.type == "select":
                    await target.select_option(role.value)
                else:
                    await form.locator(f'[name="{field.name}"][value="{role.value}"]').check()
                continue
            if field.type in {"select", "radio", "checkbox", "file"}:
                continue
            kind = data_kind(field)
            if PASSWORD_NAME.search(field.name):
                kind = "fake:password"
            elif field.type != "email" and re.search(r"login|user_?name", field.name, re.I):
                kind = "fake:username"
            value = values.get(kind) or identity.full_name
            if kind in {"fake:email", "fake:username"}:
                logins[kind] = value
            await target.first.fill(value)
        # a login of its own is what the site asks for at sign-in; else it is the email
        login = logins.get("fake:username") or logins.get("fake:email") or identity.email
        before = len(self.guard.created)
        self.guard.creating = login
        try:
            async with page.expect_response(
                lambda r: r.request.method == "POST", timeout=ADMIN_ANSWER_TIMEOUT_MS
            ) as answer:
                await form.locator(SUBMIT).first.click()
            await self.guard.on_response(await answer.value)  # learn the new id now
            await settle(page)
        except PlaywrightError:
            pass  # no request: the form did not pass its own checks (reported below)
        finally:
            self.guard.creating = ""
        if len(self.guard.created) == before:
            shown = await page.locator(
                ".error, [role=alert], .errorlist, [class*=err]"
            ).all_inner_texts()
            said = next((t.strip() for t in shown if t.strip()), "")
            raise ProvisionError(
                "test foydalanuvchi yaratilmadi" + (f": {said[:200]}" if said else "")
            )
        model, remote_id = self.guard.created[-1]
        return CreatedUser(
            role=role.id,
            alias=alias,
            login=login,
            email=identity.email,
            remote_id=remote_id,
            model=model,
        )

    async def delete_object(self, page: Page, entity: str, object_id: str) -> bool:
        return False  # no generic way; the user's own records go with the user, or are reported

    async def delete_user(self, page: Page, user: CreatedUser) -> None:
        words = [normalize_uz(w) for w in DELETE_TEXT]
        home = next((f.url for f in self.forms if role_id(f.role) == user.role), self.forms[0].url)
        pages = list(dict.fromkeys([home, *(f.url for f in self.forms)]))

        async def accept(dialog: Dialog) -> None:
            await dialog.accept()

        self.guard.deleting = user.login
        page.on("dialog", accept)
        try:
            state = "no-row"
            for url in pages:
                state = await self._find_delete(page, url, user.login, words)
                if state != "no-row":
                    break
            if state != "ok":
                raise ProvisionError(f"{user.login}: o'chirish tugmasi topilmadi ({state})")
            await page.locator("[data-yq-delete]").first.click()
            await page.wait_for_timeout(500)
            confirm = page.locator("[role=dialog] button, .modal button, dialog button").filter(
                has_text=re.compile("(ha|tasdiq|yes|confirm|o'chir|delete)", re.I)
            )
            if await confirm.count():
                await confirm.first.click()
            await settle(page)
            await page.wait_for_timeout(500)
        finally:
            page.remove_listener("dialog", accept)
            self.guard.deleting = ""
        await self._reopen(page, home)
        if user.login in (await page.locator("body").inner_text()):
            raise ProvisionError(f"{user.login}: foydalanuvchi ro'yxatdan o'chmadi")

    async def _find_delete(self, page: Page, url: str, login: str, words: list[str]) -> str:
        """Mark the user's delete button: in the row, or on the page the row opens."""
        if not await self._reopen(page, url):
            return "no-row"
        state = str(await page.evaluate(ROW_BUTTON_JS, [login, words]))
        if state != "no-button":
            return state
        before = page.url
        row = page.locator("tr, [role=row], li").filter(has_text=login).last
        cell = row.locator("td").first
        try:
            await (cell if await cell.count() else row).click(timeout=4000)
            await self._forms(page)
        except PlaywrightError:
            return "no-button"
        if page.url == before:
            return "no-button"
        return str(await page.evaluate(PAGE_DELETE_JS, [login, words]))

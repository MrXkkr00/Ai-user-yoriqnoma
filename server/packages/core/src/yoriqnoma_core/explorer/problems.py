"""Faults of the studied site, noticed while it is being learned (TZ FR-E14).

They are for the site's owner and are shown in the program only: no manual, capture or
bundle holds them. Each one has a proof (an answer code, an error of the browser, a screen);
nothing is guessed. Addresses are kept as templates («/orders/:id») and a message goes
through the personal-data mask, so no real person's data is written.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from playwright.async_api import ConsoleMessage, Page, Response
from playwright.async_api import Error as PlaywrightError

from yoriqnoma_core.safety.pii import find_pii, mask_text
from yoriqnoma_core.safety.url_guard import route_of, same_origin

Level = Literal["high", "medium", "low"]
MAX_PER_KIND = 25
SLOW_S = 5.0
VERY_SLOW_S = 10.0
ID_SEG = re.compile(r"^(\d+|[0-9a-fA-F-]{20,})$")
KEY_TEXT = re.compile(r"^[a-z][a-zA-Z0-9_]*(?:\.[a-zA-Z0-9_]+){1,4}$")
SESSION_COOKIE = re.compile(r"(?i)sess|token|auth|jwt|(^|[_-])sid($|[_-])")
# the browser's own repeat of a request that was already counted, or of one we blocked
NOISE = re.compile(
    r"(?i)failed to load resource|net::err_|favicon|blockedbyclient|content security policy"
    r"|download the react devtools|deprecated|failed to fetch|network ?error|load failed"
)

# kind -> (how serious, what to do about it)
KINDS: dict[str, tuple[Level, str]] = {
    "server_error": ("high", "Serverdagi xatoni loglardan topib tuzating."),
    "page_missing": ("high", "Havolani to'g'rilang yoki sahifani qaytaring."),
    "bad_answer": ("medium", "So'rov manzili va parametrlarini tekshiring."),
    "js_error": ("medium", "Brauzer konsolidagi xatoni tuzating."),
    "not_loaded": ("high", "Sahifa ma'lumoti nega kelmayotganini tekshiring."),
    "slow": ("medium", "So'rovlar va rasmlarni yengillashtiring."),
    "broken_image": ("low", "Rasm faylini yoki manzilini to'g'rilang."),
    "no_name": ("low", "Tugmaga matn yoki aria-label qo'shing."),
    "no_label": ("low", "Maydonga nom (label) qo'shing."),
    "untranslated": ("medium", "Tarjima kaliti o'rniga matnni qo'ying."),
    "wide": ("low", "Sahifa kengligini ekranga moslang."),
    "no_title": ("low", "Har sahifaga o'z sarlavhasini (title) bering."),
    "http": ("high", "Saytni https ga o'tkazing."),
    "cookie": ("medium", "Cookie'ga HttpOnly va Secure belgilarini qo'ying."),
    "admin_link": ("medium", "Bu rolga ko'rinmasligi kerak bo'lgan havolani yashiring."),
    "make_failed": ("high", "Yaratish formasini tekshiring."),
    "edit_failed": ("high", "Tahrirlash formasini tekshiring."),
    "no_delete": ("medium", "Yozuvni o'chirish imkonini qo'shing yoki tuzating."),
    "no_confirm": ("medium", "O'chirishdan oldin tasdiq so'rang."),
    "failed_task": ("medium", "Shu vazifani saytda qo'lda sinab ko'ring."),
}
ORDER: dict[str, int] = {"high": 0, "medium": 1, "low": 2}
LEVEL_UZ = {"high": "Jiddiy", "medium": "O'rtacha", "low": "Kichik"}


@dataclass
class Problem:
    kind: str
    title: str
    where: str
    detail: str = ""
    count: int = 1

    @property
    def level(self) -> Level:
        return KINDS.get(self.kind, ("low", ""))[0]

    @property
    def advice(self) -> str:
        return KINDS.get(self.kind, ("low", ""))[1]


def template(url: str) -> str:
    path = route_of(url).split("?")[0] or "/"
    return "/".join(":id" if ID_SEG.match(s) else s for s in path.split("/")) or "/"


class ProblemLog:
    """The faults of one run; ``problems.json`` in the run folder."""

    def __init__(self, base_url: str, ignore: Callable[[], Iterable[str]] | None = None) -> None:
        self.base_url = base_url
        self._ignore = ignore or (lambda: ())
        self.items: dict[tuple[str, str, str], Problem] = {}
        self.muted = False  # the privilege check opens closed pages on purpose

    def add(self, kind: str, title: str, where: str, detail: str = "") -> None:
        if self.muted:
            return
        detail = self._clean(detail)
        key = (kind, title, where)
        if key in self.items:
            self.items[key].count += 1
            return
        if sum(1 for k in self.items if k[0] == kind) >= MAX_PER_KIND:
            return
        self.items[key] = Problem(kind, title, where[:200], detail[:300])

    def _clean(self, text: str) -> str:
        text = " ".join(text.split())
        found = find_pii(text, set(self._ignore()))
        return mask_text(text, found) if found else text

    def watch(self, page: Page) -> None:
        """Errors of the browser and answers of the site on this page."""

        def on_error(error: Any) -> None:
            if NOISE.search(str(error)):
                return  # a request the tool itself did not let out
            self.add("js_error", "Sahifada JavaScript xatosi", template(page.url), str(error))

        def on_console(message: ConsoleMessage) -> None:
            if message.type == "error" and not NOISE.search(message.text):
                self.add("js_error", "Brauzer konsolida xato", template(page.url), message.text)

        def on_response(response: Response) -> None:
            self.answer(
                response.request.method,
                response.url,
                response.status,
                response.request.resource_type,
                page.url,
            )

        page.on("pageerror", on_error)
        page.on("console", on_console)
        page.on("response", on_response)

    def answer(self, method: str, url: str, status: int, kind: str, page_url: str) -> None:
        if status < 400 or not same_origin(url, self.base_url):
            return
        path = template(url)
        if status >= 500:
            self.add("server_error", f"Server xatosi ({status})", path, f"{method} {path}")
        elif kind == "document" and status in {404, 410}:
            self.add("page_missing", f"Sahifa topilmadi ({status})", path)
        elif kind in {"xhr", "fetch"} and method == "GET" and status in {400, 404, 405, 422}:
            self.add(
                "bad_answer", f"So'rov xato javob qaytardi ({status})", path, f"{method} {path}"
            )

    async def inspect(self, page: Page, admin_links: Iterable[str] = ()) -> None:
        """The screen that has just been photographed."""
        where = template(page.url)
        try:
            seen: dict[str, Any] = await page.evaluate(PAGE_JS)
        except PlaywrightError:
            return
        seconds = float(seen.get("load") or 0) / 1000
        if seconds >= SLOW_S:
            how = "juda sekin" if seconds >= VERY_SLOW_S else "sekin"
            self.add("slow", f"Sahifa {how} ochiladi", where, f"{seconds:.0f} soniya")
        for src in seen.get("images", []):
            name = urlsplit(str(src)).path.rsplit("/", 1)[-1][:80]
            self.add("broken_image", "Rasm ochilmaydi", where, name)
        if seen.get("unnamed"):
            count = f"{seen['unnamed']} ta"
            self.add("no_name", "Nomsiz tugma yoki havola", where, count)
        if seen.get("unlabeled"):
            self.add("no_label", "Nomi yo'q maydon", where, f"{seen['unlabeled']} ta")
        for text in seen.get("keys", []):
            if KEY_TEXT.match(str(text)):
                self.add("untranslated", "Tarjima qilinmagan matn", where, str(text))
        if seen.get("wide"):
            self.add("wide", "Sahifa ekranga sig'maydi", where, "yon tomonga suriladi")
        if not seen.get("title"):
            self.add("no_title", "Sahifa sarlavhasi (title) yo'q", where)
        for link in admin_links:
            self.add(
                "admin_link", "Rolga begona bo'lim havolasi ko'rinadi", link, f"sahifa: {where}"
            )

    async def finish(self, cookies: list[Any]) -> None:
        """Once a run: the address itself and the sign-in cookies."""
        parts = urlsplit(self.base_url)
        host = parts.hostname or ""
        local = host in {"localhost", "127.0.0.1"} or host.startswith(("10.", "192.168."))
        local = local or bool(re.match(r"172\.(1[6-9]|2\d|3[01])\.", host))
        if parts.scheme == "http" and not local:
            self.add("http", "Sayt himoyasiz (http) manzilda ishlaydi", host)
        for cookie in cookies:
            name = str(cookie.get("name", ""))
            if not SESSION_COOKIE.search(name) or "csrf" in name.lower():
                continue
            lack = [] if cookie.get("httpOnly") else ["HttpOnly"]
            if parts.scheme == "https" and not cookie.get("secure"):
                lack.append("Secure")
            if lack:
                self.add("cookie", "Kirish cookie'si himoyasiz", name, f"{', '.join(lack)} yo'q")

    def keep_linked(self, paths: set[str]) -> None:
        """A missing page counts only when the site links to it (others were guesses)."""
        for key in [k for k in self.items if k[0] == "page_missing" and k[2] not in paths]:
            del self.items[key]

    # --- the file -------------------------------------------------------------------

    def load(self, path: Path) -> None:
        for p in read_problems(path):
            self.items.setdefault((p.kind, p.title, p.where), p)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = [asdict(p) for p in sorted_problems(self.items.values())]
        with contextlib.suppress(OSError):
            path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def read_problems(path: Path) -> list[Problem]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [Problem(**item) for item in raw]
    except (OSError, ValueError, TypeError):
        return []


def sorted_problems(items: Iterable[Problem]) -> list[Problem]:
    return sorted(items, key=lambda p: (ORDER[p.level], p.kind, p.where))


PAGE_JS = r"""
() => {
  const vis = (el) => {
    const r = el.getBoundingClientRect();
    const s = getComputedStyle(el);
    return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && s.display !== 'none';
  };
  const text = (el) => (el.innerText || '').replace(/\s+/g, ' ').trim();
  const nav = performance.getEntriesByType('navigation')[0];
  const images = [...document.images]
    .filter((i) => i.complete && i.naturalWidth === 0 && i.getAttribute('src') && vis(i) &&
      i.src.startsWith(location.origin))
    .map((i) => i.src).slice(0, 10);
  const named = (el) => text(el) || el.getAttribute('aria-label') || el.getAttribute('title') ||
    el.getAttribute('aria-labelledby') || el.value ||
    [...el.querySelectorAll('img[alt], svg title, [aria-label], [title]')]
      .some((n) => n.getAttribute('alt') || n.textContent || n.getAttribute('aria-label') ||
        n.getAttribute('title'));
  const unnamed = [...document.querySelectorAll('button, a[href], [role=button]')]
    .filter((el) => vis(el) && !named(el)).length;
  const unlabeled = [...document.querySelectorAll(
      'input:not([type=hidden]):not([type=submit]):not([type=button]), select, textarea')]
    .filter((el) => vis(el) && !el.labels?.length && !el.getAttribute('aria-label') &&
      !el.getAttribute('aria-labelledby') && !el.getAttribute('placeholder') &&
      !el.getAttribute('title')).length;
  const keys = [];
  for (const el of document.querySelectorAll('button, a, th, label, h1, h2, h3, [role=tab]')) {
    const t = text(el);
    const key = t.length > 4 && t.length < 60 && /^[a-z][\w]*(\.\w+)+$/.test(t);
    const address = /\.(uz|com|ru|org|net|io)$/.test(t);
    if (key && !address && vis(el) && !el.querySelector('code') && !el.closest('code, pre'))
      keys.push(t);
  }
  const d = document.documentElement;
  return {
    load: nav && nav.loadEventEnd > 0 ? nav.loadEventEnd : 0,
    images, unnamed, unlabeled, keys: [...new Set(keys)].slice(0, 10),
    wide: d.scrollWidth > window.innerWidth + 24,
    title: (document.title || '').trim(),
  };
}
"""

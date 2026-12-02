"""Is the page fully loaded? (TZ FR-E9: no picture of a half-loaded page.)

``networkidle`` is not enough: a single-page site that changes its route («#/x») was idle
before the change, so the wait ends at once, while the new page's data is still coming.
A page is ready when: its own requests are answered, no loading sign is shown («Yuklanmoqda…»,
``aria-busy``, a spinner or skeleton), its pictures and fonts are loaded and its content has
not changed for a moment.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any
from weakref import WeakKeyDictionary

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page, Request

READY_TIMEOUT_S = 20.0
QUIET_S = 0.5  # the content must stay the same this long
WEAK_TIMEOUT_S = 8.0  # signs that may be a page's normal look (a spinner class, a clock)
LONG_POLL_S = 8.0  # a request open this long is a live channel, not the page's data
TRACKED = {"document", "xhr", "fetch", "script", "stylesheet"}

LOADING_WORDS = (
    r"(?:yuklanmoqda|yuklanyapti|yuklanayapti|kuting|kutib turing|loading|please wait|"
    r"загрузка|загружается|подождите)"
)
# "Masala yuklanmoqda…": a short text that ends with the word and dots. The word alone may be
# a status name, and inside a longer text or code (print("Loading...")) it is content.
_SIGN = rf"(?:[^\s\"]+\s+){{0,4}}{LOADING_WORDS}\s*(?:\.{{2,}}|…)"
LOADING_TEXT = re.compile(
    rf"(?im)^\s*- (?:(?!code\b)[a-z]+: \"?{_SIGN}\"?|(?!code\b)[a-z]+ \"{_SIGN}\".*)\s*$"
)

READY_JS = r"""
(words) => {
  const strongRe = new RegExp('^(?:\\S+\\s+){0,4}' + words + '\\s*(?:\\.{2,}|…)$', 'i');
  const weakRe = new RegExp('^' + words + '$', 'i');
  const shown = (el) => {
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    if (el.checkVisibility && !el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true}))
      return false;
    return getComputedStyle(el).visibility !== 'hidden';
  };
  const strong = [], weak = [];
  if (document.readyState !== 'complete') weak.push('document');
  const body = document.body;
  const walker = document.createTreeWalker(body || document.documentElement,
                                           NodeFilter.SHOW_TEXT);
  let n;
  while ((n = walker.nextNode())) {
    const t = (n.nodeValue || '').trim();
    if (!t || t.length > 60 || !n.parentElement) continue;
    if (['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEXTAREA', 'OPTION'].includes(n.parentElement.tagName))
      continue;
    if (n.parentElement.closest('code, pre, [contenteditable], [class*="editor" i]')) continue;
    if (strongRe.test(t)) { if (shown(n.parentElement)) strong.push(t); }
    else if (weakRe.test(t) && shown(n.parentElement)) weak.push(t);
  }
  const css = '[aria-busy="true"],[class*="spinner" i],[class*="skeleton" i],' +
    '[class*="preloader" i],[class*="shimmer" i],.loader,.loading,.ant-spin-spinning,' +
    '[role=progressbar]:not([aria-valuenow])';
  for (const el of document.querySelectorAll(css)) if (shown(el)) { weak.push('spinner'); break; }
  for (const img of document.images)
    if (img.loading !== 'lazy' && img.src && !img.complete && shown(img)) {
      weak.push('image'); break;
    }
  if (document.fonts && document.fonts.status === 'loading') weak.push('font');
  return {strong, weak,
          signature: location.href + '|' + document.getElementsByTagName('*').length + '|' +
                     (body ? body.innerText.length : 0)};
}
"""

# pictures further down load only when scrolled to
LAZY_IMAGES_JS = r"""
async (limit) => {
  const lazy = Array.from(document.images).filter(i => !i.complete && i.loading === 'lazy');
  if (!lazy.length) return;
  const y0 = window.scrollY;
  const end = Math.min(document.documentElement.scrollHeight, limit);
  for (let y = 0; y < end; y += Math.max(300, window.innerHeight)) {
    window.scrollTo(0, y);
    await new Promise(r => setTimeout(r, 80));
  }
  window.scrollTo(0, y0);
}
"""


class PageNotReady(PlaywrightError):
    """The page still shows a loading sign after the whole waiting time."""


_pending: WeakKeyDictionary[Page, dict[Request, float]] = WeakKeyDictionary()


def track(page: Page) -> None:
    """Remember the page's unanswered requests (call right after the page is made)."""
    if page in _pending:
        return
    open_requests: dict[Request, float] = {}
    _pending[page] = open_requests

    def started(request: Request) -> None:
        if request.resource_type in TRACKED:
            open_requests[request] = time.monotonic()

    def ended(request: Request) -> None:
        open_requests.pop(request, None)

    page.on("request", started)
    page.on("requestfinished", ended)
    page.on("requestfailed", ended)


def waiting_for_data(page: Page) -> bool:
    now = time.monotonic()
    return any(now - since < LONG_POLL_S for since in _pending.get(page, {}).values())


async def wait_ready(
    page: Page, timeout_s: float = READY_TIMEOUT_S, weak_timeout_s: float = WEAK_TIMEOUT_S
) -> str | None:
    """Wait until the page is fully loaded; None, or the loading sign that never went away."""
    track(page)
    start = since = time.monotonic()
    signature: str | None = None
    while True:
        try:
            info: dict[str, Any] = await page.evaluate(READY_JS, LOADING_WORDS)
        except PlaywrightError:  # the page is changing right now
            info = {"strong": [], "weak": ["navigation"], "signature": None}
        now = time.monotonic()
        if info["signature"] != signature:
            signature, since = info["signature"], now
        sign = str(info["strong"][0]) if info["strong"] else None
        calm = not info["weak"] and not waiting_for_data(page) and now - since >= QUIET_S
        if sign is None and (calm or now - start >= weak_timeout_s):
            return None
        if now - start >= timeout_s:
            return sign
        await asyncio.sleep(0.1)

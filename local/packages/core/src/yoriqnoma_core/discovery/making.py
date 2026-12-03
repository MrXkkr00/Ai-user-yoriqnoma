"""Forms that make something: which they are, and the steps that fill them in (TZ FR-E13).

Two kinds: a page with an empty form, and a form that a button («+ Qo'shish») opens. While
such a button is pressed here, the firewall holds every request that could change the site,
so finding a form never makes anything.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page

from yoriqnoma_core.discovery.crawler import PageSeen
from yoriqnoma_core.discovery.forms import data_kind, merge_fields, rules_of
from yoriqnoma_core.explorer import making_js as js
from yoriqnoma_core.explorer.firewall import Firewall
from yoriqnoma_core.safety.making import MAKE, OPEN, SAVE, refusal, says
from yoriqnoma_core.safety.policy_engine import is_search
from yoriqnoma_schemas import Flow, FormField, Step, Target

PER_PAGE = 3
MAX_FORMS = 15
TEXT_TYPES = {"text", "textarea", "search"}
NAME_WORDS = re.compile(r"(?i)nom|sarlavha|mavzu|title|name|subject|назван|тема|имя|заголов")
EDIT_PATH = re.compile(r"(?i)(^|[/_-])(edit|update|change|tahrir)([/_-]|$)")


OpenedForm = tuple[PageSeen, dict[str, Any], dict[str, Any]]


def _field(raw: dict[str, Any]) -> FormField:
    return FormField(
        name=raw.get("name") or "field",
        label=raw.get("label") or None,
        type=raw["type"],
        required=bool(raw.get("required")),
        rules=rules_of(raw),
        options=raw.get("options") or None,
    )


def make_steps(fields: list[dict[str, Any]]) -> list[Step] | None:
    """Steps that fill the form in; None when it holds no text to know the record by."""
    steps: list[Step] = []
    texts: list[tuple[int, dict[str, Any]]] = []
    for raw in merge_fields(fields):
        kind = raw["type"]
        if kind in {"password", "file"}:
            return None  # an account, or a file the tool does not have
        if raw.get("readonly") and not raw.get("combo"):
            continue
        label = raw.get("exact") or raw.get("label") or None
        target = Target(label=label, css=raw.get("css") or _by_name(raw))
        if kind == "checkbox":
            if raw.get("required"):
                steps.append(Step(action="check", target=target))
            continue
        field = _field(raw)
        if kind in {"select", "radio"} or raw.get("combo"):
            steps.append(Step(action="select", target=target, data="fake:option"))
            continue
        if kind in {"color", "range"}:
            continue
        data = data_kind(field)
        if kind in TEXT_TYPES and data in {"fake:text", "fake:full_name", "fake:first_name"}:
            texts.append((len(steps), raw))
        steps.append(Step(action="fill", target=target, data=data, rules=field.rules))
    if not texts:
        return None
    named = [t for t in texts if NAME_WORDS.search(f"{t[1].get('label')} {t[1].get('name')}")]
    short = [t for t in texts if t[1]["type"] != "textarea"]
    index = (named or short or texts)[0][0]
    person = steps[index].data != "fake:text" and _person(fields)
    data = "fake:marker_name" if person else "fake:marker"
    steps[index] = steps[index].model_copy(update={"data": data})
    return steps


def _person(fields: list[dict[str, Any]]) -> bool:
    """A card of a person (its name field may refuse digits)."""
    text = " ".join(f"{f.get('label')} {f.get('name')}" for f in fields)
    return bool(re.search(r"(?i)f\.?i\.?sh|familiya|last.?name|first.?name|phone|telefon", text))


def _by_name(raw: dict[str, Any]) -> str | None:
    return f'[name="{raw["name"]}"]' if raw.get("name") else None


def submit_of(buttons: list[dict[str, Any]]) -> dict[str, Any] | None:
    named = [b for b in buttons if says(SAVE, b["name"]) and len(b["name"]) <= 40]
    return named[0] if named else None


def page_form_steps(raw: dict[str, Any], path: str, page_name: str) -> list[Step] | None:
    """Steps of a page's own empty form that makes something, or None."""
    submit = str(raw.get("submit") or "")
    if not says(SAVE, submit) or is_search(submit) or EDIT_PATH.search(path):
        return None
    if any(f.get("filled") for f in raw.get("fields", [])):
        return None  # a form that changes what is already there (a profile)
    if refusal(path, submit, page_name):
        return None
    steps = make_steps(raw.get("fields", []))
    if steps is None:
        return None
    quoted = submit.replace('"', '\\"')
    css = f'form >> nth={raw["index"]} >> button:has-text("{quoted}")'
    return [
        Step(action="goto", path=path),
        *steps,
        Step(action="click", target=Target(role="button", name=submit, css=css)),
    ]


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "home"


def opener_flow(
    role: str,
    path: str,
    page_name: str,
    opener: dict[str, Any],
    form: dict[str, Any],
    login_id: str | None,
    stage: str,
) -> Flow | None:
    """The flow of a form that a button opens, or None when it is not to be sent."""
    submit = submit_of(form["buttons"])
    if submit is None or any(f.get("filled") for f in form["fields"] if not f.get("combo")):
        return None
    if refusal(path, opener["name"], submit["name"], form.get("heading", ""), page_name):
        return None
    steps = make_steps(form["fields"])
    if steps is None:
        return None

    def button(b: dict[str, Any]) -> Target:
        return Target(role=b["role"], name=b["name"], css=b["css"])

    section = [s for s in path.split("/") if s and s not in {"#", "#!"} and ":" not in s]
    return Flow(
        id=f"{role}.make.{slug(path)}_{slug(opener['name'])}"[:120],
        title=f"«{opener['name']}» — {page_name}"[:120],
        stage=stage,  # type: ignore[arg-type]
        role=role,
        entity=slug(section[-1] if section else "home")[:60],
        action="create",
        requires=[login_id] if login_id else [],
        source=f"{MAKE}button {path}",
        confidence=0.6,
        steps=[
            Step(action="goto", path=path),
            Step(action="click", target=button(opener)),
            *steps,
            Step(action="click", target=button(submit)),
        ],
    )


async def find_opened_forms(
    page: Page,
    pages: dict[str, PageSeen],
    firewall: Firewall,
    settle: Callable[[Page], Awaitable[Any]],
    allowed: Callable[[str], bool],
) -> list[OpenedForm]:
    """(page, the button, the form it opens) for the buttons that promise a new record."""
    found: list[OpenedForm] = []
    known: set[tuple[str, tuple[str, ...]]] = set()
    firewall.hold = True
    try:
        for tpl, seen in sorted(pages.items()):
            openers = [o for o in seen.openers if says(OPEN, o["name"]) or o["name"][:1] == "+"]
            openers = [o for o in openers if len(o["name"]) <= 60]
            if ":" in tpl or not openers or not allowed(tpl) or len(found) >= MAX_FORMS:
                continue
            for opener in openers[:PER_PAGE]:
                try:
                    await page.goto(seen.url)
                    await settle(page)
                    await page.evaluate(js.MARK)
                    button = page.locator(opener["css"]).first
                    if not await button.is_visible():
                        continue
                    await button.click(timeout=4000)
                    await settle(page)
                    form = await page.evaluate(js.NEW_FORM, SAVE.pattern)
                except PlaywrightError:
                    continue
                if not form or not form["fields"]:
                    continue
                key = (opener["name"], tuple(f["label"] for f in form["fields"]))
                if key not in known:
                    known.add(key)
                    found.append((seen, opener, form))
    finally:
        firewall.hold = False
    return found

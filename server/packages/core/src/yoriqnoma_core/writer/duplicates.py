"""One function, one article: functions that mean the same are found here (TZ FR-W8).

A site often shows one function under many addresses: a hundred tasks at ``/problem/m1-l2/p3``
are one function («solve a task»). Two screens are the same function when

* they are the same screen (same headings and controls), whatever the address; or
* they are records of one kind: same first part of the address, neither is a menu item,
  and they offer the same controls.

Different menu items are different functions, unless their screens are the same.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from yoriqnoma_core.discovery.urls import family_of
from yoriqnoma_core.text_uz import normalize_uz
from yoriqnoma_schemas import Flow, State

HEADING = re.compile(r'heading "((?:[^"\\]|\\.)*)"')
ARIA_ROLE = re.compile(r"^\s*- '?([a-z]+)\b", re.M)
CONTROL_KINDS = {"button", "input", "select", "tab"}
CARD_LABEL = 40  # a longer "menu label" is the text of a card (a record), not a menu item
CONTROL_NAME = 40
SAME_KIND = 0.6  # how alike the controls of two records must be
SAME_SCREEN = 0.9
SEARCH_WORDS = ("qidir", "izla", "filtr", "filter", "search", "поиск", "найти", "фильтр")


def segments(path: str) -> list[str]:
    """«/#/problem/m1-l2/p3» -> ["problem", "m1-l2", "p3"]."""
    return [s for s in path.split("/") if s and s not in {"#", "#!"}]


def _name(text: str) -> str:
    return re.sub(r"\d+", "#", normalize_uz(text)).strip()


def likeness(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


@dataclass
class Screen:
    """What a flow's screen offers, without what every page of the site has."""

    flow: Flow
    path: str
    menu: bool
    headings: set[str]
    elements: set[str]
    controls: set[str]
    roles: set[str]
    richness: int

    @property
    def head(self) -> str:
        parts = segments(self.path)
        return parts[0] if len(parts) > 1 else ""


def common_elements(states: list[State]) -> set[str]:
    """Element names on most pages: the site's menu and header."""
    pages: dict[str, set[str]] = {}
    for state in states:
        pages.setdefault(state.url, set()).update(_key(el.role, el.name) for el in state.elements)
    counts: dict[str, int] = {}
    for names in pages.values():
        for name in names:
            counts[name] = counts.get(name, 0) + 1
    return {n for n, c in counts.items() if len(pages) >= 4 and c >= 0.8 * len(pages)}


def _key(role: str, name: str) -> str:
    return f"{role}:{_name(name)}"


def screen_of(
    flow: Flow, path: str, states: list[State], menu_label: str | None, common: set[str]
) -> Screen | None:
    if not states:
        return None
    state = max(states, key=lambda s: len(s.elements)) if flow.action != "view" else states[-1]
    return Screen(
        flow=flow,
        path=path,
        menu=bool(menu_label) and len(menu_label or "") <= CARD_LABEL,
        headings={_name(h) for h in HEADING.findall(state.aria)},
        elements={_key(el.role, el.name) for el in state.elements} - common,
        # a long name is a record's own text («1-mavzu: ...»), not what the page can do
        controls={
            _key(el.role, el.name if el.kind != "input" else "")
            for el in state.elements
            if el.kind in CONTROL_KINDS and len(el.name) <= CONTROL_NAME
        }
        - common,
        roles=set(ARIA_ROLE.findall(state.aria)),
        richness=len(state.elements) * 1000 + len(state.aria),
    )


def same_screen(a: Screen, b: Screen) -> bool:
    if not (a.headings or a.elements or b.headings or b.elements):
        return False  # nothing of their own to compare
    return (
        likeness(a.headings, b.headings) >= SAME_SCREEN
        and likeness(a.elements, b.elements) >= SAME_SCREEN
    )


def same_kind(a: Screen, b: Screen) -> bool:
    """Two records of one kind («/problem/m1-l2/p3» and «/problem/m1-l4/p1»)."""
    if not a.head or a.head != b.head or a.menu or b.menu:
        return False
    family = family_of(a.path)
    if family is not None and family == family_of(b.path):
        return True  # the addresses differ only in numbers
    if not a.controls and not b.controls:
        return likeness(a.roles, b.roles) >= SAME_KIND
    return likeness(a.controls, b.controls) >= SAME_KIND


def _is_search(flow: Flow) -> bool:
    text = normalize_uz(flow.title)
    return any(w in text for w in SEARCH_WORDS)


def group(screens: list[Screen]) -> list[list[Screen]]:
    """Groups of screens that are one function; the first of a group stays in the manual."""
    groups: list[list[Screen]] = []
    for screen in (s for s in screens if s.flow.action == "view"):
        for members in groups:
            if any(same_screen(screen, m) or same_kind(screen, m) for m in members):
                members.append(screen)
                break
        else:
            groups.append([screen])
    for members in groups:
        members.sort(key=lambda s: (not s.menu, -s.richness))
    # a form on the same screen already shows it; a search only uses a part of it
    for form in (s for s in screens if s.flow.action != "view"):
        if _is_search(form.flow):
            continue
        for members in groups:
            if members[0].flow.action == "view" and same_screen(form, members[0]):
                members.insert(0, form)
                break
    return groups

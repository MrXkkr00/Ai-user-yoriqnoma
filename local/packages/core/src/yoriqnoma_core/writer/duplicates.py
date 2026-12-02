"""One function, one article: functions that mean the same are found here (TZ FR-W8).

A site often shows one function under many addresses: a hundred tasks at ``/problem/m1-l2/p3``
are one function («solve a task»). The rules are about the shape of a page, never about one
site's words, and they need proof: without it two pages stay two functions. Proof is

* the same screen (same headings, fields, tables and text) under another address; or
* addresses that differ only in numbers («/lesson/m1-l2» and «/lesson/m2-l4»); or
* records of one kind: neighbours in the address with the same fields, buttons and columns; or
* the same work in another place: several buttons that few other places have.

Two menu items with different names are always two functions. A menu item is a link of the
site's menu; a card or a lesson link that stands on a page or two is not one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from yoriqnoma_core.discovery.urls import family_of, without_numbers
from yoriqnoma_core.safety.policy_engine import is_search
from yoriqnoma_core.text_uz import normalize_uz
from yoriqnoma_schemas import Flow, State

HEADING = re.compile(r'heading "((?:[^"\\]|\\.)*)"')
COLUMN = re.compile(r'columnheader "((?:[^"\\]|\\.)*)"')
ARIA_ROLE = re.compile(r"^\s*- '?([a-z]+)\b", re.M)
ARIA_TEXT = re.compile(r"(?:text|paragraph): (.+)$", re.M)
CONTROL_KINDS = {"button", "input", "select", "tab"}
CARD_LABEL = 40  # a longer text is no name for a function
CONTROL_NAME = 40  # a longer name is a record's own text («1-mavzu: ...»)
NUMBERED = re.compile(r"^\d+\D")  # «2 Kabisa yillari»: a record in a list
ANSWER = re.compile(r"^(?:[A-FА-Е][).]?\s|#)|…$")  # an answer option, code or a hint, not a field
SAME_KIND = 0.6  # how alike the controls of two records must be
SAME_SCREEN = 0.9
SAME_LAYOUT = 0.35  # the template's share of the texts of two records
SHARED_BUTTONS = 3  # the same work in another place: so many special buttons in common
COMMON_PLACES = 3  # a button in more sections than this («Qo'shish») proves nothing
COMMON_HEADING = 4  # a heading on so many pages (and on such a part of them)...
COMMON_SHARE = 0.3  # ...is the site's name, not the name of a record with several tabs
LONG_TEXT = 25  # a sentence of the page itself
MENU_PAGES = 3  # a link in the menu of fewer pages is a card, not a menu item


def segments(path: str) -> list[str]:
    """«/#/problem/m1-l2/p3» -> ["problem", "m1-l2", "p3"]."""
    return [s for s in path.split("/") if s and s not in {"#", "#!"}]


def _name(text: str) -> str:
    return re.sub(r"\d+", "#", normalize_uz(text)).strip()


def likeness(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


def _key(role: str, name: str) -> str:
    return f"{role}:{_name(name)}"


@dataclass
class Screen:
    """What a flow's screen offers, without what every page of the site has."""

    flow: Flow
    path: str
    label: str | None  # its name in the site's menu
    headings: set[str]
    elements: set[str]
    controls: set[str]  # fields by name, buttons, lists, tabs
    columns: set[str]
    texts: set[str]
    roles: set[str]
    richness: int

    @property
    def menu(self) -> bool:
        return self.label is not None

    @property
    def head(self) -> str:
        parts = segments(self.path)
        return parts[0] if len(parts) > 1 else ""

    @property
    def place(self) -> str:
        return (segments(self.path) or [""])[0]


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


def screen_of(
    flow: Flow, path: str, states: list[State], menu_label: str | None, common: set[str]
) -> Screen | None:
    if not states:
        return None
    # a form is compared by the screen it is filled on, not by the one that comes after it
    state = states[-1]
    if flow.action != "view":
        state = max(states, key=lambda s: sum(el.kind in {"input", "select"} for el in s.elements))
    controls = set()
    for el in state.elements:
        if el.kind not in CONTROL_KINDS or NUMBERED.match(el.name):
            continue
        if el.kind == "input" and (not el.name or ANSWER.search(el.name)):
            controls.add("input")  # a place for an answer: its text is the record's own
        elif len(el.name) <= CONTROL_NAME:
            controls.add(_key(el.role, el.name))
    return Screen(
        flow=flow,
        path=path,
        label=menu_label or None,
        headings={_name(h) for h in HEADING.findall(state.aria)},
        elements={_key(el.role, el.name) for el in state.elements} - common,
        controls=controls - common,
        columns={_name(c) for c in COLUMN.findall(state.aria)},
        texts={_name(t) for t in ARIA_TEXT.findall(state.aria)},
        roles=set(ARIA_ROLE.findall(state.aria)),
        richness=len(state.elements) * 1000 + len(state.aria),
    )


@dataclass
class Rules:
    common_headings: set[str]
    common_texts: set[str]
    common_controls: set[str]

    @classmethod
    def of(cls, screens: list[Screen]) -> Rules:
        def shared(
            items: Iterable[tuple[str, set[str]]],
        ) -> dict[str, set[str]]:
            where: dict[str, set[str]] = {}
            for place, names in items:
                for name in names:
                    where.setdefault(name, set()).add(place)
            return where

        headings = shared((s.path, s.headings) for s in screens)
        texts = shared((s.place, s.texts) for s in screens)
        controls = shared((s.place, s.controls) for s in screens)
        return cls(
            {
                n
                for n, w in headings.items()
                if len(w) >= max(COMMON_HEADING, COMMON_SHARE * len({s.path for s in screens}))
            },
            {n for n, w in texts.items() if len(w) >= COMMON_PLACES},
            {n for n, w in controls.items() if len(w) > COMMON_PLACES},
        )

    def different_items(self, a: Screen, b: Screen) -> bool:
        """Two menu items with different names (numbers do not count)."""
        if a.label is None or b.label is None:
            return False
        if without_numbers(a.label) == without_numbers(b.label):
            return False
        return not self.same_layout(a, b)

    def same_layout(self, a: Screen, b: Screen) -> bool:
        """Two records shown by one template, even if the site links them from everywhere
        («/fan/algoritmlar» and «/fan/intellekt»): no fields or tables of their own, the same
        parts, and the template's own sentences around the records' texts."""
        if not a.head or a.head != b.head or len(segments(a.path)) != len(segments(b.path)):
            return False
        if a.controls or b.controls or a.columns or b.columns or a.roles != b.roles:
            return False
        same = (a.texts & b.texts) - self.common_texts
        long = [t for t in same if len(t) >= LONG_TEXT]
        return len(long) >= 1 and len(same) >= 3 and likeness(a.texts, b.texts) >= SAME_LAYOUT

    def identical(self, a: Screen, b: Screen) -> bool:
        """One page under two names: everything on it is the same, and it has its own content."""
        if not (a.headings - self.common_headings and (a.controls | a.texts)):
            return False
        return (a.headings, a.elements, a.columns, a.texts) == (
            b.headings,
            b.elements,
            b.columns,
            b.texts,
        )

    def same_screen(self, a: Screen, b: Screen) -> bool:
        own = (a.headings | b.headings) - self.common_headings
        if a.path != b.path and self.different_items(a, b):
            return False
        if not own and not (a.controls & b.controls):
            return False  # nothing of their own to compare: an empty page proves nothing
        pairs = [(a.headings, b.headings), (a.elements, b.elements), (a.columns, b.columns)]
        if a.path != b.path and a.flow.action == b.flow.action == "view":
            # an address of its own must also show the same text
            pairs.append((a.texts - self.common_texts, b.texts - self.common_texts))
            floors = [SAME_SCREEN, SAME_SCREEN, SAME_SCREEN, SAME_KIND]
        else:
            floors = [SAME_SCREEN] * 3
        return all(likeness(x, y) >= floor for (x, y), floor in zip(pairs, floors, strict=True))

    def same_kind(self, a: Screen, b: Screen) -> bool:
        """Two records of one kind, or the same work in two places."""
        if self.different_items(a, b):
            return False
        family = family_of(a.path)
        if family is not None and family == family_of(b.path):
            return True  # the addresses differ only in numbers
        if a.label and b.label and a.head and a.head == b.head:
            # «1-Mavzu» of one subject and «2-Mavzu» of another
            numbered = all(any(c.isdigit() for c in s.label or "") for s in (a, b))
            if numbered and family is not None and family_of(b.path) is not None:
                return len(segments(a.path)) == len(segments(b.path))
        if self.same_layout(a, b):
            return True
        if a.menu and b.menu and not (family and family_of(b.path)):
            return False
        special = {
            c for c in (a.controls & b.controls) - self.common_controls if c.startswith("button:")
        }
        alike = likeness(a.controls, b.controls) >= SAME_KIND
        if len(special) >= SHARED_BUTTONS and alike:
            return True  # the same work, offered in another place
        if a.menu or b.menu or not a.head or a.head != b.head:
            return False
        if len(segments(a.path)) != len(segments(b.path)):
            return False
        if likeness(a.columns, b.columns) < SAME_SCREEN:
            return False  # different tables: different lists or reports
        if a.controls or b.controls:
            # search and filter fields stand on many lists: they prove nothing alone
            return alike and bool((a.controls & b.controls) - self.common_controls)
        sentences = {t for t in a.texts & b.texts if len(t) >= LONG_TEXT} - self.common_texts
        return bool(sentences) and likeness(a.roles, b.roles) >= SAME_SCREEN


def _is_search(flow: Flow) -> bool:
    return is_search(flow.title)


def group(screens: list[Screen]) -> list[list[Screen]]:
    """Groups of screens that are one function; the first of a group stays in the manual."""
    rules = Rules.of(screens)
    groups: list[list[Screen]] = []
    for screen in (s for s in screens if s.flow.action == "view"):

        def fits(members: list[Screen], one: Screen = screen) -> bool:
            # a chain of likeness must not join two menu items
            return not any(rules.different_items(one, m) for m in members) and any(
                rules.same_screen(one, m) or rules.same_kind(one, m) for m in members
            )

        home = next((members for members in groups if fits(members)), None)
        if home is None:
            groups.append([screen])
        else:
            home.append(screen)
    merged: list[list[Screen]] = []
    for members in groups:
        same = next(
            (g for g in merged if any(rules.identical(a, b) for a in members for b in g)), None
        )
        if same is None:
            merged.append(members)
        else:
            same.extend(members)
    groups = merged
    for members in groups:
        members.sort(key=lambda s: (not s.menu, -s.richness))
    # a form on the same screen already shows it; a search only uses a part of it
    for form in (s for s in screens if s.flow.action != "view"):
        if _is_search(form.flow):
            continue
        for members in groups:
            if members[0].flow.action == "view" and rules.same_screen(form, members[0]):
                members.insert(0, form)
                break
    return groups

"""Assemble manual.json (TZ FR-W4, FR-W5): 9 sections, verified flows only.

Every section is always present; a section without flows gets a template sentence
(no LLM call) and its reason in coverage. Failed flows go to the "Tekshirilmagan" annex.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from yoriqnoma_core.discovery.urls import family_of
from yoriqnoma_core.explorer.ready import LOADING_TEXT
from yoriqnoma_core.explorer.session import path_template
from yoriqnoma_core.safety.url_guard import route_of
from yoriqnoma_core.text_uz import normalize_uz
from yoriqnoma_core.writer import templates_uz as tpl
from yoriqnoma_core.writer.coverage import compute
from yoriqnoma_core.writer.duplicates import (
    CARD_LABEL,
    MENU_PAGES,
    common_elements,
    group,
    screen_of,
    segments,
)
from yoriqnoma_core.writer.tasks import TaskRunner
from yoriqnoma_core.writer.validate import known_set
from yoriqnoma_schemas import (
    QA,
    Article,
    Blueprint,
    CaptureRun,
    CoverageItem,
    Flow,
    FlowResult,
    Manual,
    RefEntry,
    Section,
    Stage,
    State,
    StatusRow,
    Step,
    StepText,
)

SECTIONS: list[tuple[str, str]] = [
    ("start", "1. Boshlash"),
    ("core", "2. Asosiy ishlar"),
    ("manage", "3. O'z ma'lumotlarini boshqarish"),
    ("social", "4. Boshqa foydalanuvchilar bilan"),
    ("payment", "5. To'lovlar"),
    ("settings", "6. Sozlamalar va xavfsizlik"),
    ("exit", "7. Hisobni o'chirish"),
    ("reference", "8. Imkoniyatlar ma'lumotnomasi (A–Z)"),
    ("faq", "9. Xatolar va savollar (FAQ)"),
]
NAV_ROLES = {"link"}
H1 = re.compile(r'heading "((?:[^"\\]|\\.)*)"\s*\[level=1\]')
INNER_HEADING = re.compile(r'heading "((?:[^"\\]|\\.)*)"\s*\[level=[23]\]')
RECORD_NUMBER = re.compile(r"\s*\d+\s*%|^[\d.]+\s*[-–.)]?\s*|\s*\(\d[^)]*\)")
LABEL_START = re.compile(r"^[^\w«“\"'(]+")
LABEL_NUMBER = re.compile(r"^\d{1,2}\s+(?=[A-ZА-ЯЎҚҒҲ])")  # «2 Vazifalar»: its place in a list
LABEL_NOTE = re.compile(r"\s*\([^)]*\d+\s*%[^)]*\)$")
PROGRESS = re.compile(r"\s*\d+\s*%$")  # «Amaliy topshiriqlar 0%»: the user's progress, not a name
NO_RECORD = re.compile(r"(?i)topilmadi|not found|не найден")
RECORD_TAIL = re.compile(r"\s*#\d+.*$")
CONTACT = re.compile(r"@|\d[\d\s()+-]{6,}")  # an e-mail or a phone number is not a menu item
# "«Saqlash» — Arizalar": the button part of a form flow's title
BUTTON_PREFIX = re.compile(r"^(«[^»]*»\s*—\s*)")
# the site answered with an error page: such a screen teaches nothing and is left out
ERROR_PAGE = re.compile(
    r'(?i)img "40[34]"|heading "[^"]*(?:\b40[34]\b|opps|oops|not found|sahifa topilmadi'
    r"|страница не найдена|access denied|forbidden|доступ запрещ)"
)
# an empty list ("no data"): a real page, but a poor picture; kept only when there is room
EMPTY_DATA = re.compile(
    r"(?i)ma.lumot(?:lar)? (?:topilmadi|mavjud emas|yo.q)|hech narsa topilmadi|no data"
    r"|no records|нет данных|ничего не найдено"
)
# a menu label left untranslated by the site's developers ("TaskClassification")
TECHNICAL_LABEL = re.compile(r"^[A-Za-z][a-z]+(?:[A-Z][a-z0-9]+)+$")
MAX_PAGES = 60  # a printed manual of at most this many A4 pages (two functions a page)
ARTICLES_PER_PAGE = 2
FIXED_PAGES = 14  # cover, small sections, reference table, FAQ and the annex
# the PPTX (at most 100 slides) also holds the cover, the nine sections, the reference
# tables (about one slide a ten functions) and the FAQ
MAX_FUNCTIONS = 80
RESULT_STEP = "Natija rasmda ko'rsatilgan."
# A manual shows only what the role can do. A sentence that says something is missing,
# restricted or impossible («bunday imkoniyat yo'q», «topilmadi», «cheklangan») is left out.
CANNOT = re.compile(
    r"(?i)topilmadi|mavjud emas|mavjud bo.lmas|imkoni(?:yat(?:i)?)? yo.q|\byo.q\b|mumkin emas"
    r"|cheklangan|ruxsat (?:berilmagan|etilmagan)|ishlamay|olmaysiz|olmayapman|olmaydi"
    r"|faol emas|bloklangan|ko.rinmaydi|не найден|недоступ|not available|not found"
)
SENTENCE = re.compile(r"(?<=[.!?])\s+")
OMITTED_REASON = "asosiy funksiyalar ro'yxatiga kirmadi (yo'riqnoma {pages} varoqdan oshmasin)"


def clean_label(label: str) -> str:
    """A menu label without arrows, pictures, list numbers and the user's progress.

    «← 1.1-mashg'ulot (80% kerak)» -> «1.1-mashg'ulot», «2 Vazifalar 0%» -> «Vazifalar».
    """
    text = LABEL_NOTE.sub("", PROGRESS.sub("", label.strip()))
    text = LABEL_START.sub("", text)
    return LABEL_NUMBER.sub("", text).strip() or label.strip()


def page_heading(state: State | None) -> str | None:
    """The page's own <h1> from the aria snapshot, without a record number («Buyurtma #4 Yangi»)."""
    if state is None:
        return None
    match = H1.search(state.aria)
    if match is None:
        return None
    text = RECORD_TAIL.sub("", match.group(1).replace('\\"', '"')).strip()
    return text or None


def only_can(text: str) -> str:
    """The sentences of ``text`` about what the role can do; the "cannot" ones go."""
    kept = [s for s in SENTENCE.split(text.strip()) if s and not CANNOT.search(s)]
    return " ".join(kept)


def function_room(max_pages: int) -> int:
    """How many functions a manual holds: two a PDF page, and the deck in 100 slides."""
    return min((max_pages - FIXED_PAGES) * ARTICLES_PER_PAGE, MAX_FUNCTIONS)


def one_picture(steps: list[StepText]) -> list[StepText]:
    """One function, one picture: the screen most steps point at, with all their markers.

    A printed page holds two functions; a function with a picture per step would not fit.
    The screen with markers (the form being filled) wins over a plain one (the result).
    """
    pictured = [st for st in steps if st.image]
    if len(pictured) <= 1:
        return steps
    weight: dict[str, int] = {}
    for st in pictured:
        assert st.image is not None
        weight[st.image] = weight.get(st.image, 0) + (2 if st.markers else 1)
    best = max(pictured, key=lambda st: (weight[st.image or ""], bool(st.markers)))
    markers = sorted({m for st in pictured if st.image == best.image for m in st.markers})
    out: list[StepText] = []
    for st in steps:
        if st is best:
            out.append(st.model_copy(update={"n": len(out) + 1, "markers": markers}))
        elif st.text != RESULT_STEP:  # "the result is in the picture" needs its picture
            out.append(st.model_copy(update={"n": len(out) + 1, "image": None}))
    return out


def useful_rules(rules: str | None) -> str:
    """Rules worth telling a person: drop trivial ones (min:0, min:1) and long email regexes."""
    keep = []
    for rule in (rules or "").split("|"):
        key, _, value = rule.partition(":")
        if not key or (key == "min" and value in {"0", "1"}):
            continue
        if key == "regex" and "@" in value:
            continue
        keep.append(rule)
    return "|".join(keep)


def same_place(a: str | None, b: str | None) -> bool:
    """Two CSS paths that end alike (one may begin at an id, the other is cut short)."""
    if not a or not b:
        return False
    ends = [path.split(" > ")[-3:] for path in (a, b)]
    length = min(len(end) for end in ends)
    return ends[0][-length:] == ends[1][-length:]


def element_marker(state: State | None, step: Step) -> int | None:
    if state is None or step.target is None:
        return None
    t = step.target
    wanted = [normalize_uz(x) for x in (t.label, t.name) if x]
    if not wanted:
        return None
    named = [
        el
        for el in state.elements
        if normalize_uz(el.name) in wanted and (t.role is None or el.role == t.role or t.label)
    ]
    if named:  # every row has an «O'chirish»: the one the step has really pressed
        return next((el for el in named if same_place(el.css, t.css)), named[0]).marker
    for el in state.elements:
        name = normalize_uz(el.name)
        if any(w and (w in name or name in w) for w in wanted if len(w) >= 3):
            return el.marker
    return None


class ManualBuilder:
    def __init__(
        self,
        bp: Blueprint,
        capture: CaptureRun,
        tasks: TaskRunner,
        capture_dir: Path,
        source_mode: str = "local",
        max_pages: int | None = MAX_PAGES,
    ) -> None:
        self.bp = bp
        self.capture = capture
        self.tasks = tasks
        self.capture_dir = capture_dir
        self.source_mode = source_mode
        self.max_pages = max_pages
        self.role = capture.role
        info = bp.role(self.role)
        self.role_label = info.label if info else self.role
        self.self_signup = bool(info and info.self_signup)
        # a half-loaded screen («Yuklanmoqda…») teaches nothing and is never shown
        self.states = {s.id: s for s in capture.states if not LOADING_TEXT.search(s.aria)}
        self.nav: dict[str, str] = {}
        for n in bp.nav:  # the shortest label of a page: the others are cards and notices
            path, label = n.get("path", ""), n.get("label", "")
            label = clean_label(label)
            if label and (path not in self.nav or len(label) < len(self.nav[path])):
                self.nav[path] = label
        # a link in the menu of only a page or two is a card or a path line, not a menu item
        # (an older blueprint does not say: then every link counts as a menu item)
        self.menu = {
            n["path"]: self.nav[n["path"]]
            for n in bp.nav
            if n.get("path") in self.nav and int(n.get("pages") or MENU_PAGES) >= MENU_PAGES
        }
        # the site's own menu order: the order a person meets the functions in
        self.nav_order: dict[str, int] = {}
        for n in bp.nav:
            self.nav_order.setdefault(n.get("path", ""), len(self.nav_order))
        self.notes: list[str] = []
        self.omitted: list[tuple[str, str]] = []  # (title, reason) of verified flows left out
        self.kept_paths: set[str] | None = None  # pages of the chosen functions, when cut
        self.page_purposes: dict[str, str] = {}  # page -> what its article says it is for
        self.titles: dict[str, str] = {}
        self.record_flows: dict[str, str] = {}  # flow that stands for many records -> its name
        pages_of_title: dict[str, set[str]] = {}
        pages_of_heading: dict[str, set[str]] = {}
        for state in self.states.values():
            if state.patched or state.account == "B":
                continue
            path = path_template(route_of(state.url))
            own_heading = page_heading(state)
            if own_heading:
                pages_of_heading.setdefault(normalize_uz(own_heading), set()).add(path)
            if state.title:
                pages_of_title.setdefault(normalize_uz(state.title), set()).add(path)
            if ":" not in path and path not in self.titles:
                heading = page_heading(state)
                if heading:
                    self.titles[path] = heading
        # a single-page app shows one <title> on every page ("IHMA Inson"): it names no function
        self.site_titles = {t for t, paths in pages_of_title.items() if len(paths) >= 3}
        self.site_titles.add(normalize_uz(bp.project))
        # a greeting with the account's name («test») heads many pages or is a test value
        self.site_titles |= {t for t, paths in pages_of_heading.items() if len(paths) >= 3}
        self.site_titles |= {normalize_uz(v) for v in capture.test_values if len(v) >= 3}
        self.titles = {p: t for p, t in self.titles.items() if not self.generic(t)}
        # «Algoritmlar O'quv platformasi»: the site's name after the page's own one
        ends = sorted({s.title.strip() for s in capture.states if s.title}, key=len, reverse=True)
        for path, label in list(self.nav.items()):
            for end in ends:
                if self.generic(end) and label.endswith(end) and len(label) > len(end) + 3:
                    self.nav[path] = label.removesuffix(end).strip(" -–—|:") or label
                    break
        flow_titles: dict[str, set[str]] = {}  # what is done with one page's records is one page
        for flow in bp.flows:
            base = normalize_uz(BUTTON_PREFIX.sub("", flow.title))
            flow_titles.setdefault(base, set()).add(self.flow_path(flow) or flow.id)
        self.site_titles |= {t for t, paths in flow_titles.items() if len(paths) >= 3}

    # --- helpers ------------------------------------------------------------------

    def _known(self, states: list[State]) -> set[str]:
        names: list[str] = []
        for s in states:
            names += [el.name for el in s.elements]
        names += list(self.nav.values()) + list(self.bp.i18n.values())
        names += [st.label or st.value for e in self.bp.entities for st in e.statuses]
        names += [self.role_label, self.bp.project]
        return known_set(names)

    def _image(self, state: State | None, kind: str = "clean") -> str | None:
        return state.images.get(kind) if state else None  # type: ignore[call-overload]

    def page_title(self, path: str, state: State | None) -> str:
        """A readable page name: the menu label, else the page's <h1>, else the path.

        A page of one record (``/orders/:id``) is named after its list page, because its own
        heading carries the record's data («Choynak», «Buyurtma #4»).
        """
        label = self.nav.get(path)
        if label:
            return label
        if ":" in path:
            parent = path.rsplit("/", 1)[0] or "/"
            parent_label = self.nav.get(parent) or self.titles.get(parent)
            if parent_label:
                return f"{parent_label} — tafsilot"
        heading = page_heading(state)
        if heading and not self.generic(heading):
            return heading
        if state is not None and state.title and not self.generic(state.title):
            return state.title
        for inner in INNER_HEADING.findall(state.aria) if state is not None else []:
            if not self.generic(inner) and not inner.startswith("#"):
                return str(inner)[:80]
        if state is not None and any(el.kind == "input" for el in state.elements):
            names = [el.name for el in state.elements if el.kind == "button" and el.name]
            if names and not self.generic(names[-1]):
                return names[-1][:80]  # a form without a heading: what its button does
        return self.section_name(path) or path

    def section_name(self, path: str) -> str | None:
        """A name from the address: the menu label it lives under, else its own last word."""
        parts = segments(path)
        if not parts:
            return "Bosh sahifa"
        for menu_path, label in self.nav.items():
            head = (segments(menu_path) or [""])[0]
            if len(segments(menu_path)) == 1 and head in {parts[0], parts[0] + "s"}:
                return f"{label} — tafsilot" if len(parts) > 1 or head != parts[0] else label
        words = [w for w in parts if not w.startswith(":") and not any(c.isdigit() for c in w)]
        return words[-1].replace("-", " ").replace("_", " ").capitalize() if words else None

    def generic(self, title: str) -> bool:
        """A title shared by many pages (the site's name), not the name of one function."""
        return normalize_uz(title) in self.site_titles

    @staticmethod
    def flow_path(flow: Flow) -> str:
        """The page a flow works on: its first ``goto`` (a template, without the query)."""
        goto = next((s.path for s in flow.steps if s.action == "goto" and s.path), "")
        return path_template(route_of(goto)) if goto else ""

    def display_title(self, flow: Flow, states: list[State]) -> str:
        """A short name of the function: the menu label of its page, not the site's name.

        A page view is named after its menu item («Arizalar»); a form keeps its button
        («Qidiruv» — Arizalar). A title the flow already has is kept when it names something.
        """
        path = self.flow_path(flow)
        if flow.id in self.record_flows:
            return self.record_flows[flow.id]
        label = self.nav.get(path) if path else None
        match = BUTTON_PREFIX.match(flow.title)
        prefix = match.group(1) if match else ""
        base = flow.title[len(prefix) :]
        if flow.action == "view" and label:
            return label
        if not self.generic(base) or not path:
            return flow.title
        state = next(
            (s for s in states if path_template(route_of(s.url)) == path),
            states[-1] if states else None,
        )
        return prefix + (label or self.page_title(path, state))

    def _state_for_step(self, states: list[State], index: int) -> State | None:
        exact = [s for s in states if s.step_index == index]
        if exact:
            return exact[0]
        before = [s for s in states if s.step_index is not None and s.step_index <= index]
        return before[-1] if before else (states[0] if states else None)

    def step_texts(self, flow: Flow, states: list[State]) -> list[StepText]:
        out: list[StepText] = []
        used_images: set[str] = set()
        for i, step in enumerate(flow.steps):
            state = self._state_for_step(states, i if step.action != "goto" else i + 1)
            marker = element_marker(state, step) if step.action != "goto" else None
            label = None
            if step.action == "goto":
                goto_path = step.path or ""
                label = self.nav.get(goto_path) or (
                    None
                    if "{own:" in goto_path or ":" in goto_path
                    else self.titles.get(path_template(route_of(goto_path)))
                )
                # an address is not for the reader: the page is called by its name
                if flow.id in self.record_flows or (label is None and len(goto_path) > 1):
                    label = self.record_flows.get(flow.id) or (
                        None if "{own:" in goto_path else self.page_title(goto_path, state)
                    )
                    if label and "/" in label:
                        label = None
            text = tpl.step_sentence(step, marker, label)
            if text is None:
                continue
            image = self._image(state)
            if image and (marker or image not in used_images):
                used_images.add(image)
            else:
                image = None
            out.append(
                StepText(
                    n=len(out) + 1,
                    text=text,
                    image=image,
                    markers=[marker] if marker else [],
                    state_id=state.id if state else None,
                )
            )
        final = next((s for s in states if s.step_index == len(flow.steps)), None)
        if final is not None and len(flow.steps) > 1 and self._image(final) not in used_images:
            out.append(
                StepText(
                    n=len(out) + 1,
                    text=RESULT_STEP,
                    image=self._image(final),
                    state_id=final.id,
                )
            )
        if not out and states:
            out.append(
                StepText(
                    n=1,
                    text="Sahifa rasmda ko'rsatilgan.",
                    image=self._image(states[-1]),
                    state_id=states[-1].id,
                )
            )
        return one_picture(out)

    # --- articles -----------------------------------------------------------------

    async def article(self, flow: Flow, result: FlowResult) -> Article:
        states = [self.states[s] for s in result.state_ids if s in self.states]
        steps = self.step_texts(flow, states)
        main = next((s for s in states if s.elements), states[0] if states else None)
        elements = [
            {"marker": el.marker, "role": el.role, "name": el.name}
            for el in (main.elements if main else [])[:40]
        ]
        rules = sorted(
            {
                f"«{s.target.label or s.target.name}»: {useful_rules(s.rules)}"
                for s in flow.steps
                if s.target is not None and useful_rules(s.rules)
            }
        )
        som = self.capture_dir / main.images["som"] if main else None
        title = self.display_title(flow, states)
        answer, review = await self.tasks.describe_flow(
            title=title,
            project=self.bp.project,
            url=route_of(main.url) if main else "",
            steps=[st.text for st in steps],
            elements=elements,
            rules=rules,
            images=[som] if som else [],
            known=self._known(states),
        )
        fallback = f"Bu bo'limda «{title}» vazifasi ko'rsatilgan."
        purpose = (only_can(answer.purpose) if answer else "") or fallback
        if answer and flow.action == "view":
            self.page_purposes.setdefault(self.flow_path(flow), purpose)
        notes = [kept for n in (answer.notes if answer else []) if (kept := only_can(n))]
        return Article(
            flow_id=flow.id,
            title=title,
            purpose=purpose,
            steps=steps,
            notes=notes,
            needs_review=review,
        )

    async def status_rows(self, entity_name: str) -> list[StatusRow]:
        entity = self.bp.entity(entity_name)
        if entity is None or not entity.statuses:
            return []
        seen = {
            s.entity_status: s
            for s in self.states.values()
            if s.entity == entity_name and s.entity_status
        }
        statuses = [
            {"value": st.value, "label": st.label or st.value, "own": self.role in st.reachable_by}
            for st in entity.statuses
        ]
        images = [self.capture_dir / s.images["som"] for s in seen.values()][:3]
        noun = entity_name
        answer, _ = await self.tasks.describe_statuses(
            entity_label=noun,
            statuses=statuses,
            images=images,
            known=self._known(list(seen.values())),
        )
        answer_rows = answer.rows if answer else []
        by_label = {normalize_uz(r.status.strip("«»")): r for r in answer_rows}
        same_order = len(answer_rows) == len(entity.statuses)
        rows: list[StatusRow] = []
        for index, st in enumerate(entity.statuses):
            label = st.label or st.value
            row = by_label.get(normalize_uz(label)) or by_label.get(normalize_uz(st.value))
            if row is None and same_order:
                row = answer_rows[index]
            state = seen.get(st.value)
            rows.append(
                StatusRow(
                    status=label,
                    meaning=row.meaning if row else f"Obyekt «{label}» holatida.",
                    what_you_can_do=row.what_you_can_do if row else "—",
                    patched_image=bool(state and state.patched),
                    image=self._image(state),
                )
            )
        return rows

    # --- the whole manual ---------------------------------------------------------

    def _states_of(self, result: FlowResult) -> list[State]:
        return [self.states[s] for s in result.state_ids if s in self.states]

    def menu_key(self, flow: Flow) -> tuple[int, int, int, str]:
        """Where a person meets the function: sign-up and sign-in first, then the menu order.

        A page that is not a menu item stays next to the item it lives under
        («/documents/order/new» after «/documents/order»); a form follows its page.
        """
        path = self.flow_path(flow)
        index = self.nav_order.get(path)
        if index is None:
            parents = [p for p in self.nav_order if segments(p) and path.startswith(p + "/")]
            if parents:
                index = self.nav_order[max(parents, key=len)]
            else:
                first_word = (segments(path) or [""])[0]
                near = [
                    i
                    for p, i in self.nav_order.items()
                    if (segments(p) or [""])[0] in {first_word, first_word + "s"}
                ]
                index = min(near) if near else len(self.nav_order)
        first = {"register": 0, "verify_email": 1, "login": 2}.get(flow.action or "", 3)
        return (first, index, 0 if flow.action == "view" else 1, path)

    def ordered(self, flows: list[Flow]) -> list[Flow]:
        """Menu order, but a flow never before the flows it needs (create before cancel)."""
        import heapq

        ids = {f.id for f in flows}
        waiting = {f.id: {r for r in f.requires if r in ids and r != f.id} for f in flows}
        by_id = {f.id: f for f in flows}
        heap = [(self.menu_key(f), i, f.id) for i, f in enumerate(flows) if not waiting[f.id]]
        heapq.heapify(heap)
        position = {f.id: i for i, f in enumerate(flows)}
        out: list[Flow] = []
        while heap:
            _, _, fid = heapq.heappop(heap)
            out.append(by_id[fid])
            for other, needs in waiting.items():
                if fid in needs:
                    needs.discard(fid)
                    if not needs and other not in {f.id for f in out}:
                        heapq.heappush(heap, (self.menu_key(by_id[other]), position[other], other))
        done = {f.id for f in out}
        return out + [f for f in flows if f.id not in done]  # a cycle cannot happen; keep all

    def select(self, flows: list[Flow], results: dict[str, FlowResult]) -> list[Flow]:
        """The main functions that fit the printed manual (``max_pages``, two a page).

        Error screens (404, 403) are always left out. When there are more functions than
        room, the menu groups («/documents», «/reports»...) share the room in turn, each
        giving its best first: a page with data before an empty list, a translated menu
        name before a developer's one («TaskClassification»), one page of a name before
        a second page of the same name. Every function left out is reported with its reason.
        """
        usable: list[Flow] = []
        titles: dict[str, str] = {}
        for flow in flows:
            states = self._states_of(results[flow.id])
            titles[flow.id] = self.display_title(flow, states)
            if any(ERROR_PAGE.search(s.aria) for s in states):
                self.omitted.append((titles[flow.id], "sayt xato sahifasini ko'rsatdi (404/403)"))
                continue
            if flow.action == "view" and states and self.no_record(flow, states[-1]):
                self.omitted.append((titles[flow.id], "sahifadagi yozuv topilmadi"))
                continue
            if results[flow.id].state_ids and not states:
                self.omitted.append((titles[flow.id], "sahifa to'liq yuklanmagan"))
                continue
            usable.append(flow)
        usable = self.one_of_each(usable, results)
        if self.max_pages is None:
            return usable
        room = function_room(self.max_pages)
        if len(usable) <= room:
            return usable
        pinned = [f for f in usable if f.stage != "core"]
        pool = sorted((f for f in usable if f.stage == "core"), key=self.menu_key)
        seen_names: set[str] = set()
        score: dict[str, int] = {}
        for flow in pool:
            name = normalize_uz(titles[flow.id])
            points = 0
            if TECHNICAL_LABEL.match(BUTTON_PREFIX.sub("", titles[flow.id])):
                points -= 2
            if any(EMPTY_DATA.search(s.aria) for s in self._states_of(results[flow.id])):
                points -= 1
            if name in seen_names:
                points -= 1
            seen_names.add(name)
            score[flow.id] = points
        groups: dict[str, list[Flow]] = {}
        for flow in sorted(pool, key=lambda f: (-score[f.id], self.menu_key(f))):
            head = (segments(self.flow_path(flow)) or [""])[0]
            groups.setdefault(head, []).append(flow)
        turn = sorted(groups, key=lambda g: min(self.menu_key(f)[1] for f in groups[g]))
        chosen: list[Flow] = []
        left = max(room - len(pinned), 0)
        while len(chosen) < left and any(groups.values()):
            for head in turn:
                if groups[head] and len(chosen) < left:
                    chosen.append(groups[head].pop(0))
        reason = OMITTED_REASON.format(pages=self.max_pages)
        for flow in sorted((f for g in groups.values() for f in g), key=self.menu_key):
            self.omitted.append((titles[flow.id], reason))
        keep = {f.id for f in pinned + chosen}
        self.kept_paths = {self.flow_path(f) for f in flows if f.id in keep}
        for flow in flows:
            if flow.id in keep:
                for state in self._states_of(results[flow.id]):
                    self.kept_paths.add(path_template(route_of(state.url)))
        return [f for f in usable if f.id in keep]

    def no_record(self, flow: Flow, state: State) -> bool:
        """The page of a record that does not exist: it says so and offers nothing.

        An empty list is not such a page: it has its table, fields or a place in the menu.
        """
        path = self.flow_path(flow)
        if path in self.menu or len(segments(path)) < 2 or not NO_RECORD.search(state.aria):
            return False
        if re.search(r"^\s*- (?:table|grid|heading)\b", state.aria, re.M):
            return False
        return not any(el.kind in {"input", "select"} for el in state.elements)

    def one_of_each(self, flows: list[Flow], results: dict[str, FlowResult]) -> list[Flow]:
        """Functions that mean the same are written once; the others go to the report."""
        common = common_elements(list(self.states.values()))
        screens = []
        for flow in flows:
            path = self.flow_path(flow)
            label = self.menu.get(path) if path else None
            screen = screen_of(flow, path, self._states_of(results[flow.id]), label, common)
            # what people do with an object (view, pay, cancel) is never merged with another
            if screen is not None and not flow.entity:
                screens.append(screen)
        dropped: set[str] = set()
        for members in group(screens):
            keeper, rest = members[0], members[1:]
            if not rest:
                continue
            label = self.nav.get(keeper.path, "")
            # all of them records: numbered addresses, or neighbours outside the menu
            records = [
                m
                for m in members
                if m.head
                and m.flow.action == "view"
                and (not m.menu or family_of(m.path) is not None)
            ]
            if len(records) == len(members) and len({m.path for m in members}) > 1:
                # «4-mashg'ulot» stands for all of them: «Mashg'ulot»
                own = RECORD_NUMBER.sub("", label).strip(" .-–—:()").capitalize()
                name: str | None = own if 3 <= len(own) <= CARD_LABEL else None
                name = name or self.section_name("/" + segments(keeper.path)[0] + "/:id")
                if name:
                    self.record_flows[keeper.flow.id] = name
            title = self.display_title(keeper.flow, self._states_of(results[keeper.flow.id]))
            for other in rest:
                dropped.add(other.flow.id)
                self.omitted.append(
                    (f"{other.flow.title} ({other.path})", f"«{title}» bilan bir xil funksiya")
                )
        if dropped:
            self.kept_paths = set()
            for flow in flows:
                if flow.id not in dropped:
                    self.kept_paths.add(self.flow_path(flow))
                    for state in self._states_of(results[flow.id]):
                        self.kept_paths.add(path_template(route_of(state.url)))
        return [f for f in flows if f.id not in dropped]

    async def build(self, models: list[str]) -> Manual:
        results = {r.flow_id: r for r in self.capture.flows if not r.helper}
        flows = [f for f in self.bp.topo_order() if f.id in results]
        verified = [f for f in flows if results[f.id].status == "verified"]
        failed = [f for f in flows if results[f.id].status != "verified"]
        verified = self.ordered(self.select(verified, results))
        sections: list[Section] = []
        status_done: set[str] = set()
        for stage_name, title in SECTIONS[:7]:
            stage = cast(Stage, stage_name)
            articles: list[Article] = []
            for flow in [f for f in verified if f.stage == stage]:
                article = await self.article(flow, results[flow.id])
                if flow.entity and flow.action == "view" and flow.entity not in status_done:
                    article.statuses = await self.status_rows(flow.entity)
                    status_done.add(flow.entity)
                articles.append(article)
            if stage == "manage":
                for entity in self.bp.entities:
                    has_states = any(
                        s.entity == entity.name and s.entity_status for s in self.capture.states
                    )
                    if entity.statuses and entity.name not in status_done and has_states:
                        rows = await self.status_rows(entity.name)
                        articles.append(
                            Article(
                                flow_id=f"{entity.name}.statuses",
                                title=f"«{entity.name}» statuslari",
                                purpose="Obyekt qaysi holatda ekanini bilish.",
                                statuses=rows,
                            )
                        )
                        status_done.add(entity.name)
            intro, empty = await self._intro(stage, title, articles)
            sections.append(
                Section(
                    id=stage,
                    stage=stage,
                    title=title,
                    intro=intro,
                    articles=articles,
                    empty_reason=empty,
                )
            )
        reference, common = await self._reference()
        reference_intro = "Rolingiz ko'radigan sahifalar va ulardagi asosiy elementlar."
        if common:
            reference_intro += (
                " Har sahifada bor menyu va tugmalar: " + ", ".join(f"«{n}»" for n in common) + "."
            )
        sections.append(
            Section(
                id="reference",
                stage="reference",
                title=SECTIONS[7][1],
                intro=reference_intro,
                articles=[],
            )
        )
        faq = await self._faq(failed, results)
        sections.append(
            Section(
                id="faq",
                stage="faq",
                title=SECTIONS[8][1],
                intro="Ko'p uchraydigan xatolar va savollarga javoblar.",
                articles=[],
            )
        )
        if failed:
            sections.append(
                Section(
                    id="unverified",
                    stage="unverified",
                    title="Ilova: Tekshirilmagan vazifalar",
                    intro=tpl.UNVERIFIED_INTRO,
                    articles=[
                        Article(
                            flow_id=f.id,
                            title=self.display_title(f, self._states_of(results[f.id])),
                            purpose=results[f.id].reason or "sabab yozilmagan",
                        )
                        for f in self.ordered(failed)
                    ],
                )
            )
        manual = Manual(
            project=self.bp.project,
            language=self.bp.language,
            role=self.role,
            role_label=self.role_label,
            role_granted_by=(
                "Bu rolni saytda ro'yxatdan o'tib o'zingiz olasiz."
                if self.self_signup
                else "Bu rolni sayt administratori beradi."
            ),
            generated_at=datetime.now(UTC),
            source_mode=self.source_mode,  # type: ignore[arg-type]
            models=models,
            sections=sections,
            reference=reference,
            faq=faq,
        )
        manual.coverage = compute(self.bp, self.capture, manual)
        manual.coverage.items += [
            CoverageItem(
                kind="stopped",
                key=self.display_title(f, self._states_of(results[f.id])),
                covered=True,
                reason=results[f.id].reason or tpl.STOPPED_NOTE,
            )
            for f in verified
            if results[f.id].stopped_at_confirm
        ]
        for flow in self.ordered(failed):
            reason = results[flow.id].reason or "sabab yozilmagan"
            title = self.display_title(flow, self._states_of(results[flow.id]))
            self.omitted.append((title, f"tekshiruvdan o'tmadi: {reason}"))
        manual.coverage.items += [
            CoverageItem(kind="omitted", key=title, covered=False, reason=reason)
            for title, reason in self.omitted
        ]
        return manual

    async def _intro(
        self, stage: str, title: str, articles: list[Article]
    ) -> tuple[str, str | None]:
        if not articles:
            return tpl.EMPTY_SECTION, "bu rol uchun bunday flow topilmadi"
        prefix = tpl.role_intro(self.role_label, self.self_signup) + " " if stage == "start" else ""
        answer, _ = await self.tasks.section_intro(
            title=title, articles=[a.title for a in articles], known=self._known([])
        )
        listed = f"Bu bo'limda: {', '.join(a.title for a in articles[:4])}."
        text = (only_can(answer.intro) if answer else "") or listed
        return prefix + text, None

    async def _reference(self) -> tuple[list[RefEntry], list[str]]:
        """(entries, names on every page). The menu that repeats on each page is listed once."""
        pages: dict[str, State] = {}
        for state in self.states.values():
            if state.patched or state.account == "B":
                continue
            tpl_path = path_template(route_of(state.url))
            if self.kept_paths is not None and tpl_path not in self.kept_paths:
                continue  # the reference lists the pages of the functions in the manual
            if ERROR_PAGE.search(state.aria):
                continue
            pages.setdefault(tpl_path, state)
        counts: dict[str, int] = {}
        for state in pages.values():
            for name in {el.name for el in state.elements if el.name}:
                counts[name] = counts.get(name, 0) + 1
        threshold = max(3, (len(pages) + 1) // 2)
        common = sorted(
            (
                n
                for n, c in counts.items()
                if c >= threshold and len(pages) >= 4 and not CONTACT.search(n)
            ),
            key=lambda n: -counts[n],
        )[:12]
        entries = [
            RefEntry(
                page_title=self.page_title(path, s),
                path=path,
                purpose="—",
                elements=[el.name for el in s.elements if el.name and el.name not in common][:12],
            )
            for path, s in sorted(pages.items())
        ]
        answer, _ = await self.tasks.reference(
            pages=[
                {"path": e.path, "title": e.page_title, "elements": e.elements} for e in entries
            ],
            known=self._known(list(pages.values())),
        )
        purposes = {p.path: p.purpose for p in (answer.pages if answer else [])}
        for entry in entries:
            # the model may skip a page (or the whole answer): the article about it says it
            entry.purpose = only_can(purposes.get(entry.path, "")) or self.page_purposes.get(
                entry.path, "—"
            )
        return sorted(entries, key=lambda e: normalize_uz(e.page_title)), common

    async def _faq(self, failed: list[Flow], results: dict[str, FlowResult]) -> list[QA]:
        forms = []
        for form in self.bp.forms:
            rules = [
                f"«{f.label or f.name}»: {useful_rules(f.rules)}"
                for f in form.fields
                if useful_rules(f.rules)
            ]
            if rules:
                forms.append({"title": form.submit.name or form.id, "rules": rules})
        # failed checks are not asked about: they would only teach what does not work
        answer, _ = await self.tasks.faq(
            forms=forms[:12], problems=[], known=self._known(list(self.states.values())[:30])
        )
        out = []
        for item in answer.items if answer else []:
            text = only_can(item.a)
            if text and not CANNOT.search(item.q):
                out.append(QA(q=item.q, a=text))
        return out

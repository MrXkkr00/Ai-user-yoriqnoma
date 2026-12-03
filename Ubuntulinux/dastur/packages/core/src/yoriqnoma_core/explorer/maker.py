"""The role's work, done for real: make a record, change it, delete it (TZ FR-E13).

Every record the run makes carries a value of its own («Sinov 48213»). That value is how it
is found again, changed and deleted, and only the buttons that stand with that value are
ever pressed. ``made.json`` is written before a form is sent, so a run that stops half-way
still knows what to take back.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from playwright.async_api import Dialog, Page, Response
from playwright.async_api import Error as PlaywrightError

from yoriqnoma_core.explorer import making_js as js
from yoriqnoma_core.explorer.session import AccountContext, path_template
from yoriqnoma_core.explorer.steps import StepFailed
from yoriqnoma_core.safety.making import (
    CANCEL,
    CONFIRM,
    DELETE,
    OWN_RECORD,
    SAVE,
    control_kind,
    says,
)
from yoriqnoma_core.safety.url_guard import route_of, same_origin, site_root
from yoriqnoma_schemas import Flow, FlowResult, Step, Target

if TYPE_CHECKING:
    from yoriqnoma_core.explorer.runner import Runner

MadeState = Literal["sent", "made", "deleted", "none", "left"]
MAX_PLACES = 6
NO_DELETE_LIMIT = 2  # after so many records without a delete button nothing more is made
CHANGED = " B"  # what a change adds to the record's value
ID_KEYS = ("id", "_id", "uuid", "pk", "ID", "Id")
OWN_ENTITY = "__made__"


@dataclass
class Made:
    """One record of the run on the site."""

    flow_id: str
    marker: str
    place: str  # the page it was last seen on (route)
    title: str = ""
    entity: str = "record"
    stage: str = "core"
    ids: list[str] = field(default_factory=list)
    state: MadeState = "sent"
    note: str = ""


@dataclass
class MadeLedger:
    """``made.json`` of a run: no password, no data but the run's own test values."""

    path: Path
    records: list[Made] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> MadeLedger:
        ledger = cls(path)
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            ledger.records = [Made(**item) for item in raw]
        return ledger

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        data = [asdict(r) for r in self.records]
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def pending(self) -> list[Made]:
        return [r for r in self.records if r.state in {"sent", "made", "left"}]

    def report(self) -> dict[str, Any]:
        done = [r for r in self.records if r.state != "none"]
        left = [r for r in done if r.state != "deleted"]
        return {
            "made": len(done),
            "deleted": len(done) - len(left),
            "left": [
                f"«{r.marker}» ({r.title or r.place}): {r.note or 'o‘chirilmadi'}" for r in left
            ],
        }


def ids_with(data: Any, marker: str) -> set[str]:
    """Ids of the JSON objects that hold our value."""
    out: set[str] = set()
    if isinstance(data, list):
        for item in data:
            out |= ids_with(item, marker)
    elif isinstance(data, dict):
        if any(isinstance(v, str) and marker in v for v in data.values()):
            out |= {str(data[k]) for k in ID_KEYS if isinstance(data.get(k), str | int)}
        for value in data.values():
            if isinstance(value, dict | list):
                out |= ids_with(value, marker)
    return out


def top_ids(data: Any) -> set[str]:
    """The id in the answer to our own POST: {id: 5} or {data: {id: 5}}."""
    for node in (data, data.get("data") if isinstance(data, dict) else None):
        if isinstance(node, dict):
            found = {str(node[k]) for k in ID_KEYS if isinstance(node.get(k), str | int)}
            if found:
                return found
    return set()


class Maker:
    def __init__(self, runner: Runner) -> None:
        self.runner = runner
        self.ledger = MadeLedger.load(runner.run_dir / "made.json")
        self.no_delete = 0
        self._answers: list[Response] = []
        for made in self.ledger.records:  # a resumed run: its records are still its own
            self._own(made)

    # --- making -------------------------------------------------------------------

    def refuses(self, flow: Flow) -> str | None:
        """Why this form is only shown and not sent."""
        if self.no_delete >= NO_DELETE_LIMIT:
            return "saytda o'chirish tugmasi topilmadi: ortiqcha yozuv qoldirmaslik uchun"
        return None

    async def before(self, page: Page, flow: Flow, marker: str) -> Made:
        """Right before the form is sent: the record is written down first."""
        if not marker:
            raise StepFailed("yozuvni tanib olish uchun matn kiritilmadi")
        first = next((s.path for s in flow.steps if s.action == "goto" and s.path), "/")
        made = Made(
            flow_id=flow.id,
            marker=marker,
            place=first,
            title=re.sub(r"^«[^»]*»\s*—\s*", "", flow.title),
            entity=flow.entity or "record",
            stage=flow.stage,
        )
        self.ledger.records.append(made)
        self.ledger.save()
        self._answers = []
        page.on("response", self._on_response)
        return made

    def _on_response(self, response: Response) -> None:
        if same_origin(response.url, self.runner.opts.base_url):
            self._answers.append(response)

    async def after(self, page: Page, acc: AccountContext, made: Made) -> None:
        """Is the record there? Learn its ids, so that the firewall lets us change it."""
        try:
            await self._settle(page)
            await self._learn_ids(made)
            seen = await self._find(page, made)
        finally:
            with contextlib.suppress(Exception):
                page.remove_listener("response", self._on_response)
        if seen is None:
            said = ""
            with contextlib.suppress(PlaywrightError):
                said = await page.evaluate(js.COMPLAINT)
            made.note = said or "forma yuborildi, lekin yozuv saytda ko'rinmadi"
            self.ledger.save()
            self.runner.problems.add(
                "make_failed",
                "Yangi yozuv saqlanmaydi yoki ko'rinmaydi",
                made.title or made.place,
                made.note,
            )
            raise StepFailed(made.note)
        made.state = "made"
        self._own(made)
        self.ledger.save()
        if not await self._has_delete(page, made, seen):
            self.no_delete += 1
            made.note = "o'chirish tugmasi topilmadi"
            self.ledger.save()

    async def _learn_ids(self, made: Made) -> None:
        found: set[str] = set()
        for response in list(self._answers):
            if "json" not in response.headers.get("content-type", ""):
                continue
            try:
                data = await asyncio.wait_for(response.json(), 5)
            except Exception:  # noqa: BLE001 - not JSON after all, or gone
                continue
            found |= ids_with(data, made.marker)
            if response.request.method == "POST" and response.ok and not found:
                found |= top_ids(data)
        made.ids = sorted(set(made.ids) | found)
        self._own(made)

    def _own(self, made: Made) -> None:
        if made.ids:
            self.runner.ledger.own_ids.setdefault(OWN_ENTITY, set()).update(made.ids)

    # --- finding ------------------------------------------------------------------

    async def _settle(self, page: Page) -> None:
        await self.runner.capturer.settle(page)

    async def _look(self, page: Page, made: Made) -> dict[str, Any] | None:
        try:
            found: dict[str, Any] | None = await page.evaluate(js.RECORD, made.marker)
        except PlaywrightError:
            return None
        if found is not None:
            made.ids = sorted(set(made.ids) | {str(i) for i in found["ids"]})
            self._own(made)
        return found

    def _places(self, made: Made) -> list[str]:
        """Where the record may be listed: its own list first, then pages near it."""
        out = [made.place]
        parts = [s for s in made.place.split("/") if s]
        for n in range(len(parts) - 1, 0, -1):
            out.append("/" + "/".join(parts[:n]))
        head = parts[1] if len(parts) > 1 and parts[0] in {"#", "#!"} else (parts or [""])[0]
        for page in self.runner.bp.pages:
            if page.kind == "page" and ":" not in page.path and head and head in page.path:
                out.append(page.path)
        seen: list[str] = []
        for path in out:
            if path not in seen and self.runner.engine.allows_path(path):
                seen.append(path)
        return seen[:MAX_PLACES]

    async def _open(self, page: Page, path: str) -> bool:
        self.runner.problems.muted = True  # a guessed address: that it is missing is no fault
        try:
            response = await page.goto(site_root(self.runner.opts.base_url) + path)
            if response is not None and response.status >= 400:
                return False
            await page.reload()  # a list in a single-page app may show an old copy
            await self._settle(page)
        except PlaywrightError:
            return False
        finally:
            self.runner.problems.muted = False
        return True

    async def _find(self, page: Page, made: Made, fresh: bool = False) -> dict[str, Any] | None:
        """The record's row on the page it is listed on (the page stays open there)."""
        if not fresh:
            seen = await self._look(page, made)
            if seen is not None:
                made.place = route_of(page.url)
                return seen
        for path in self._places(made):
            if not await self._open(page, path):
                continue
            seen = await self._look(page, made) or await self._search(page, made)
            if seen is not None:
                made.place = path
                return seen
        return None

    async def _search(self, page: Page, made: Made) -> dict[str, Any] | None:
        """A long list shows other pages first: its own search box finds the record."""
        firewall = (await self.runner.session.account(self._key())).firewall
        firewall.hold = True
        try:
            css = await page.evaluate(js.SEARCH_BOX)
            if not css:
                return None
            await page.locator(css).first.fill(made.marker)
            await page.keyboard.press("Enter")
            await self._settle(page)
            return await self._look(page, made)
        except PlaywrightError:
            return None
        finally:
            firewall.hold = False

    def _key(self) -> str:
        return f"{self.runner.role}:A"

    # --- the record's own buttons ---------------------------------------------------

    @staticmethod
    def _one(controls: list[dict[str, Any]], kind: str) -> dict[str, Any] | None:
        """The only button of that kind; two of them mean two records: refuse."""
        found = [c for c in controls if control_kind(c["name"], c["hint"]) == kind]
        names = {c["css"] for c in found}
        return found[0] if len(names) == 1 else None

    async def _control(
        self, page: Page, made: Made, seen: dict[str, Any], kind: str
    ) -> tuple[dict[str, Any], list[Step]] | None:
        """(button, the steps that lead to it): in the row, in its menu or on its own page."""
        direct = self._one(seen["controls"], kind)
        if direct is not None:
            return direct, []
        menu = self._one(seen["controls"], "menu")
        if menu is not None:
            await page.evaluate(js.MARK)
            await page.locator(menu["css"]).first.click()
            await self._settle(page)
            item = self._one(await page.evaluate(js.NEW_BUTTONS), kind)
            if item is not None:
                return item, [self._click(menu, "⋮")]
            await page.keyboard.press("Escape")
        return await self._on_own_page(page, made, seen, kind)

    async def _on_own_page(
        self, page: Page, made: Made, seen: dict[str, Any], kind: str
    ) -> tuple[dict[str, Any], list[Step]] | None:
        before = page.url
        if not seen.get("heading"):
            link = next((c for c in seen["controls"] if c["has"]), None)
            target = link or {"css": seen["view"], "name": made.marker, "role": "link"}
            firewall = (await self.runner.session.account(self._key())).firewall
            firewall.hold = True
            try:
                await page.evaluate(js.MARK)
                await page.locator(target["css"]).first.click(timeout=4000)
                await self._settle(page)
            except PlaywrightError:
                return None
            finally:
                firewall.hold = False
            if page.url == before and await page.evaluate(js.NEW_FORM, SAVE.pattern) is None:
                return None
            opened = self._click({**target, "name": "", "role": "link"}, made.marker)
            steps = [opened.model_copy(update={"data": OWN_RECORD})]
        else:
            steps = []
        page_seen = await self._look(page, made)
        field_css = await page.evaluate(js.FIELD_WITH, made.marker)
        if page_seen is None and field_css is None:
            return None  # not our record's page
        if page_seen is not None and page_seen["row"]:
            return None  # still a list: its other rows are not ours
        found = self._one(await page.evaluate(js.PAGE_CONTROLS), kind)
        return (found, steps) if found is not None else None

    @staticmethod
    def _click(control: dict[str, Any], fallback: str) -> Step:
        name = control["name"] or fallback
        return Step(
            action="click",
            target=Target(role=control.get("role") or "button", name=name, css=control["css"]),
        )

    async def _has_delete(self, page: Page, made: Made, seen: dict[str, Any]) -> bool:
        try:
            found = await self._control(page, made, seen, "delete")
            with contextlib.suppress(PlaywrightError):
                await page.keyboard.press("Escape")
            return found is not None
        except PlaywrightError:
            return False

    # --- captured flows -------------------------------------------------------------

    def _flow(self, made: Made, action: str, title: str, steps: list[Step]) -> Flow:
        source = self.runner.bp.flow(made.flow_id)
        return Flow(
            id=f"{made.flow_id}.{action}"[:120],
            title=f"«{title}» — {made.title}"[:120],
            stage=source.stage if source else "core",
            role=self.runner.role,
            entity=made.entity,
            action=action,
            requires=[made.flow_id] if source else [],
            source=f"made {action}",
            confidence=1.0,
            steps=steps,
        )

    async def _snap(self, page: Page, acc: AccountContext, flow_id: str, index: int) -> str:
        state = await self.runner.capturer.snapshot(
            page, account=acc.key, network=acc.network, flow_id=flow_id, step_index=index
        )
        acc.network.clear()
        return state.id

    async def edit_all(self) -> None:
        for made in self.ledger.records:
            flow_id = f"{made.flow_id}.update"[:120]
            if made.state != "made" or flow_id in self.runner.results:
                continue
            self.runner._check_cancel()
            try:
                await self._edit(made)
            except (PlaywrightError, StepFailed) as exc:
                self.runner.notes.append(
                    f"«{made.title}»: tahrirlash sinalmadi: {str(exc).splitlines()[0][:150]}"
                )

    async def _session(self) -> AccountContext:
        await self.runner._ensure_login(self.runner.role, "A")
        return await self.runner.session.account(self._key())

    async def _edit(self, made: Made) -> None:
        acc = await self._session()
        page = acc.page
        seen = await self._find(page, made, fresh=True)
        if seen is None:
            return
        found = await self._control(page, made, seen, "edit")
        if found is None:
            return
        control, lead = found
        flow_id = f"{made.flow_id}.update"[:120]
        steps = [Step(action="goto", path=made.place), *lead, self._click(control, "Tahrirlash")]
        states = [await self._snap(page, acc, flow_id, len(steps) - 1)]
        await page.evaluate(js.MARK)
        await page.locator(control["css"]).first.click()
        await self._settle(page)
        css = await page.evaluate(js.FIELD_WITH, made.marker)
        if css is None:
            raise StepFailed("tahrirlash formasida yozuv ko'rinmadi")
        for part in re.findall(r"/(\d+|[0-9a-f-]{20,})(?=/|$)", route_of(page.url)):
            made.ids = sorted({*made.ids, part})  # the page shows our value: its id is ours
        self._own(made)
        await self._learn_open(page, made)
        form = await page.evaluate(js.NEW_FORM, SAVE.pattern)
        save = next(
            (b for b in (form or {}).get("buttons", []) if says(SAVE, b["name"])), None
        ) or next((b for b in await page.evaluate(js.PAGE_CONTROLS) if says(SAVE, b["name"])), None)
        if save is None:
            raise StepFailed("saqlash tugmasi topilmadi")
        fields: list[dict[str, Any]] = (form or {}).get("fields", [])
        raw: dict[str, Any] = next((f for f in fields if f["css"] == css), {})
        label = raw.get("exact") or raw.get("label") or "Nomi"
        value = made.marker + CHANGED
        steps.append(Step(action="fill", target=Target(label=label, css=css), data="fake:text"))
        steps.append(self._click(save, "Saqlash"))
        await page.locator(css).first.fill(value)
        self.runner.datagen.generated.add(value)
        self.runner.datagen.own_values.add(value)
        states.append(await self._snap(page, acc, flow_id, len(steps) - 1))
        await page.locator(save["css"]).first.click()
        await self._settle(page)
        flow = self._flow(made, "update", control["name"] or "Tahrirlash", steps)
        changed = Made(made.flow_id, value, made.place, ids=list(made.ids))
        if await self._find(page, changed) is None:
            said = await page.evaluate(js.COMPLAINT)
            reason = said or "o'zgarish saqlanmadi"
            self.runner.problems.add(
                "edit_failed", "Tahrirlangan yozuv saqlanmaydi", made.title, reason
            )
            self.runner.add_flow(
                flow, FlowResult(flow_id=flow.id, status="failed", reason=reason, role=flow.role)
            )
            return
        states.append(await self._snap(page, acc, flow_id, len(steps)))
        made.place = changed.place
        self.ledger.save()
        self.runner.add_flow(
            flow,
            FlowResult(flow_id=flow.id, status="verified", state_ids=states, role=flow.role),
        )

    async def _learn_open(self, page: Page, made: Made) -> None:
        """An address like «/tasks/edit/5» or «?id=5» of a form that shows our value."""
        for part in re.findall(r"[?&](?:id|pk|uuid)=([\w-]{1,40})", page.url):
            made.ids = sorted({*made.ids, part})
        self._own(made)

    # --- deleting -------------------------------------------------------------------

    async def delete_all(self, capture: bool = True, again: bool = False) -> None:
        """Take back everything the run has made (never stopped by a cancel).

        ``again``: also what an earlier try could not delete («Tozalashni qayta urinish»).
        """
        pending = [r for r in self.ledger.pending() if again or r.state != "left"]
        if not pending:
            return
        try:
            acc = await self._session()
        except Exception as exc:  # noqa: BLE001 - reported, never silent
            for made in pending:
                made.state, made.note = "left", f"kirib bo'lmadi: {str(exc)[:120]}"
            self.ledger.save()
            return
        for made in reversed(pending):
            try:
                await self._delete(acc, made, capture)
            except (PlaywrightError, StepFailed) as exc:
                made.state = "left"
                made.note = f"o'chirishda xato: {str(exc).splitlines()[0][:150]}"
            if made.state == "left":
                self.runner.progress.log("warning", f"o'chirilmadi: {made.marker}: {made.note}")
                self.runner.problems.add(
                    "no_delete",
                    "Yaratilgan yozuvni o'chirib bo'lmadi",
                    made.title or made.place,
                    made.note,
                )
            self.ledger.save()
        done = self.ledger.report()
        self.runner.progress.log(
            "info" if not done["left"] else "warning",
            f"vosita yaratgan yozuvlar: {done['made']} ta, o'chirildi: {done['deleted']} ta",
        )

    async def _delete(self, acc: AccountContext, made: Made, capture: bool) -> None:
        page = acc.page
        seen = await self._find(page, made, fresh=True)
        if seen is None:
            # sent, but never seen on the site: there is nothing to take back
            if made.state == "sent":
                made.state = "none"
            else:
                made.state, made.note = "deleted", ""
            return
        found = await self._control(page, made, seen, "delete")
        if found is None:
            made.state, made.note = "left", "o'chirish tugmasi topilmadi"
            return
        control, lead = found
        flow_id = f"{made.flow_id}.delete"[:120]
        capture = capture and flow_id not in self.runner.results
        press = self._click(control, "O'chirish")
        press.destructive = True
        steps = [Step(action="goto", path=made.place), *lead, press]
        states: list[str] = []
        if capture:
            states.append(await self._snap(page, acc, flow_id, len(steps) - 1))
        asked: list[str] = []

        async def on_dialog(dialog: Dialog) -> None:
            asked.append(dialog.message)
            await dialog.accept()

        page.on("dialog", on_dialog)
        place_before = path_template(route_of(page.url))
        try:
            await page.evaluate(js.MARK)
            await page.locator(control["css"]).first.click()
            await self._settle(page)
            if not asked:
                confirm = await self._confirm(page, made, place_before)
                if confirm is not None:
                    steps.append(self._click(confirm, "Tasdiqlash"))
                    steps[-1].confirm = True
                    if capture:
                        states.append(await self._snap(page, acc, flow_id, len(steps) - 1))
                    asked.append(confirm["name"])
                    await page.locator(confirm["css"]).first.click()
                    await self._settle(page)
        finally:
            page.remove_listener("dialog", on_dialog)
        if await self._find(page, made, fresh=True) is not None:
            made.state, made.note = "left", "o'chirish tugmasi bosildi, lekin yozuv qoldi"
            return
        made.state, made.note = "deleted", ""
        if not asked:
            self.runner.problems.add(
                "no_confirm",
                "O'chirishda tasdiq so'ralmaydi",
                made.title or made.place,
                "yozuv bir bosishda o'chib ketadi",
            )
        if not capture:
            return
        await self._open(page, made.place)
        states.append(await self._snap(page, acc, flow_id, len(steps)))
        flow = self._flow(made, "delete", control["name"] or "O'chirish", steps)
        self.runner.add_flow(
            flow,
            FlowResult(flow_id=flow.id, status="verified", state_ids=states, role=flow.role),
        )

    async def _confirm(self, page: Page, made: Made, before: str) -> dict[str, Any] | None:
        """The button that confirms: new on the page, says «Ha» or «O'chirish», not «Yo'q»."""
        fresh: list[dict[str, Any]] = await page.evaluate(js.NEW_BUTTONS)
        yes = [b for b in fresh if not says(CANCEL, b["name"])]
        for pattern in (DELETE, CONFIRM):
            named = [b for b in yes if says(pattern, b["name"])]
            if len({b["css"] for b in named}) == 1:
                return named[0]
        moved = path_template(route_of(page.url)) != before
        if moved and await self._look(page, made) is not None:
            page_controls: list[dict[str, Any]] = await page.evaluate(js.PAGE_CONTROLS)
            named = [
                b
                for b in page_controls
                if b["role"] == "button" and (says(DELETE, b["name"]) or says(CONFIRM, b["name"]))
            ]
            if len({b["css"] for b in named}) == 1:
                return named[0]
        return None

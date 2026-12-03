"""Explorer runner (TZ FR-E2..E12, SEC-5, SEC-6; ARCHITECTURE §4.3 "Runner tartibi").

1. accounts for the target role (and helper roles that prepare objects);
2. privilege check after every login;
3. flows in topological order: the target role's flows are captured, helper flows only
   prepare objects (a manager ships an order a test customer created and paid);
4. state graph (tabs, expanders, a foreign record's detail page) and patched statuses;
5. capture.json. Progress is saved after every flow, so a stopped run resumes.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import time
from collections.abc import Awaitable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Response

from yoriqnoma_core.explorer import js
from yoriqnoma_core.explorer.accounts import AccountManager, AccountMissing
from yoriqnoma_core.explorer.capture import Capturer, normalize_for_hash
from yoriqnoma_core.explorer.datagen import DataGen, Identity
from yoriqnoma_core.explorer.firewall import Firewall, StatusPatch
from yoriqnoma_core.explorer.mailbox import Mailbox, make_mailbox
from yoriqnoma_core.explorer.maker import OWN_ENTITY, Made, Maker
from yoriqnoma_core.explorer.ocr import OcrEngine
from yoriqnoma_core.explorer.options import (
    Cancelled,
    CancelToken,
    ExploreOptions,
    HumanInput,
    ProgressSink,
)
from yoriqnoma_core.explorer.privilege import PrivilegedAccountError, privilege_check
from yoriqnoma_core.explorer.problems import ProblemLog
from yoriqnoma_core.explorer.pseudonymize import PrivacyLedger, ugc_text_headers
from yoriqnoma_core.explorer.ready import PageNotReady
from yoriqnoma_core.explorer.session import AccountContext, BrowserSession, path_template
from yoriqnoma_core.explorer.steps import (
    StepContext,
    StepExecutor,
    StepFailed,
    StoppedAtConfirm,
    describe_step,
)
from yoriqnoma_core.safety.making import MAKE
from yoriqnoma_core.safety.policy_engine import ClickContext, PolicyEngine, glob_to_regex, is_search
from yoriqnoma_core.safety.url_guard import HostGuard, check_url, route_of, same_origin, site_root
from yoriqnoma_schemas import (
    BlockedRequest,
    Blueprint,
    CaptureRun,
    Flow,
    FlowResult,
    State,
    load_json,
    save_json,
)

STATUS_UZ = {"verified": "bajarildi", "failed": "bajarilmadi", "skipped": "o'tkazib yuborildi"}
INTERACTIVE = {"click", "fill", "select", "check", "upload", "verify_email"}
PAGE_CHANGING = {"goto", "click", "verify_email"}
ACCOUNT_ACTIONS = {"register", "login"}
# steps a passive run may take (TZ SEC-9): reading and following links, nothing typed
PASSIVE_ACTIONS = {"goto", "click", "expect_url", "expect_text", "expect_visible", "wait_for"}


def passive_safe(flow: Flow) -> bool:
    """A guest flow that only reads: no form, no confirmation, no payment."""
    return flow.role == "guest" and all(
        s.action in PASSIVE_ACTIONS and not (s.confirm or s.destructive or s.payment)
        for s in flow.steps
    )


class RunAborted(Exception):
    """The run cannot continue (missing account, privileged account, wrong role)."""


class Runner:
    def __init__(
        self,
        blueprint: Blueprint,
        run_dir: Path,
        opts: ExploreOptions,
        human: HumanInput,
        progress: ProgressSink,
        cancel: CancelToken,
    ) -> None:
        check_url(opts.base_url, allow_private=opts.allow_private)
        role = blueprint.role(opts.role)
        if role is None or role.kind != "role":
            raise RunAborted(
                f"«{opts.role}» rolini tanlab bo'lmaydi (yo'q yoki chiqarib tashlangan)"
            )
        self.bp = blueprint
        self.run_dir = run_dir
        self.opts = opts
        self.human = human
        self.progress = progress
        self.cancel = cancel
        self.role = opts.role
        self.run_id = opts.run_id or run_dir.name
        policy = blueprint.policy.model_copy(
            update={"target_role": opts.role, "environment": opts.environment}
        )
        self.policy = policy
        self.engine = PolicyEngine(
            policy, opts.base_url, passive=opts.passive, trusted_hosts=tuple(opts.trusted_hosts)
        )
        self.passive = opts.passive
        self.datagen = DataGen(
            opts.seed,
            self.run_id,
            opts.pseudonym_key.get_secret_value(),
            scope=opts.pseudonym_scope,
        )
        self.accounts = AccountManager(blueprint, opts, self.datagen)
        self.ledger = PrivacyLedger(
            datagen=self.datagen,
            base_url=opts.base_url,
            entities={e.name: e for e in blueprint.entities},
            self_signup_roles={r.id for r in blueprint.roles if r.self_signup},
            org_domains=list(opts.org_domains),
            editorial_is_ugc=False,
            ugc_headers=ugc_text_headers(blueprint),
        )
        self.problems = ProblemLog(opts.base_url, self.ledger.ignore)
        self.problems.load(run_dir / "problems.json")
        self.extra_flows: list[Flow] = []  # flows the run itself found (change, delete)
        self.mailbox: Mailbox | None = (
            make_mailbox(opts.mailbox_kind, opts.mailbox_target) if opts.mailbox_target else None
        )
        self.capturer = Capturer(
            run_dir=run_dir,
            ledger=self.ledger,
            forbidden_patterns=self._forbidden_patterns(),
            max_height=opts.max_page_height,
            ocr=OcrEngine() if opts.ocr else None,
            text_patterns=self._text_patterns(),
            role_patterns=[
                glob_to_regex(p.path)
                for p in blueprint.pages
                if p.kind == "page" and (p.access == "guest" or self.role in p.roles)
            ],
        )
        collections = {
            e.name + "s" if not e.name.endswith("y") else e.name[:-1] + "ies"
            for e in blueprint.entities
        }
        self.firewall_log: list[BlockedRequest] = []
        guard = HostGuard(allow_private=opts.allow_private)  # shared DNS cache (SEC-10)
        self.session = BrowserSession(
            opts,
            lambda: Firewall(
                self.engine,
                self.ledger,
                collections,
                log=self.firewall_log,
                guard=guard,
                read_only=opts.read_only,
            ),
            self.problems,
        )
        self.capturer.problems = self.problems
        self.results: dict[str, FlowResult] = {}
        self.object_status: dict[str, dict[str, str]] = {}
        self.privilege_checked: set[str] = set()
        self.notes: list[str] = []
        self.started_at = datetime.now(UTC)
        self.target_ids: set[str] = set()
        self.maker = Maker(self) if opts.make_records and not opts.passive else None

    # --- setup --------------------------------------------------------------------

    def _forbidden_patterns(self) -> list[str]:
        """Paths the target role must not see: excluded routes and other roles' pages."""
        patterns = [glob_to_regex(p) for p in self.bp.policy.deny_paths]
        patterns += [glob_to_regex(r.path) for r in self.bp.excluded if r.kind == "page"]
        for page in self.bp.pages:
            if page.kind == "page" and page.access == "roles" and self.role not in page.roles:
                patterns.append(glob_to_regex(page.path))
        return sorted(set(patterns))

    def _text_patterns(self) -> list[str]:
        """Links never named in the text. A page that only the site's JavaScript mentions is
        not one of them: the account sees the link, so it is the role's own business."""
        unclear = {glob_to_regex(r.path) for r in self.bp.excluded if r.source == "js"}
        deny = {glob_to_regex(p) for p in self.bp.policy.deny_paths}
        return [p for p in self._forbidden_patterns() if p not in unclear - deny]

    @property
    def progress_path(self) -> Path:
        return self.run_dir / "capture" / "progress.json"

    def _load_progress(self) -> None:
        if not self.progress_path.exists():
            return
        data = json.loads(self.progress_path.read_text(encoding="utf-8"))
        if data.get("run_id") != self.run_id or data.get("role") != self.role:
            return
        for raw in data.get("flows", []):
            fr = FlowResult.model_validate(raw)
            if fr.status == "verified":
                self.results[fr.flow_id] = fr
        self.capturer.states = [State.model_validate(s) for s in data.get("states", [])]
        kept = {sid for fr in self.results.values() for sid in fr.state_ids}
        self.capturer.states = [s for s in self.capturer.states if s.id in kept]
        for entity, ids in data.get("own_objects", {}).items():
            self.ledger.own_ids[entity] = set(ids)
        self.object_status = data.get("object_status", {})
        for raw in data.get("extra_flows", []):
            self._know_flow(Flow.model_validate(raw))
        self.accounts.registered = {(str(x[0]), str(x[1])) for x in data.get("registered", [])}
        self.ledger.test_values |= set(data.get("test_values", []))
        self.ledger.public_values |= set(data.get("public_values", []))
        self.firewall_log.extend(
            BlockedRequest.model_validate(b) for b in data.get("firewall_log", [])
        )
        self.progress.log("info", f"davom ettirish: {len(self.results)} ta vazifa avval bajarilgan")

    def _save_progress(self) -> None:
        data = {
            "run_id": self.run_id,
            "role": self.role,
            "flows": [r.model_dump(mode="json") for r in self.results.values()],
            "states": [s.model_dump(mode="json") for s in self.capturer.states],
            "own_objects": self._own_objects(),
            "extra_flows": [f.model_dump(mode="json") for f in self.extra_flows],
            "object_status": self.object_status,
            "registered": sorted(list(x) for x in self.accounts.registered),
            "test_values": sorted(self.ledger.test_values | self.datagen.generated),
            "public_values": sorted(self.ledger.public_values),
            "firewall_log": [b.model_dump(mode="json") for b in self.firewall_log],
        }
        self.progress_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.progress_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.progress_path)

    def _own_objects(self) -> dict[str, list[str]]:
        """What the admin clean-up may still have to remove (the maker removes its own)."""
        return {k: sorted(v) for k, v in self.ledger.own_ids.items() if k != OWN_ENTITY}

    def _know_flow(self, flow: Flow) -> None:
        if self.bp.flow(flow.id) is None:
            self.extra_flows.append(flow)
            self.bp = self.bp.model_copy(update={"flows": [*self.bp.flows, flow]})

    def add_flow(self, flow: Flow, result: FlowResult) -> None:
        """A flow found while the role's work was done: it joins the blueprint and the manual."""
        self._know_flow(flow)
        self.target_ids.add(flow.id)
        self.results[flow.id] = result
        self._tell(flow, result)
        self._save_progress()

    def _tell(self, flow: Flow, result: FlowResult) -> None:
        level = "info" if result.status == "verified" else "warning"
        text = f"{flow.title}: {STATUS_UZ[result.status]}"
        self.progress.log(level, text + (f" ({result.reason})" if result.reason else ""))

    @staticmethod
    def _sends(flow: Flow, index: int) -> bool:
        """Does this click send what was typed or chosen before it (and not only search)?"""
        step = flow.steps[index]
        if step.action != "click" or flow.action in {"login", "view", "list"}:
            return False
        name = (step.target.name or step.target.label or "") if step.target else ""
        if step.destructive or step.payment:
            return True
        # a form of check boxes alone («Bildirishnomalar» — «Saqlash») has nothing to type
        typed = any(s.action in {"fill", "select", "check", "upload"} for s in flow.steps[:index])
        return (typed or flow.action == "submit") and not is_search(name)

    def _stays_unsent(self, flow: Flow) -> bool:
        """A real person's account sends nothing; a form found behind a button is sent only
        by the maker, which takes the record back."""
        return self.opts.read_only or flow.source.startswith(f"{MAKE}button")

    def _check_cancel(self) -> None:
        if self.cancel.is_cancelled():
            raise Cancelled("ish bekor qilindi")

    # --- main ---------------------------------------------------------------------

    async def run(self) -> CaptureRun:
        target = self.bp.flows_for_role(self.role)
        if self.passive:
            skipped = [f.id for f in target if not passive_safe(f)]
            target = [f for f in target if passive_safe(f)]
            if skipped:
                self.notes.append(
                    "passiv rejim (domen tasdiqlanmagan): "
                    f"{len(skipped)} ta flow bajarilmadi: {', '.join(skipped[:20])}"
                )
        self.target_ids = {f.id for f in target}
        order = self.bp.requirement_closure(sorted(self.target_ids))
        if self.passive:
            order = [f for f in order if passive_safe(f)]
        self._load_progress()
        if not self.passive:
            try:
                self.accounts.identity(self.role, "A")
            except AccountMissing as exc:
                raise RunAborted(str(exc)) from exc
        self.progress.stage("explore", len(order))
        await self.session.start()
        # logout and account deletion end the session: they run after everything else
        final = [f for f in order if f.action in {"logout", "delete_account"}]
        main = [f for f in order if f not in final]
        try:
            await self._run_all(main)
            self._check_cancel()
            if self.maker is not None:
                await self.maker.edit_all()
            if self.opts.patching and not self.passive:
                await self._patched_statuses()
            self._check_cancel()
            if self.opts.state_graph:
                await self._state_graph()
            if self.maker is not None:
                await self.maker.delete_all()
            await self._run_all(final)
        finally:
            try:
                if self.maker is not None:  # after an error or a cancel too
                    await self.maker.delete_all(capture=False)
                await self._last_look()
            finally:
                await self.session.close()
        return self._write()

    async def clean_up(self) -> None:
        """Only take back what an earlier try of this run left on the site."""
        self._load_progress()
        self.maker = self.maker or Maker(self)
        if not self.maker.ledger.pending():
            return
        await self.session.start()
        try:
            await self.maker.delete_all(capture=False, again=True)
        finally:
            await self.session.close()

    async def _last_look(self) -> None:
        """Faults that are known only at the end; the list goes to problems.json."""
        for result in self.results.values():
            if result.status == "failed" and not result.helper and result.reason:
                flow = self.bp.flow(result.flow_id)
                title = flow.title if flow else result.flow_id
                if "sahifa ochilmadi" in result.reason:
                    continue  # its 404 or 500 is already on the list
                loading = "to'liq yuklanmadi" in result.reason
                kind = "not_loaded" if loading else "failed_task"
                name = "Sahifa to'liq yuklanmaydi" if loading else "Vazifa bajarilmadi"
                self.problems.add(kind, name, title, result.reason)
        for acc in self.session.contexts.values():
            if acc.key.startswith(f"{self.role}:"):
                cookies: list[Any] = []
                with contextlib.suppress(PlaywrightError):
                    cookies = list(await acc.context.cookies())
                await self.problems.finish(cookies)
        self.problems.save(self.run_dir / "problems.json")

    async def _run_all(self, flows: list[Flow]) -> None:
        for flow in flows:
            self._check_cancel()
            if flow.id in self.results:
                self.progress.advance()
                continue
            result = await self._run_flow(flow, capture=flow.id in self.target_ids)
            self.results[flow.id] = result
            self._tell(flow, result)
            self.progress.advance()
            self._save_progress()

    def _write(self) -> CaptureRun:
        flows = [self.results[f.id] for f in self.bp.topo_order() if f.id in self.results]
        role_info = self.bp.role(self.role)
        capture = CaptureRun(
            run_id=self.run_id,
            blueprint_hash=self.bp.content_hash(),
            role=self.role,
            role_label=role_info.label if role_info else self.role,
            project=self.bp.project,
            base_url=self.opts.base_url,  # type: ignore[arg-type]
            environment=self.opts.environment,
            started_at=self.started_at,
            finished_at=datetime.now(UTC),
            flows=flows,
            states=self.capturer.states,
            firewall_log=self.firewall_log,
            own_objects=self._own_objects(),
            test_values=sorted(self.ledger.test_values | self.datagen.generated),
            public_values=sorted(self.ledger.public_values),
            privilege_ok=True if f"{self.role}:A" in self.privilege_checked else None,
            notes=self.notes,
            pseudonym_scope=self.datagen.scope,
        )
        save_json(self.run_dir / "capture" / "capture.json", capture)
        if self.extra_flows:  # the writer reads their steps from the blueprint
            save_json(self.run_dir / "blueprint.json", self.bp)
        self._save_progress()
        return capture

    # --- accounts -----------------------------------------------------------------

    async def _ensure_login(self, role: str, alias: str) -> None:
        key = (role, alias)
        if key in self.accounts.logged_in:
            return
        if self.accounts.needs_register(role, alias):
            register = self.bp.flow(f"{role}.register")
            if register is None:
                raise StepFailed(f"«{role}» uchun ro'yxatdan o'tish formasi topilmadi")
            result = await self._run_flow(register, capture=False, alias=alias, nested=True)
            if result.status != "verified":
                raise StepFailed(f"{alias} akkauntni ro'yxatdan o'tkazib bo'lmadi: {result.reason}")
        login = self.bp.flow(f"{role}.login")
        if login is None:
            raise StepFailed(f"«{role}» uchun kirish formasi topilmadi")
        result = await self._run_flow(login, capture=False, alias=alias, nested=True)
        if result.status != "verified":
            raise StepFailed(f"{alias} akkaunt bilan kirib bo'lmadi: {result.reason}")

    async def _after_login(self, role: str, alias: str, acc: AccountContext) -> None:
        self.accounts.logged_in.add((role, alias))
        key = f"{role}:{alias}"
        if key in self.privilege_checked:
            return
        self.problems.muted = True
        try:
            await privilege_check(acc.context, acc.firewall, self.bp, role, self.opts.base_url)
        except PrivilegedAccountError as exc:
            raise RunAborted(f"Imtiyoz tekshiruvi: {exc}. Ish to'xtatildi (SEC-6).") from exc
        finally:
            self.problems.muted = False
        self.privilege_checked.add(key)

    # --- objects ------------------------------------------------------------------

    def _pick_object(self, entity: str, needs: list[str]) -> str | None:
        statuses = self.object_status.get(entity, {})
        ids = sorted(self.ledger.own_ids.get(entity, set()), key=lambda x: (len(x), x))
        if needs:
            ids = [i for i in ids if statuses.get(i) in needs]
        return ids[-1] if ids else None

    async def _prepare(self, flow: Flow, depth: int) -> str | None:
        assert flow.entity is not None
        chain = [
            f
            for f in self.bp.requirement_closure([flow.id])
            if f.entity == flow.entity and f.id != flow.id
        ]
        self.progress.log(
            "info", f"{flow.id}: obyekt tayyorlanmoqda ({', '.join(f.id for f in chain)})"
        )
        for step_flow in chain:
            result = await self._run_flow(step_flow, capture=False, nested=True, depth=depth + 1)
            if result.status != "verified":
                return None
        return self._pick_object(flow.entity, flow.needs_status)

    # --- one flow -----------------------------------------------------------------

    async def _run_flow(
        self,
        flow: Flow,
        *,
        capture: bool,
        alias: str | None = None,
        nested: bool = False,
        depth: int = 0,
    ) -> FlowResult:
        started = time.monotonic()
        helper = not capture
        role = flow.role
        alias = alias or flow.account

        def result(
            status: str,
            reason: str | None = None,
            states: list[str] | None = None,
            stopped: bool = False,
        ) -> FlowResult:
            return FlowResult(
                flow_id=flow.id,
                status=status,  # type: ignore[arg-type]
                reason=reason,
                state_ids=states or [],
                duration_s=round(time.monotonic() - started, 2),
                role=role,
                helper=helper,
                stopped_at_confirm=stopped,
            )

        if not nested:
            failed = [
                r
                for r in flow.requires
                if r in self.results and self.results[r].status != "verified"
            ]
            if failed:
                return result("skipped", "oldingi vazifa bajarilmadi: " + ", ".join(failed))
        if depth > 6:
            return result("failed", "obyekt tayyorlash zanjiri juda chuqur")

        key = "guest" if role == "guest" else f"{role}:{alias}"
        identity: Identity | None = None
        peer: Identity | None = None
        try:
            if role != "guest":
                identity = self.accounts.identity(role, alias)
                if flow.action not in ACCOUNT_ACTIONS:
                    await self._ensure_login(role, alias)
                elif flow.action == "login" and self.accounts.needs_register(role, alias):
                    register = self.bp.flow(f"{role}.register")
                    if register is not None and register.id not in self.results:
                        await self._run_flow(register, capture=False, alias=alias, nested=True)
                if any((s.data or "").startswith("peer:") for s in flow.steps):
                    other = "B" if alias == "A" else "A"
                    peer = self.accounts.identity(role, other)
                    await self._ensure_login(role, other)
        except AccountMissing as exc:
            return result("skipped", str(exc))
        except StepFailed as exc:
            return result("failed", str(exc))

        objects: dict[str, str] = {}
        uses_own = any("{own:" in (s.path or "") for s in flow.steps)
        if flow.entity and (flow.needs_status or uses_own) and flow.action != "create":
            obj = self._pick_object(flow.entity, flow.needs_status)
            if obj is None:
                obj = await self._prepare(flow, depth)
            if obj is None:
                return result("failed", f"«{flow.entity}» obyektini tayyorlab bo'lmadi")
            objects[flow.entity] = obj
        if uses_own:
            for entity in {
                m for s in flow.steps for m in re.findall(r"\{own:([a-z_]+)_id\}", s.path or "")
            }:
                if entity not in objects:
                    picked = self._pick_object(entity, [])
                    if picked is not None:
                        objects[entity] = picked

        acc = await self.session.account(key)
        page = acc.page
        start_responses = len(acc.responses)
        created: list[Awaitable[Any]] = []

        def on_response(response: Response) -> None:
            req = response.request
            if (
                flow.creates
                and req.method == "POST"
                and response.ok
                and same_origin(response.url, self.opts.base_url)
                and "json" in response.headers.get("content-type", "")
            ):
                created.append(response.json())

        def api_errors() -> list[str]:
            return [
                f"{m} {urlsplit(u).path} -> {s}"
                for m, u, s, _ in acc.responses[start_responses:]
                if m not in {"GET", "HEAD"} and s >= 400
            ]

        page.on("response", on_response)
        ctx = StepContext(
            identity=identity,
            peer=peer,
            current_objects=objects,
            datagen=self.datagen,
            mailbox=self.mailbox,
            human=self.human,
            environment=self.opts.environment,
            base_url=self.opts.base_url,
            timeout_ms=self.opts.step_timeout_ms,
        )
        executor = StepExecutor(page, ctx, api_errors)
        states: list[str] = []
        prev_action = "goto"
        acc.network.clear()

        async def snap(index: int) -> None:
            if not capture:
                return
            status = self.object_status.get(flow.entity or "", {}).get(
                objects.get(flow.entity or "", ""), None
            )
            if index == len(flow.steps) and flow.sets_status:
                status = flow.sets_status  # the final state shows the new status
            state = await self.capturer.snapshot(
                page,
                account=key,
                network=acc.network,
                flow_id=flow.id,
                step_index=index,
                entity=flow.entity,
                entity_status=status,
                strict=flow.action not in {"login", "register", "verify_email"},
                reload=flow.action == "view" and prev_action in {"goto", "expect_url"},
            )
            acc.network.clear()
            states.append(state.id)

        current = 0
        makes = self.maker is not None and capture and flow.source.startswith(MAKE)
        made: Made | None = None
        try:
            for i, step in enumerate(flow.steps):
                current = i
                self._check_cancel()
                if step.action in INTERACTIVE and (
                    prev_action in PAGE_CHANGING or step.action == "click"
                ):
                    await snap(i)
                if step.action == "click" and step.target is not None and step.destructive:
                    allowed, why = self.engine.allows_click(
                        step.target.name or "", ClickContext(own_object=True, flow_step=True)
                    )
                    if not allowed:
                        raise StepFailed(f"siyosat ruxsat bermadi: {why}")
                if makes and i == len(flow.steps) - 1:
                    assert self.maker is not None
                    refused = self.maker.refuses(flow)
                    if refused is not None:
                        raise StoppedAtConfirm(refused)
                    made = await self.maker.before(page, flow, ctx.marker)
                elif self._stays_unsent(flow) and self._sends(flow, i):
                    target = step.target.describe() if step.target else "-"
                    raise StoppedAtConfirm(f"{target}: akkaunt egasiniki, forma yuborilmadi")
                await executor.run(step)
                prev_action = step.action
                if self.opts.step_delay_ms:
                    await asyncio.sleep(self.opts.step_delay_ms / 1000)
            await snap(len(flow.steps))
            if made is not None and self.maker is not None:
                await self.maker.after(page, acc, made)
        except StoppedAtConfirm as exc:
            try:
                await snap(len(flow.steps) - 1)
            except PageNotReady as not_ready:
                self.notes.append(f"{flow.id}: tasdiqlash oynasi rasmi olinmadi: {not_ready}")
            page.remove_listener("response", on_response)
            return result(
                "verified",
                f"oxirgi tugma bosilmadi: {exc}",
                states,
                stopped=True,
            )
        except PageNotReady as exc:
            page.remove_listener("response", on_response)
            return result("failed", str(exc), states)
        except StepFailed as exc:
            page.remove_listener("response", on_response)
            try:
                await snap(current)
            except PlaywrightError:
                pass
            failed_step = describe_step(flow.steps[current]) if flow.steps else "-"
            return result("failed", f"{current + 1}-qadam ({failed_step}): {exc}", states)
        except PlaywrightError as exc:
            page.remove_listener("response", on_response)
            return result("failed", f"brauzer xatosi: {str(exc).splitlines()[0][:200]}", states)
        page.remove_listener("response", on_response)

        if flow.creates:
            new_id = None
            for pending in created:
                try:
                    body = await pending
                except Exception:  # noqa: BLE001 - not JSON after all
                    continue
                if isinstance(body, dict) and body.get("id") is not None:
                    new_id = str(body["id"])
            if new_id is None:
                match = re.search(r"/(\d+)(?:[/?#]|$)", page.url)
                new_id = match.group(1) if match else None
            if new_id is None:
                return result("failed", "yaratilgan obyekt id'sini aniqlab bo'lmadi", states)
            self.ledger.own_ids.setdefault(flow.creates, set()).add(new_id)
            self.object_status.setdefault(flow.creates, {})[new_id] = flow.sets_status or "new"
        elif flow.entity and flow.sets_status and flow.entity in objects:
            self.object_status.setdefault(flow.entity, {})[objects[flow.entity]] = flow.sets_status

        if flow.action == "register" and role != "guest":
            self.accounts.registered.add((role, alias))
        elif flow.action == "login" and role != "guest":
            await self._after_login(role, alias, acc)
        elif flow.action == "logout":
            self.accounts.logged_in.discard((role, alias))
        elif flow.action == "delete_account":
            self.accounts.logged_in.discard((role, alias))
            self.accounts.registered.discard((role, alias))
            await self.session.reset(key)
        return result("verified", None, states)

    # --- patched statuses (FR-E8) ---------------------------------------------------

    async def _patched_statuses(self) -> None:
        key = f"{self.role}:A"
        for entity in self.bp.entities:
            if not entity.status_field or not entity.statuses:
                continue
            view = next(
                (
                    f
                    for f in self.bp.flows
                    if f.role == self.role
                    and f.entity == entity.name
                    and f.action == "view"
                    and self.results.get(f.id, FlowResult(flow_id=f.id, status="failed")).status
                    == "verified"
                ),
                None,
            )
            if view is None or not view.steps or view.steps[0].action != "goto":
                continue
            obj = self._pick_object(entity.name, [])
            if obj is None:
                continue
            unreachable = [s.value for s in entity.statuses if self.role not in s.reachable_by]
            if not unreachable:
                continue
            try:
                await self._ensure_login(self.role, "A")
            except (StepFailed, RunAborted) as exc:
                self.notes.append(f"yamalgan statuslar olinmadi: {exc}")
                return
            acc = await self.session.account(key)
            path = (view.steps[0].path or "").replace(f"{{own:{entity.name}_id}}", obj)
            for value in unreachable:
                self._check_cancel()
                patch = StatusPatch(entity.name, obj, entity.status_field, value)
                acc.firewall.patches.append(patch)
                try:
                    await acc.page.goto(site_root(self.opts.base_url) + path)
                    acc.network.clear()
                    await self.capturer.snapshot(
                        acc.page,
                        account=key,
                        network=acc.network,
                        entity=entity.name,
                        entity_status=value,
                        patched=True,
                        trigger=f"status={value}",
                        strict=True,
                    )
                except PlaywrightError as exc:
                    self.notes.append(f"yamalgan status {value} olinmadi: {exc}")
                finally:
                    acc.firewall.patches.remove(patch)

    # --- state graph (FR-E7) --------------------------------------------------------

    async def _state_graph(self) -> None:
        account = "guest" if self.passive else "A"
        key = "guest" if self.passive else f"{self.role}:A"
        limit = self.opts.max_states or self.policy.max_states
        seen = {s.hash for s in self.capturer.states}
        urls: list[tuple[str, str]] = []
        for state in self.capturer.states:
            if state.account != account or state.patched or state.flow_id is None:
                continue
            tpl = path_template(route_of(state.url))
            if tpl not in [t for t, _ in urls]:
                urls.append((tpl, state.url))
        if not self.passive:
            try:
                await self._ensure_login(self.role, "A")
            except (StepFailed, RunAborted):
                return
        acc = await self.session.account(key)
        page = acc.page
        own = {i for ids in self.ledger.own_ids.values() for i in ids}
        row_visits = 0
        for _tpl, url in urls[:15]:
            if len(self.capturer.states) >= limit:
                break
            self._check_cancel()
            if not self.engine.allows_path(route_of(url)):
                continue
            parent = next((s.id for s in self.capturer.states if s.url == url), None)
            try:
                await page.goto(url)
                await self.capturer.settle(page)
                candidates: list[dict[str, Any]] = await page.evaluate(js.SAFE_CANDIDATES)
            except PlaywrightError:
                continue
            for index, cand in enumerate(candidates[:8]):
                name = str(cand.get("name") or "")
                if not name:
                    continue
                ok, _ = self.engine.allows_click(name, ClickContext())
                if not ok:
                    continue
                try:
                    await page.mouse.click(
                        float(cand["x"]) + float(cand["w"]) / 2 - await page.evaluate("scrollX"),
                        float(cand["y"]) + float(cand["h"]) / 2 - await page.evaluate("scrollY"),
                    )
                    await self.capturer.settle(page)
                    aria = await page.locator("body").aria_snapshot(timeout=4000)
                except PlaywrightError:
                    continue
                digest_probe = normalize_for_hash(aria)
                if digest_probe and not any(
                    s.aria and normalize_for_hash(s.aria) == digest_probe
                    for s in self.capturer.states
                ):
                    acc.network.clear()
                    state = await self.capturer.snapshot(
                        page,
                        account=key,
                        network=acc.network,
                        parent_id=parent,
                        trigger=name,
                        strict=True,
                    )
                    if state.hash in seen:
                        self.capturer.states.pop()
                    else:
                        seen.add(state.hash)
                try:
                    await page.keyboard.press("Escape")
                    if page.url != url:
                        await page.goto(url)
                    else:
                        await page.goto(url)
                    await self.capturer.settle(page)
                except PlaywrightError:
                    break
                if index >= 5 or len(self.capturer.states) >= limit:
                    break
            # a list page of the role: open one record that is not ours (data is replaced)
            role_page = any(
                p.kind == "page"
                and p.access == "roles"
                and self.role in p.roles
                and re.fullmatch(glob_to_regex(p.path), route_of(url))
                for p in self.bp.pages
            )
            if role_page and row_visits < 3 and ":id" not in path_template(route_of(url)):
                opened = 0
                try:
                    links: list[dict[str, str]] = await page.evaluate(js.ROW_LINKS)
                except PlaywrightError:
                    links = []
                # Records of other people first: a row that shows a value our own test
                # accounts made (their names, emails) is the tool's leftover, not a real one.
                made = {v for v in self.datagen.own_values if len(v) >= 5}
                links.sort(key=lambda lk: any(v in lk.get("row", "") for v in made))
                for link in links:
                    ids = re.findall(r"/(\d+)(?:/|$)", link["href"])
                    if not ids or ids[-1] in own or not self.engine.allows_path(link["href"]):
                        continue
                    if any(re.fullmatch(p, link["href"]) for p in self.capturer.forbidden_patterns):
                        continue
                    entity = self.ledger.entity_for_path(urlsplit(link["href"]).path)
                    try:
                        acc.responses.clear()
                        await page.goto(site_root(self.opts.base_url) + link["href"])
                        await self.capturer.settle(page)  # SPA data arrives after "load"
                        from_json = any(
                            "json" in ctype
                            for method, _u, _s, ctype in acc.responses
                            if method == "GET"
                        )
                        if self.ledger.is_ugc(entity) and not from_json:
                            # Server-rendered text someone else wrote cannot be told apart
                            # from the page's own text: default-deny, the page is not kept.
                            note = (
                                f"{path_template(urlsplit(link['href']).path)}: boshqa "
                                "foydalanuvchi yozgan matn server sahifasida ajratilmaydi — "
                                "bu yozuv sahifasi olinmadi (FR-E10)"
                            )
                            if note not in self.notes:
                                self.notes.append(note)
                            continue
                        acc.network.clear()
                        state = await self.capturer.snapshot(
                            page,
                            account=key,
                            network=acc.network,
                            parent_id=parent,
                            trigger=link["name"] or link["href"],
                            strict=True,
                        )
                        row_visits += 1
                        opened += 1
                        seen.add(state.hash)
                    except PlaywrightError:
                        pass
                    if opened >= 2:
                        break


async def run_explorer(
    blueprint: Blueprint,
    run_dir: Path,
    opts: ExploreOptions,
    human: HumanInput,
    progress: ProgressSink,
    cancel: CancelToken,
) -> CaptureRun:
    runner = Runner(blueprint, run_dir, opts, human, progress, cancel)
    return await runner.run()


def load_capture(run_dir: Path) -> CaptureRun:
    return load_json(run_dir / "capture" / "capture.json", CaptureRun)

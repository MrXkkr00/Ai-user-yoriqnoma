"""Runs: start, execute (explore -> write -> render), cancel, human input (FR-L4, FR-L7).

Modes with an admin login (2: code + admin, 3: admin only): before exploring, test users
of the needed roles are made through the admin panel; mode 1 then learns the pages and
tasks from the site itself (core discovery). Right after exploring — also when it fails
or is cancelled — the test users and what they created are removed (``provision.json``
keeps the list, «Tozalashni qayta urinish» repeats it).

The core pipeline runs in an asyncio loop inside a Huey worker thread (never in a view).
Django ORM calls from that loop go through ``_db``: a dedicated thread, because Django
forbids synchronous ORM calls from an async context.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import secrets
import shutil
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, TypeVar

from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone
from pydantic import SecretBytes, SecretStr

from projects.models import BlueprintVersion, Project
from projects.services import accounts_for, effective_blueprint
from runs.models import InputRequest, Run, RunEvent
from settings_app.models import AppSettings
from yoriqnoma_core.explorer.options import CancelToken, HumanInput, NeverCancel, ProgressSink
from yoriqnoma_core.pipeline import (
    AccountCredentials,
    Cancelled,
    ExploreOptions,
    RunAborted,
    make_bundle,
    run_explore,
    run_render,
    run_write,
)
from yoriqnoma_core.safety.url_guard import UrlBlocked
from yoriqnoma_core.writer.providers import OllamaProvider
from yoriqnoma_core.writer.providers.base import ProviderError
from yoriqnoma_core.writer.providers.ollama import DEFAULT_MODEL
from yoriqnoma_local import net
from yoriqnoma_local.keys import decrypt, encrypt, pseudonym_key
from yoriqnoma_schemas import Blueprint, CaptureRun, load_json, save_json

T = TypeVar("T")
FORMATS = ("html", "pdf", "docx", "pptx", "tour", "gif")
DEFAULT_FORMATS = ("html", "pdf", "docx", "pptx")
# Sites without code (modes 1, 2): every link of the site is followed (two samples of each
# page template), and the agent then picks the tasks worth a manual.
DISCOVERY_MAX_PAGES = 150
DISCOVERY_AGENT_STEPS = 30
DISCOVERY_VERSION = 2  # 2: also the forms that make something (TZ FR-E13)


class DeleteBlocked(RuntimeError):
    """Deleting is refused; the reason is shown to the user."""


ACTIVE_STATUSES = {"queued", "running", "waiting_input"}


def remove_run_folder(path: Path) -> None:
    """Delete a folder of ``var/runs`` (never anything outside it, never the root itself)."""
    root = Path(settings.MEDIA_ROOT).resolve()
    target = path.resolve()
    if target == root or root not in target.parents:
        raise DeleteBlocked(f"Papka ish papkalari ichida emas, o'chirilmadi: {target}")
    if target.exists():
        shutil.rmtree(target)


def block_reason(run: Run) -> str:
    """Why this run must not be deleted now ('' when it may be)."""
    if run.status in ACTIVE_STATUSES:
        return "Ish hali ishlayapti: avval uni bekor qiling."
    if run.messages.filter(state__in=["queued", "running"]).exists():
        return "Chatdagi so'rov hali bajarilmoqda: tugashini kuting."
    from yoriqnoma_core.provision.base import Ledger

    ledger = Path(run.run_dir) / "provision.json"
    if ledger.is_file() and Ledger(ledger).pending():
        return (
            "Saytda vosita yaratgan test foydalanuvchilar hali o'chirilmagan: avval "
            "«Tozalashni qayta urinish» tugmasini bosing."
        )
    return ""


def delete_run(run: Run) -> None:
    """Remove the run, its folder (HTML, PDF, DOCX, capture) and its log."""
    reason = block_reason(run)
    if reason:
        raise DeleteBlocked(reason)
    folder = Path(run.run_dir)
    run.delete()
    remove_run_folder(folder)


class RunError(ValueError):
    pass


def new_run_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)


def start_run(
    project: Project,
    output: str,
    role: str = "",
    formats: list[str] | None = None,
    enqueue: bool = True,
    previous: Run | None = None,
) -> Run:
    """Create a run (one per role) and queue it. ``blueprint`` output finishes at once."""
    version = project.current_blueprint()
    if version is None:
        raise RunError("Avval «Tekshirish» tugmasini bosing")
    bp, _ = effective_blueprint(version)
    if output == "blueprint" and project.discovers_site:
        raise RunError(
            "Kodsiz rejimda sahifa va vazifalar faqat ish davomida saytdan o'rganiladi. "
            "«To'liq yo'riqnoma» yoki «Bundle» ni tanlang; blueprint.json ish natijalarida bo'ladi."
        )
    if output != "blueprint":
        info = bp.role(role)
        if info is None or info.kind != "role":
            raise RunError(f"«{role}» rolini tanlab bo'lmaydi")
        offline = net.problem(project.base_url)
        if offline:
            raise RunError(offline)
    run_id = new_run_id()
    run_dir = Path(settings.MEDIA_ROOT) / project.slug / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    run = Run.objects.create(
        project=project,
        blueprint=version,
        role=role if output != "blueprint" else "",
        output=output,
        model=DEFAULT_MODEL,
        formats=[f for f in (formats or list(DEFAULT_FORMATS)) if f in FORMATS] or ["html"],
        run_dir=str(run_dir),
        previous=previous,
    )
    if output == "blueprint":
        save_json(run_dir / "blueprint.json", bp)
        if version.report_path and Path(version.report_path).is_file():
            shutil.copy(version.report_path, run_dir / "scan_report.md")
        run.status = "done"
        run.started_at = run.finished_at = timezone.now()
        run.save()
        log(
            run,
            "info",
            "blueprint.json tayyor. Uni server sahifasidagi «Yangi ish» formasida yuklang.",
        )
        return run
    if enqueue:
        from runs.tasks import execute_run_task

        execute_run_task(run.pk)
    return run


def log(run: Run, level: str, message: str, stage: str = "") -> None:
    text = message[:2000]
    event = RunEvent.objects.create(run=run, level=level, stage=stage or run.stage, message=text)
    # the same line goes to logs/run.jsonl in the run folder (NFR-6; no secrets are logged)
    try:
        path = Path(run.run_dir) / "logs" / "run.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        line = {"at": event.at.isoformat(timespec="seconds"), "level": level}
        line.update({"stage": event.stage, "message": text})
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError:  # the DB copy is the source of truth; a full disk must not stop a run
        pass


def cancel_run(run: Run) -> None:
    if run.finished:
        return
    run.cancel_requested = True
    if run.status == "queued":
        run.status = "cancelled"
        run.finished_at = timezone.now()
    run.save(update_fields=["cancel_requested", "status", "finished_at"])


def answer_input(request: InputRequest, value: str) -> None:
    request.value_enc = encrypt(value)
    request.answered_at = timezone.now()
    request.save(update_fields=["value_enc", "answered_at"])


# --- bridges between the core pipeline and the database ---------------------------------


class _DbThread:
    """Runs ORM calls on one worker thread (allowed), not on the event loop thread."""

    def __init__(self) -> None:
        self.pool = concurrent.futures.ThreadPoolExecutor(1, thread_name_prefix="run-db")

    def __call__(self, fn: Callable[[], T]) -> T:
        def wrapped() -> T:
            close_old_connections()
            return fn()

        return self.pool.submit(wrapped).result()

    def close(self) -> None:
        def close_here() -> None:
            from django.db import connection  # this thread's own connection

            connection.close()

        self.pool.submit(close_here).result()
        self.pool.shutdown()


class DbProgressSink:
    def __init__(self, run_id: int, db: _DbThread) -> None:
        self.run_id = run_id
        self.db = db
        self._last_flush = 0.0
        self._pending = 0

    def stage(self, name: str, total: int) -> None:
        stage = name if name in dict(Run.STAGES) else ""

        def go() -> None:
            Run.objects.filter(pk=self.run_id).update(
                stage=stage, progress_done=0, progress_total=total
            )

        self.db(go)

    def advance(self, n: int = 1) -> None:
        self._pending += n
        if time.monotonic() - self._last_flush < 1.0:
            return
        self._flush()

    def _flush(self) -> None:
        pending, self._pending = self._pending, 0
        self._last_flush = time.monotonic()
        if pending:
            from django.db.models import F

            self.db(
                lambda: Run.objects.filter(pk=self.run_id).update(
                    progress_done=F("progress_done") + pending
                )
            )

    def log(self, level: str, message: str) -> None:
        self._flush()

        def go() -> None:
            run = Run.objects.get(pk=self.run_id)
            log(run, level, message)

        self.db(go)

    def event(self, kind: str, payload: dict[str, object]) -> None:
        return None


class DbCancelToken:
    def __init__(self, run_id: int, db: _DbThread) -> None:
        self.run_id = run_id
        self.db = db
        self._checked = 0.0
        self._value = False

    def is_cancelled(self) -> bool:
        if self._value or time.monotonic() - self._checked < 1.0:
            return self._value
        self._checked = time.monotonic()
        self._value = self.db(
            lambda: bool(Run.objects.filter(pk=self.run_id, cancel_requested=True).exists())
        )
        return self._value


class DbHumanInput:
    """Asks the person on the run page; waits up to 10 minutes (FR-E5)."""

    def __init__(self, run_id: int, db: _DbThread, timeout_s: int = 600) -> None:
        self.run_id = run_id
        self.db = db
        self.timeout_s = timeout_s

    async def ask(self, kind: Literal["sms_code", "captcha", "confirm"], message: str) -> str:
        def create() -> int:
            Run.objects.filter(pk=self.run_id).update(status="waiting_input")
            return InputRequest.objects.create(run_id=self.run_id, kind=kind, message=message).pk

        req_id = self.db(create)
        deadline = time.monotonic() + self.timeout_s
        while time.monotonic() < deadline:
            await asyncio.sleep(2)

            def check() -> str | None:
                req = InputRequest.objects.get(pk=req_id)
                if req.answered_at is None:
                    return None
                Run.objects.filter(pk=self.run_id).update(status="running")
                return decrypt(req.value_enc)

            answer = self.db(check)
            if answer is not None:
                return answer
        raise RunAborted("odam javobini kutish vaqti tugadi (10 daqiqa)")


# --- execution ------------------------------------------------------------------------


MAILPIT_URL = "http://127.0.0.1:8025"


def auto_mailbox(project: Project, target: str | None = None) -> tuple[str, str]:
    """The test mailbox, chosen by the app (not asked in the form).

    A folder or Mailpit set by a command (``--mailbox``) or an older project is kept;
    otherwise a Mailpit running on this computer is used; if there is none, no mailbox:
    confirmation mails are simply not read (only sites that confirm emails need one).
    """
    import os

    import httpx

    given = target or project.mailbox_target
    if given:
        kind = "mailpit" if given.startswith("http") or project.mailbox_kind == "mailpit" else "dir"
        return kind, given
    url = os.environ.get("YORIQNOMA_MAILPIT_URL", MAILPIT_URL).rstrip("/")
    try:
        if httpx.get(f"{url}/api/v1/info", timeout=1.0).status_code == 200:
            return "mailpit", url
    except httpx.HTTPError:
        pass
    return "dir", ""


def explore_options(
    run: Run,
    mailbox_target: str | None = None,
    created: dict[str, dict[str, AccountCredentials]] | None = None,
) -> ExploreOptions:
    project = run.project
    accounts = {
        role: {
            alias: AccountCredentials(login=login, password=SecretStr(password))
            for alias, (login, password) in aliases.items()
        }
        for role, aliases in accounts_for(project).items()
    }
    for role, aliases in (created or {}).items():  # test users made through the admin
        accounts.setdefault(role, {}).update(aliases)
    if project.mode == "account" and run.role and run.role not in accounts:
        # mode 2: a role's name is only a title; the only given account is the run's account,
        # whatever role id it was saved under (the name may have changed since the check)
        given = [a for a in accounts.values() if a.get("A")]
        accounts = {run.role: given[0]} if len(given) == 1 else {}
    mailbox_kind, mailbox_dir = auto_mailbox(project, mailbox_target)
    return ExploreOptions(
        base_url=project.base_url,
        role=run.role,
        environment=project.environment,  # type: ignore[arg-type]
        accounts=accounts,
        mailbox_kind=mailbox_kind,  # type: ignore[arg-type]
        mailbox_target=mailbox_dir,
        allow_private=True,  # the local app may study a site on 127.0.0.1 (TZ SEC-10)
        headless=True,
        # a real person's login: nothing is sent but the records the run makes and deletes
        read_only=project.mode == "account",
        make_records=project.discovers_site and project.make_records,
        device_scale_factor=2.0,  # sharp images in the manual (2x)
        pseudonym_key=SecretBytes(pseudonym_key()),
        run_id=Path(run.run_dir).name,
        pseudonym_scope=previous_scope(run),
        trusted_hosts=project.trusted_hosts,
    )


def previous_scope(run: Run) -> str:
    """An update keeps the fakes of the run it updates, so unchanged screens match."""
    if run.previous is None:
        return ""
    path = Path(run.previous.run_dir) / "capture" / "capture.json"
    if not path.is_file():
        return ""
    old = load_json(path, CaptureRun)
    return old.pseudonym_scope or old.run_id


def update_run(run: Run) -> Run:
    """A new full run of the same role that compares itself with ``run`` (T30)."""
    if run.output != "full" or run.status != "done":
        raise RunError("Faqat tayyor «To'liq yo'riqnoma» natijasini yangilash mumkin")
    return start_run(run.project, "full", run.role, list(run.formats), previous=run)


def provider_for(run: Run) -> OllamaProvider:
    cfg = AppSettings.load()
    offline = net.problem(cfg.ollama_host)  # an Ollama on the internet
    if offline:
        raise RunError(offline)
    if run.model != DEFAULT_MODEL:  # an older run may name another model
        Run.objects.filter(pk=run.pk).update(model=DEFAULT_MODEL)
        run.model = DEFAULT_MODEL
    return OllamaProvider(host=cfg.ollama_host, num_ctx=cfg.num_ctx)


def _finish(run: Run, status: str, error: str = "") -> None:
    run.status = status
    run.error = error[:4000]
    run.finished_at = timezone.now()
    run.save(update_fields=["status", "error", "finished_at"])


def needed_roles(run: Run, bp: Blueprint) -> dict[str, tuple[str, str]]:
    """Roles that get admin-made test users: the target role (A and B) and, in mode 4,
    the helper roles its tasks need (A). Roles the admin does not have are left to the
    owner's accounts or to sign-up."""
    project = run.project
    matched: dict[str, str] = dict((run.blueprint.stats or {}).get("admin_roles", {}))
    label = {r.id: r.label for r in bp.roles}
    out: dict[str, tuple[str, str]] = {run.role: (label.get(run.role, run.role), "AB")}
    if project.mode == "code_admin":
        target = [f.id for f in bp.flows_for_role(run.role)]
        for flow in bp.requirement_closure(target):
            if flow.role not in {"guest", run.role} and matched.get(flow.role):
                out.setdefault(flow.role, (label.get(flow.role, flow.role), "A"))
        if not matched.get(run.role):
            out.pop(run.role)
    return out


def fetch_site_file(url: str) -> str | None:
    """A JS file or source map of the studied site (mode 1 discovery)."""
    import httpx

    from yoriqnoma_core.safety.url_guard import check_url

    try:
        check_url(url, allow_private=True)
        answer = httpx.get(url, timeout=10, follow_redirects=False)
    except (UrlBlocked, httpx.HTTPError):
        return None
    if answer.status_code != 200 or len(answer.content) > 16 * 1024 * 1024:
        return None
    return answer.text


def _discover(
    run: Run,
    role_label: str,
    accounts: dict[str, AccountCredentials],
    work_dir: Path,
    human: HumanInput,
    progress: ProgressSink,
    cancel: CancelToken,
) -> Blueprint:
    """Pages, forms and tasks of the run's role, learned from the site itself."""
    from yoriqnoma_core.discovery.kit import ScoutKit
    from yoriqnoma_core.discovery.run import DiscoveryFailed, DiscoveryInput, discover_site
    from yoriqnoma_schemas import Policy

    opts = explore_options(run, created={run.role: accounts} if accounts else None)
    kit = ScoutKit.create(opts, work_dir, Policy(target_role=run.role))
    inp = DiscoveryInput(
        base_url=run.project.base_url,
        role=run.role,
        role_label=role_label,
        project=run.project.name,
        accounts=accounts or opts.accounts.get(run.role, {}),
        start_urls=run.project.start_urls,
        allow_signup=False,
        fetch_text=fetch_site_file,
        classify=provider_for(run),
        agent=provider_for(run),
        max_pages=DISCOVERY_MAX_PAGES,
        agent_steps=DISCOVERY_AGENT_STEPS,
        generator="yoriqnoma-local discovery",
    )
    progress.stage("explore", 80)
    try:
        return asyncio.run(discover_site(kit, inp, human, progress, cancel))
    except DiscoveryFailed as exc:
        raise RunAborted(str(exc)) from exc


def discover_blueprint(
    run: Run,
    roles_bp: Blueprint,
    created: dict[str, dict[str, AccountCredentials]],
    human: DbHumanInput,
    progress: DbProgressSink,
    cancel: DbCancelToken,
) -> Blueprint:
    """Modes 1 and 2 at run time: the site studied with the run's account."""
    role = roles_bp.role(run.role)
    label = role.label if role else run.role
    bp = _discover(
        run, label, created.get(run.role, {}), Path(run.run_dir), human, progress, cancel
    )
    # the other roles, with what is already known about them
    bp = combine_roles(roles_bp, [bp, roles_bp] if roles_bp.flows else [bp])
    version = _discovered_version(run, bp)
    Run.objects.filter(pk=run.pk).update(blueprint=version)
    return bp


class _CheckHuman:
    """«Tekshirish» has no form for a code: the run asks for it instead."""

    async def ask(self, kind: Literal["sms_code", "captcha", "confirm"], message: str) -> str:
        raise RunAborted(
            f"Sayt kirishda qo'shimcha ma'lumot so'radi ({message}). «Tekshirish» uni kirita "
            "olmaydi: «Ishga tushirish»ni bosing, sayt shu ma'lumotni ish sahifasida so'raydi "
            "va o'rganish o'sha yerda bajariladi."
        )


class _CheckProgress:
    """Shows what the check is doing under «Tekshirish» (project.check_error while running)."""

    def __init__(self, project_id: int, db: _DbThread, prefix: str = "") -> None:
        self.project_id, self.db, self.prefix = project_id, db, prefix
        self.done, self.last, self.at = 0, "", 0.0

    def stage(self, name: str, total: int) -> None:
        return None

    def advance(self, n: int = 1) -> None:
        self.done += n
        self._flush()

    def log(self, level: str, message: str) -> None:
        self.last = message
        self._flush()

    def event(self, kind: str, payload: dict[str, object]) -> None:
        return None

    def _flush(self) -> None:
        if time.monotonic() - self.at < 2:
            return
        self.at = time.monotonic()
        text = f"{self.prefix}{self.done} qadam bajarildi. {self.last}"[:500]
        self.db(lambda: Project.objects.filter(pk=self.project_id).update(check_error=text))


def discover_at_check(project: Project, version: BlueprintVersion) -> BlueprintVersion:
    """Mode 2 «Tekshirish»: sign in with each given account and study the site now, so the
    project page shows its pages and tasks; a run then uses this blueprint (no second crawl).
    Runs in a Huey worker, never in a view."""
    from projects.services import _new_version

    roles_bp = load_json(version.path, Blueprint)
    work_dir = _check_dir(project)
    db = _DbThread()
    found: list[Blueprint] = []
    notes: list[str] = []
    try:
        for role in roles_bp.selectable_roles():
            role_dir = work_dir / role.id
            role_dir.mkdir(parents=True, exist_ok=True)
            probe = Run(project=project, role=role.id, run_dir=str(role_dir))  # never saved
            progress = _CheckProgress(project.pk, db, f"«{role.label}»: ")
            progress.log("info", "sayt o'rganilmoqda")
            try:
                found.append(
                    _discover(
                        probe, role.label, {}, role_dir, _CheckHuman(), progress, NeverCancel()
                    )
                )
            except Exception as exc:  # noqa: BLE001 - reported, the other roles go on
                if len(roles_bp.selectable_roles()) == 1:
                    raise
                notes.append(f"«{role.label}»: {' '.join(str(exc).split())}"[:400])
    finally:
        db.close()
    if not found:
        raise RunAborted("Hech bir rol bilan sayt o'rganilmadi. " + " ".join(notes))
    bp = combine_roles(roles_bp, found)
    stats = dict(version.stats or {})
    stats.update(_discovery_stats(bp, notes))
    return _new_version(project, bp, "discovered", stats=stats)


def _discovery_stats(bp: Blueprint, notes: list[str]) -> dict[str, Any]:
    return {
        "flows": len(bp.flows),
        "pages": sum(1 for p in bp.pages if p.kind == "page"),
        "discovered_at_check": True,
        "discovery": DISCOVERY_VERSION,
        "check_notes": notes,
    }


def studied(run: Run, bp: Blueprint) -> bool:
    """«Tekshirish» has studied the site for this role, with today's way of studying."""
    stats = run.blueprint.stats or {}
    return (
        bool(stats.get("discovered_at_check"))
        and stats.get("discovery") == DISCOVERY_VERSION
        and any(f.role == run.role for f in bp.flows)
    )


def _check_dir(project: Project) -> Path:
    from projects.services import project_dir

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = project_dir(project) / "checks" / f"{stamp}-{secrets.token_hex(3)}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def combine_roles(roles_bp: Blueprint, found: list[Blueprint]) -> Blueprint:
    """One blueprint from the per-role discoveries of «Tekshirish» (mode 1)."""
    pages: dict[str, Any] = {}
    for bp in found:
        for page in bp.pages:
            old = pages.get(page.path)
            if old is None:
                pages[page.path] = page
            elif old.access != "guest" and page.access != "guest":
                both = sorted(set(old.roles) | set(page.roles))
                pages[page.path] = old.model_copy(update={"roles": both})
            elif page.access == "guest":
                pages[page.path] = page
    excluded: dict[str, Any] = {}
    for bp in found:
        for page in bp.excluded:
            if page.path not in pages:
                excluded.setdefault(page.path, page)

    def unique(items: list[Any], key: Callable[[Any], Any]) -> list[Any]:
        seen: dict[Any, Any] = {}
        for item in items:
            seen.setdefault(key(item), item)
        return list(seen.values())

    roles = list(roles_bp.roles)
    known = {r.id for r in roles}
    roles += [r for bp in found for r in bp.roles if r.id not in known]
    merged = found[0].model_copy(
        update={
            "roles": unique(roles, lambda r: r.id),
            "pages": list(pages.values()),
            "excluded": list(excluded.values()),
            "flows": unique([f for bp in found for f in bp.flows], lambda f: f.id),
            "forms": unique([f for bp in found for f in bp.forms], lambda f: f.id),
            "entities": unique([e for bp in found for e in bp.entities], lambda e: e.name),
            "nav": unique([n for bp in found for n in bp.nav], lambda n: tuple(sorted(n.items()))),
        }
    )
    return Blueprint.model_validate(merged.model_dump())


def discover_roles_at_check(project: Project, version: BlueprintVersion) -> BlueprintVersion:
    """Mode 1 «Tekshirish»: for every role of the admin panel a test user is made, the site
    is studied with it, and the users are removed at once. The project page then shows the
    pages and tasks; a run reuses this blueprint (its own test users are made again)."""
    from projects.admin_access import ProvisionSession
    from projects.services import _new_version

    roles_bp = load_json(version.path, Blueprint)
    targets = [r for r in roles_bp.roles if r.kind == "role"]
    if not targets:
        return version
    work_dir = _check_dir(project)
    db = _DbThread()
    progress = _CheckProgress(project.pk, db)
    session = ProvisionSession(project, work_dir, work_dir.name, progress.log)
    found: list[Blueprint] = []
    notes: list[str] = []
    left: list[str] = []
    try:
        for role in targets:
            progress.log("info", f"«{role.label}»: test foydalanuvchi yaratilmoqda")
            role_dir = work_dir / role.id
            role_dir.mkdir(parents=True, exist_ok=True)
            probe = Run(project=project, role=role.id, run_dir=str(role_dir))  # never saved
            try:
                created = asyncio.run(session.create({role.id: (role.label, "A")}))
                progress.log("info", f"«{role.label}»: sayt o'rganilmoqda")
                found.append(
                    _discover(
                        probe,
                        role.label,
                        created.get(role.id, {}),
                        role_dir,
                        _CheckHuman(),
                        progress,
                        NeverCancel(),
                    )
                )
            except Exception as exc:  # noqa: BLE001 - reported, the other roles go on
                notes.append(f"«{role.label}»: {' '.join(str(exc).split())}"[:400])
    finally:
        own: dict[str, list[str]] = {}
        for role in targets:
            for entity, ids in own_objects_of(work_dir / role.id).items():
                own.setdefault(entity, []).extend(ids)
        try:
            report = asyncio.run(session.cleanup(own))
            left = [] if report.clean else [str(x) for x in report.left]
        except Exception as exc:  # noqa: BLE001 - shown under «Tekshirish», never silent
            left = [f"tozalash ishlamadi: {exc}"]
        db.close()
    if left:
        raise RunAborted(
            "Tekshiruvda yaratilgan test foydalanuvchilar to'liq o'chirilmadi, ularni admin "
            "panelida qo'lda o'chiring: " + "; ".join(left)[:1500]
        )
    if not found:
        raise RunAborted("Hech bir rol bilan sayt o'rganilmadi. " + " ".join(notes))
    bp = combine_roles(roles_bp, found)
    stats = dict(version.stats or {})
    stats.update(_discovery_stats(bp, notes))
    return _new_version(project, bp, "discovered", stats=stats)


def _discovered_version(run: Run, bp: Blueprint) -> BlueprintVersion:
    from projects.services import _new_version

    stats = dict(run.blueprint.stats or {})
    stats.update({"flows": len(bp.flows), "pages": len(bp.pages)})
    return _new_version(run.project, bp, "discovered", stats=stats)


def execute_run(run_id: int) -> Run:
    """Explore, then (full) write with Ollama and render, or (bundle) package."""
    run = Run.objects.select_related("project", "blueprint").get(pk=run_id)
    if run.finished or run.cancel_requested:
        if not run.finished:
            _finish(run, "cancelled")
        return run
    run.status = "running"
    run.started_at = timezone.now()
    run.save(update_fields=["status", "started_at"])
    run_dir = Path(run.run_dir)
    db = _DbThread()
    progress = DbProgressSink(run.pk, db)
    cancel = DbCancelToken(run.pk, db)
    human = DbHumanInput(run.pk, db)
    try:
        bp, notes = effective_blueprint(run.blueprint)
        for note in notes:
            log(run, "info", note, "explore")
        info = bp.role(run.role)
        run.stats = {**(run.stats or {}), "role_label": info.label if info else run.role}
        run.save(update_fields=["stats"])
        provider = provider_for(run) if run.output == "full" else None
        if provider is not None:
            provider.check()  # fail early with a clear message (FR-L11)
        try:
            capture = explore_with_test_users(run, bp, run_dir, human, progress, cancel)
        finally:
            note_made(run)
        verified = sum(1 for f in capture.flows if not f.helper and f.status == "verified")
        total = sum(1 for f in capture.flows if not f.helper)
        stats: dict[str, Any] = {
            "flows_verified": verified,
            "flows_total": total,
            "states": len(capture.states),
            "blocked_requests": len(capture.firewall_log),
        }
        if run.output == "bundle":
            Run.objects.filter(pk=run.pk).update(stage="package")
            make_bundle(run_dir)
        elif provider is not None:
            manual = asyncio.run(
                run_write(
                    run_dir,
                    provider,
                    progress,
                    cancel,
                    cache_dir=Path(settings.VAR_DIR) / "cache" / "llm",
                    previous=Path(run.previous.run_dir) if run.previous else None,
                )
            )
            stats["coverage"] = manual.coverage.percent.get("total", 0)
            stats["needs_review"] = sum(a.needs_review for s in manual.sections for a in s.articles)
            Run.objects.filter(pk=run.pk).update(stage="render")
            run_render(run_dir, set(run.formats))
        run.refresh_from_db()
        run.stats = {**(run.stats or {}), **stats}
        run.save(update_fields=["stats"])
        _finish(run, "done")
        log(run, "info", "Tayyor.")
    except Cancelled:
        run.refresh_from_db()
        _finish(run, "cancelled")
        log(run, "warning", "Ish bekor qilindi. Davom ettirish mumkin.")
    except (RunAborted, ProviderError) as exc:
        run.refresh_from_db()
        _finish(run, "failed", str(exc))
        log(run, "error", str(exc))
    except UrlBlocked as exc:
        run.refresh_from_db()
        text = f"Sayt ochilmadi: {exc}." + ("" if net.online() else f" {net.OFF_HINT}")
        _finish(run, "failed", text)
        log(run, "error", text)
    except Exception as exc:  # noqa: BLE001 - shown on the run page, never silent
        run.refresh_from_db()
        _finish(run, "failed", f"{type(exc).__name__}: {exc}")
        log(run, "error", f"Kutilmagan xato: {type(exc).__name__}: {exc}")
    finally:
        db.close()
    return run


def explore_with_test_users(
    run: Run,
    bp: Blueprint,
    run_dir: Path,
    human: DbHumanInput,
    progress: DbProgressSink,
    cancel: DbCancelToken,
) -> CaptureRun:
    """Explore; in admin modes with test users made before and removed right after."""
    if run.project.mode == "account":
        # mode 2: the owner's account of the role; the run takes its own records back itself
        if studied(run, bp):
            log(run, "info", "«Tekshirish»da o'rganilgan sahifalar ishlatilmoqda", "explore")
        else:
            log(run, "info", "Berilgan akkaunt bilan sayt o'rganilmoqda", "explore")
            bp = discover_blueprint(run, bp, {}, human, progress, cancel)
        return asyncio.run(run_explore(bp, run_dir, explore_options(run), human, progress, cancel))
    if not run.project.uses_admin:
        return asyncio.run(run_explore(bp, run_dir, explore_options(run), human, progress, cancel))
    from projects.admin_access import ProvisionSession, report_dict

    db = _DbThread()  # the admin session logs from its event loop: ORM on its own thread
    session = ProvisionSession(
        run.project,
        run_dir,
        run_dir.name,
        lambda level, msg: db(lambda: log(run, level, msg, "explore")),
    )
    try:
        log(run, "info", "Admin orqali test foydalanuvchilar yaratilmoqda", "explore")
        log(
            run,
            "warning",
            "Test foydalanuvchilar haqiqiy saytda yaratiladi va ish oxirida o'chiriladi.",
            "explore",
        )
        created = asyncio.run(session.create(needed_roles(run, bp)))
        if run.project.mode == "admin":
            if studied(run, bp):
                log(run, "info", "«Tekshirish»da o'rganilgan sahifalar ishlatilmoqda", "explore")
            else:
                bp = discover_blueprint(run, bp, created, human, progress, cancel)
        opts = explore_options(run, created=created)
        return asyncio.run(run_explore(bp, run_dir, opts, human, progress, cancel))
    finally:
        own = own_objects_of(run_dir)
        try:
            report = asyncio.run(session.cleanup(own))
            result = report_dict(report)
        except Exception as exc:  # noqa: BLE001 - reported on the run page, never silent
            result = {"clean": False, "left": [f"tozalash ishlamadi: {exc}"[:300]]}
            log(run, "error", f"Tozalash ishlamadi: {exc}", "explore")
        stats = dict(Run.objects.get(pk=run.pk).stats or {})
        stats["cleanup"] = result
        Run.objects.filter(pk=run.pk).update(stats=stats)
        db.close()


def note_made(run: Run) -> None:
    """What the run made on the site and whether all of it was taken back (TZ FR-E13)."""
    from yoriqnoma_core.explorer.maker import MadeLedger

    ledger = MadeLedger.load(Path(run.run_dir) / "made.json")
    if not ledger.records:
        return
    stats = dict(Run.objects.get(pk=run.pk).stats or {})
    stats["made"] = ledger.report()
    Run.objects.filter(pk=run.pk).update(stats=stats)
    run.stats = stats


def retry_made(run: Run) -> None:
    """Take back the records of the run that are still on the site (mode 2: the role's login)."""
    from yoriqnoma_core.explorer.maker import MadeLedger
    from yoriqnoma_core.pipeline import run_clean_up

    run_dir = Path(run.run_dir)
    if not MadeLedger.load(run_dir / "made.json").pending():
        return
    bp = load_json(run_dir / "blueprint.json", Blueprint)
    db = _DbThread()
    try:
        asyncio.run(
            run_clean_up(
                bp,
                run_dir,
                explore_options(run),
                DbHumanInput(run.pk, db),
                DbProgressSink(run.pk, db),
            )
        )
    finally:
        db.close()
    note_made(run)


def own_objects_of(run_dir: Path) -> dict[str, list[str]]:
    """Objects the test users made (capture.json, or progress.json if it stopped early)."""
    import json

    for name in ("capture.json", "progress.json"):
        path = run_dir / "capture" / name
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            own = data.get("own_objects") or {}
            return {str(k): [str(i) for i in v] for k, v in own.items()}
    return {}


def retry_cleanup(run_id: int) -> Run:
    """«Tozalashni qayta urinish»: remove what is still on the site (made.json, provision.json)."""
    from projects.admin_access import ProvisionSession, report_dict

    run = Run.objects.select_related("project").get(pk=run_id)
    run_dir = Path(run.run_dir)
    if run.project.mode == "account":
        try:
            retry_made(run)
        except Exception as exc:  # noqa: BLE001 - shown on the run page
            log(run, "error", f"Tozalash ishlamadi: {' '.join(str(exc).split())[:300]}", "explore")
        run.refresh_from_db()
        return run
    db = _DbThread()
    session = ProvisionSession(
        run.project,
        run_dir,
        run_dir.name,
        lambda level, msg: db(lambda: log(run, level, msg, "explore")),
    )
    try:
        result = report_dict(asyncio.run(session.cleanup(own_objects_of(run_dir))))
    except Exception as exc:  # noqa: BLE001 - shown on the run page
        result = {"clean": False, "left": [f"tozalash ishlamadi: {exc}"[:300]]}
    finally:
        db.close()
    run.refresh_from_db()
    stats = dict(run.stats or {})
    stats["cleanup"] = result
    run.stats = stats
    run.save(update_fields=["stats"])
    return run


def resume_run(run: Run) -> Run:
    """Restart a stopped run in the same folder: finished flows are not repeated (FR-E12)."""
    if run.status not in {"failed", "cancelled"}:
        raise RunError("Faqat to'xtagan ishni davom ettirish mumkin")
    run.status = "queued"
    run.cancel_requested = False
    run.error = ""
    run.finished_at = None
    run.save()
    from runs.tasks import execute_run_task

    execute_run_task(run.pk)
    return run


def file_kind(rel: str) -> str:
    """The short sign before a file's name."""
    if rel.endswith("index.html"):
        return "HTML"
    if rel.endswith(("coverage_report.html", "changelog.md", "scan_report.md")):
        return "Hisobot"
    return Path(rel).suffix[1:].upper()


def run_files(run: Run) -> list[dict[str, Any]]:
    """Downloadable results of a run (only files inside run_dir)."""
    base = Path(run.run_dir)
    names = [("dist/html/index.html", "Yo'riqnomani ochish")]
    code = settings.SHOW_CODE_FEATURES
    # documents are named for whom they are: «Menejer uchun Kun.uz sayti yo'riqnomasi.pdf»
    for suffix in (".pdf", ".docx", ".pptx"):
        found = sorted((base / "dist").glob(f"*{suffix}"))
        names += [(f"dist/{p.name}", p.stem) for p in found]
    names += [
        ("dist/coverage_report.html", "Qamrov hisoboti"),
        ("dist/changelog.md", "O'zgarishlar ro'yxati (oldingi natijaga nisbatan)"),
        ("dist/tour/tour.js", "Interaktiv tur: tour.js (Driver.js)"),
        ("dist/tour/tours.json", "Interaktiv tur: tours.json"),
        ("dist/tour/README.md", "Interaktiv tur: qo'llanma"),
    ]
    if code or run.output != "full":
        names += [
            ("blueprint.json", "blueprint.json"),
            ("bundle.zip", "bundle.zip"),
            ("scan_report.md", "Skan hisoboti"),
            ("manual.json", "manual.json"),
        ]
    gifs = sorted((base / "dist" / "gif").glob("*.gif"))
    names += [(f"dist/gif/{g.name}", f"GIF: {g.stem}") for g in gifs]
    out = []
    for rel, label in names:
        path = base / rel
        if path.is_file():
            import hashlib

            out.append(
                {
                    "rel": rel,
                    "label": label,
                    "kind": file_kind(rel),
                    "size": path.stat().st_size,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest()
                    if rel in {"blueprint.json", "bundle.zip"}
                    else "",
                }
            )
    return out


def blueprint_version_for(run: Run) -> BlueprintVersion:
    return run.blueprint

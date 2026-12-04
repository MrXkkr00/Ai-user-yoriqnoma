from __future__ import annotations

import mimetypes
import os
import subprocess
import sys
from pathlib import Path

from django.contrib import messages
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from projects.forms import NewRunForm
from projects.models import Project
from projects.services import effective_blueprint, role_options
from runs import chat
from runs.models import InputRequest, Run
from runs.services import (
    DEFAULT_FORMATS,
    DeleteBlocked,
    RunError,
    answer_input,
    cancel_run,
    delete_run,
    resume_run,
    run_files,
    start_run,
    update_run,
)


@require_http_methods(["GET", "POST"])
def run_new(request: HttpRequest, pk: int) -> HttpResponse:
    project = get_object_or_404(Project, pk=pk)
    version = project.current_blueprint()
    if version is None:
        messages.error(request, "Avval «Tekshirish» tugmasini bosing.")
        return redirect("project-detail", pk)
    bp, _ = effective_blueprint(version)
    options = role_options(project, bp)
    choices = [(o.id, o.label) for o in options if o.selectable]
    form = NewRunForm(request.POST or None, role_choices=choices)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        roles = d["roles"] if d["output"] != "blueprint" else [""]
        created: list[Run] = []
        try:
            for role in roles:
                created.append(
                    start_run(
                        project,
                        d["output"],
                        role,
                        d["formats"] or list(DEFAULT_FORMATS),
                    )
                )
        except RunError as exc:
            messages.error(request, str(exc))
            return redirect("run-new", pk)
        if len(created) > 1:
            messages.success(
                request, f"{len(created)} ta ish navbatga qo'yildi (har rol uchun alohida)."
            )
        return redirect("run-detail", created[0].pk)
    usable = [o for o in options if o.selectable]
    return render(
        request,
        "runs/new.html",
        {
            "project": project,
            "form": form,
            "options": options,
            "usable_count": len(usable),
        },
    )


def run_detail(request: HttpRequest, pk: int) -> HttpResponse:
    run = get_object_or_404(Run.objects.select_related("project"), pk=pk)
    return render(request, "runs/detail.html", {"run": run, **_status_ctx(run)})


def run_status(request: HttpRequest, pk: int) -> HttpResponse:
    run = get_object_or_404(Run, pk=pk)
    return render(request, "runs/_status.html", {"run": run, **_status_ctx(run)})


def _status_ctx(run: Run) -> dict[str, object]:
    pending = run.inputs.filter(answered_at__isnull=True).first()
    ahead = 0
    if run.status == "queued":
        ahead = Run.objects.filter(status__in=["queued", "running"], pk__lt=run.pk).count()
        if not ahead and not Run.objects.filter(status__in=["running", "waiting_input"]).exists():
            _wake_queue(run)  # nothing works before it: make sure a worker takes it
    last = run.events.order_by("-pk").first()
    return {
        "ahead": ahead,
        "last_event": last.message if last else "",
        **_chat_ctx(run),
        "events": list(run.events.order_by("-pk")[:60])[::-1],
        "pending": pending,
        "files": run_files(run) if run.finished else [],
        "stages": _stages(run),
    }


def _stages(run: Run) -> list[tuple[str, str]]:
    """The stages of this kind of run, each with its state: done, current or nothing."""
    stages = Run.STAGES[:3] if run.output == "full" else Run.STAGES[:1] + Run.STAGES[3:]
    keys = [key for key, _ in stages]
    at = keys.index(run.stage) if run.stage in keys else -1
    out = []
    for i, (_, label) in enumerate(stages):
        if run.status == "done" or i < at:
            state = "done"
        elif i == at:
            state = "current" if not run.finished else "stopped"
        else:
            state = ""
        out.append((state, label))
    return out


def _wake_queue(run: Run) -> None:
    """Start the queue again if the job has waited long with nothing working before it."""
    from datetime import timedelta

    from django.utils import timezone
    from huey.contrib.djhuey import HUEY

    from runs.models import RunMessage
    from runs.tasks import BUSY, execute_run_task

    waited = timezone.now() - run.created_at
    if waited < timedelta(seconds=20):
        return
    chatting = RunMessage.objects.filter(author="user", state="running").exists()
    if waited > timedelta(seconds=60) and not chatting:
        HUEY.flush_locks(BUSY)  # a lock left by a worker that died: nobody is working now
    execute_run_task(run.pk)


def _chat_ctx(run: Run) -> dict[str, object]:
    return {
        "can_chat": chat.can_chat(run),
        "chat": list(run.messages.order_by("-pk")[:60])[::-1],
        "chat_busy": chat.busy(run),
        "can_undo": bool(chat.versions(run)),
    }


@require_http_methods(["GET", "POST"])
def run_chat(request: HttpRequest, pk: int) -> HttpResponse:
    """The chat of a result: POST a request, GET while it is being worked on (HTMX)."""
    run = get_object_or_404(Run.objects.select_related("project"), pk=pk)
    error = ""
    if request.method == "POST":
        kind = "undo" if request.POST.get("kind") == "undo" else "ask"
        try:
            chat.ask(run, request.POST.get("text", ""), kind)
        except chat.ChatError as exc:
            error = str(exc)
    ctx = _chat_ctx(run)
    response = render(request, "runs/_chat.html", {"run": run, **ctx, "chat_error": error})
    if not ctx["chat_busy"]:
        response["HX-Trigger"] = "filesChanged"  # the list of files shows their new sizes
    return response


@require_POST
def run_cancel(request: HttpRequest, pk: int) -> HttpResponse:
    cancel_run(get_object_or_404(Run, pk=pk))
    return redirect("run-detail", pk)


@require_POST
def run_update(request: HttpRequest, pk: int) -> HttpResponse:
    run = get_object_or_404(Run, pk=pk)
    try:
        new = update_run(run)
    except RunError as exc:
        messages.error(request, str(exc))
        return redirect("run-detail", pk)
    messages.success(request, "Yangilash boshlandi: o'zgarishlar ro'yxati ham tuziladi.")
    return redirect("run-detail", new.pk)


@require_POST
def run_resume(request: HttpRequest, pk: int) -> HttpResponse:
    run = get_object_or_404(Run, pk=pk)
    try:
        resume_run(run)
    except RunError as exc:
        messages.error(request, str(exc))
    return redirect("run-detail", pk)


@require_POST
def run_input(request: HttpRequest, pk: int, req_id: int) -> HttpResponse:
    req = get_object_or_404(InputRequest, pk=req_id, run_id=pk)
    value = request.POST.get("value", "").strip()
    if value:
        answer_input(req, value)
    return redirect("run-detail", pk)


def run_file(request: HttpRequest, pk: int, name: str) -> FileResponse:
    """Files of the run folder only (path traversal is refused)."""
    run = get_object_or_404(Run, pk=pk)
    base = Path(run.run_dir).resolve()
    target = (base / name).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise Http404("Fayl topilmadi")
    if target.name in {"progress.json"} or target.suffix in {".key"}:
        raise Http404("Fayl topilmadi")
    ctype, _ = mimetypes.guess_type(target.name)
    inline = target.suffix in {".html", ".css", ".js", ".png", ".webp", ".jpg", ".svg"}
    response = FileResponse(
        target.open("rb"),
        content_type=ctype or "application/octet-stream",
        as_attachment=not inline,
        filename=target.name,
    )
    if target.suffix == ".html":
        response["X-Frame-Options"] = "SAMEORIGIN"
    return response


@require_POST
def run_open_folder(request: HttpRequest, pk: int) -> HttpResponse:
    run = get_object_or_404(Run, pk=pk)
    folder = Path(run.run_dir)
    if folder.is_dir():
        if sys.platform == "win32":
            os.startfile(folder)  # noqa: S606
        else:
            # the system's file manager must not load the libraries of the Ubuntu package
            env = {k: v for k, v in os.environ.items() if k != "LD_LIBRARY_PATH"}
            subprocess.Popen(["xdg-open", str(folder)], env=env)  # noqa: S603, S607
    return redirect("run-detail", pk)


@require_POST
def run_cleanup(request: HttpRequest, pk: int) -> HttpResponse:
    """Repeat the removal of test users and their objects (modes 1 and 4)."""
    from runs.tasks import cleanup_run_task

    run = get_object_or_404(Run, pk=pk)
    if not run.project.uses_admin and run.project.mode != "account":
        return redirect("run-detail", pk)
    cleanup_run_task(run.pk)
    messages.info(request, "Tozalash qayta boshlandi.")
    return redirect("run-detail", pk)


@require_POST
def run_delete(request: HttpRequest, pk: int) -> HttpResponse:
    run = get_object_or_404(Run.objects.select_related("project"), pk=pk)
    project_id = run.project_id
    try:
        delete_run(run)
    except DeleteBlocked as exc:
        messages.error(request, str(exc))
        return redirect("run-detail", pk)
    messages.success(request, "Natija va uning fayllari o'chirildi.")
    return redirect("project-detail", project_id)

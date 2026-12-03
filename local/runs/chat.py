"""The chat of one result (TZ FR-W9): a person asks, the manual and its files are changed.

What is asked here stays with this result: the manual of this run is edited and its files are
made again. No other result, project or rule of the program changes.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

from django.utils import timezone
from huey.contrib.djhuey import HUEY
from huey.exceptions import TaskLockedException

from runs.models import Run, RunMessage
from yoriqnoma_core.pipeline import run_render
from yoriqnoma_core.render.style import NAME as STYLE
from yoriqnoma_core.writer.edit import Editor, summary
from yoriqnoma_schemas import CaptureRun, Manual, load_json, save_json

BUSY = "yoriqnoma-chat"
MAX_TEXT = 2000
VERSIONED = ("manual.json", STYLE)


class ChatError(ValueError):
    """The request cannot be taken; the reason is shown to the person."""


def can_chat(run: Run) -> bool:
    return run.output == "full" and run.status == "done" and manual_path(run).is_file()


def manual_path(run: Run) -> Path:
    return Path(run.run_dir) / "manual.json"


def versions(run: Run) -> list[Path]:
    """Earlier states of the manual, the oldest first."""
    folder = Path(run.run_dir) / "versions"
    return sorted(p for p in folder.glob("[0-9]*") if p.is_dir()) if folder.is_dir() else []


def busy(run: Run) -> bool:
    return run.messages.filter(state__in=["queued", "running"]).exists()


def ask(run: Run, text: str, kind: str = "ask") -> RunMessage:
    """Put a request into the queue; a worker answers it."""
    if not can_chat(run):
        raise ChatError("Chat faqat tayyor yo'riqnoma uchun ishlaydi")
    if busy(run):
        raise ChatError("Oldingi so'rov hali bajarilmoqda: tugashini kuting")
    text = text.strip()[:MAX_TEXT]
    if kind == "undo":
        if not versions(run):
            raise ChatError("Qaytariladigan o'zgarish yo'q")
        text = "Oxirgi o'zgarishni qaytaring"
    if not text:
        raise ChatError("Nimani o'zgartirish kerakligini yozing")
    from runs.tasks import chat_task

    message = RunMessage.objects.create(run=run, author="user", kind=kind, text=text)
    chat_task(message.pk)
    return message


def work_off() -> None:
    """Answer the queued requests one after another (one worker at a time)."""
    while RunMessage.objects.filter(state="queued", author="user").exists():
        try:
            with HUEY.lock_task(BUSY):
                message = (
                    RunMessage.objects.select_related("run", "run__project")
                    .filter(state="queued", author="user")
                    .order_by("pk")
                    .first()
                )
                if message is not None:
                    answer_one(message)
        except TaskLockedException:
            return


def answer(message_id: int) -> None:
    work_off()


def answer_one(message: RunMessage) -> None:
    run = message.run
    message.state = "running"
    message.save(update_fields=["state"])
    try:
        text = _undo(run) if message.kind == "undo" else _edit(run, message)
        state = "done"
    except Exception as exc:  # noqa: BLE001 - shown in the chat, never silent
        text, state = f"Bajarilmadi: {' '.join(str(exc).split())[:400]}", "failed"
    message.state = state
    message.save(update_fields=["state"])
    RunMessage.objects.create(run=run, author="bot", text=text, state=state)
    Run.objects.filter(pk=run.pk).update(finished_at=run.finished_at or timezone.now())


def _edit(run: Run, message: RunMessage) -> str:
    from runs.services import provider_for

    run_dir = Path(run.run_dir)
    provider = provider_for(run)
    provider.check()
    manual = load_json(manual_path(run), Manual)
    capture = load_json(run_dir / "capture" / "capture.json", CaptureRun)
    history = list(
        run.messages.filter(author="user", kind="ask", state="done", pk__lt=message.pk)
        .order_by("pk")
        .values_list("text", flat=True)
    )
    editor = Editor(run_dir, provider, [*capture.test_values, *capture.public_values])
    version = _keep(run)
    try:
        outcome = asyncio.run(editor.apply(manual, message.text, history))
        if outcome.changes:
            save_json(manual_path(run), outcome.manual)
            run_render(run_dir, set(run.formats))
    except Exception:
        _restore(run, version)
        raise
    if not outcome.changes:
        shutil.rmtree(version)
    return summary(outcome)


def _keep(run: Run) -> Path:
    """A copy of the manual as it is now (for «Qaytarish»)."""
    last = versions(run)
    number = int(last[-1].name) + 1 if last else 1
    folder = Path(run.run_dir) / "versions" / f"{number:03d}"
    folder.mkdir(parents=True)
    for name in VERSIONED:
        source = Path(run.run_dir) / name
        if source.is_file():
            shutil.copy2(source, folder / name)
    return folder


def _restore(run: Run, version: Path) -> None:
    for name in VERSIONED:
        target = Path(run.run_dir) / name
        if (version / name).is_file():
            shutil.copy2(version / name, target)
        else:
            target.unlink(missing_ok=True)
    shutil.rmtree(version)


def _undo(run: Run) -> str:
    found = versions(run)
    if not found:
        return "Qaytariladigan o'zgarish yo'q."
    _restore(run, found[-1])
    run_render(Path(run.run_dir), set(run.formats))
    return "Oxirgi o'zgarish qaytarildi, fayllar yangilandi."

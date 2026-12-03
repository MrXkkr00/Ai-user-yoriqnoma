"""Huey tasks. Only one exploration at a time (one browser and one GPU on this machine)."""

from __future__ import annotations

from huey.contrib.djhuey import HUEY, db_task
from huey.exceptions import TaskLockedException

from projects.models import Project
from projects.services import check_project, scan_project

BUSY = "yoriqnoma-explore"


def run_queue() -> None:
    """Work off the queued runs one after another, the oldest first.

    A worker that finds another one at work goes away: the run it came for is already in the
    queue, and the working one looks at the queue again before it stops.
    """
    from runs.models import Run
    from runs.services import execute_run

    while Run.objects.filter(status="queued").exists():
        try:
            with HUEY.lock_task(BUSY):
                run = Run.objects.filter(status="queued").order_by("pk").first()
                if run is not None:
                    execute_run(run.pk)
        except TaskLockedException:
            return


@db_task()
def execute_run_task(run_id: int) -> None:
    run_queue()


@db_task()
def scan_project_task(project_id: int) -> None:
    scan_project(Project.objects.get(pk=project_id))


@db_task()
def check_project_task(project_id: int) -> None:
    """Scan and/or sign in to the admin; errors are stored on the project."""
    try:
        check_project(Project.objects.get(pk=project_id))
    except Exception:  # noqa: BLE001 - already stored in Project.check_error
        return


@db_task(retries=720, retry_delay=5)
def cleanup_run_task(run_id: int) -> None:
    from runs.services import retry_cleanup

    try:
        with HUEY.lock_task(BUSY):
            retry_cleanup(run_id)
    except TaskLockedException:
        raise
    run_queue()


@db_task()
def chat_task(message_id: int) -> None:
    """A person asked for a change of one result (the chat of its page)."""
    from runs.chat import answer

    answer(message_id)

"""A job left in the queue with nothing working before it is started again."""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone
from huey.contrib.djhuey import HUEY

from runs import views
from runs.models import Run
from runs.tasks import BUSY


@pytest.mark.django_db
def test_a_waiting_job_wakes_the_queue_and_a_stale_lock_goes() -> None:
    run = mock.Mock(spec=Run, pk=7)
    lock = HUEY.lock_task(BUSY)
    lock.acquire()  # as a worker that died left it
    try:
        with mock.patch("runs.tasks.execute_run_task") as task:
            run.created_at = timezone.now()
            views._wake_queue(run)
            assert task.call_count == 0  # just made: the worker takes it by itself
            run.created_at = timezone.now() - timedelta(seconds=30)
            views._wake_queue(run)
            assert task.call_count == 1 and lock.is_locked()
            run.created_at = timezone.now() - timedelta(minutes=5)
            views._wake_queue(run)
            assert not lock.is_locked()
    finally:
        lock.clear()


def test_a_new_process_clears_the_lock_by_its_name() -> None:
    """A fresh process has made no lock object yet: the name must be given."""
    HUEY.put(f"{HUEY.name}.lock.{BUSY}", "1")
    HUEY._locks.clear()
    assert BUSY in HUEY.flush_locks(BUSY)
    assert not HUEY.lock_task(BUSY).is_locked()


def test_stages_before_the_current_one_are_done() -> None:
    def states(**kw: object) -> list[str]:
        run = mock.Mock(spec=Run, output="full", **kw)
        return [state for state, _ in views._stages(run)]

    assert states(stage="explore", status="running", finished=False) == ["current", "", ""]
    assert states(stage="write", status="running", finished=False) == ["done", "current", ""]
    assert states(stage="write", status="failed", finished=True) == ["done", "stopped", ""]
    assert states(stage="render", status="done", finished=True) == ["done", "done", "done"]
    assert states(stage="", status="queued", finished=False) == ["", "", ""]

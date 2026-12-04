"""A job left in the queue with nothing working before it is started again."""

from __future__ import annotations

from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from runs import views
from runs.models import Run


@pytest.mark.django_db
def test_a_waiting_job_wakes_the_queue_and_stale_locks_go() -> None:
    run = mock.Mock(spec=Run, pk=7)
    with (
        mock.patch("runs.tasks.execute_run_task") as task,
        mock.patch("huey.contrib.djhuey.HUEY.flush_locks") as flush,
    ):
        run.created_at = timezone.now()
        views._wake_queue(run)
        assert task.call_count == 0  # just made: the worker takes it by itself
        run.created_at = timezone.now() - timedelta(seconds=30)
        views._wake_queue(run)
        assert task.call_count == 1 and flush.call_count == 0
        run.created_at = timezone.now() - timedelta(minutes=5)
        views._wake_queue(run)
        assert flush.call_count == 1

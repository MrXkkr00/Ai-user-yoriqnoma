from __future__ import annotations

from collections.abc import Callable

from django.db.models import Q
from django.http import HttpRequest, HttpResponse
from django.utils import timezone

from projects.models import Project
from runs.models import Run
from yoriqnoma_local import net

ACTIVE = ("queued", "running", "waiting_input")
SEEN = "opened"


# A job that started before this process died with the one it ran in: a computer that was
# switched off leaves it "running" for ever.
PROCESS_STARTED = timezone.now()


def working() -> bool:
    """A job or a check that may need the site it is studying."""
    run = Q(started_at__gte=PROCESS_STARTED) | Q(status="queued", created_at__gte=PROCESS_STARTED)
    return (
        Run.objects.filter(run, status__in=ACTIVE).exists()
        or Project.objects.filter(check_state="running").exists()
    )


class OfflineOnEntry:
    """Opening the program in a new browser session finds it cut off from the internet.

    A job that is still running is not cut: its site may be on the internet.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        # a person opens a page in a browser; a health check, an icon or a script is no entry
        entry = request.method == "GET" and request.headers.get("Sec-Fetch-Mode") == "navigate"
        if entry and not request.session.get(SEEN):
            request.session[SEEN] = True
            request.session.set_expiry(0)  # until the browser is closed
            if not working():
                net.set_online(False)
        return self.get_response(request)

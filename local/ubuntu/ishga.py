"""Start the app inside the Ubuntu folder (called by start.sh)."""

from __future__ import annotations

import signal
import sys


def _stop(signum: int, frame: object) -> None:
    raise KeyboardInterrupt  # the launcher then stops its worker too


signal.signal(signal.SIGTERM, _stop)
if hasattr(signal, "SIGHUP"):
    signal.signal(signal.SIGHUP, _stop)

from yoriqnoma_local.launcher import main  # noqa: E402

main(sys.argv[1:])

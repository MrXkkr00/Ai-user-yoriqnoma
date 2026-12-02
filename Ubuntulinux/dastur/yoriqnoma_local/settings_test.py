"""Test settings: Huey runs tasks inline instead of queueing them (ARCHITECTURE §9)."""

from yoriqnoma_local.settings import *  # noqa: F403
from yoriqnoma_local.settings import HUEY

NET_GUARD = False  # the test process itself is not cut off; see settings_app/tests/test_net.py
HUEY = {**HUEY, "immediate": True}

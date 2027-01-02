"""End an app on the signals that would otherwise end it before it has cleaned up."""

from __future__ import annotations

import asyncio
import signal
from collections.abc import Collection
from typing import Any

from textual.app import App

# What ends a command from outside: a request, an interrupt, and the terminal
# going away. By itself each ends the process at once, with what it started.
ENDINGS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


def end_on(endings: Collection[signal.Signals], app: App[Any]) -> None:
    """Have an app that runs close as it does by its own key, on any of some signals.

    It stays so until the event loop ends, since a second one must not cut short
    what the first began. The status is the one a shell gives such a command.
    """
    loop = asyncio.get_running_loop()
    for one in endings:
        loop.add_signal_handler(one, lambda by=one: app.exit(return_code=128 + by))

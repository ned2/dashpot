"""Assemble the dashboard around one collector and run it until it closes."""

from __future__ import annotations

import os
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from ..core.event_log import EventLog
from ..core.pydantic import build_deferred_models
from ..github.github import LatestRateLimit
from ..observation.collect import ObservationScheduler
from ..queries.pages import QuerySource
from ..repository.change_review import configure_change_reviewer
from ..repository.cleanup import (
    FinishedCheck,
    GitCleanupAdapter,
    GitFinishedCleanupAdapter,
)
from ..repository.fetch import remote_fetcher
from ..repository.worktree_launcher import configure_worktree_launcher
from ..sessions.session_panes import tmux_pane_switcher
from .app import DashpotApp
from .attendance import Attendance, tmux_attachment
from .endings import ENDINGS
from .key_actions import DEFAULT_KEYS
from .key_settings import configure_keys

if TYPE_CHECKING:
    from .code_map_screen import CheckoutFinder
    from .mapped_checkout import MappedCheckout


def harness_check() -> bool | None:
    """Whether any harness is integrated; ``None`` when that could not be told."""
    # Loaded by the pool thread that asks, so the dashboard opens without it.
    from ..sessions.integrate import any_harness_integrated

    return any_harness_integrated()


def checkout_finder(timeout: float) -> CheckoutFinder:
    """What finds a checkout for the Code Map, with its imports and editor to come."""

    def find(place: Path | None) -> MappedCheckout:
        # Loaded by the pool thread that looks, once the Code Map is first shown.
        from .mapped_checkout import find_checkout

        return find_checkout(place, os.environ, timeout)

    return find


def _tell(line: str) -> None:
    """Print a line where there still is a terminal, which may be why the run ended."""
    with suppress(OSError):
        print(line, flush=True)


def run_dashboard(
    collector: ObservationScheduler,
    sources: Mapping[str, QuerySource],
    *,
    rate_limit: LatestRateLimit | None,
    refresh_seconds: float,
    query_refresh_seconds: float,
    unattended_seconds: float | None,
    timeout: float,
    event_log: EventLog | None,
    default_keys: bool = False,
) -> int:
    """Open the dashboard on ``collector`` and return the status its run ends with.

    ``rate_limit`` is the reading the Query Sources share, which Runtime
    Stats shows, or ``None`` when no Query Source reads GitHub.
    ``query_refresh_seconds`` paces the Query Sources that ask GitHub; the
    others keep the local period. ``unattended_seconds`` is how long without a
    key or mouse event pauses the automatic GitHub refreshes, or ``None`` when
    no Query Source reads GitHub and nothing needs pausing.
    ``default_keys`` opens it on the built-in keys, whatever the settings say.
    """
    # The dashboard's modules define models that its thread pools share.
    build_deferred_models()
    # Inside tmux, a detached session also shows nobody watching.
    attendance = (
        Attendance(
            idle_seconds=unattended_seconds,
            probe=tmux_attachment(os.environ, timeout),
        )
        if unattended_seconds is not None
        else None
    )
    finished = FinishedCheck.asking_github(timeout, latest_rate_limit=rate_limit)
    dashboard = DashpotApp(
        collector,
        sources=sources,
        event_log=event_log,
        git_timeout=timeout,
        rate_limit=rate_limit,
        attendance=attendance,
        refresh_seconds=refresh_seconds,
        query_refresh_seconds=query_refresh_seconds,
        fetcher=remote_fetcher(timeout),
        cleaner=GitCleanupAdapter(timeout, finished),
        finished_cleaner=GitFinishedCleanupAdapter(timeout, finished),
        launcher_configuration=configure_worktree_launcher(timeout),
        reviewer=configure_change_reviewer(os.environ, timeout),
        effective_keys=(DEFAULT_KEYS if default_keys else configure_keys()),
        pane_shower=tmux_pane_switcher(os.environ, timeout),
        harness_check=harness_check,
        find_checkout=checkout_finder(timeout),
        endings=ENDINGS,
    )
    try:
        dashboard.run()
    finally:
        # Where the app never came to do it itself.
        dashboard.code_map_screen.close()
        # Interpreter exit waits for these without a word of its own.
        for command in dashboard.running_commands.awaited():
            _tell(
                f"Waiting for {command.name} to finish before Dashpot exits; it, "
                f"and each command after it, may take up to {command.timeout:g}s."
            )
        # Quitting while finished Worktrees were being removed ends that after
        # the one in progress; its outcomes had nowhere left to be shown.
        dashboard.finished_cleanups.settle(_tell)
    # Textual prints the traceback of a handler that raised and returns
    # from ``run`` with return code 1 rather than raising, so the crash
    # reaches the shell and ``process.end`` only through this status.
    return dashboard.return_code or 0

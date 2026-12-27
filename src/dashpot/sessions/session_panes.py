"""Show the tmux pane an Agent Session's Host Process runs in, on explicit request.

The pane is found when it is asked for and never stored: the recorded Host
Process is observed again, its controlling terminal is matched with those of
the tmux server's panes, and only a single match is shown. Showing a pane
sends the agent no input and changes no Agent Session, Agent Run or Issue
Binding (ADR 0198).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..core.commands import (
    CommandError,
    CommandRunner,
    nonzero_exit_fails,
    run_command,
)
from ..core.errors import DashpotError
from ..core.model import AgentRun
from .harnesses import adapter
from .processes import (
    ProcessLookup,
    ProcessPresent,
    ProcessUnobservable,
    TerminalLookup,
    host_process_lookup,
    process_terminal,
    recorded_process_lookup,
)

PaneShower = Callable[[AgentRun], None]

PANE_ID = re.compile(r"%\d+")
# The session name is last because it alone may hold a space. A pane without
# a terminal would leave an empty field, so it is written as ``-``.
PANE_FORMAT = (
    "#{?pane_tty,#{pane_tty},-} #{pane_dead} #{pane_active} #{pane_id} #{window_id} "
    "#{session_id} #{window_active} #{session_attached} #{window_index} "
    "#{session_name}"
)
CLIENT_FORMAT = "#{pane_id} #{client_activity} #{session_id} #{client_name}"


class SessionPaneError(DashpotError):
    """Why a session's pane was not shown, for the dashboard to tell the person."""


@dataclass(frozen=True, slots=True)
class PanePlace:
    """One tmux session's view of a pane: a grouped session shares its windows."""

    terminal: str
    pane: str
    window: str
    session: str
    # Whether the pane is its window's active one. A window has one active
    # pane, whichever tmux session shows it.
    active: bool
    # Whether the pane's window is the one the tmux session currently shows.
    current: bool
    # How many clients are attached to the tmux session.
    attached: int
    label: str

    @property
    def target(self) -> str:
        """The exact tmux target, leaving tmux no session or window to choose."""
        return f"{self.session}:{self.window}.{self.pane}"


@dataclass(frozen=True, slots=True)
class DashboardClient:
    """The tmux client showing the dashboard, and the tmux session it is attached to."""

    name: str
    session: str


@dataclass(frozen=True, slots=True)
class SessionPaneSwitcher:
    """Switch the dashboard's tmux client to the pane running an Agent Session."""

    # The dashboard's own pane, or ``None`` outside tmux.
    pane: str | None
    timeout: float = 10
    runner: CommandRunner = run_command
    lookup: ProcessLookup = host_process_lookup
    terminal: TerminalLookup = process_terminal

    def __call__(self, run: AgentRun) -> None:
        """Show the one pane running ``run``'s session, or say why none is shown."""
        if self.pane is None:
            raise SessionPaneError(
                "Dashpot is not running inside tmux, so it cannot show a tmux pane"
            )
        terminal = self.session_terminal(run)
        client = self.dashboard_client(self.pane)
        place = choose_place(self.places(terminal), client)
        # The pane may have closed since it was listed. tmux never gives its
        # id to another, so the switch then fails rather than going astray.
        self.tmux("switch-client", "-c", client.name, "-t", place.target)

    def session_terminal(self, run: AgentRun) -> str:
        """The terminal of the session's recorded Host Process, proved still that process."""
        process = run.host_process
        if process is None:
            raise SessionPaneError("This session has no recorded Host Process")
        observed = recorded_process_lookup(self.lookup, process.pid_namespace)(
            process.pid
        )
        if isinstance(observed, ProcessUnobservable):
            raise unobservable(process.pid, observed.reason)
        if (
            not isinstance(observed, ProcessPresent)
            or observed.identity.started_at != process.started_at
        ):
            raise host_process_gone(process.pid)
        if adapter(run.harness).serves_clients(observed.identity):
            raise SessionPaneError(
                f"This session runs on a shared {run.harness} server "
                f"(pid {process.pid}), which does not say which terminal shows it"
            )
        terminal = self.terminal(process.pid)
        if isinstance(terminal, ProcessUnobservable):
            raise unobservable(process.pid, terminal.reason)
        # The terminal is read with the start time beside it, so a pid reused
        # since the lookup above is caught here too.
        if terminal is None or terminal.started_at != process.started_at:
            raise host_process_gone(process.pid)
        if terminal.path is None:
            raise SessionPaneError(
                f"The session's Host Process (pid {process.pid}) has no terminal"
            )
        return terminal.path

    def dashboard_client(self, pane: str) -> DashboardClient:
        """The client that shows the dashboard's pane and was used last.

        tmux would choose a client itself, and in a grouped session it can
        choose another person's, so the one to move is always named.
        """
        showing: list[tuple[int, DashboardClient]] = []
        for line in self.tmux("list-clients", "-F", CLIENT_FORMAT):
            fields = line.split(" ", 3)
            if len(fields) == 4 and fields[0] == pane and fields[1].isdigit():
                showing.append((int(fields[1]), DashboardClient(fields[3], fields[2])))
        latest = max((activity for activity, _ in showing), default=None)
        candidates = [client for activity, client in showing if activity == latest]
        if not candidates:
            raise SessionPaneError("No tmux client is showing this dashboard")
        if len(candidates) > 1:
            raise SessionPaneError(
                "Several tmux clients show this dashboard and Dashpot cannot tell "
                "which one to switch"
            )
        return candidates[0]

    def places(self, terminal: str) -> tuple[PanePlace, ...]:
        """Every place of the one live pane on ``terminal``."""
        listed = (
            pane_place(line)
            for line in self.tmux("list-panes", "-a", "-F", PANE_FORMAT)
        )
        places = tuple(
            place
            for place in listed
            if place is not None and place.terminal == terminal
        )
        panes = {place.pane for place in places}
        if not panes:
            raise SessionPaneError(
                f"No pane on this tmux server runs the session (terminal {terminal})"
            )
        if len(panes) > 1:
            raise SessionPaneError(
                f"More than one tmux pane reports the session's terminal {terminal}"
            )
        return places

    def tmux(self, *args: str) -> Sequence[str]:
        """The output lines of one tmux command, or why it failed."""
        try:
            # tmux answers the same from any directory, and the root always
            # exists, while a removed Worktree takes the working one away.
            with nonzero_exit_fails(SessionPaneError):
                result = self.runner(("tmux", *args), Path("/"), self.timeout)
        except (CommandError, OSError) as exc:
            raise SessionPaneError(f"tmux {args[0]} could not run: {exc}") from exc
        if result.returncode:
            detail = " ".join((result.stderr or result.stdout).split())[:500]
            raise SessionPaneError(
                f"tmux {args[0]} exited {result.returncode}: {detail}"
            )
        return result.stdout.splitlines()


def unobservable(pid: int, reason: str) -> SessionPaneError:
    """The refusal for a Host Process nothing is known about."""
    return SessionPaneError(
        f"The session's Host Process (pid {pid}) cannot be observed: {reason}"
    )


def host_process_gone(pid: int) -> SessionPaneError:
    """The refusal for a Host Process that ended, whoever holds its pid now."""
    return SessionPaneError(f"The session's Host Process (pid {pid}) is gone")


def pane_place(line: str) -> PanePlace | None:
    """Read one listed pane; a dead one, whose terminal may be reused, is none."""
    fields = line.split(" ", 9)
    if len(fields) < 10 or fields[1] != "0" or not fields[7].isdigit():
        return None
    (
        terminal,
        _dead,
        active,
        pane,
        window,
        session,
        current,
        attached,
        index,
        name,
    ) = fields
    return PanePlace(
        terminal=terminal,
        pane=pane,
        window=window,
        session=session,
        active=active == "1",
        current=current == "1",
        attached=int(attached),
        label=f"{name}:{index}",
    )


def choose_place(places: Sequence[PanePlace], client: DashboardClient) -> PanePlace:
    """Choose the tmux session to show the pane in without moving its other clients.

    A window has one active pane wherever it is shown, so a pane that is not
    active is not selected while a client of another tmux session is on its
    window. A tmux session has one current window for all its clients, so the
    dashboard's own comes first, then one already showing the window, then
    one nobody is attached to.
    """
    watched = [
        place
        for place in places
        if place.session != client.session and place.attached and place.current
    ]
    if not watched or places[0].active:
        for suits in (
            lambda place: place.session == client.session,
            lambda place: place.current,
            lambda place: place.attached == 0,
        ):
            for place in places:
                if suits(place):
                    return place
    raise SessionPaneError(
        f"The session's pane is in tmux window {(watched or places)[0].label}, and "
        "showing it here would change what another attached client sees"
    )


def tmux_pane_switcher(
    environ: Mapping[str, str], timeout: float
) -> SessionPaneSwitcher:
    """The switcher for a dashboard started with ``environ``."""
    pane = environ.get("TMUX_PANE", "")
    inside = bool(environ.get("TMUX")) and PANE_ID.fullmatch(pane) is not None
    return SessionPaneSwitcher(pane if inside else None, timeout)

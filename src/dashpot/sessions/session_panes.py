"""Show the tmux pane an Agent Session is in, on explicit request.

The pane is found when it is asked for and never stored. The recorded Host
Process is observed again, its controlling terminal is matched with those of
the tmux server's panes, and only a single match is shown (ADR 0198). An
OpenCode session's Host Process is a server, so the terminal is instead that
of a client whose Displayed-Session Record names the session (ADR 0220).
Showing a pane sends the agent no input and changes no Agent Session, Agent
Run or Issue Binding.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..core.commands import CommandRunner, run_command
from ..core.errors import DashpotError
from ..core.given_paths import GivenPathError
from ..core.harness_names import HARNESS_DISPLAY
from ..core.model import AgentRun
from ..core.tmux import DashboardClient, Tmux, enclosing_pane
from .displayed_sessions import displayed_sessions_directory, fresh_displayed_sessions
from .harnesses import adapter
from .processes import (
    ProcessLookup,
    ProcessPresent,
    ProcessUnobservable,
    TerminalLookup,
    host_process_lookup,
    pid_namespace,
    process_terminal,
    recorded_process_lookup,
)

PaneShower = Callable[[AgentRun], None]

# The session name is last because it alone may hold a space. A pane without
# a terminal would leave an empty field, so it is written as ``-``.
PANE_FORMAT = (
    "#{?pane_tty,#{pane_tty},-} #{pane_dead} #{pane_active} #{pane_id} #{window_id} "
    "#{session_id} #{window_active} #{session_attached} #{window_index} "
    "#{pane_index} #{session_name}"
)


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
    # The tmux session and window as a person names them, and the pane's
    # place in that window.
    label: str
    index: int

    @property
    def target(self) -> str:
        """The exact tmux target, leaving tmux no session or window to choose."""
        return f"{self.session}:{self.window}.{self.pane}"


@dataclass(frozen=True, slots=True)
class SessionPaneSwitcher:
    """Switch the dashboard's tmux client to the pane an Agent Session is in."""

    # The dashboard's own pane, or ``None`` outside tmux.
    pane: str | None
    timeout: float = 10
    runner: CommandRunner = run_command
    lookup: ProcessLookup = host_process_lookup
    terminal: TerminalLookup = process_terminal
    # Where terminal clients keep their Displayed-Session Records; by default
    # found when a session needs them, so that a directory that cannot be
    # found refuses that session alone and never stops the dashboard opening.
    displayed: Path | None = None

    def __call__(self, run: AgentRun) -> None:
        """Show the one pane ``run``'s session is in, or say why none is shown."""
        if self.pane is None:
            raise SessionPaneError(
                "Dashpot is not running inside tmux, so it cannot show a tmux pane"
            )
        tmux = Tmux(self.timeout, self.runner)
        if adapter(run.harness).records_displayed_sessions:
            terminals = self.displaying_terminals(run)
            client = tmux.dashboard_client(self.pane)
            panes = places_of(
                tmux,
                terminals,
                "No pane on this tmux server shows the session: its "
                f"{HARNESS_DISPLAY[run.harness]} terminal is {', '.join(terminals)}",
            )
            places = choose_displaying_pane(panes, terminals, client)
        else:
            terminal = self.session_terminal(run)
            client = tmux.dashboard_client(self.pane)
            (places,) = places_of(
                tmux,
                (terminal,),
                f"No pane on this tmux server runs the session (terminal {terminal})",
            )
        place = choose_place(places, client)
        # The pane may have closed since it was listed. tmux never gives its
        # id to another, so the switch then fails rather than going astray.
        tmux.lines("switch-client", "-c", client.name, "-t", place.target)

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

    def displaying_terminals(self, run: AgentRun) -> tuple[str, ...]:
        """The terminal of each client proved to display the session just now.

        A client's record counts while the client keeps it fresh and is the
        very process it names, of this command's PID namespace, in the
        foreground of a terminal. Whatever fails that may show another
        session by now, or nothing.
        """
        try:
            records = fresh_displayed_sessions(
                self.displayed or displayed_sessions_directory()
            )
        except (OSError, GivenPathError) as exc:
            raise SessionPaneError(
                f"Cannot read which session each {HARNESS_DISPLAY[run.harness]} "
                f"terminal shows: {exc}"
            ) from exc
        terminals: dict[str, None] = {}
        hidden: SessionPaneError | None = None
        for record in records:
            if run.session_id is None or not record.displays(run.session_id):
                continue
            observed = (
                self.terminal(record.pid)
                if record.pid_namespace == pid_namespace()
                else ProcessUnobservable(record.pid, "isolated-namespace")
            )
            if isinstance(observed, ProcessUnobservable):
                hidden = SessionPaneError(
                    f"The {HARNESS_DISPLAY[run.harness]} terminal that reports "
                    f"showing this session (pid {record.pid}) cannot be observed: "
                    f"{observed.reason}"
                )
            elif (
                observed is not None
                and observed.started_at == record.started_at
                and observed.foreground
                and observed.path is not None
            ):
                terminals[observed.path] = None
        if not terminals:
            raise hidden or SessionPaneError(
                f"No {HARNESS_DISPLAY[run.harness]} terminal reports showing this "
                f"session. If one does, run `dashpot integrate {run.harness}`"
            )
        return tuple(terminals)


def places_of(
    tmux: Tmux, terminals: Collection[str], refusal: str
) -> tuple[tuple[PanePlace, ...], ...]:
    """Every place of the one live pane on each terminal that has one, pane by pane.

    ``refusal`` says that no pane is on any of them.
    """
    panes: dict[str, list[PanePlace]] = {}
    for line in tmux.lines("list-panes", "-a", "-F", PANE_FORMAT):
        place = pane_place(line)
        if place is not None and place.terminal in terminals:
            panes.setdefault(place.pane, []).append(place)
    if not panes:
        raise SessionPaneError(refusal)
    found = [places[0].terminal for places in panes.values()]
    for terminal in found:
        if found.count(terminal) > 1:
            raise SessionPaneError(
                f"More than one tmux pane reports the session's terminal {terminal}"
            )
    return tuple(tuple(places) for places in panes.values())


def choose_displaying_pane(
    panes: Sequence[tuple[PanePlace, ...]],
    terminals: Sequence[str],
    client: DashboardClient,
) -> tuple[PanePlace, ...]:
    """Choose among the panes of the ``terminals`` that each display the session.

    The only terminal's is chosen, or the only one in the dashboard's own
    tmux session. None is wrong otherwise, but which one is wanted is not
    known: a terminal in no pane of this server may be the one.
    """
    if len(terminals) == 1:
        return panes[0]
    beside = [
        places
        for places in panes
        if any(place.session == client.session for place in places)
    ]
    if len(beside) == 1:
        return beside[0]
    named = {
        places[0].terminal: f"{places[0].label}.{places[0].index}" for places in panes
    }
    raise SessionPaneError(
        f"{len(terminals)} terminals show this session, and Dashpot cannot tell "
        "which one you want: "
        + ", ".join(named.get(terminal, terminal) for terminal in terminals)
    )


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
    fields = line.split(" ", 10)
    if (
        len(fields) < 11
        or fields[1] != "0"
        or not (fields[7].isdigit() and fields[9].isdigit())
    ):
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
        window_index,
        pane_index,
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
        label=f"{name}:{window_index}",
        index=int(pane_index),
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
    return SessionPaneSwitcher(enclosing_pane(environ), timeout)

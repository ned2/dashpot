"""Ask the tmux server Dashpot runs inside, and pass it outside text literally."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .commands import CommandError, CommandRunner, nonzero_exit_fails, run_command
from .errors import DashpotError

PANE_ID = re.compile(r"%\d+")
CLIENT_FORMAT = "#{pane_id} #{client_activity} #{session_id} #{client_name}"


class TmuxError(DashpotError):
    """A tmux command that failed, or a tmux client that cannot be told."""


def enclosing_pane(environ: Mapping[str, str]) -> str | None:
    """The tmux pane a process started with ``environ`` runs in, or none outside tmux."""
    pane = environ.get("TMUX_PANE", "")
    inside = bool(environ.get("TMUX")) and PANE_ID.fullmatch(pane) is not None
    return pane if inside else None


def literal_text(text: str) -> str:
    """Escape ``text`` for a tmux argument that is expanded as a format.

    A starting directory (``-c``) and a window name (``-n``) are such
    arguments. tmux expands ``#`` in them, and separately reads a final
    semicolon of any argument as the end of the command, even without a shell.
    It leaves a run of ``#`` before ``[``, a style, as written, so that run
    is not doubled.
    """
    return literal_argument(re.sub(r"#+(?![#\[])", lambda run: run[0] * 2, text))


def literal_argument(text: str) -> str:
    """Escape ``text`` for a tmux argument that is not expanded, as a command's are not."""
    return text[:-1] + r"\;" if text.endswith(";") else text


@dataclass(frozen=True, slots=True)
class DashboardClient:
    """The tmux client showing the dashboard, and the tmux session it is attached to."""

    name: str
    session: str


@dataclass(frozen=True, slots=True)
class Tmux:
    """Run ``tmux`` against the server Dashpot runs inside, with one timeout."""

    timeout: float = 10
    runner: CommandRunner = run_command

    def lines(self, *args: str) -> Sequence[str]:
        """The output lines of one tmux command, or why it failed."""
        try:
            # tmux answers the same from any directory, and the root always
            # exists, while a removed Worktree takes the working one away.
            with nonzero_exit_fails(TmuxError):
                result = self.runner(("tmux", *args), Path("/"), self.timeout)
        except (CommandError, OSError) as exc:
            raise TmuxError(f"tmux {args[0]} could not run: {exc}") from exc
        if result.returncode:
            detail = " ".join((result.stderr or result.stdout).split())[:500]
            raise TmuxError(f"tmux {args[0]} exited {result.returncode}: {detail}")
        return result.stdout.splitlines()

    def open_window(
        self,
        pane: str,
        directory: Path,
        command: Sequence[str],
        name: str | None = None,
    ) -> None:
        """Run a command in a new window beside ``pane``, which stays if it fails."""
        # With no session named, tmux can open the window in another of a
        # group's sessions, and move the client attached to it.
        session = self.dashboard_client(pane).session
        named = () if name is None else ("-n", literal_text(name))
        self.lines(
            *("new-window", "-t", f"{session}:", "-c", literal_text(str(directory))),
            *named,
            # Several arguments, which tmux gives to no shell.
            *map(literal_argument, command),
            # In the same call, so that a command that fails at once cannot take
            # its window and its error away first.
            *(";", "set-option", "-p", "remain-on-exit", "failed"),
            # tmux's own line about the dead pane scrolls the first line of a
            # short error, the reason, out of sight. ``-q``: tmux 3.2 has no
            # such option.
            *(";", "set-option", "-pq", "remain-on-exit-format", ""),
        )

    def dashboard_client(self, pane: str) -> DashboardClient:
        """The client that shows the dashboard's ``pane`` and was used last.

        tmux would choose a client itself, and in a grouped session it can
        choose another person's, so the one to act for is always named
        ([ADR 0198](../../../docs/adr/0198-show-a-sessions-tmux-pane-on-explicit-key-press.md)).
        """
        showing: list[tuple[int, DashboardClient]] = []
        for line in self.lines("list-clients", "-F", CLIENT_FORMAT):
            fields = line.split(" ", 3)
            if len(fields) == 4 and fields[0] == pane and fields[1].isdigit():
                showing.append((int(fields[1]), DashboardClient(fields[3], fields[2])))
        latest = max((activity for activity, _ in showing), default=None)
        candidates = [client for activity, client in showing if activity == latest]
        if not candidates:
            raise TmuxError("No tmux client is showing this dashboard")
        if len(candidates) > 1:
            raise TmuxError(
                "Several tmux clients show this dashboard and Dashpot cannot tell "
                "which one is yours"
            )
        return candidates[0]

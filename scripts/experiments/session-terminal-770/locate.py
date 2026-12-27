"""PROTOTYPE for Issue #770: find the tmux pane showing a shared server's session.

Not part of Dashpot: nothing imports it, and it is kept only as the evidence
of the spike in ``docs/spikes/shared-server-session-terminal-spike.md``. It
answers for one conversation which terminal displays it now, from what each
harness's own client says about itself:

- ``codex``: a client whose ``tui.terminal_title`` ends with ``thread-id``
  writes the displayed thread's id into its terminal's title, which tmux keeps
  as ``pane_title``. A killed client leaves its title behind, so a title counts
  only while a Codex client is in the foreground of that pane's terminal, and
  only when that client must have written it: the thread is younger than the
  client, or the client was started to resume it. ``--trust-title`` drops the
  second condition, to measure what the title alone would answer;
- ``opencode``: ``presence/tui.js``, a TUI plugin, records the session its
  client displays under the client's pid and start time.

It prints the one pane as JSON, or says on standard error why it names none
and exits 1. ``--client`` also switches that tmux client to the pane.

    python locate.py --socket <tmux socket> codex <thread id>
    python locate.py --socket <tmux socket> --presence <dir> opencode <session id>
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

# Codex cuts a title item to 32 characters, the last three an ellipsis.
CODEX_ID_LENGTH = 29
TITLE_SEPARATOR = " | "
# The Codex commands that hold a terminal without being the interactive client.
CODEX_NOT_A_CLIENT = frozenset({"app-server", "exec", "e", "mcp-server", "review"})
# ``ps`` works a start time out from the uptime, to a whole second.
START_TIME_ERROR = 2.0


class NotLocatedError(Exception):
    """Why no single pane is named."""


@dataclass(frozen=True, slots=True)
class Pane:
    """One live pane of the tmux server."""

    pane: str
    window: str
    session: str
    terminal: str
    title: str


@dataclass(frozen=True, slots=True)
class Process:
    """One process, as ``ps`` shows it."""

    pid: int
    group: int
    foreground_group: int
    terminal: str
    started_at: str
    arguments: str

    @property
    def in_foreground(self) -> bool:
        """Whether the process is what its terminal shows, not a stopped job."""
        return self.group == self.foreground_group


def output(*args: str) -> str:
    """The output of one read-only command, in a locale and zone that never vary."""
    return subprocess.run(
        args,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
        env={**os.environ, "LC_ALL": "C.UTF-8", "TZ": "UTC"},
    ).stdout


def panes(socket: str) -> list[Pane]:
    """Every live pane; a grouped session lists its panes once here."""
    listed = output(
        *("tmux", "-S", socket, "list-panes", "-a", "-F"),
        "#{pane_dead} #{pane_id} #{window_id} #{session_id} #{pane_tty} #{pane_title}",
    )
    found: dict[str, Pane] = {}
    for line in listed.splitlines():
        fields = line.split(" ", 5)
        if len(fields) == 6 and fields[0] == "0":
            found.setdefault(fields[1], Pane(*fields[1:]))
    return list(found.values())


def processes(*selection: str) -> list[Process]:
    """The selected processes."""
    columns = ("pid", "pgid", "tpgid", "tty", "lstart", "args")
    selected = [part for column in columns for part in ("-o", f"{column}=")]
    found = []
    for line in output("ps", "-ww", *selection, *selected).splitlines():
        fields = line.split(maxsplit=9)
        if len(fields) == 10:
            pid, group, foreground, tty = fields[:4]
            started_at = " ".join(fields[4:9])
            found.append(
                Process(
                    int(pid),
                    int(group),
                    int(foreground),
                    f"/dev/{tty}",
                    started_at,
                    fields[9],
                )
            )
    return found


def is_codex_client(process: Process) -> bool:
    """Whether a process is an interactive Codex client."""
    words = process.arguments.split()
    return Path(words[0]).name == "codex" and not CODEX_NOT_A_CLIENT & set(words[1:])


def wrote_the_title(thread: str, client: Process) -> bool:
    """Whether no earlier client of the terminal can have left the thread's title.

    A thread id is a UUIDv7, which holds the time the thread was created. A
    title naming a thread younger than the client is not older than the
    client either.
    """
    if thread in client.arguments.split():
        return True
    identity = uuid.UUID(thread)
    if identity.version != 7:
        return False
    started = datetime.strptime(client.started_at, "%a %b %d %H:%M:%S %Y")
    created = (identity.int >> 80) / 1000
    return created >= started.replace(tzinfo=UTC).timestamp() - START_TIME_ERROR


def codex_panes(
    thread: str, listed: Iterable[Pane], trust_title: bool
) -> list[tuple[Pane, Process]]:
    """Each pane whose title ends with the thread's id and shows a live client."""
    shown = f"{thread[:CODEX_ID_LENGTH]}..."
    titled = [pane for pane in listed if pane.title.split(TITLE_SEPARATOR)[-1] == shown]
    found = []
    for pane in titled:
        clients = [
            process
            for process in processes("-t", pane.terminal.removeprefix("/dev/"))
            if process.in_foreground and is_codex_client(process)
        ]
        if not clients:
            continue
        if not trust_title and not wrote_the_title(thread, clients[0]):
            raise NotLocatedError(
                f"The title of {pane.pane} may be a leftover: its Codex client "
                "started after this conversation"
            )
        found.append((pane, clients[0]))
    if titled and not found:
        raise NotLocatedError("The title is a leftover: no Codex client runs there")
    return found


def opencode_panes(
    session: str, listed: Iterable[Pane], presence: Path
) -> list[tuple[Pane, Process]]:
    """Each pane whose client says it displays the session, proved still that client."""
    by_terminal = {pane.terminal: pane for pane in listed}
    found = []
    for path in sorted(presence.glob("*.json")):
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if session not in (record["sessionID"], record["rootID"]):
            continue
        for process in processes("-p", str(record["pid"])):
            if (
                process.started_at == record["startedAt"]
                and process.in_foreground
                and process.terminal in by_terminal
            ):
                found.append((by_terminal[process.terminal], process))
    return found


def locate(arguments: argparse.Namespace) -> tuple[Pane, Process]:
    """The one pane showing the conversation, or why there is none."""
    listed = panes(arguments.socket)
    if arguments.harness == "codex":
        found = codex_panes(arguments.conversation, listed, arguments.trust_title)
    else:
        found = opencode_panes(arguments.conversation, listed, arguments.presence)
    if not found:
        raise NotLocatedError("No pane says it shows this conversation")
    if len({pane.pane for pane, _ in found}) > 1:
        names = ", ".join(pane.pane for pane, _ in found)
        raise NotLocatedError(f"Several panes show this conversation: {names}")
    return found[0]


def main() -> int:
    """Print the pane, and switch a client to it when one is named."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True)
    parser.add_argument("--presence", type=Path, default=Path("/nonexistent"))
    parser.add_argument("--trust-title", action="store_true")
    parser.add_argument("--client")
    parser.add_argument("harness", choices=("codex", "opencode"))
    parser.add_argument("conversation")
    arguments = parser.parse_args()
    try:
        pane, process = locate(arguments)
    except NotLocatedError as error:
        print(error, file=sys.stderr)
        return 1
    print(json.dumps({"pane": pane.pane, "tty": pane.terminal, "pid": process.pid}))
    if arguments.client:
        target = f"{pane.session}:{pane.window}.{pane.pane}"
        output(
            *("tmux", "-S", arguments.socket, "switch-client"),
            *("-c", arguments.client, "-t", target),
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())

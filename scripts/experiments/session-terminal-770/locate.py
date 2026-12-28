"""PROTOTYPE for Issue #770: find the tmux pane showing a shared server's session.

Not part of Dashpot: nothing imports it, and it is kept only as the evidence
of the spike in ``docs/spikes/shared-server-session-terminal-spike.md``. It
answers for one conversation which terminal displays it now, from what each
harness's own client says about itself:

- ``codex``: a client whose ``tui.terminal_title`` ends with ``thread-id``
  writes the displayed thread's id into its terminal's title, which tmux keeps
  as ``pane_title``. A killed or suspended client leaves its title behind, so a
  title counts only while a Codex client is in the foreground of that pane's
  terminal, and by one of three rules:

  - by default, when no *earlier* client can have left it: the thread is
    younger than the client, or the client was started to resume it, and no
    other Codex client is on the terminal. This **can name a wrong pane**: a
    later client, since killed, can have left it;
  - ``--writer``: when the tmux hook of ``title-writer.sh`` recorded that this
    very client wrote it;
  - ``--trust-title``: always, to measure what the title alone would answer;

- ``opencode``: ``presence/tui.js``, a TUI plugin, records the session its
  client displays under the client's pid and start time, and keeps the record
  fresh. ``--server`` instead takes the terminal of a ``--standalone`` private
  server's parent, to measure what that alone would answer; it does not say
  which session the parent displays.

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
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

# Codex cuts a title item to 32 characters, the last three an ellipsis.
CODEX_ID_LENGTH = 29
TITLE_SEPARATOR = " | "
# The commands of Codex 0.180.0 that are not the interactive client, which
# ``agents``, ``resume``, ``fork`` and no command at all are.
CODEX_NOT_A_CLIENT = frozenset(
    [
        "a",
        "app",
        "app-server",
        "apply",
        "archive",
        "cloud",
        "completion",
        "debug",
        "delete",
        "doctor",
        "e",
        "exec",
        "exec-server",
        "execpolicy",
        "features",
        "git-credential",
        "help",
        "login",
        "logout",
        "mcp",
        "mcp-server",
        "migrate-nfs-db",
        "migrate-rollouts",
        "plugin",
        "queue",
        "remote-control",
        "responses-api-proxy",
        "review",
        "sandbox",
        "tcp-tunnel",
        "unarchive",
        "update",
    ]
)
# The options that take the next word as their value.
CODEX_VALUE_OPTIONS = frozenset(
    [
        "-c",
        "--config",
        "--enable",
        "--disable",
        "--remote",
        "--remote-auth-token-env",
        "--env",
        "-i",
        "--image",
        "-m",
        "--model",
        "--local-provider",
        "-p",
        "--profile",
        "-s",
        "--sandbox",
        "-C",
        "--cd",
        "--add-dir",
        "-a",
        "--ask-for-approval",
    ]
)
# How long a presence record may go untouched; its plugin touches it every 250 ms.
FRESH_SECONDS = 2.0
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
    writer: str
    title: str


@dataclass(frozen=True, slots=True)
class Process:
    """One process, as ``ps`` shows it."""

    pid: int
    parent: int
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
        "#{pane_dead}\t#{pane_id}\t#{window_id}\t#{session_id}\t#{pane_tty}\t"
        "#{@title_writer}\t#{pane_title}",
    )
    found: dict[str, Pane] = {}
    for line in listed.splitlines():
        fields = line.split("\t", 6)
        if len(fields) == 7 and fields[0] == "0":
            found.setdefault(fields[1], Pane(*fields[1:]))
    return list(found.values())


def processes(*selection: str) -> list[Process]:
    """The selected processes."""
    columns = ("pid", "ppid", "pgid", "tpgid", "tty", "lstart", "args")
    selected = [part for column in columns for part in ("-o", f"{column}=")]
    found = []
    for line in output("ps", "-ww", *selection, *selected).splitlines():
        fields = line.split(maxsplit=10)
        if len(fields) == 11:
            pid, parent, group, foreground, tty = fields[:5]
            started_at = " ".join(fields[5:10])
            found.append(
                Process(
                    int(pid),
                    int(parent),
                    int(group),
                    int(foreground),
                    f"/dev/{tty}",
                    started_at,
                    fields[10],
                )
            )
    return found


def codex_command(process: Process) -> list[str]:
    """A Codex process's words from its command or prompt on, its options dropped.

    ``ps`` joins the arguments, so a prompt is only known by its first word:
    one that begins with a command's name is taken for that command, and names
    no pane.
    """
    words = process.arguments.split()[1:]
    kept = []
    while words:
        word = words.pop(0)
        if word in CODEX_VALUE_OPTIONS:
            words = words[1:]
        elif not word.startswith("-"):
            kept.append(word)
    return kept


def is_codex_client(process: Process) -> bool:
    """Whether a process is an interactive Codex client."""
    if Path(process.arguments.split()[0]).name != "codex":
        return False
    return not CODEX_NOT_A_CLIENT & set(codex_command(process)[:1])


def no_earlier_client_left_it(thread: str, client: Process) -> bool:
    """Whether no earlier client of the terminal can have left the thread's title.

    A thread id is a UUIDv7, which holds the time the thread was created. A
    title naming a thread younger than the client is not older than the
    client either. It can still be a later client's.
    """
    if codex_command(client)[:2] == ["resume", thread]:
        return True
    identity = uuid.UUID(thread)
    if identity.version != 7:
        return False
    started = datetime.strptime(client.started_at, "%a %b %d %H:%M:%S %Y")
    created = (identity.int >> 80) / 1000
    return created >= started.replace(tzinfo=UTC).timestamp() - START_TIME_ERROR


def is_recorded_writer(pane: Pane, client: Process) -> bool:
    """Whether the tmux hook saw this client write the id the title ends with."""
    started_at = client.started_at.replace(" ", "_")
    cut = pane.title.split(TITLE_SEPARATOR)[-1]
    return pane.writer.split() == [str(client.group), started_at, cut]


def codex_panes(
    thread: str, listed: Iterable[Pane], rule: str
) -> list[tuple[Pane, Process]]:
    """Each pane whose title ends with the thread's id and shows a live client."""
    shown = f"{thread[:CODEX_ID_LENGTH]}..."
    titled = [pane for pane in listed if pane.title.split(TITLE_SEPARATOR)[-1] == shown]
    found = []
    refused = []
    for pane in titled:
        clients = [
            process
            for process in processes("-t", pane.terminal.removeprefix("/dev/"))
            if is_codex_client(process)
        ]
        front = [process for process in clients if process.in_foreground]
        if not front:
            refused.append(f"The title of {pane.pane} is a leftover: no client there")
        elif rule == "writer" and not is_recorded_writer(pane, front[0]):
            refused.append(f"The title of {pane.pane} was not written by its client")
        elif rule == "age" and len(clients) > 1:
            refused.append(f"Several Codex clients are on the terminal of {pane.pane}")
        elif rule == "age" and not no_earlier_client_left_it(thread, front[0]):
            refused.append(
                f"The title of {pane.pane} may be a leftover: its Codex client "
                "started after this conversation"
            )
        else:
            found.append((pane, front[0]))
    if refused and not found:
        raise NotLocatedError("; ".join(refused))
    return found


def opencode_panes(
    session: str, listed: Iterable[Pane], presence: Path
) -> list[tuple[Pane, Process]]:
    """Each pane whose client says it displays the session, proved still that client."""
    by_terminal = {pane.terminal: pane for pane in listed}
    found = []
    for path in sorted(presence.glob("*.json")):
        try:
            if time.time() - path.stat().st_mtime > FRESH_SECONDS:
                continue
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


def parent_panes(server: int, listed: Iterable[Pane]) -> list[tuple[Pane, Process]]:
    """The pane of the client that started a ``--standalone`` private server."""
    by_terminal = {pane.terminal: pane for pane in listed}
    return [
        (by_terminal[client.terminal], client)
        for process in processes("-p", str(server))
        for client in processes("-p", str(process.parent))
        if Path(client.arguments.split()[0]).name == "opencode"
        and client.in_foreground
        and client.terminal in by_terminal
    ]


def locate(arguments: argparse.Namespace) -> tuple[Pane, Process]:
    """The one pane showing the conversation, or why there is none."""
    listed = panes(arguments.socket)
    if arguments.harness == "codex":
        found = codex_panes(arguments.conversation, listed, arguments.rule)
    elif arguments.server:
        found = parent_panes(arguments.server, listed)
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
    parser.add_argument("--server", type=int)
    rules = parser.add_mutually_exclusive_group()
    rules.add_argument(
        "--trust-title", action="store_const", const="title", dest="rule"
    )
    rules.add_argument("--writer", action="store_const", const="writer", dest="rule")
    parser.set_defaults(rule="age")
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

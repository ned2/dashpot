"""PROTOTYPE for Issue #776: find the tmux pane whose Codex status line shows a thread.

Not part of Dashpot: nothing imports it but the sampler beside it, and it is
kept only as the evidence of the spike in
``docs/spikes/codex-status-line-terminal-spike.md``.

A Codex client whose ``tui.status_line`` holds ``thread-id`` draws the id of
the thread it displays under its composer. This reads that line with ``tmux
capture-pane``, and names a pane only when

- one interactive Codex client is in the foreground of the pane's terminal, has
  given the terminal to no program of its own, and is the same process, by pid
  and start time, before and after the capture;
- the bottom of the screen has the shape of a live composer: a prompt row, the
  cursor in it, one separator above it and one below, and under that the status
  line and at most one row of hints;
- the item at the configured place of that status line is a whole thread id.

It reads no Codex configuration: ``--items`` says what ``tui.status_line``
holds, in order. Whatever else is on the screen, ids included, is never
evidence. Even so a capture says what the screen *holds*, not which process
drew it, so between a client's coming to the foreground and its first frame
the line can be an earlier client's. ``--reads`` asks for several agreeing
captures and ``--age`` refuses a client that has only just started, which make
that rarer and do not rule it out. ``--challenge`` widens the pane by a column
and waits for a frame drawn to the new width; it changes the person's terminal,
and is here only to measure whether it closes that gap.

    python status_line.py --socket <tmux socket> <thread id>
    python status_line.py --socket <tmux socket> --all
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "session-terminal-770"))
import locate  # ty: ignore[import-not-found]  # found by the path set above

THREAD_ID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
)
SEPARATOR = " · "
PROMPT = re.compile(r"[\u203a»!](?: |$)")
# Codex wraps a long status line over at most four rows and cuts the rest.
STATUS_ROWS = 4
# A hint row under the status line; anything else there is not known.
HINT = re.compile(
    r"  (?:← for agents|\? for shortcuts|esc to interrupt|\? / esc close"
    r"|tab to queue|Side from main thread|\s+⚠ )"
)
# What `capture-pane -e` adds to the text: colours, links and character sets.
COLOUR = re.compile(r"\x1b\[([0-9;:]*)m")
ESCAPE = re.compile(r"\x1b\[[0-9;:]*m|\x1b\]8;.*?(?:\x1b\\|\x07)|[\x0e\x0f]")
PANE = (
    "#{pane_id}\t#{pane_tty}\t#{pane_dead}\t#{pane_width}\t#{pane_height}\t"
    "#{cursor_x}\t#{cursor_y}\t#{cursor_flag}\t#{alternate_on}\t#{pane_in_mode}"
)


class NotReadError(Exception):
    """Why a pane's screen names no thread."""


@dataclass(frozen=True, slots=True)
class Screen:
    """What tmux holds of one pane at one moment: its rows and its cursor."""

    pane: str
    terminal: str
    width: int
    height: int
    cursor_row: int
    cursor_shown: bool
    alternate: bool
    in_mode: bool
    rows: tuple[str, ...]
    # Whether each row begins on a coloured background, as a composer's do.
    filled: tuple[bool, ...]


def tmux(socket: str, *args: str) -> str:
    """The output of one command to the tmux server."""
    return subprocess.run(
        ("tmux", "-S", socket, *args),
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    ).stdout


def background_after(text: str, filled: bool) -> bool:
    """Whether a coloured background is set after some text, given one before it."""
    for found in COLOUR.finditer(text):
        codes: list[str] = str(found[1]).replace(":", ";").split(";")
        while codes:
            code = codes.pop(0)
            if code in ("38", "48", "58"):
                filled = filled or code == "48"
                codes = codes[2:] if codes[:1] == ["5"] else codes[4:]
            elif code in ("", "0", "49"):
                filled = False
            elif re.fullmatch(r"4[0-7]|10[0-7]", code):
                filled = True
    return filled


def drawn(text: str, height: int) -> tuple[tuple[str, ...], tuple[bool, ...]]:
    """The plain rows of an escaped capture, and which begin on a background."""
    rows: list[str] = []
    filled: list[bool] = []
    background = False
    for row in text.split("\n")[:height]:
        start = re.match(r"(?:\x1b\[[0-9;:]*m)*", row)
        filled.append(background_after(start[0] if start else "", background))
        background = background_after(row, background)
        rows.append(ESCAPE.sub("", row).rstrip())
    return tuple(rows), tuple(filled)


def screens(socket: str, panes: Sequence[str]) -> Iterator[Screen]:
    """Each pane's screen and cursor, taken by tmux in one command sequence."""
    for pane in panes:
        taken = tmux(
            socket,
            *("display-message", "-p", "-t", pane, PANE, ";"),
            *("capture-pane", "-e", "-p", "-t", pane),
        )
        head, _, text = taken.partition("\n")
        fields = head.split("\t")
        if len(fields) != 10 or fields[2] != "0":
            continue
        rows, filled = drawn(text, int(fields[4]))
        yield Screen(
            pane=fields[0],
            terminal=fields[1],
            width=int(fields[3]),
            height=int(fields[4]),
            cursor_row=int(fields[6]),
            cursor_shown=fields[7] == "1",
            alternate=fields[8] == "1",
            in_mode=fields[9] != "0",
            rows=rows,
            filled=filled,
        )


def composer_rows(screen: Screen) -> tuple[int, int]:
    """The first and last row of the lowest composer on the screen.

    Codex draws a rule above and below it, or, where the terminal told it the
    background colour, fills its rows and draws none. Text in a composer is
    indented and cannot clear its background, so it makes neither, nor a prompt.
    """
    rule = "─" * screen.width
    rules = [row for row, text in enumerate(screen.rows) if text == rule]
    fills = [row for row, filled in enumerate(screen.filled) if filled]
    if len(rules) > 1 and rules[-1] > max(fills, default=-1):
        return rules[-2] + 1, rules[-1] - 1
    if fills:
        # A menu above the composer is filled too, so look for the lowest prompt.
        row = last = fills[-1]
        while row and screen.filled[row - 1] and not PROMPT.match(screen.rows[row]):
            row -= 1
        if row and not screen.rows[last] and not screen.rows[row - 1]:
            return row, last - 1
    raise NotReadError("no composer")


def status_rows(screen: Screen) -> list[str]:
    """The rows of the status line under a live composer, or why there is none."""
    if any("│" in row for row in screen.rows[-(STATUS_ROWS + 4) :]):
        raise NotReadError("the screen is split")
    first, last = composer_rows(screen)
    held = screen.rows[first : last + 1]
    if not held or not PROMPT.match(held[0]):
        raise NotReadError("no composer")
    if any(row and not row.startswith("  ") for row in held[1:]):
        raise NotReadError("something else wrote in the composer")
    if not screen.cursor_shown or not first <= screen.cursor_row <= last:
        raise NotReadError("the cursor is not in the composer")
    footer = list(screen.rows[last + 2 :])
    while footer and not footer[-1]:
        footer.pop()
    if footer and HINT.match(footer[-1]):
        footer.pop()
    if not footer:
        raise NotReadError("no status line")
    if len(footer) > STATUS_ROWS or not all(re.match(r"  \S", row) for row in footer):
        raise NotReadError("not a status line")
    return footer


def thread_shown(screen: Screen, items: Sequence[str]) -> str:
    """The thread id at its configured place in the status line."""
    shown = " ".join(row.strip() for row in status_rows(screen)).split(SEPARATOR)
    place = items.index("thread-id")
    # Codex leaves out an item it has no value for, and cuts a long line, so
    # only the first item's place is known without counting.
    if place and len(shown) != len(items):
        raise NotReadError("the status line does not hold the configured items")
    # A row can end between two items, or be cut after the first.
    found = re.sub(r"(?: ·)? ?…?$", "", shown[place])
    if not THREAD_ID.fullmatch(found):
        raise NotReadError("the configured place holds no thread id")
    return found


def client_in_front(terminal: str) -> locate.Process:
    """The one Codex client that has the terminal, or why there is none."""
    front = [
        process
        for process in locate.processes("-t", terminal.removeprefix("/dev/"))
        if process.in_foreground
    ]
    pids = {process.pid for process in front if locate.is_codex_client(process)}
    clients = [
        process
        for process in front
        if process.pid in pids and process.parent not in pids
    ]
    if len(clients) != 1:
        raise NotReadError("no Codex client in the foreground")
    client = clients[0]
    for process in front:
        if process.parent == client.pid and not is_probe(process, client):
            program = Path(process.arguments.split(" ")[0]).name
            raise NotReadError(f"the client gave its terminal to {program}")
    return client


def is_probe(child: locate.Process, client: locate.Process) -> bool:
    """Whether a client's child is its own question to tmux, not a program it runs.

    Codex asks tmux for its mouse setting every two seconds, with nothing of the
    command on the terminal. That child is seen as the client's double before it
    becomes tmux, and as defunct once it has answered.
    """
    arguments = str(child.arguments)
    return (
        arguments == str(client.arguments)
        or arguments.endswith("<defunct>")
        or Path(arguments.split(" ")[0]).name in ("tmux", "[tmux]")
    )


def read(socket: str, pane: str, items: Sequence[str]) -> tuple[str, locate.Process]:
    """The thread one pane shows, by one capture between two looks at its client."""
    terminal = tmux(socket, "display-message", "-p", "-t", pane, "#{pane_tty}").strip()
    before = client_in_front(terminal)
    screen = next(screens(socket, [pane]), None)
    if screen is None:
        raise NotReadError("no such pane")
    thread = thread_shown(screen, items)
    after = client_in_front(terminal)
    if (before.pid, before.started_at) != (after.pid, after.started_at):
        raise NotReadError("the client changed")
    return thread, after


def challenge(socket: str, pane: str, items: Sequence[str]) -> str:
    """The thread in a frame drawn to a width the pane has only had since now.

    A row left by an earlier client is one column short of the wider pane, so
    a full-width rule is newer than the client that is in the foreground.
    """
    client = client_in_front(
        tmux(socket, "display-message", "-p", "-t", pane, "#{pane_tty}").strip()
    )
    screen = next(screens(socket, [pane]))
    size = ("resize-window", "-t", pane, "-x")
    tmux(socket, *size, str(screen.width + 1))
    try:
        end = time.monotonic() + 3
        while time.monotonic() < end:
            wider = next(screens(socket, [pane]))
            if "─" * (screen.width + 1) in wider.rows:
                thread, now = read(socket, pane, items)
                if (now.pid, now.started_at) == (client.pid, client.started_at):
                    return thread
                raise NotReadError("the client changed")
            time.sleep(0.02)
        raise NotReadError("no frame at the new width")
    finally:
        tmux(socket, *size, str(screen.width))


def seconds_since_start(client: locate.Process) -> float:
    """How long ago a client started, to the second that ``ps`` gives."""
    started = datetime.strptime(client.started_at, "%a %b %d %H:%M:%S %Y")
    return time.time() - started.replace(tzinfo=UTC).timestamp()


def answer(arguments: argparse.Namespace, pane: str) -> dict[str, str | int | None]:
    """What one pane answers under the chosen rules: a thread, or a reason."""
    items = arguments.items.split(",")
    try:
        thread, client = read(arguments.socket, pane, items)
        if arguments.age and seconds_since_start(client) < arguments.age:
            raise NotReadError("the client has just started")
        for _ in range(arguments.reads - 1):
            time.sleep(arguments.gap)
            if read(arguments.socket, pane, items) != (thread, client):
                raise NotReadError("two reads disagree")
        if arguments.challenge:
            thread = challenge(arguments.socket, pane, items)
    except NotReadError as error:
        return {"thread": None, "reason": str(error)}
    return {"thread": thread, "pid": client.pid}


def main() -> int:
    """Print the one pane showing the thread, or what every pane answers."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True)
    parser.add_argument("--items", default="thread-id")
    parser.add_argument("--reads", type=int, default=1)
    parser.add_argument("--gap", type=float, default=0.3)
    parser.add_argument("--age", type=float, default=0)
    parser.add_argument("--challenge", action="store_true")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("thread", nargs="?")
    arguments = parser.parse_args()
    listed = locate.panes(arguments.socket)
    answers = {pane.pane: answer(arguments, pane.pane) for pane in listed}
    if arguments.all:
        print(json.dumps(answers))
        return 0
    named = [
        pane for pane, said in answers.items() if said["thread"] == arguments.thread
    ]
    if len(named) != 1:
        print(f"{len(named)} panes show this thread", file=sys.stderr)
        return 1
    print(json.dumps({"pane": named[0]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())

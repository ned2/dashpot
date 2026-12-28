"""PROTOTYPE for Issue #776: read one pane's status line over and over as clients change.

Each sample looks at the foreground client, captures the screen, and looks at
the client again, as ``status_line.py`` does, but in one process and from
``/proc``, so that a sample takes a few milliseconds. Consecutive samples that
say the same are one span. It says what two readers answer: ``strict`` is the
prototype's, and ``lax`` takes the last thread id in the bottom eight rows,
whatever is around it.

    python sample.py --socket <tmux socket> --pane <pane> --shell <pid> --seconds 6

It prints ``ready`` once it is sampling and a JSON report at the end. Times are
milliseconds since its first sample.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import status_line

MARKER = re.compile(r"^(?:.*│ *)?\u203a (?:.*\W)?SPIKE:([a-z0-9-]+)")


def group_and_foreground(pid: str) -> tuple[str, str] | None:
    """A process's group and its terminal's foreground group."""
    try:
        fields = Path("/proc", pid, "stat").read_text().rpartition(")")[2].split()
    except OSError:
        return None
    return fields[2], fields[5]


def client_of(group: str) -> str | None:
    """The Codex client in one process group: its leader, or one the leader started."""
    waiting = [group]
    while waiting:
        pid = waiting.pop(0)
        if is_client(pid):
            return pid
        try:
            children = Path("/proc", pid, "task", pid, "children").read_text()
        except OSError:
            continue
        for child in children.split():
            held = group_and_foreground(child)
            if held and held[0] == group:
                waiting.append(child)
    return None


def is_client(pid: str) -> bool:
    """Whether a process runs the Codex command and has not ended."""
    try:
        name = Path("/proc", pid, "cmdline").read_bytes().split(b"\0")[0]
    except OSError:
        return False
    return Path(name.decode()).name == "codex"


class Front:
    """The Codex client in the foreground of one terminal, looked up again on change."""

    def __init__(self, shell: str) -> None:
        self.shell = shell
        self.group = ""
        self.client: str | None = None

    def now(self) -> str | None:
        """The pid of the client that has the terminal at this moment."""
        held = group_and_foreground(self.shell)
        if held is None:
            return None
        if held[1] != self.group or self.client is None or not is_client(self.client):
            self.group = held[1]
            self.client = client_of(self.group)
        return self.client


def main() -> int:
    """Sample one pane for a time, then report its spans."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True)
    parser.add_argument("--pane", required=True)
    parser.add_argument("--shell", required=True)
    parser.add_argument("--items", default="thread-id")
    parser.add_argument("--seconds", type=float, required=True)
    parser.add_argument("--until", help="end early, soon after a client shows this")
    parser.add_argument("--unless", help="a client whose showing it does not count")
    arguments = parser.parse_args()
    items = arguments.items.split(",")
    front = Front(arguments.shell)
    spans: list[dict[str, Any]] = []
    lengths = []
    begun = time.monotonic()
    print("ready", flush=True)
    limit = begun + arguments.seconds
    ending = False
    while time.monotonic() < limit:
        at = time.monotonic()
        before = front.now()
        screen = next(status_line.screens(arguments.socket, [arguments.pane]), None)
        after = front.now()
        done = time.monotonic()
        lengths.append((done - at) * 1000)
        if screen is None:
            break
        lax = status_line.THREAD_ID.findall("\n".join(screen.rows[-8:]))
        try:
            strict, reason = status_line.thread_shown(screen, items), None
        except status_line.NotReadError as error:
            strict, reason = None, str(error)
        said = {
            "client": before if before == after else None,
            "strict": strict,
            "reason": reason,
            "lax": lax[-1] if lax else None,
            "markers": sorted(
                {found[1] for row in screen.rows if (found := MARKER.match(row))}
            ),
        }
        if (
            not ending
            and strict == arguments.until is not None
            and said["client"] not in (None, arguments.unless)
        ):
            ending = True
            limit = min(limit, done + 0.5)
        if spans and all(spans[-1][key] == value for key, value in said.items()):
            spans[-1]["to"] = round((done - begun) * 1000, 1)
            spans[-1]["samples"] += 1
        else:
            spans.append(
                {
                    "from": round((at - begun) * 1000, 1),
                    "to": round((done - begun) * 1000, 1),
                    "samples": 1,
                    **said,
                }
            )
    report = {
        "samples": len(lengths),
        "medianMs": round(statistics.median(lengths), 2),
        "longestMs": round(max(lengths), 2),
        "spans": spans,
    }
    print(json.dumps(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())

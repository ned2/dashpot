"""Start and drive the ``dashpot`` command in a pseudo-terminal, as a person does.

Textual's ``run_test`` starts the dashboard another way than the command does:
without a terminal, and on an event loop that does not start tasks eagerly.
What only a real start reaches is checked here, for the suite and for each
installed distribution, so this needs nothing beyond the standard library.
"""

from __future__ import annotations

import os
import pty
import re
import select
import signal
import subprocess
import termios
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

ROWS, COLUMNS = 42, 151
# Bounds a dashboard that stopped responding; a passing run takes a second or two.
TIMEOUT_SECONDS = 60.0

_CURSOR_MOVE = re.compile(r"\x1b\[[0-9;]*H")
_CONTROL_SEQUENCE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"  # CSI
    r"|\x1b\].*?(?:\x07|\x1b\\)"  # OSC
    r"|\x1b[ -/]*[0-~]",  # any other escape
    re.DOTALL,
)
_LEFT_FULL_SCREEN = b"\x1b[?1049l"


@dataclass(frozen=True, slots=True)
class Step:
    """Text to wait for, all written since the last key, and the key to press then."""

    shows: tuple[str, ...]
    key: str


def shown_text(output: bytes) -> str:
    """The text a terminal was sent, without its control sequences."""
    text = output.decode(errors="replace")
    return _CONTROL_SEQUENCE.sub("", _CURSOR_MOVE.sub("\n", text))


def drive(
    command: Sequence[str],
    steps: Sequence[Step],
    *,
    cwd: Path,
    environment: Mapping[str, str],
    timeout: float = TIMEOUT_SECONDS,
) -> None:
    """Take a command through ``steps``, then expect it to exit cleanly.

    Raises an ``AssertionError`` with what the terminal showed when the command
    ends early, exits with another code than 0, prints a traceback, or takes
    longer than ``timeout`` in all, and leaves none of its processes running.
    The queries it sends the terminal go unanswered, as some terminals leave them.
    """
    terminal, command_side = pty.openpty()
    try:
        termios.tcsetwinsize(command_side, (ROWS, COLUMNS))
        process = subprocess.Popen(
            command,
            cwd=cwd,
            env=environment,
            stdin=command_side,
            stdout=command_side,
            stderr=command_side,
            start_new_session=True,
        )
        try:
            _drive(process, terminal, steps, time.monotonic() + timeout)
        except BaseException:
            # The command may have ended by itself and left processes running;
            # macOS refuses the signal once only ended ones are left.
            with suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            raise
    finally:
        # Held open until now: once every holder closes the command's side,
        # reading what it last wrote fails on Linux and can lose it on macOS.
        os.close(command_side)
        os.close(terminal)


def _drive(
    process: subprocess.Popen[bytes],
    terminal: int,
    steps: Sequence[Step],
    deadline: float,
) -> None:
    """Press each step's key once its text is shown, and check how the command ends."""
    waiting = list(steps)
    output, since_key = b"", 0
    while True:
        # Asked before reading, so output written just before the exit is read.
        exited = process.poll() is not None
        if select.select([terminal], [], [], 0.1)[0]:
            output += os.read(terminal, 65536)
            shown = shown_text(output[since_key:])
            if waiting and all(text in shown for text in waiting[0].shows):
                since_key = len(output)
                os.write(terminal, waiting.pop(0).key.encode())
        elif exited:
            break
        if time.monotonic() > deadline:
            break
    if process.returncode == 0 and not waiting and b"Traceback" not in output:
        return
    ended = (
        "was still running at the time limit"
        if process.returncode is None
        else f"exited with code {process.returncode}"
    )
    awaited = f", waiting to show {waiting[0].shows}" if waiting else ""
    # What follows the full-screen display is what a person is left reading.
    _, left, after = output.rpartition(_LEFT_FULL_SCREEN)
    shown = shown_text(after if left else output[since_key:])
    raise AssertionError(f"{process.args!r} {ended}{awaited}; it showed:\n{shown}")


def check_dashboard(
    dashpot: Path, project: Path, *, home: Path, issue_title: str
) -> None:
    """Start the dashboard, switch to both Peer Screens and quit it.

    ``project`` is a Local Markdown Project with one Branch and one Issue. The
    command gets ``home``, with no harness integrated, for its home directory,
    and no credentials.
    """
    dashboard = ("BRANCHES · 1", "no integrated harness found", "Fetch")
    drive(
        [str(dashpot)],
        [
            Step(dashboard, "2"),
            Step((issue_title, "Lifecycle"), "1"),
            Step(dashboard, "q"),
        ],
        cwd=project,
        environment={
            "PATH": os.environ["PATH"],
            "HOME": str(home),
            "XDG_CACHE_HOME": str(home / "cache"),
            "XDG_CONFIG_HOME": str(home / "config"),
            "XDG_DATA_HOME": str(home / "data"),
            "XDG_STATE_HOME": str(home / "state"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONUTF8": "1",
            "TERM": "xterm-256color",
        },
    )

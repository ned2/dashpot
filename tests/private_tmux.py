"""A tmux server of a test's own, apart from any the person running the suite uses."""

from __future__ import annotations

import os
import pty
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path

import pytest


class PrivateTmux:
    """A tmux server of the test's own, with real clients on pseudo-terminals."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.socket = str(directory / "s")
        self.environ = {
            name: value
            for name, value in os.environ.items()
            if name not in {"TMUX", "TMUX_PANE"}
        } | {"TERM": "xterm"}
        self.readers: list[threading.Thread] = []
        self.clients: list[subprocess.Popen[bytes]] = []

    def run(self, *args: str) -> str:
        return subprocess.run(
            ["tmux", "-S", self.socket, "-f", "/dev/null", *args],
            env=self.environ,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout.strip()

    def attach(self, session: str) -> str:
        """Attach one more client to ``session`` and answer its name."""
        controller, terminal = pty.openpty()
        name = os.ttyname(terminal)
        reader = threading.Thread(target=drain, args=(controller,), daemon=True)
        reader.start()
        self.readers.append(reader)
        self.clients.append(
            subprocess.Popen(
                ["tmux", "-S", self.socket, "attach", "-t", session],
                env=self.environ,
                stdin=terminal,
                stdout=terminal,
                stderr=terminal,
                start_new_session=True,
            )
        )
        os.close(terminal)
        self.wait_until(lambda: name in self.shown(), "the tmux client never attached")
        return name

    def wait_until(self, holds: Callable[[], bool], otherwise: str) -> None:
        """Wait for the server to reach a state, which it reaches on its own time."""
        deadline = time.monotonic() + 10
        while not holds():
            assert time.monotonic() < deadline, otherwise
            time.sleep(0.02)

    def shown(self) -> dict[str, str]:
        """The pane each attached client is looking at."""
        lines = self.run("list-clients", "-F", "#{client_name} #{pane_id}")
        shown = {}
        for line in lines.splitlines():
            name, _, pane_id = line.partition(" ")
            shown[name] = pane_id
        return shown

    def close(self) -> None:
        self.run("kill-server")
        for client in self.clients:
            client.wait(timeout=10)
        for reader in self.readers:
            reader.join(timeout=10)


def drain(controller: int) -> None:
    """Read a client's terminal until the client ends, then close it.

    Left unread, a client blocks once a full-screen program has filled its
    terminal, and never ends.
    """
    try:
        while os.read(controller, 65536):
            pass
    except OSError:
        # Linux reports the last writer's exit as an error, not as an end.
        pass
    finally:
        os.close(controller)


@contextmanager
def private_tmux_server() -> Generator[PrivateTmux]:
    """Run a server with one tmux session, ``dash``, and end it with its clients."""
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    # A socket path has a short limit, which pytest's own directories can pass.
    with tempfile.TemporaryDirectory(prefix="dpt", dir="/tmp") as directory:
        server = PrivateTmux(Path(directory))
        server.run("new-session", "-d", "-s", "dash", "exec sleep 600")
        try:
            yield server
        finally:
            server.close()

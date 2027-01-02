"""A small project, and a language server of a test's own that answers about it.

The server is a real process that speaks the protocol, so that what a map does
with one that is slow, silent or gone is seen as it would be. It finds names by
their text alone, which is enough for functions whose names are each their own.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from dashpot.codeflow.language import Language
from dashpot.codeflow.languages import language_of
from dashpot.codeflow.programs import Choice, server_for
from dashpot.codeflow.reader import LinkReader
from dashpot.codeflow.trust import keep_answer, take_back
from dashpot.core.git import Git
from helpers import gone

APP = """\
from lib import load, save


def main():
    start()
    save()


def start():
    load()


def unused():
    return 1
"""
LIB = """\
def load():
    parse()


def save():
    return 2


def parse():
    load()
"""

# Each start adds to ``pids`` the process IDs of itself and of a child that
# ignores being told to stop. ``mode`` has a word for what it does when asked
# about a name, and may have the one name that it does it for.
_SERVER = (
    f"#!{sys.executable}\n"
    + """\
import json, os, pathlib, re, signal, subprocess, sys, time

control = pathlib.Path(os.environ["CODE_SERVER"])
stubborn = "import signal, time; signal.signal(15, signal.SIG_IGN); print(flush=True); time.sleep(60)"
child = subprocess.Popen([sys.executable, "-c", stubborn], stdout=subprocess.PIPE)
child.stdout.readline()
with open(control / "pids", "a") as pids:
    print(os.getpid(), child.pid, file=pids)
root = pathlib.Path.cwd()

def receive():
    length = 0
    while line := sys.stdin.buffer.readline():
        if not line.strip():
            return json.loads(sys.stdin.buffer.read(length))
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":")[1])
    sys.exit()

def send(**message):
    body = json.dumps({"jsonrpc": "2.0", **message}).encode()
    sys.stdout.buffer.write(b"Content-Length: %d\\r\\n\\r\\n" % len(body) + body)
    sys.stdout.buffer.flush()

def places(pattern):
    found = []
    for path in sorted(root.glob("*.py")):
        if not os.access(path, os.R_OK):
            continue
        for number, line in enumerate(path.read_text().split("\\n")):
            for one in re.finditer(pattern, line):
                start = {"line": number, "character": one.start(1)}
                found.append({"uri": path.as_uri(), "range": {"start": start, "end": start}})
    return found

def obey(name):
    while (said := (control / "mode").read_text().split()) and said[1:] in ([], [name]):
        (control / "met").write_text(name)
        if said[0] == "die":
            sys.exit(1)
        if said[0] == "silent":
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            time.sleep(60)
        time.sleep(0.01)

while asked := receive():
    if "id" not in asked:
        continue
    method, params = asked["method"], asked["params"]
    result = None
    if method == "initialize":
        kept = {"TY_UV": os.environ.get("TY_UV"), "options": params.get("initializationOptions")}
        with open(control / "paths", "a") as log:
            print(os.environ["PATH"], file=log)
        with open(control / "started", "a") as log:
            print(json.dumps(kept), file=log)
        obey("initialize")
        result = {"capabilities": {"callHierarchyProvider": True}}
    elif "position" in params:
        at = params["position"]
        path = pathlib.Path(params["textDocument"]["uri"].removeprefix("file://"))
        line = path.read_text().split("\\n")[at["line"]]
        name = re.match(r"\\w*", line[at["character"]:])[0]
        with open(control / "asked", "a") as log:
            print(method, name, file=log)
        obey(name)
        if method == "textDocument/definition":
            result = places(rf"^(?:def |class |(?={name} =))({name})\\b")
        elif method == "textDocument/references":
            result = places(rf"(?<!def )\\b({name})\\b")
    send(id=asked["id"], result=result)
"""
)


class CodeServer:
    """The project in ``root``, and what its language server was asked and told."""

    def __init__(self, directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = directory / "project"
        self.root.mkdir()
        self.write("app.py", APP)
        self.write("lib.py", LIB)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self._control = directory / "control"
        self._control.mkdir()
        self.behave("")
        programs = directory / "bin"
        programs.mkdir()
        self.program = programs / "ty"
        self.program.write_text(_SERVER, encoding="utf-8")
        self.program.chmod(0o755)
        git = Path(shutil.which("git") or "").parent
        self.environment = {
            "CODE_SERVER": str(self._control),
            "PATH": f"{programs}{os.pathsep}{git}",
        }
        for name, value in self.environment.items():
            monkeypatch.setenv(name, value)

    def write(self, name: str, text: str) -> None:
        """Save a file of the project."""
        (self.root / name).write_text(text, encoding="utf-8")

    def behave(self, mode: str) -> None:
        """Have it ``wait``, be ``silent`` or ``die`` when asked, or of one name."""
        (self._control / "met").unlink(missing_ok=True)
        # In one step, as the server may be reading it.
        (self._control / "new").write_text(mode)
        (self._control / "new").replace(self._control / "mode")

    @property
    def has_met(self) -> bool:
        """Whether it was asked what it has a mode for."""
        return (self._control / "met").exists()

    @property
    def questions(self) -> list[str]:
        """Each question about a name: its method, then the name."""
        log = self._control / "asked"
        return log.read_text().splitlines() if log.exists() else []

    @property
    def pids(self) -> list[int]:
        """The process IDs of each server that was started, and of its child."""
        log = self._control / "pids"
        return [int(one) for one in log.read_text().split()] if log.exists() else []

    @property
    def started_with(self) -> list[object]:
        """What each server was given that keeps it from running other programs."""
        return [
            json.loads(one)
            for one in (self._control / "started").read_text().splitlines()
        ]

    @property
    def search_paths(self) -> list[list[str]]:
        """The places on ``PATH`` that each server was given."""
        given = (self._control / "paths").read_text().splitlines()
        return [one.split(os.pathsep) for one in given]

    @property
    def starts(self) -> int:
        """How many times a server was started."""
        return len(self.pids) // 2

    def choose(self, language: Language) -> Choice:
        """What may be asked now, as the command finds it where no one can answer."""
        return server_for(self.root, language, 10)

    def give_project(self, *, is_trusted: bool) -> Path:
        """Put a server of the project's own in it, and say whether to trust it."""
        own = self.root / ".venv/bin/ty"
        own.parent.mkdir(parents=True)
        shutil.copy2(self.program, own)
        self.trust(is_trusted)
        return own

    def trust(self, is_trusted: bool | None) -> None:
        """Say that the project is trusted or not, or take back what was said."""
        if is_trusted is None:
            take_back(self.root, Git(self.root))
        else:
            keep_answer(self.root, Git(self.root), is_trusted=is_trusted)

    def reader(self, *, timeout: float = 10) -> LinkReader:
        """A reader of the project."""
        return LinkReader(self.root, language_of(Path("app.py")), timeout=timeout)

    def assert_nothing_is_left(self) -> None:
        """Every server that was started has ended, and so has what it started."""
        assert self.pids
        wait_for(lambda: all(gone(pid) for pid in self.pids), "a process was left")


def wait_for(holds: Callable[[], bool], otherwise: str, timeout: float = 10) -> None:
    """Wait, outside any event loop, for what another thread or process does."""
    deadline = time.monotonic() + timeout
    while not holds():
        assert time.monotonic() < deadline, otherwise
        time.sleep(0.01)

"""How ``dashpot map`` fares with a language server that misbehaves, or is missing."""

from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from dashpot.codeflow.language import ServerProgram
from dashpot.codeflow.lsp import LanguageServer, from_server, path_of, to_server
from dashpot.codeflow.model import CodeMapError
from dashpot.codeflow.programs import find_server
from dashpot.codeflow.protocol import Position
from dashpot.core.commands import REPOSITORY_VARIABLES
from helpers import gone

# Speaks the protocol as the named mode has it, and writes the process IDs of
# itself and of a child that ignores being told to stop.
SERVER = (
    f"#!{sys.executable}\n"
    + """\
import json, os, signal, subprocess, sys, time

mode = os.environ["FAKE_MODE"]
stubborn = "import signal, time; signal.signal(15, signal.SIG_IGN); print(flush=True); time.sleep(60)"
child = subprocess.Popen([sys.executable, "-c", stubborn], stdout=subprocess.PIPE)
child.stdout.readline()
with open(os.environ["FAKE_PIDS"], "w") as pids:
    print(os.getpid(), child.pid, file=pids)
with open(os.environ["FAKE_PIDS"] + ".env", "w") as environment:
    json.dump(dict(os.environ), environment)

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

def ask(identity, method, params):
    send(id=identity, method=method, params=params)
    while "method" in (answer := receive()):
        waiting.append(answer)
    return answer["result"]

waiting = []

first = receive()
with open(os.environ["FAKE_PIDS"] + ".first", "w") as said:
    json.dump(first, said)
if mode == "silent":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(60)
elif mode == "crash":
    sys.exit(1)
elif mode == "garbage":
    sys.stdout.write("Content-Length: 5\\r\\n\\r\\nhello")
    sys.stdout.flush()
    time.sleep(60)
elif mode == "refuses":
    send(id=first["id"], error={"code": 1, "message": "no such project"})
elif mode == "odd":
    send(id=first["id"], result={"capabilities": []})
elif mode == "old":
    send(id=first["id"], result={"capabilities": {}})
send(id=first["id"], result={"capabilities": {"callHierarchyProvider": True}})
receive()
if mode == "deaf":
    time.sleep(60)
settings = ask("a", "workspace/configuration", {"items": [{"section": "ty"}, {}]})
other = ask("b", "client/registerCapability", {})
asked = waiting.pop() if waiting else receive()
send(method="window/logMessage", params={})
if mode == "complains":
    for grade, said in enumerate(["broken\\n", "odd", "only news", "broken"]):
        send(method="window/showMessage", params={"type": [1, 2, 3, 1][grade], "message": said})
send(id=-1, result="an answer to something else")
place = {"line": 0, "character": 0}
span = {"start": place, "end": place}
send(id=asked["id"], result={"uri": f"file:///{json.dumps([settings, other])}", "range": span})
receive()
"""
)


@pytest.fixture
def pids(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "pids"
    monkeypatch.setenv("FAKE_PIDS", str(path))
    return path


FAKE = ServerProgram(
    "fake",
    (),
    "uv tool install fake",
    environment={"FAKE_RUNS": "nothing"},
    options={"trusted": False},
)


def started(root: Path, mode: str, *, timeout: float = 10) -> LanguageServer:
    program = root / "fake"
    program.write_text(SERVER, encoding="utf-8")
    program.chmod(0o755)
    os.environ["FAKE_MODE"] = mode
    return LanguageServer(
        FAKE, (str(program),), root, timeout=timeout, settings={"ty": {"a": 1}}
    )


@pytest.fixture(autouse=True)
def _mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_MODE", "")


def assert_nothing_is_left(pids: Path) -> None:
    found = [int(one) for one in pids.read_text().split()]
    assert len(found) == 2
    deadline = time.monotonic() + 5
    while not all(gone(pid) for pid in found):
        assert time.monotonic() < deadline, "a process was left behind"
        time.sleep(0.01)


@pytest.mark.parametrize(
    ("mode", "said"),
    [
        ("silent", "fake did not answer initialize within 2s"),
        ("crash", "fake stopped before answering initialize"),
        ("garbage", "fake stopped before answering initialize"),
        ("refuses", "fake refused initialize: no such project"),
        ("odd", "fake gave an answer to initialize that Dashpot cannot read"),
        ("old", "this version of fake cannot say what calls what"),
    ],
)
def test_a_server_that_fails_to_start_is_told_of_and_leaves_nothing(
    tmp_path: Path, pids: Path, mode: str, said: str
) -> None:
    with pytest.raises(CodeMapError, match=said):
        started(tmp_path, mode, timeout=2 if mode == "silent" else 10)

    assert_nothing_is_left(pids)


def test_a_server_that_stops_reading_does_not_hold_up_the_command(
    tmp_path: Path, pids: Path
) -> None:
    with (
        pytest.raises(CodeMapError, match="did not answer textDocument/definition"),
        started(tmp_path, "deaf", timeout=2) as server,
    ):
        # Far more than a pipe holds.
        server.open(tmp_path / "big.py", "python", "x = 1\n" * 200_000)
        server.definitions(tmp_path / "big.py", Position(line=0, character=0))

    assert_nothing_is_left(pids)


def test_a_server_is_told_its_settings_and_only_its_own_answer_counts(
    tmp_path: Path, pids: Path
) -> None:
    with started(tmp_path, "well") as server:
        (found,) = server.definitions(
            tmp_path / "code.py", Position(line=0, character=0)
        )

    assert found.uri == 'file:///[[{"a": 1}, {}], null]'
    assert_nothing_is_left(pids)
    # Stopping it again does nothing.
    server.stop()


def test_a_server_inherits_a_persons_settings_but_no_repository(
    tmp_path: Path, pids: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in REPOSITORY_VARIABLES:
        monkeypatch.setenv(name, "inherited")
    monkeypatch.setenv("GIT_SSH_COMMAND", "ssh -F own")

    started(tmp_path, "well").stop()

    found = json.loads(Path(f"{pids}.env").read_text())
    assert not REPOSITORY_VARIABLES & found.keys()
    assert found["GIT_SSH_COMMAND"] == "ssh -F own"


def test_a_server_is_started_with_what_keeps_it_from_running_others(
    tmp_path: Path, pids: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # What a person has set for themselves does not undo it.
    monkeypatch.setenv("FAKE_RUNS", "anything")

    started(tmp_path, "well").stop()

    assert json.loads(Path(f"{pids}.env").read_text())["FAKE_RUNS"] == "nothing"
    first = json.loads(Path(f"{pids}.first").read_text())
    assert first["params"]["initializationOptions"] == {"trusted": False}


def test_a_server_that_is_no_program_is_told_of(tmp_path: Path) -> None:
    with pytest.raises(CodeMapError, match="gone did not start"):
        LanguageServer(
            replace(FAKE, name="gone"),
            (str(tmp_path / "gone"),),
            tmp_path,
            timeout=1,
            settings={},
        )


def test_places_are_counted_as_a_server_counts_them() -> None:
    text = 'x = "é🙂"; run()'

    place = to_server(text, 3, text.index("run"))

    assert (place.line, place.character) == (2, text.index("run") + 1)
    assert from_server(("", "", text), place) == (3, text.index("run"))
    # A file may have changed since the server read it.
    assert from_server(("",), place) == (3, 0)
    assert path_of("file:///a%20b/c.py") == Path("/a b/c.py")


WANTED = ServerProgram("fake", ("server",), "uv tool install fake")


def program(directory: Path) -> Path:
    directory.mkdir(parents=True)
    found = directory / "fake"
    found.write_text("#!/bin/sh\n")
    found.chmod(0o755)
    return found


def test_a_program_of_the_checkouts_own_is_never_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    checkout, sibling = tmp_path / "checkout", tmp_path / "sibling"
    own = program(checkout / ".venv/bin")
    program(sibling / ".venv/bin")
    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / "fake").symlink_to(own)
    monkeypatch.chdir(checkout / ".venv/bin")
    # The checkout's own links, to a program that is itself outside it.
    elsewhere = program(tmp_path / "elsewhere/bin")
    (checkout / "env").symlink_to(elsewhere.parent.parent)
    (checkout / "fake").symlink_to(elsewhere)
    chained = tmp_path / "chained"
    chained.mkdir()
    (chained / "fake").symlink_to("../checkout/fake")
    inside = [
        own.parent,
        sibling / ".venv/bin",
        linked,
        checkout / "env/bin",
        chained,
        "",
    ]
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, inside)))

    with pytest.raises(
        CodeMapError, match=r"the project's own, .*uv tool install fake"
    ):
        find_server(WANTED, [checkout, sibling])

    outside = program(tmp_path / "bin")
    monkeypatch.setenv("PATH", os.pathsep.join(map(str, [*inside, outside.parent])))

    assert find_server(WANTED, [checkout, sibling]) == (str(outside), "server")


def test_a_missing_program_is_told_of_with_how_to_install_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    with pytest.raises(
        CodeMapError,
        match="fake is not on PATH; install it with `uv tool install fake`",
    ):
        find_server(WANTED, [])


def test_what_a_server_says_is_wrong_is_kept_once_and_its_news_is_not(
    tmp_path: Path, pids: Path
) -> None:
    with started(tmp_path, "complains") as server:
        server.definitions(tmp_path / "code.py", Position(line=0, character=0))

        assert server.complaints == ("broken", "odd")
        # It did not say that it can tell what builds on a class.
        assert not server.knows_subclasses
    assert_nothing_is_left(pids)

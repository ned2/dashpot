"""A command is a person's only when nothing suggests an agent runs it (ADR 0213)."""

from __future__ import annotations

import contextlib
import subprocess
import sys
from collections.abc import Iterator, Mapping
from dataclasses import replace
from pathlib import Path
from typing import override

import pytest

from conftest import SUITE_CHECKOUT
from dashpot.sessions.harnesses import (
    ADAPTERS,
    HARNESS_SHELL_VARIABLES,
    HarnessError,
    override_claim,
)
from dashpot.sessions.person import person_doubt
from dashpot.sessions.processes import (
    ProcessIdentity,
    ProcessLookup,
    ProcessObservation,
    ProcessUnobservable,
)
from helpers import absent, table_lookup, unobservable

STARTED = "Tue Aug 25 01:00:00 2026"
SHELL = ProcessIdentity(10, 20, "bash", STARTED)
TERMINAL = ProcessIdentity(20, 1, "tmux: server", STARTED)
INIT = ProcessIdentity(1, 0, "systemd", STARTED)
PERSON = table_lookup({10: SHELL, 20: TERMINAL, 1: INIT})
# OpenCode's shell daemon, once init has adopted it from a replaced server.
DAEMON = ProcessIdentity(
    20,
    1,
    "opencode-pty",
    STARTED,
    "/home/person/.cache/opencode/bin/opencode-pty/0.6.1/opencode-pty daemon "
    "--runtime-dir /home/person/.local/state/opencode/pty --name 1",
)
ORPHANED = table_lookup({10: SHELL, 20: DAEMON, 1: INIT})

# A test, and a process it starts, that each find none of the variables.
INHERITS_NOTHING = """
import os
import subprocess
import sys

from dashpot.sessions.harnesses import HARNESS_SHELL_VARIABLES

def test_inherits_nothing():
    assert not os.environ.keys() & set(HARNESS_SHELL_VARIABLES)
    show = "import os; print(*os.environ, sep='\\\\n')"
    child = subprocess.run(
        [sys.executable, "-c", show], capture_output=True, text=True, check=True
    )
    assert "PATH" in child.stdout.splitlines()
    assert not set(child.stdout.splitlines()) & set(HARNESS_SHELL_VARIABLES)
"""


@pytest.fixture(autouse=True)
def _under_a_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start the walk at the tables' shell, whatever runs the suite."""
    monkeypatch.setattr("dashpot.sessions.processes.os.getppid", lambda: 10)


def doubt(lookup: ProcessLookup, environ: Mapping[str, str] | None = None) -> str:
    found = person_doubt(lookup, environ or {})
    assert found is not None
    return found


def test_a_shell_no_harness_started_is_a_persons() -> None:
    assert person_doubt(PERSON, {"TERM": "xterm", "CLAUDE_PID": ""}) is None


@pytest.mark.parametrize(
    ("command", "named"),
    [("claude", "Claude Code"), ("codex", "Codex"), ("opencode", "OpenCode")],
)
def test_a_harness_among_the_ancestors_is_an_agents(command: str, named: str) -> None:
    # A sub-agent's shell is a child of the same process as its session's.
    harness = ProcessIdentity(20, 1, command, STARTED, command)

    found = doubt(table_lookup({10: SHELL, 20: harness, 1: INIT}))

    assert named in found
    assert "pid 20" in found


def test_a_shell_under_an_orphaned_opencode_daemon_is_an_agents() -> None:
    # Nothing else above the shell names OpenCode once its server is gone. An
    # agent's command that dropped its variables and a person's in the ``!``
    # shell look the same here, as they do below a live server.
    assert doubt(ORPHANED) == "it runs under OpenCode's shell daemon"


def test_a_shell_daemon_below_its_live_server_is_named_by_the_server() -> None:
    server = ProcessIdentity(30, 1, "opencode", STARTED, "opencode serve --service")
    below = replace(DAEMON, parent_pid=30)

    found = doubt(table_lookup({10: SHELL, 20: below, 30: server, 1: INIT}))

    assert found == "it runs under OpenCode, pid 30"


@pytest.mark.parametrize(
    "variable", ["OPENCODE", "OPENCODE_SESSION_ID", "DASHPOT_OPENCODE_PID"]
)
def test_a_variable_is_a_doubt_below_an_orphaned_daemon_too(variable: str) -> None:
    assert doubt(ORPHANED, {variable: "1"}).startswith(f"{variable} is set")


def test_the_harness_nearest_the_shell_is_the_one_named() -> None:
    # A Claude Code session started in a shell the orphaned daemon keeps.
    claude = ProcessIdentity(15, 20, "claude", STARTED, "claude")
    inside = replace(SHELL, parent_pid=15)
    assert doubt(table_lookup({10: inside, 15: claude, 20: DAEMON, 1: INIT})) == (
        "it runs under Claude Code, pid 15"
    )

    # The other way round, the daemon is the nearer.
    outside = replace(claude, pid=30, parent_pid=1)
    below = replace(DAEMON, parent_pid=30)
    assert doubt(table_lookup({10: SHELL, 20: below, 30: outside, 1: INIT})) == (
        "it runs under OpenCode's shell daemon"
    )


def test_a_shell_daemon_is_named_though_the_walk_stops_above_it() -> None:
    def stopped(pid: int) -> ProcessObservation:
        return ORPHANED(pid) if pid != 1 else ProcessUnobservable(pid, "ps-failed")

    assert doubt(stopped) == "it runs under OpenCode's shell daemon"


@pytest.mark.parametrize("variable", HARNESS_SHELL_VARIABLES)
def test_any_variable_a_harness_sets_is_a_doubt(variable: str) -> None:
    # A shell no harness is an ancestor of is named by nothing else, and a
    # malformed or partial claim is still a sign of a harness.
    assert variable in doubt(PERSON, {variable: "malformed value"})


def test_ancestors_that_cannot_be_observed_are_a_doubt() -> None:
    assert "isolated-namespace" in doubt(unobservable("isolated-namespace"))


def test_ancestors_that_cannot_all_be_followed_are_a_doubt() -> None:
    assert "could not all be followed" in doubt(absent())
    # An ancestor gone before the walk reached it hides whatever started it.
    assert "could not all be followed" in doubt(table_lookup({10: SHELL}))
    # So does a chain longer than the walk.
    chain = {
        pid: ProcessIdentity(pid, pid + 1, "bash", STARTED) for pid in range(10, 40)
    }
    assert "could not all be followed" in doubt(table_lookup(chain))


class RecordedEnvironment(Mapping[str, str]):
    """An environment that remembers each variable it is asked for."""

    def __init__(self, variables: Mapping[str, str]) -> None:
        self.variables = variables
        self.asked: set[str] = set()

    @override
    def __getitem__(self, key: str) -> str:
        self.asked.add(key)
        return self.variables[key]

    @override
    def __iter__(self) -> Iterator[str]:
        return iter(self.variables)

    @override
    def __len__(self) -> int:
        return len(self.variables)


@pytest.mark.parametrize("value", ["", "ses_1"])
def test_every_variable_a_session_is_claimed_by_is_a_doubt(value: str) -> None:
    # A variable a harness gains later must not be left out of the person test.
    environ = RecordedEnvironment(
        dict.fromkeys(HARNESS_SHELL_VARIABLES, value) if value else {}
    )

    with contextlib.suppress(HarnessError):
        override_claim(environ)
    for adapter in ADAPTERS.values():
        with contextlib.suppress(HarnessError):
            adapter.claim_session_identity(environ)

    assert environ.asked
    assert environ.asked <= set(HARNESS_SHELL_VARIABLES)


def test_the_suite_run_from_a_harness_hides_its_variables_from_every_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    inner = tmp_path / "test_inner.py"
    inner.write_text(INHERITS_NOTHING)
    for name in HARNESS_SHELL_VARIABLES:
        monkeypatch.setenv(name, "an-agent")
    monkeypatch.setenv("PYTHONPATH", str(SUITE_CHECKOUT / "tests"))
    # This suite's own configuration and fixtures, over the test above alone.
    command = [sys.executable, "-m", "pytest", "-q", "-p", "conftest", "-n", "0"]
    # Its own temporary tree, since pytest keeps only the last three it made.
    command += ["--basetemp", str(tmp_path / "inner")]
    command += ["-c", str(SUITE_CHECKOUT / "pyproject.toml"), str(inner)]

    run = subprocess.run(command, cwd=tmp_path, capture_output=True, text=True)

    assert run.returncode == pytest.ExitCode.OK, run.stdout + run.stderr

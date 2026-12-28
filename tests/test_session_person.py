"""A command is a person's only when nothing suggests an agent runs it (ADR 0213)."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator, Mapping
from typing import override

import pytest

from dashpot.sessions.harnesses import (
    ADAPTERS,
    HARNESS_SHELL_VARIABLES,
    HarnessError,
    override_claim,
)
from dashpot.sessions.person import person_doubt
from dashpot.sessions.processes import ProcessIdentity, ProcessLookup
from helpers import absent, table_lookup, unobservable

STARTED = "Tue Aug 25 01:00:00 2026"
SHELL = ProcessIdentity(10, 20, "bash", STARTED)
TERMINAL = ProcessIdentity(20, 1, "tmux: server", STARTED)
INIT = ProcessIdentity(1, 0, "systemd", STARTED)
PERSON = table_lookup({10: SHELL, 20: TERMINAL, 1: INIT})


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


@pytest.mark.parametrize("variable", HARNESS_SHELL_VARIABLES)
def test_any_variable_a_harness_sets_is_a_doubt(variable: str) -> None:
    # An OpenCode shell under an orphaned server is named by nothing else, and
    # a malformed or partial claim is still a sign of a harness.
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

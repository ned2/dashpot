"""``integrate --status`` confirms only the identity ``work start`` would use.

Each case gives one environment to both commands. A sandbox hides the harness
process, so there the environment and the hook records alone decide.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from dashpot.core.harness_names import Harness
from dashpot.sessions.harnesses import SESSION_OVERRIDE_VARIABLE, HarnessError
from dashpot.sessions.integrate import IntegrationEnvironment, integrations_status
from dashpot.sessions.processes import ProcessIdentity, ProcessLookup
from dashpot.sessions.session_identity import IssueWorkError
from dashpot.sessions.work import start_issue_work
from dashpot.sessions.work_store import WorkStore
from factories import CLAUDE, CODEX, hook_record
from helpers import table_lookup
from test_work import (
    CLAUDE_ENVIRON,
    CLAUDE_SESSION,
    CODEX_ENVIRON,
    CODEX_SESSION,
    ISOLATED,
    repository,
)

BOTH = {**CODEX_ENVIRON, **CLAUDE_ENVIRON}
CLAIMED_HERE = "Agent Session identity claimed here: "
CODEX_CLAIM = f"Codex session {CODEX_SESSION} (from Codex environment)"
CLAUDE_CLAIM = f"Claude Code session {CLAUDE_SESSION} (from Claude Code environment)"
AMBIGUOUS = (
    f"the environment claims more than one live Agent Session (Codex session "
    f"{CODEX_SESSION} and Claude Code session {CLAUDE_SESSION}); set "
    f"{SESSION_OVERRIDE_VARIABLE}=<harness>:<session id> to say which session "
    f"this command belongs to"
)

IdentityLines = Callable[[ProcessLookup, Mapping[str, str]], dict[Harness, str]]
# The lookup of a command in a shell of the named process; ``None`` is a sandbox.
Within = Callable[[ProcessIdentity | None], ProcessLookup]


@pytest.fixture
def within(monkeypatch: pytest.MonkeyPatch) -> Within:
    """Both harnesses run, and a command sees the one enclosing it, or neither."""

    def lookup(host: ProcessIdentity | None) -> ProcessLookup:
        if host is None:
            return ISOLATED
        monkeypatch.setattr("dashpot.sessions.processes.os.getppid", lambda: host.pid)
        return table_lookup({CODEX.pid: CODEX, CLAUDE.pid: CLAUDE})

    return lookup


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return repository(tmp_path / "repo").resolve()


@pytest.fixture
def identity_lines(tmp_path: Path, project: Path) -> IdentityLines:
    """The identity line of each harness, from one ``integrate --status`` of both."""

    def lines(lookup: ProcessLookup, environ: Mapping[str, str]) -> dict[Harness, str]:
        combined = integrations_status(
            ("codex", "claude-code"),
            current=project,
            environment=IntegrationEnvironment(
                lookup=lookup,
                environ={
                    **environ,
                    "CODEX_HOME": str(tmp_path / "codex-home"),
                    "CLAUDE_CONFIG_DIR": str(tmp_path / "claude-home"),
                },
            ),
        )
        found: dict[Harness, str] = {}
        for report in combined.harnesses:
            [line] = [m for m in report.messages if m.startswith(CLAIMED_HERE)]
            found[report.harness] = line.removeprefix(CLAIMED_HERE)
        return found

    return lines


def overridden(claim: str, harness: Harness, named: str) -> str:
    return (
        f"{claim}, overridden: {SESSION_OVERRIDE_VARIABLE} names {named}, and "
        f"'dashpot work' goes by that alone (check 'dashpot integrate {harness} "
        f"--status')"
    )


def test_a_malformed_override_is_named_by_status_as_by_work_start(
    project: Path, identity_lines: IdentityLines, within: Within
) -> None:
    lookup = within(None)
    # It stands alone, so not even a live native claim is reported beside it.
    hook_record(project, CODEX_SESSION, "codex", CODEX)
    environ = {**CODEX_ENVIRON, SESSION_OVERRIDE_VARIABLE: "codex"}
    malformed = (
        f"{SESSION_OVERRIDE_VARIABLE} must be '<harness>:<session id>' with a "
        "supported harness (codex, claude-code, opencode); got 'codex'"
    )

    assert identity_lines(lookup, environ) == {
        "codex": malformed,
        "claude-code": malformed,
    }
    with pytest.raises(HarnessError) as refusal:
        start_issue_work(project, "build-observer", lookup=lookup, environ=environ)
    assert str(refusal.value) == malformed


@pytest.mark.parametrize(
    "host",
    [
        pytest.param(None, id="sandbox"),
        pytest.param(CODEX, id="codex-visible"),
        pytest.param(CLAUDE, id="claude-code-visible"),
    ],
)
def test_two_live_identities_are_ambiguous_to_status_as_to_work_start(
    project: Path,
    identity_lines: IdentityLines,
    within: Within,
    host: ProcessIdentity | None,
) -> None:
    lookup = within(host)
    records = [
        hook_record(project, CODEX_SESSION, "codex", CODEX),
        hook_record(project, CLAUDE_SESSION, "claude-code", CLAUDE),
    ]
    stored = [record.read_bytes() for record in records]

    assert identity_lines(lookup, BOTH) == {
        "codex": f"{CODEX_CLAIM}, ambiguous: {AMBIGUOUS}",
        "claude-code": f"{CLAUDE_CLAIM}, ambiguous: {AMBIGUOUS}",
    }
    assert [record.read_bytes() for record in records] == stored
    with pytest.raises(IssueWorkError) as refusal:
        start_issue_work(project, "build-observer", lookup=lookup, environ=BOTH)
    assert str(refusal.value) == AMBIGUOUS
    assert WorkStore(project).active()[0] == []


def test_an_identity_that_fails_validation_makes_no_other_ambiguous(
    project: Path, identity_lines: IdentityLines
) -> None:
    hook_record(project, CLAUDE_SESSION, "claude-code", CLAUDE)

    lines = identity_lines(ISOLATED, BOTH)

    assert lines["codex"].startswith(
        f"{CODEX_CLAIM}, rejected: no lifecycle hook record"
    )
    assert lines["claude-code"] == (
        f"{CLAUDE_CLAIM}, confirmed by its unknown hook record"
    )
    start_issue_work(project, "build-observer", lookup=ISOLATED, environ=BOTH)
    [work] = WorkStore(project).active()[0]
    assert (work.harness, work.session_id) == ("claude-code", CLAUDE_SESSION)


@pytest.mark.parametrize(
    ("native", "harness", "claim", "other", "session", "named"),
    [
        pytest.param(
            CODEX_ENVIRON,
            "codex",
            CODEX_CLAIM,
            "claude-code",
            CLAUDE_SESSION,
            f"Claude Code session {CLAUDE_SESSION}",
            id="codex-overridden",
        ),
        pytest.param(
            CLAUDE_ENVIRON,
            "claude-code",
            CLAUDE_CLAIM,
            "codex",
            CODEX_SESSION,
            f"Codex session {CODEX_SESSION}",
            id="claude-code-overridden",
        ),
    ],
)
def test_status_confirms_the_session_an_override_names_and_not_the_harness_own(
    project: Path,
    identity_lines: IdentityLines,
    native: Mapping[str, str],
    harness: Harness,
    claim: str,
    other: Harness,
    session: str,
    named: str,
) -> None:
    """In a sandbox, ``work start`` binds the session the override names."""
    hook_record(project, CODEX_SESSION, "codex", CODEX)
    hook_record(project, CLAUDE_SESSION, "claude-code", CLAUDE)
    environ = {**native, SESSION_OVERRIDE_VARIABLE: f"{other}:{session}"}

    assert identity_lines(ISOLATED, environ) == {
        harness: overridden(claim, other, named),
        other: f"{named} (from {SESSION_OVERRIDE_VARIABLE}), confirmed by its "
        f"unknown hook record",
    }
    start_issue_work(project, "build-observer", lookup=ISOLATED, environ=environ)
    [work] = WorkStore(project).active()[0]
    assert (work.harness, work.session_id) == (other, session)


@pytest.mark.parametrize(
    ("recorded", "host", "reason"),
    [
        pytest.param(
            True,
            CODEX,
            "the claimed Agent Session Identity does not corroborate the "
            "enclosing harness process",
            id="other-harness-visible",
        ),
        pytest.param(
            False,
            None,
            f"no lifecycle hook record for Claude Code session {CLAUDE_SESSION}",
            id="no-record",
        ),
    ],
)
def test_status_confirms_no_identity_where_an_override_is_refused(
    project: Path,
    identity_lines: IdentityLines,
    within: Within,
    recorded: bool,
    host: ProcessIdentity | None,
    reason: str,
) -> None:
    lookup = within(host)
    hook_record(project, CODEX_SESSION, "codex", CODEX)
    if recorded:
        hook_record(project, CLAUDE_SESSION, "claude-code", CLAUDE)
    environ = {
        **CODEX_ENVIRON,
        SESSION_OVERRIDE_VARIABLE: f"claude-code:{CLAUDE_SESSION}",
    }

    lines = identity_lines(lookup, environ)

    named = f"Claude Code session {CLAUDE_SESSION}"
    assert lines["codex"] == overridden(CODEX_CLAIM, "claude-code", named)
    assert lines["claude-code"].startswith(
        f"{named} (from {SESSION_OVERRIDE_VARIABLE}), rejected: {reason}"
    )
    with pytest.raises(IssueWorkError, match=reason):
        start_issue_work(project, "build-observer", lookup=lookup, environ=environ)
    assert WorkStore(project).active()[0] == []


def test_an_override_settles_two_live_identities_for_both_commands(
    project: Path, identity_lines: IdentityLines
) -> None:
    hook_record(project, CODEX_SESSION, "codex", CODEX)
    hook_record(project, CLAUDE_SESSION, "claude-code", CLAUDE)
    environ = {**BOTH, SESSION_OVERRIDE_VARIABLE: f"codex:{CODEX_SESSION}"}

    named = f"Codex session {CODEX_SESSION}"
    assert identity_lines(ISOLATED, environ) == {
        "codex": f"{named} (from {SESSION_OVERRIDE_VARIABLE}), confirmed by its "
        f"unknown hook record",
        "claude-code": overridden(CLAUDE_CLAIM, "codex", named),
    }
    start_issue_work(project, "build-observer", lookup=ISOLATED, environ=environ)
    [work] = WorkStore(project).active()[0]
    assert (work.harness, work.session_id) == ("codex", CODEX_SESSION)

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from typing import NoReturn

import pytest

from dashpot.core.command_outcomes import OutcomeNote
from dashpot.core.errors import DashpotError
from dashpot.core.event_log import EVENTS_DIRECTORY, EventLog, EventLogDestination
from dashpot.core.harness_names import Harness
from dashpot.core.model import ObservationTarget
from dashpot.core.runtime_events import ProcessIdentity as EventProcessIdentity
from dashpot.core.runtime_events import ProcessStart
from dashpot.core.state_paths import project_state_directory
from dashpot.core.timestamps import utc_stamp
from dashpot.issues.issue_resolution import IssueResolutionError
from dashpot.issues.issue_sources import IssueSourceRefreshError
from dashpot.sessions.agent_runs import observe_agent_runs
from dashpot.sessions.deferred_end import (
    RETURN_SECONDS,
    DeferredEnd,
    Settler,
    settle_session_end,
    spawn_settler,
)
from dashpot.sessions.harnesses import SESSION_OVERRIDE_VARIABLE, HarnessError
from dashpot.sessions.hook_publish import HookPublication, publish_hook_event
from dashpot.sessions.hook_records import session_directory, state_directory
from dashpot.sessions.processes import ProcessIdentity, ProcessLookup, ProcessPresent
from dashpot.sessions.session_identity import IssueWorkError, identify_agent_session
from dashpot.sessions.work import (
    relocate_issue_work,
    show_issue_work,
    show_session_events,
    start_issue_work,
    stop_issue_work,
)
from dashpot.sessions.work_store import SessionProcess, WorkStore
from factories import (
    CLAUDE,
    CODEX,
    EARLIER,
    LATER,
    add_submodule,
    dashpot_project,
    git,
    hook_record,
    init_repository,
    legacy_ended_record,
    write_project_config,
)
from helpers import absent, present, table_lookup, unobservable


def codex_lookup(_pid: int) -> ProcessPresent:
    return ProcessPresent(CODEX)


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


def repository(root: Path) -> Path:
    return dashpot_project(root)


def issue_ids(root: Path) -> dict[str, str]:
    active, _ = WorkStore(root).active()
    return {item.session_key: item.issue_id for item in active}


def test_start_resolves_reference_and_records_active_work(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    note = OutcomeNote()

    messages = start_issue_work(
        root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON, outcome=note
    )

    active, diagnostics = WorkStore(root).active()
    assert diagnostics == []
    assert len(active) == 1
    assert (note.action, note.harness, note.session_id, note.issue_id) == (
        "started",
        "codex",
        CODEX_SESSION,
        active[0].issue_id,
    )
    assert active[0].issue_reference == "build-observer"
    assert active[0].binding_provenance == "explicit-reference"
    assert active[0].harness == "codex"
    assert active[0].session_process is not None
    assert active[0].session_process.pid == 4242
    assert active[0].session_label == "codex pid 4242"
    assert "started work on build-observer" in messages[0]


def test_switch_ends_the_old_run_and_begins_a_new_one(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    first, _ = WorkStore(root).active()
    note = OutcomeNote()

    messages = start_issue_work(
        root, "fix-crash", lookup=codex_lookup, environ=CODEX_ENVIRON, outcome=note
    )

    second, _ = WorkStore(root).active()
    assert len(second) == 1
    assert (note.action, note.issue_id) == ("switched", second[0].issue_id)
    restarted = OutcomeNote()
    start_issue_work(
        root, "fix-crash", lookup=codex_lookup, environ=CODEX_ENVIRON, outcome=restarted
    )
    assert restarted.action == "restarted"
    assert second[0].issue_id != first[0].issue_id
    assert second[0].run_id != first[0].run_id
    assert "switched from build-observer to fix-crash" in messages[0]


def test_stop_ends_work_while_the_session_stays_identifiable(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    ids = issue_ids(root)
    stopped, again = OutcomeNote(), OutcomeNote()

    messages = stop_issue_work(
        root, lookup=codex_lookup, environ=CODEX_ENVIRON, outcome=stopped
    )

    active, _ = WorkStore(root).active()
    assert active == []
    assert messages == ["stopped work on build-observer"]
    assert stop_issue_work(
        root, lookup=codex_lookup, environ=CODEX_ENVIRON, outcome=again
    ) == ["no active Issue work for this session"]
    assert (stopped.action, stopped.session_id, stopped.issue_id) == (
        "stopped",
        CODEX_SESSION,
        *ids.values(),
    )
    assert (again.action, again.session_id, again.issue_id) == (
        "no-work",
        CODEX_SESSION,
        None,
    )


def test_stop_by_session_key_ends_an_orphaned_run_without_a_session(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    ((session_key, issue_id),) = issue_ids(root).items()
    stopped, again = OutcomeNote(), OutcomeNote()

    messages = stop_issue_work(
        root, session_key=session_key, lookup=absent(), outcome=stopped
    )

    active, _ = WorkStore(root).active()
    assert active == []
    assert messages == ["stopped orphaned work on build-observer for codex pid 4242"]
    assert stop_issue_work(
        root, session_key=session_key, lookup=absent(), outcome=again
    ) == [f"no active Issue work recorded for session {session_key}"]
    # The command names the orphaned session whose run it ended.
    assert (stopped.action, stopped.harness, stopped.issue_id) == (
        "stopped",
        "codex",
        issue_id,
    )
    assert (again.action, again.issue_id) == ("no-work", None)


def test_stop_by_session_key_refuses_a_live_session(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    (session_key,) = issue_ids(root)

    with pytest.raises(IssueWorkError, match="still running"):
        stop_issue_work(root, session_key=session_key, lookup=present(CODEX))

    active, _ = WorkStore(root).active()
    assert len(active) == 1


def test_stop_by_session_key_refuses_an_identity_route_session_still_placed(
    tmp_path: Path,
) -> None:
    # A sandboxed session whose hook could not publish a host process is
    # recorded by Agent Session Identity alone; its hook record is the only
    # evidence of liveness, and an unended one is not evidence it is over.
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", None)
    start_issue_work(root, "build-observer", lookup=ISOLATED, environ=CODEX_ENVIRON)
    (session_key,) = issue_ids(root)
    (work,) = WorkStore(root).active()[0]
    assert work.session_process is None

    with pytest.raises(IssueWorkError, match="still running"):
        stop_issue_work(root, session_key=session_key, lookup=absent())
    assert len(WorkStore(root).active()[0]) == 1

    hook_record(root, CODEX_SESSION, "codex", None, state="ended")
    messages = stop_issue_work(root, session_key=session_key, lookup=absent())

    assert messages[0].startswith("stopped orphaned work on build-observer")
    assert WorkStore(root).active()[0] == []


def test_show_lists_active_work_at_the_worktree(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    assert show_issue_work(root) == ["no active Issue work at this worktree"]

    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)

    messages = show_issue_work(root)
    assert len(messages) == 1
    assert "build-observer" in messages[0]
    assert "codex pid 4242" in messages[0]


def session_event_log(
    root: Path, session_id: str, at: datetime, *, run: str = "a" * 32
) -> EventLog:
    """A Codex hook's Event Log in ``root``'s checkout, stamped at ``at``."""
    return EventLog(
        EventLogDestination(project_state_directory(root) / EVENTS_DIRECTORY),
        identity=EventProcessIdentity(
            run_id=run, kind="hook:codex:Stop", harness="codex", session_id=session_id
        ),
        level="standard",
        facts=lambda: ProcessStart(
            version="0.1.0",
            install_kind="editable",
            revision="unknown",
            pid=4242,
            python_version="3.14.0",
        ),
        clock=lambda: at,
        monotonic=lambda: 0.0,
    )


def test_show_lists_the_sessions_recent_outcomes_from_its_event_log(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    now = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)
    at = now - timedelta(hours=1)
    own = session_event_log(root, CODEX_SESSION, at)
    own.start()
    own.end(1)
    other = session_event_log(root, CLAUDE_SESSION, at, run="b" * 32)
    other.end(1)
    stamp = utc_stamp(at)

    assert show_session_events(
        root, lookup=codex_lookup, environ=CODEX_ENVIRON, now=now
    ) == [
        "recent events of codex pid 4242:",
        f"  {stamp} standard hook:codex:Stop process.end "
        f"dashpot.agent_session.harness=codex "
        f"dashpot.agent_session.id={CODEX_SESSION} "
        f"process.exit.code=1 dashpot.duration_seconds=0",
    ]
    # Outside the session, or at a Worktree with nothing to list, nothing is added.
    assert show_session_events(root, lookup=codex_lookup, environ={}, now=now) == []
    assert (
        show_session_events(
            root,
            lookup=codex_lookup,
            environ=CODEX_ENVIRON,
            now=now + timedelta(days=8),
        )
        == []
    )


def test_a_version_one_work_store_record_remains_readable(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    (path,) = WorkStore(root).directory.glob("*.json")
    record = json.loads(path.read_text())
    record["version"] = 1
    record.pop("relocation", None)
    path.write_text(json.dumps(record))

    active, diagnostics = WorkStore(root).active()

    assert len(active) == 1
    assert active[0].relocation is None
    assert diagnostics == []


def test_a_version_one_record_cannot_claim_version_two_relocation_semantics(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    (path,) = WorkStore(root).directory.glob("*.json")
    record = json.loads(path.read_text())
    record["version"] = 1
    record["relocation"] = {
        "targetWorktree": "/other",
        "requestedAt": "2026-09-05T05:20:00.000000Z",
    }
    path.write_text(json.dumps(record))

    active, diagnostics = WorkStore(root).active()

    assert active == []
    assert "version 1" in diagnostics[0].message


def test_start_refuses_when_this_sessions_own_record_is_unreadable(
    tmp_path: Path,
) -> None:
    # Writing beside an unreadable record for this session's key would leave
    # two records for one session, so the start is a refusal (issue #77 O-A5).
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    (record_path,) = WorkStore(root).directory.glob("*.json")
    record_path.write_text("not json")

    with pytest.raises(DashpotError, match="Cannot read Work Store record"):
        start_issue_work(root, "fix-crash", lookup=codex_lookup, environ=CODEX_ENVIRON)

    assert sorted(WorkStore(root).directory.glob("*.json")) == [record_path]


def test_start_refuses_unreadable_records_that_could_hide_ownership(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    corrupt = WorkStore(root).directory / "other-session.json"
    corrupt.parent.mkdir(parents=True)
    corrupt.write_text("not json")
    with pytest.raises(DashpotError, match="Cannot read Work Store record"):
        start_issue_work(
            root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON
        )
    assert WorkStore(root).active()[0] == []


def test_stop_surfaces_unreadable_records_beside_the_outcome(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    corrupt = WorkStore(root).directory / "other-session.json"
    corrupt.parent.mkdir(parents=True)
    corrupt.write_text("not json")

    messages = stop_issue_work(root, lookup=codex_lookup, environ=CODEX_ENVIRON)

    assert messages[0] == "no active Issue work for this session"
    assert "Cannot read Work Store record" in messages[1]


def test_stop_by_session_key_refuses_an_unreadable_record(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    (session_key,) = issue_ids(root)
    WorkStore(root).record_path(session_key).write_text("not json")

    with pytest.raises(DashpotError, match="Cannot read Work Store record"):
        stop_issue_work(root, session_key=session_key, lookup=absent())


def test_opt_in_requires_an_enclosing_supported_session(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")

    with pytest.raises(IssueWorkError, match="supported agent session"):
        start_issue_work(root, "build-observer", lookup=absent())


def test_unmatched_reference_is_an_actionable_error(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)

    with pytest.raises(IssueResolutionError, match="did not match an Issue"):
        start_issue_work(
            root, "no-such-issue", lookup=codex_lookup, environ=CODEX_ENVIRON
        )

    active, _ = WorkStore(root).active()
    assert active == []


def test_unavailable_issue_source_defers_resolution(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    write_project_config(root, issue_source={"kind": "markdown", "path": "missing"})

    with pytest.raises(IssueSourceRefreshError, match="unavailable"):
        start_issue_work(
            root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON
        )


def test_session_identity_is_stable_for_one_named_session(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    first = identify_agent_session(codex_lookup, worktree=root, environ=CODEX_ENVIRON)
    second = identify_agent_session(ISOLATED, worktree=root, environ=CODEX_ENVIRON)
    assert first.session_key == second.session_key
    assert first.session_id == second.session_id == CODEX_SESSION


def test_claude_code_session_can_opt_into_issue_work(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CLAUDE_SESSION, "claude-code", CLAUDE)

    messages = start_issue_work(
        root, "build-observer", lookup=present(CLAUDE), environ=CLAUDE_ENVIRON
    )

    active, _ = WorkStore(root).active()
    assert active[0].harness == "claude-code"
    assert active[0].session_key.startswith("claude-code-session-")
    assert "started work on build-observer" in messages[0]


def test_codex_and_claude_code_runs_on_one_issue_are_independent(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CLAUDE_SESSION, "claude-code", CLAUDE)
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    start_issue_work(
        root, "build-observer", lookup=present(CLAUDE), environ=CLAUDE_ENVIRON
    )

    active, _ = WorkStore(root).active()

    assert len(active) == 2
    assert {work.harness for work in active} == {"codex", "claude-code"}
    assert len({work.run_id for work in active}) == 2


def test_bare_issue_number_resolves_like_the_prefixed_hint(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)

    start_issue_work(root, "2", lookup=codex_lookup, environ=CODEX_ENVIRON)
    bare, _ = WorkStore(root).active()
    start_issue_work(root, "#2", lookup=codex_lookup, environ=CODEX_ENVIRON)
    prefixed, _ = WorkStore(root).active()

    assert bare[0].issue_id == "I_crash"
    assert prefixed[0].issue_id == bare[0].issue_id
    assert prefixed[0].issue_reference == bare[0].issue_reference == "fix-crash"


# --- Sandboxed Agent Sessions: identity by Agent Session Identity -----------

ISOLATED = unobservable("isolated-namespace")
CODEX_SESSION = "01a05099-1563-79a3-8504-e30d50949ca6"
CLAUDE_SESSION = "01c7192b-2990-4f83-ad33-290ac22eb4d1"
CODEX_ENVIRON = {"CODEX_THREAD_ID": CODEX_SESSION}
OTHER_CODEX_SESSION = "01a05099-1563-79a3-8504-e30d50949cb7"
CLAUDE_ENVIRON = {"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION, "CLAUDE_PID": "7777"}


def test_isolated_namespace_without_a_claim_reproduces_the_gap(tmp_path: Path) -> None:
    """The real sandbox lookup result, and no identity, is the #53 failure."""
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)

    with pytest.raises(IssueWorkError, match="isolated process namespace") as failure:
        start_issue_work(root, "build-observer", lookup=ISOLATED, environ={})

    assert "no supported agent session encloses this command" in str(failure.value)
    assert "dashpot integrate <harness> --status" in str(failure.value)
    active, _ = WorkStore(root).active()
    assert active == []


def test_codex_session_opts_in_from_its_sandbox_by_hook_identity(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)

    messages = start_issue_work(
        root, "build-observer", lookup=ISOLATED, environ=CODEX_ENVIRON
    )

    active, diagnostics = WorkStore(root).active()
    assert diagnostics == []
    assert len(active) == 1
    work = active[0]
    assert work.harness == "codex"
    assert work.session_id == CODEX_SESSION
    # The hook published the harness's host process; the record keys and
    # labels the session exactly as the process route would have.
    assert work.session_process == SessionProcess(
        pid=CODEX.pid, started_at=CODEX.started_at
    )
    assert work.session_key.startswith("codex-session-")
    assert work.session_label == "codex pid 4242"
    assert "started work on build-observer" in messages[0]


def test_claude_code_session_opts_in_from_a_hidden_ancestry_by_hook_identity(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CLAUDE_SESSION, "claude-code", CLAUDE)

    start_issue_work(root, "build-observer", lookup=ISOLATED, environ=CLAUDE_ENVIRON)

    active, _ = WorkStore(root).active()
    assert active[0].harness == "claude-code"
    assert active[0].session_id == CLAUDE_SESSION
    assert active[0].session_label == "claude-code pid 7777"
    assert active[0].session_key.startswith("claude-code-session-")


def test_claude_code_with_visible_ancestry_records_its_corroborated_identity(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CLAUDE_SESSION, "claude-code", CLAUDE)

    start_issue_work(
        root, "build-observer", lookup=present(CLAUDE), environ=CLAUDE_ENVIRON
    )

    active, _ = WorkStore(root).active()
    assert active[0].session_key.startswith("claude-code-session-")
    assert active[0].session_id == CLAUDE_SESSION
    assert active[0].session_label == "claude-code pid 7777"


def test_visible_ancestry_refuses_a_claim_that_does_not_corroborate(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    other = ProcessIdentity(9999, 1, "claude", "Tue Aug 25 03:00:00 2026")
    hook_record(root, CLAUDE_SESSION, "claude-code", other)
    with pytest.raises(IssueWorkError):
        start_issue_work(
            root, "build-observer", lookup=present(CLAUDE), environ=CLAUDE_ENVIRON
        )
    assert WorkStore(root).active()[0] == []


def test_identity_route_is_stable_across_start_switch_and_stop(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)

    start_issue_work(root, "build-observer", lookup=ISOLATED, environ=CODEX_ENVIRON)
    first, _ = WorkStore(root).active()
    switched = start_issue_work(
        root, "fix-crash", lookup=ISOLATED, environ=CODEX_ENVIRON
    )
    second, _ = WorkStore(root).active()
    stopped = stop_issue_work(root, lookup=ISOLATED, environ=CODEX_ENVIRON)

    assert "switched from build-observer to fix-crash" in switched[0]
    assert len(second) == 1
    assert second[0].session_key == first[0].session_key
    assert second[0].issue_id == "I_crash"
    assert stopped == ["stopped work on fix-crash"]
    assert WorkStore(root).active()[0] == []


def test_a_session_keeps_one_record_across_sandboxed_and_host_commands(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CLAUDE_SESSION, "claude-code", CLAUDE)
    start_issue_work(
        root, "build-observer", lookup=present(CLAUDE), environ=CLAUDE_ENVIRON
    )

    messages = stop_issue_work(root, lookup=ISOLATED, environ=CLAUDE_ENVIRON)

    assert messages == ["stopped work on build-observer"]
    assert WorkStore(root).active()[0] == []


@pytest.mark.parametrize(
    ("harness", "session_id", "environ"),
    [
        ("codex", CODEX_SESSION, CODEX_ENVIRON),
        ("claude-code", CLAUDE_SESSION, CLAUDE_ENVIRON),
    ],
)
def test_a_record_without_a_hook_process_is_keyed_by_session_identity(
    tmp_path: Path,
    harness: str,
    session_id: str,
    environ: dict[str, str],
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, session_id, harness, None)

    start_issue_work(root, "build-observer", lookup=ISOLATED, environ=environ)

    active, _ = WorkStore(root).active()
    assert active[0].session_process is None
    assert active[0].session_id == session_id
    assert active[0].session_key.startswith(f"{harness}-session-")
    assert session_id not in active[0].session_key
    assert active[0].session_label == f"{harness} session {session_id}"
    assert stop_issue_work(root, lookup=ISOLATED, environ=environ) == [
        "stopped work on build-observer"
    ]


def test_legacy_unnamed_record_requires_explicit_recovery(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    store = WorkStore(root)
    (named,) = store.active()[0]
    unnamed = replace(named, session_id=None)
    assert store.stop_current(named)
    store.start(unnamed)
    with pytest.raises(IssueWorkError, match="ownership of legacy Agent Run"):
        start_issue_work(root, "fix-crash", lookup=ISOLATED, environ=CODEX_ENVIRON)
    assert store.active()[0] == [unnamed]
    with pytest.raises(IssueWorkError, match="still running"):
        stop_issue_work(root, session_key=unnamed.session_key, lookup=ISOLATED)
    stop_issue_work(root, session_key=unnamed.session_key, lookup=absent())
    assert store.active()[0] == []


@pytest.mark.parametrize(
    ("arrange", "environ", "expected"),
    [
        pytest.param(
            lambda root: None,
            CODEX_ENVIRON,
            "no lifecycle hook record for Codex session",
            id="missing",
        ),
        pytest.param(
            lambda root: hook_record(root, CODEX_SESSION, "claude-code", CLAUDE),
            CODEX_ENVIRON,
            "no lifecycle hook record for Codex session",
            id="cross-harness",
        ),
        pytest.param(
            # A graceful SessionEnd removes the record; an ended record is a
            # legacy shape that still identifies no running session.
            lambda root: legacy_ended_record(root, CLAUDE_SESSION, "claude-code"),
            CLAUDE_ENVIRON,
            "is stale (ended)",
            id="ended",
        ),
        pytest.param(
            lambda root: hook_record(
                root,
                CLAUDE_SESSION,
                "claude-code",
                ProcessIdentity(4141, 1, "claude", "Tue Aug 25 02:00:00 2026"),
            ),
            CLAUDE_ENVIRON,
            "published for pid 4141",
            id="pid-mismatch",
        ),
        pytest.param(
            lambda root: (
                session_directory(root).mkdir(parents=True),
                (session_directory(root) / f"{CODEX_SESSION}.json").write_text(
                    "{not json"
                ),
            ),
            CODEX_ENVIRON,
            "cannot be read",
            id="unreadable",
        ),
    ],
)
def test_rejected_identities_fail_actionably_and_write_no_binding(
    tmp_path: Path,
    arrange: Callable[[Path], object],
    environ: dict[str, str],
    expected: str,
) -> None:
    root = repository(tmp_path / "repo")
    arrange(root)

    with pytest.raises(IssueWorkError, match=re.escape(expected)):
        start_issue_work(root, "build-observer", lookup=ISOLATED, environ=environ)

    assert WorkStore(root).active()[0] == []
    with pytest.raises(IssueWorkError, match=re.escape(expected)):
        stop_issue_work(root, lookup=ISOLATED, environ=environ)


def test_a_gone_session_record_is_stale_not_an_identity(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)

    with pytest.raises(IssueWorkError, match="process is gone"):
        start_issue_work(root, "build-observer", lookup=absent(), environ=CODEX_ENVIRON)

    assert WorkStore(root).active()[0] == []


def test_coexisting_harness_identities_are_ambiguous_until_named(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    hook_record(root, CLAUDE_SESSION, "claude-code", CLAUDE)
    both = {**CODEX_ENVIRON, **CLAUDE_ENVIRON}

    with pytest.raises(IssueWorkError, match="more than one live Agent Session"):
        start_issue_work(root, "build-observer", lookup=ISOLATED, environ=both)
    assert WorkStore(root).active()[0] == []

    named = {**both, SESSION_OVERRIDE_VARIABLE: f"codex:{CODEX_SESSION}"}
    start_issue_work(root, "build-observer", lookup=ISOLATED, environ=named)

    active, _ = WorkStore(root).active()
    assert [work.harness for work in active] == ["codex"]
    assert active[0].session_id == CODEX_SESSION


def test_coexisting_harnesses_resolve_when_only_one_identity_is_live(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CLAUDE_SESSION, "claude-code", CLAUDE)
    both = {**CODEX_ENVIRON, **CLAUDE_ENVIRON}

    start_issue_work(root, "build-observer", lookup=ISOLATED, environ=both)

    active, _ = WorkStore(root).active()
    assert [work.harness for work in active] == ["claude-code"]


def test_codex_and_claude_code_sandboxed_runs_on_one_issue_are_independent(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    hook_record(root, CLAUDE_SESSION, "claude-code", CLAUDE)

    start_issue_work(root, "build-observer", lookup=ISOLATED, environ=CODEX_ENVIRON)
    start_issue_work(root, "build-observer", lookup=ISOLATED, environ=CLAUDE_ENVIRON)

    active, _ = WorkStore(root).active()
    assert {work.harness for work in active} == {"codex", "claude-code"}
    assert len({work.session_key for work in active}) == 2
    assert stop_issue_work(root, lookup=ISOLATED, environ=CODEX_ENVIRON) == [
        "stopped work on build-observer"
    ]
    assert [work.harness for work in WorkStore(root).active()[0]] == ["claude-code"]


def test_override_must_name_a_supported_harness(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")

    with pytest.raises(HarnessError, match=SESSION_OVERRIDE_VARIABLE):
        start_issue_work(
            root,
            "build-observer",
            lookup=ISOLATED,
            environ={SESSION_OVERRIDE_VARIABLE: "cursor:abc"},
        )


def test_claim_without_a_worktree_cannot_be_validated() -> None:
    with pytest.raises(IssueWorkError, match="only be validated at a Worktree"):
        identify_agent_session(ISOLATED, environ=CODEX_ENVIRON)


# --- One active Agent Run per session across a Repository's Worktrees -------


def linked_worktree(root: Path, path: Path, branch: str) -> Path:
    """Commit the Project's configuration and Issues, then link a Worktree."""
    subprocess.run(["git", "add", ".dashpot", "issues"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "seed"], cwd=root, check=True)
    subprocess.run(
        ["git", "worktree", "add", "-q", "-b", branch, str(path)],
        cwd=root,
        check=True,
    )
    return path.resolve()


def two_worktrees(tmp_path: Path) -> tuple[Path, Path]:
    main = repository(tmp_path / "repo").resolve()
    linked = linked_worktree(main, tmp_path / "repo-linked", "linked")
    return main, linked


def test_work_starts_in_a_linked_worktree_without_the_issue_files(
    tmp_path: Path,
) -> None:
    main, linked = two_worktrees(tmp_path)
    git(linked, "rm", "-q", "-r", "issues")
    hook_record(linked, CODEX_SESSION, "codex", CODEX)

    messages = start_issue_work(
        linked, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON
    )

    assert messages[0].startswith("started work on build-observer")
    assert list(issue_ids(linked).values()) == ["I_observer"]
    assert issue_ids(main) == {}


def submodule_worktrees(tmp_path: Path) -> tuple[Path, Path]:
    """A Project that is a submodule of another Repository, and a linked Worktree of it."""
    source = repository(tmp_path / "source")
    git(source, "add", ".dashpot", "issues")
    git(source, "commit", "-q", "-m", "seed")
    nested = add_submodule(init_repository(tmp_path / "outer"), source, "nested")
    linked = (tmp_path / "nested-linked").resolve()
    git(nested, "worktree", "add", "-q", "-b", "linked", str(linked))
    return nested, linked


def test_a_session_in_a_submodule_starts_shows_and_stops_issue_work(
    tmp_path: Path,
) -> None:
    """Its hook record and its run are both in the submodule's own checkout."""
    nested, _linked = submodule_worktrees(tmp_path)
    record = hook_record(nested, CODEX_SESSION, "codex", CODEX)
    record.write_text(
        json.dumps({**json.loads(record.read_text()), "liveSubagents": ["worker-1"]})
    )

    started = start_issue_work(
        nested, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON
    )

    assert started[0].startswith("started work on build-observer")
    shown = show_issue_work(nested, lookup=codex_lookup)
    assert "build-observer" in shown[0]
    assert "worker-1" in shown[1]
    assert stop_issue_work(nested, lookup=codex_lookup, environ=CODEX_ENVIRON) == [
        "stopped work on build-observer"
    ]
    assert issue_ids(nested) == {}


def test_a_session_that_leaves_a_submodules_checkout_takes_its_one_run_along(
    tmp_path: Path,
) -> None:
    nested, linked = submodule_worktrees(tmp_path)
    hook_record(nested, CODEX_SESSION, "codex", CODEX)
    start_issue_work(
        nested, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON
    )
    hook_record(linked, CODEX_SESSION, "codex", CODEX, at=LATER)

    messages = start_issue_work(
        linked, "fix-crash", lookup=codex_lookup, environ=CODEX_ENVIRON
    )

    assert messages[0].startswith(f"switched from build-observer at {nested} to ")
    assert issue_ids(nested) == {}
    assert len(issue_ids(linked)) == 1


def target(worktree: Path) -> ObservationTarget:
    return ObservationTarget(
        path=str(worktree),
        head="abc123",
        branch="main",
        detached=False,
        dirty=False,
        availability="available",
        elapsed_ms=0,
        diagnostics=[],
        role="main",
    )


ROUTES = [
    pytest.param(codex_lookup, CODEX_ENVIRON, id="process-route"),
    pytest.param(ISOLATED, CODEX_ENVIRON, id="sandboxed-claim"),
]


def test_codex_declares_where_its_active_run_will_resume(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    (before,) = WorkStore(a).active()[0]
    note = OutcomeNote()

    messages = relocate_issue_work(
        a, b, lookup=codex_lookup, environ=CODEX_ENVIRON, outcome=note
    )

    (pending,) = WorkStore(a).active()[0]
    assert (note.action, note.target_path, note.issue_id) == (
        "relocation-prepared",
        b,
        before.issue_id,
    )
    assert messages == [
        f"prepared this Agent Run to resume at {b}; exit this Codex client "
        f"before resuming session {CODEX_SESSION} there"
    ]
    assert pending.run_id == before.run_id
    assert pending.started_at == before.started_at
    assert pending.relocation is not None
    assert pending.relocation.target_worktree == str(b)
    assert WorkStore(b).active()[0] == []


def test_relocation_requires_a_confirmed_codex_identity(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)

    with pytest.raises(IssueWorkError, match="supported agent session"):
        relocate_issue_work(a, b, lookup=codex_lookup, environ={})

    assert WorkStore(a).active()[0][0].relocation is None


def test_relocation_refuses_a_target_outside_the_linked_worktrees(
    tmp_path: Path,
) -> None:
    a, _b = two_worktrees(tmp_path)
    unrelated = repository(tmp_path / "unrelated")
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)

    with pytest.raises(IssueWorkError, match="not a linked Worktree"):
        relocate_issue_work(a, unrelated, lookup=codex_lookup, environ=CODEX_ENVIRON)

    assert WorkStore(a).active()[0][0].relocation is None


def test_relocation_refuses_unreadable_work_store_state(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    unreadable = WorkStore(b).record_path("other-session")
    unreadable.parent.mkdir(parents=True)
    unreadable.write_text("not json")

    with pytest.raises(DashpotError, match="repair the Work Store"):
        relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)

    assert WorkStore(a).active()[0][0].relocation is None


def test_session_end_keeps_a_declared_codex_relocation_pending(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    (before,) = WorkStore(a).active()[0]

    session_end(a, CODEX_SESSION, "codex", CODEX)

    (pending,) = WorkStore(a).active()[0]
    assert pending == before
    assert session_directory(a).joinpath(f"{CODEX_SESSION}.json").exists() is False


def test_relocation_preserves_a_named_process_keyed_run(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    store = WorkStore(a)
    (named,) = store.active()[0]
    assert store.stop_current(named)
    legacy = replace(named, session_key="codex-4242-legacy")
    store.start(legacy)

    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    (pending,) = WorkStore(a).active()[0]
    assert pending.session_id == CODEX_SESSION
    assert pending.run_id == legacy.run_id

    session_end(a, CODEX_SESSION, "codex", CODEX)

    assert WorkStore(a).active()[0] == [pending]


@pytest.mark.parametrize("with_process", [True, False])
def test_target_hook_completes_the_declared_relocation_as_the_same_run(
    tmp_path: Path,
    with_process: bool,
) -> None:
    a, b = two_worktrees(tmp_path)
    resumed = ProcessIdentity(5252, 1, "codex", "Sat Sep 05 05:20:00 2026")
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    (before,) = WorkStore(a).active()[0]
    ending = session_end(a, CODEX_SESSION, "codex", CODEX)

    publication = publish_hook_event(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(b),
            "hook_event_name": "SessionStart",
        },
        process=resumed if with_process else None,
        harness="codex",
        lookup=table_lookup({resumed.pid: resumed} if with_process else {}),
    )

    # The pending relocation outlives SessionEnd; the target hook moves it.
    # The resumed session's start begins no turn (ADR 0106).
    assert ending.work == "unchanged"
    assert (publication.state, publication.work, publication.issue_id) == (
        "waiting",
        "relocated",
        before.issue_id,
    )
    assert WorkStore(a).active()[0] == []
    (continued,) = WorkStore(b).active()[0]
    assert continued.run_id == before.run_id
    assert continued.started_at == before.started_at
    assert continued.issue_id == before.issue_id
    assert continued.relocation is None
    assert continued.session_process == (
        SessionProcess(pid=resumed.pid, started_at=resumed.started_at)
        if with_process
        else None
    )
    assert continued.working_directory == str(b)
    assert continued.branch == "linked"
    assert continued.session_label == (
        "codex pid 5252" if with_process else f"codex session {CODEX_SESSION}"
    )


def test_target_hook_repairs_the_persisted_two_record_crash_window(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    resumed = ProcessIdentity(5252, 1, "codex", "Sat Sep 05 05:20:00 2026")
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    (pending,) = WorkStore(a).active()[0]
    session_end(a, CODEX_SESSION, "codex", CODEX)
    WorkStore(b).start(
        replace(
            pending,
            session_label=f"codex pid {resumed.pid}",
            session_process=SessionProcess(
                pid=resumed.pid, started_at=resumed.started_at
            ),
            working_directory=str(b),
            branch="linked",
            relocation=None,
        )
    )

    publish_hook_event(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(b),
            "hook_event_name": "UserPromptSubmit",
        },
        process=resumed,
        harness="codex",
        lookup=table_lookup({resumed.pid: resumed}),
    )

    assert WorkStore(a).active()[0] == []
    (continued,) = WorkStore(b).active()[0]
    assert continued.run_id == pending.run_id
    assert continued.relocation is None


def test_a_retry_from_a_new_process_repairs_the_two_record_crash_window(
    tmp_path: Path,
) -> None:
    # A crash between the two writes leaves the copy the pre-crash client
    # completed at B; after a reboot the resumed client has another process.
    a, b = two_worktrees(tmp_path)
    before_crash = ProcessIdentity(5252, 1, "codex", "Sat Sep 05 05:20:00 2026")
    after_reboot = ProcessIdentity(6161, 1, "codex", "Sat Sep 05 06:30:00 2026")
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    (pending,) = WorkStore(a).active()[0]
    session_end(a, CODEX_SESSION, "codex", CODEX)
    WorkStore(b).start(
        replace(
            pending,
            session_label=f"codex pid {before_crash.pid}",
            session_process=SessionProcess(
                pid=before_crash.pid, started_at=before_crash.started_at
            ),
            working_directory=str(b),
            branch="linked",
            relocation=None,
        )
    )

    publication = publish_hook_event(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(b),
            "hook_event_name": "UserPromptSubmit",
        },
        process=after_reboot,
        harness="codex",
        lookup=table_lookup({after_reboot.pid: after_reboot}),
    )

    assert (publication.work, publication.issue_id) == ("relocated", pending.issue_id)
    assert WorkStore(a).active()[0] == []
    (continued,) = WorkStore(b).active()[0]
    assert continued.run_id == pending.run_id
    assert continued.started_at == pending.started_at
    assert continued.relocation is None
    assert continued.session_process == SessionProcess(
        pid=after_reboot.pid, started_at=after_reboot.started_at
    )
    assert continued.session_label == f"codex pid {after_reboot.pid}"


def test_a_different_run_at_the_target_is_never_taken_for_an_interrupted_move(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    resumed = ProcessIdentity(5252, 1, "codex", "Sat Sep 05 05:20:00 2026")
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    (pending,) = WorkStore(a).active()[0]
    session_end(a, CODEX_SESSION, "codex", CODEX)
    other = replace(
        pending,
        started_at="2026-09-05T06:00:00Z",
        working_directory=str(b),
        relocation=None,
    )
    WorkStore(b).start(other)

    publication = publish_hook_event(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(b),
            "hook_event_name": "UserPromptSubmit",
        },
        process=resumed,
        harness="codex",
        lookup=table_lookup({resumed.pid: resumed}),
    )

    assert publication.work == "unchanged"
    assert WorkStore(a).active()[0] == [pending]
    assert WorkStore(b).active()[0] == [other]


def test_an_abandoned_relocation_remains_visible_and_actionable(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    session_end(a, CODEX_SESSION, "codex", CODEX)

    runs, diagnostics = observe_agent_runs(
        {"project:test": [target(a), target(b)]},
        state_directory(),
        lookup=absent(),
    )

    assert [(run.issue_id, run.state, run.started_at) for run in runs] == [
        ("I_observer", "unknown", WorkStore(a).active()[0][0].started_at)
    ]
    assert [item.code for item in diagnostics] == ["work-relocation-pending"]
    assert str(b) in diagnostics[0].message
    assert "work stop --session" in diagnostics[0].message
    assert "relocation pending" in show_issue_work(a)[0]


def test_a_resume_at_the_wrong_target_cannot_reassign_the_pending_run(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    c = (tmp_path / "repo-third").resolve()
    subprocess.run(
        ["git", "worktree", "add", "-q", "-b", "third", str(c)],
        cwd=a,
        check=True,
    )
    resumed = ProcessIdentity(5252, 1, "codex", "Sat Sep 05 05:20:00 2026")
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    session_end(a, CODEX_SESSION, "codex", CODEX)
    publish_hook_event(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(c),
            "hook_event_name": "SessionStart",
        },
        process=resumed,
        harness="codex",
        lookup=table_lookup({resumed.pid: resumed}),
    )

    with pytest.raises(IssueWorkError, match=re.escape(f"prepared to resume at {b}")):
        start_issue_work(
            c,
            "build-observer",
            lookup=present(resumed),
            environ=CODEX_ENVIRON,
        )

    assert len(WorkStore(a).active()[0]) == 1
    assert WorkStore(b).active()[0] == []
    assert WorkStore(c).active()[0] == []
    _runs, diagnostics = observe_agent_runs(
        {"project:test": [target(a), target(b), target(c)]},
        state_directory(),
        lookup=table_lookup({resumed.pid: resumed}),
    )
    assert [item.code for item in diagnostics] == ["work-relocation-mismatched"]
    assert str(c) in diagnostics[0].message
    assert str(b) in diagnostics[0].message


def test_start_cannot_bypass_an_unreadable_pending_source(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    resumed = ProcessIdentity(5252, 1, "codex", "Sat Sep 05 05:20:00 2026")
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    session_end(a, CODEX_SESSION, "codex", CODEX)
    (source_record,) = WorkStore(a).directory.glob("*.json")
    source_record.write_text("not json")
    publish_hook_event(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(b),
            "hook_event_name": "SessionStart",
        },
        process=resumed,
        harness="codex",
        lookup=table_lookup({resumed.pid: resumed}),
    )

    with pytest.raises(DashpotError, match="Cannot read Work Store record"):
        start_issue_work(
            b,
            "build-observer",
            lookup=present(resumed),
            environ=CODEX_ENVIRON,
        )

    assert source_record.read_text() == "not json"
    assert WorkStore(b).active()[0] == []


def test_concurrent_codex_clients_cannot_complete_a_relocation(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    resumed = ProcessIdentity(5252, 1, "codex", "Sat Sep 05 05:20:00 2026")
    both_live = table_lookup({CODEX.pid: CODEX, resumed.pid: resumed})
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    (before,) = WorkStore(a).active()[0]

    publish_hook_event(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(b),
            "hook_event_name": "SessionStart",
        },
        process=resumed,
        harness="codex",
        lookup=both_live,
    )

    assert WorkStore(a).active()[0] == [before]
    assert WorkStore(b).active()[0] == []
    _runs, diagnostics = observe_agent_runs(
        {"project:test": [target(a), target(b)]},
        state_directory(),
        lookup=both_live,
    )
    assert [item.code for item in diagnostics] == ["work-relocation-concurrent"]
    assert str(a) in diagnostics[0].message
    assert str(b) in diagnostics[0].message

    session_end(a, CODEX_SESSION, "codex", CODEX)
    publish_hook_event(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(b),
            "hook_event_name": "UserPromptSubmit",
        },
        process=resumed,
        harness="codex",
        lookup=table_lookup({resumed.pid: resumed}),
    )

    assert WorkStore(a).active()[0] == []
    assert WorkStore(b).active()[0][0].run_id == before.run_id


def test_a_live_client_publishing_to_the_global_store_blocks_completion(
    tmp_path: Path,
) -> None:
    # The old client's checkout predates its configuration, so its records
    # go to the global store rather than A's (ADR 0069).
    a, b = two_worktrees(tmp_path)
    resumed = ProcessIdentity(5252, 1, "codex", "Sat Sep 05 05:20:00 2026")
    both_live = table_lookup({CODEX.pid: CODEX, resumed.pid: resumed})
    hook_record(a, CODEX_SESSION, "codex", CODEX, store=state_directory())
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    (before,) = WorkStore(a).active()[0]

    publication = publish_hook_event(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(b),
            "hook_event_name": "SessionStart",
        },
        process=resumed,
        harness="codex",
        lookup=both_live,
    )

    assert publication.work == "unchanged"
    assert WorkStore(a).active()[0] == [before]
    assert WorkStore(b).active()[0] == []


@pytest.mark.parametrize("session", ["unrelated", "the run's own"])
def test_an_ordinary_hook_creates_no_state_at_another_worktree(
    tmp_path: Path, session: str
) -> None:
    # Neither session has an intent naming A, so no store needs locking.
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    if session == "the run's own":
        relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    (before,) = WorkStore(a).active()[0]
    session_id = CODEX_SESSION if session == "the run's own" else OTHER_CODEX_SESSION

    publication = publish_hook_event(
        {
            "session_id": session_id,
            "cwd": str(a),
            "hook_event_name": "UserPromptSubmit",
        },
        process=CODEX,
        harness="codex",
        lookup=codex_lookup,
    )

    assert publication.work == "unchanged"
    assert WorkStore(a).active()[0] == [before]
    assert not project_state_directory(b).exists()


@pytest.mark.parametrize("session", ["unrelated", "the run's own"])
def test_an_ordinary_hook_locks_no_existing_store_at_another_worktree(
    tmp_path: Path, session: str
) -> None:
    # B's hook store exists, so only the check for an intent naming A,
    # read before any lock, keeps completion from locking it.
    a, b = two_worktrees(tmp_path)
    hook_record(b, CLAUDE_SESSION, "claude-code", CLAUDE)
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    if session == "the run's own":
        relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    session_id = CODEX_SESSION if session == "the run's own" else OTHER_CODEX_SESSION

    publish_hook_event(
        {
            "session_id": session_id,
            "cwd": str(a),
            "hook_event_name": "UserPromptSubmit",
        },
        process=CODEX,
        harness="codex",
        lookup=codex_lookup,
    )

    assert session_directory(b).is_dir()
    assert not session_directory(b).joinpath(f".{session_id}.lock").exists()


def test_a_killed_old_client_can_resume_after_its_process_is_proved_gone(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    resumed = ProcessIdentity(5252, 1, "codex", "Sat Sep 05 05:20:00 2026")
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    (before,) = WorkStore(a).active()[0]

    publish_hook_event(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(b),
            "hook_event_name": "SessionStart",
        },
        process=resumed,
        harness="codex",
        lookup=table_lookup({resumed.pid: resumed}),
    )

    assert WorkStore(a).active()[0] == []
    assert WorkStore(b).active()[0][0].run_id == before.run_id


def test_sandboxed_identity_route_preserves_the_run_across_resume(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    resumed = ProcessIdentity(5252, 1, "codex", "Sat Sep 05 05:20:00 2026")
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=ISOLATED, environ=CODEX_ENVIRON)
    (before,) = WorkStore(a).active()[0]
    relocate_issue_work(a, b, lookup=ISOLATED, environ=CODEX_ENVIRON)
    session_end(a, CODEX_SESSION, "codex", CODEX)

    publish_hook_event(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(b),
            "hook_event_name": "SessionStart",
        },
        process=resumed,
        harness="codex",
        lookup=table_lookup({resumed.pid: resumed}),
    )

    assert WorkStore(a).active()[0] == []
    assert WorkStore(b).active()[0][0].run_id == before.run_id


def test_a_tool_call_at_another_worktree_cannot_prepare_relocation(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)

    with pytest.raises(IssueWorkError, match=re.escape(f"not at {b}")):
        relocate_issue_work(b, a, lookup=codex_lookup, environ=CODEX_ENVIRON)

    (unchanged,) = WorkStore(a).active()[0]
    assert unchanged.relocation is None
    assert WorkStore(b).active()[0] == []


def test_claude_code_keeps_using_enter_worktree_instead_of_relocation_intent(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CLAUDE_SESSION, "claude-code", CLAUDE)
    start_issue_work(
        a, "build-observer", lookup=present(CLAUDE), environ=CLAUDE_ENVIRON
    )

    with pytest.raises(IssueWorkError, match=r"Claude Code moves.*EnterWorktree"):
        relocate_issue_work(a, b, lookup=present(CLAUDE), environ=CLAUDE_ENVIRON)

    assert WorkStore(a).active()[0][0].relocation is None


def test_resuming_at_the_origin_can_cancel_a_failed_relocation(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    resumed = ProcessIdentity(5252, 1, "codex", "Sat Sep 05 05:20:00 2026")
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    (before,) = WorkStore(a).active()[0]
    session_end(a, CODEX_SESSION, "codex", CODEX)
    publish_hook_event(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(a),
            "hook_event_name": "SessionStart",
        },
        process=resumed,
        harness="codex",
        lookup=table_lookup({resumed.pid: resumed}),
    )

    note = OutcomeNote()
    messages = relocate_issue_work(
        a, a, lookup=present(resumed), environ=CODEX_ENVIRON, outcome=note
    )

    (continued,) = WorkStore(a).active()[0]
    assert messages == ["cancelled the pending relocation; this Agent Run remains here"]
    assert note.action == "relocation-cancelled"
    assert continued.run_id == before.run_id
    assert continued.started_at == before.started_at
    assert continued.relocation is None
    assert continued.session_process == SessionProcess(
        pid=resumed.pid, started_at=resumed.started_at
    )


@pytest.mark.parametrize(("lookup", "environ"), ROUTES)
def test_start_after_a_verified_relocation_moves_the_run(
    tmp_path: Path, lookup: ProcessLookup, environ: dict[str, str]
) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX, at=EARLIER)
    start_issue_work(a, "build-observer", lookup=lookup, environ=environ)
    hook_record(b, CODEX_SESSION, "codex", CODEX, at=LATER)

    messages = start_issue_work(b, "fix-crash", lookup=lookup, environ=environ)

    assert messages == [
        f"switched from build-observer at {a} to fix-crash at {b} (I_crash)"
    ]
    assert WorkStore(a).active()[0] == []
    assert list(issue_ids(b).values()) == ["I_crash"]
    assert show_issue_work(a) == ["no active Issue work at this worktree"]
    assert len(show_issue_work(b)) == 1


@pytest.mark.parametrize(("lookup", "environ"), ROUTES)
def test_start_after_returning_from_a_worktree_moves_the_run_back(
    tmp_path: Path, lookup: ProcessLookup, environ: dict[str, str]
) -> None:
    """The return trip is a relocation too: ``ExitWorktree`` publishes from A."""
    a, b = two_worktrees(tmp_path)
    returned = "2026-08-30T03:41:00.000000Z"
    hook_record(a, CODEX_SESSION, "codex", CODEX, at=EARLIER)
    start_issue_work(a, "build-observer", lookup=lookup, environ=environ)
    hook_record(b, CODEX_SESSION, "codex", CODEX, at=LATER)
    start_issue_work(b, "fix-crash", lookup=lookup, environ=environ)
    hook_record(a, CODEX_SESSION, "codex", CODEX, at=returned)

    messages = start_issue_work(a, "build-observer", lookup=lookup, environ=environ)

    assert messages == [
        f"switched from fix-crash at {b} to build-observer at {a} (I_observer)"
    ]
    assert WorkStore(b).active()[0] == []
    assert list(issue_ids(a).values()) == ["I_observer"]


def test_start_where_the_session_is_not_is_refused(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)

    with pytest.raises(IssueWorkError, match=re.escape(f"is at {a}")):
        start_issue_work(b, "fix-crash", lookup=codex_lookup, environ=CODEX_ENVIRON)

    assert WorkStore(b).active()[0] == []
    assert list(issue_ids(a).values()) == ["I_observer"]


@pytest.mark.parametrize(("lookup", "environ"), ROUTES)
def test_a_stale_record_cannot_confirm_a_start_where_the_session_left(
    tmp_path: Path, lookup: ProcessLookup, environ: dict[str, str]
) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX, at=EARLIER)
    hook_record(b, CODEX_SESSION, "codex", CODEX, at=LATER)

    with pytest.raises(IssueWorkError, match=re.escape(f"is at {b}")):
        start_issue_work(a, "build-observer", lookup=lookup, environ=environ)

    assert WorkStore(a).active()[0] == []
    assert WorkStore(b).active()[0] == []


def test_a_global_store_record_places_a_session_at_its_worktree(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX, store=state_directory())

    with pytest.raises(IssueWorkError, match=re.escape(f"is at {a}")):
        start_issue_work(b, "fix-crash", lookup=codex_lookup, environ=CODEX_ENVIRON)
    messages = start_issue_work(
        a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON
    )

    assert messages == ["started work on build-observer (I_observer)"]
    assert WorkStore(b).active()[0] == []


def test_stop_ends_the_run_wherever_in_the_repository_it_is(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)

    messages = stop_issue_work(b, lookup=codex_lookup, environ=CODEX_ENVIRON)

    assert messages == [f"stopped work on build-observer at {a}"]
    assert WorkStore(a).active()[0] == []
    assert stop_issue_work(b, lookup=codex_lookup, environ=CODEX_ENVIRON) == [
        "no active Issue work for this session"
    ]


def test_without_hook_records_process_only_start_is_refused(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    for root in (a, b):
        with pytest.raises(IssueWorkError, match="supported agent session"):
            start_issue_work(root, "build-observer", lookup=codex_lookup, environ={})
        assert WorkStore(root).active()[0] == []


def test_a_relocated_session_is_observed_once_without_conflict(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX, at=EARLIER)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    hook_record(b, CODEX_SESSION, "codex", CODEX, at=LATER)
    start_issue_work(b, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)

    runs, diagnostics = observe_agent_runs(
        {"project:test": [target(a), target(b)]},
        state_directory(),
        lookup=codex_lookup,
    )

    assert [(run.observation_target, run.issue_id) for run in runs] == [
        (str(b), "I_observer")
    ]
    assert "work-session-conflict" not in {item.code for item in diagnostics}


# --- A graceful SessionEnd ends the session's Agent Run (ADR 0015) -----------


def session_end(
    root: Path, session_id: str, harness: Harness, process: ProcessIdentity
) -> HookPublication:
    """Publish the session's SessionEnd from ``root`` as its harness would."""
    return publish_hook_event(
        {"session_id": session_id, "cwd": str(root), "hook_event_name": "SessionEnd"},
        process=process,
        harness=harness,
    )


def test_session_end_ends_the_sessions_run(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    (run,) = WorkStore(root).active()[0]

    publication = session_end(root, CODEX_SESSION, "codex", CODEX)

    assert (publication.state, publication.work, publication.issue_id) == (
        "ended",
        "ended",
        run.issue_id,
    )
    assert WorkStore(root).active() == ([], [])
    assert session_directory(root).joinpath(f"{CODEX_SESSION}.json").exists() is False
    runs, diagnostics = observe_agent_runs(
        {"project:example": [target(root)]}, tmp_path / "global-state", lookup=absent()
    )
    assert runs == []
    assert [d.code for d in diagnostics] == []


def test_session_end_ends_the_run_wherever_in_the_repository_it_is(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX)
    start_issue_work(a, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)

    session_end(b, CODEX_SESSION, "codex", CODEX)

    assert WorkStore(a).active()[0] == []
    assert WorkStore(b).active()[0] == []


def test_session_end_leaves_other_sessions_runs_alone(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    hook_record(root, CLAUDE_SESSION, "claude-code", CLAUDE)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    start_issue_work(root, "fix-crash", lookup=present(CLAUDE), environ=CLAUDE_ENVIRON)

    session_end(root, CODEX_SESSION, "codex", CODEX)

    assert list(issue_ids(root).values()) == ["I_crash"]


def test_session_end_ends_a_run_opted_in_by_agent_session_identity(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=ISOLATED, environ=CODEX_ENVIRON)
    (work,) = WorkStore(root).active()[0]
    assert work.session_id == CODEX_SESSION

    # The hook runs on the host, so it sees the process the sandbox could not.
    session_end(root, CODEX_SESSION, "codex", CODEX)

    assert WorkStore(root).active() == ([], [])


def test_session_end_outside_any_repository_reconciles_nothing(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    session_end(elsewhere, CODEX_SESSION, "codex", CODEX)

    assert list(issue_ids(root).values()) == ["I_observer"]


# --- A same-identity continuation keeps its Agent Run (ADR 0053) -------------

RESUMED_CLAUDE = ProcessIdentity(8888, 1, "claude", "Wed Aug 26 09:00:00 2026")


def resume(
    root: Path,
    session_id: str,
    harness: Harness,
    process: ProcessIdentity,
    lookup: ProcessLookup,
    event: str = "SessionStart",
) -> HookPublication:
    """Publish ``event`` from a new process of the session at ``root``."""
    return publish_hook_event(
        {"session_id": session_id, "cwd": str(root), "hook_event_name": event},
        process=process,
        harness=harness,
        lookup=lookup,
    )


def claude_run(root: Path) -> None:
    hook_record(root, CLAUDE_SESSION, "claude-code", CLAUDE)
    start_issue_work(
        root, "build-observer", lookup=present(CLAUDE), environ=CLAUDE_ENVIRON
    )


ONLY_RESUMED = table_lookup({RESUMED_CLAUDE.pid: RESUMED_CLAUDE})


def test_a_resumed_claude_session_continues_its_orphaned_run(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    claude_run(root)
    (before,) = WorkStore(root).active()[0]

    # The original process died without SessionEnd; only the new one runs.
    publication = resume(
        root, CLAUDE_SESSION, "claude-code", RESUMED_CLAUDE, ONLY_RESUMED
    )

    assert (publication.work, publication.issue_id) == ("continued", before.issue_id)
    (after,) = WorkStore(root).active()[0]
    assert after == replace(
        before,
        session_label="claude-code pid 8888",
        session_process=SessionProcess(
            pid=RESUMED_CLAUDE.pid, started_at=RESUMED_CLAUDE.started_at
        ),
    )
    assert after.run_id == before.run_id
    # The continued run is the new process's, so its graceful end ends it.
    session_end(root, CLAUDE_SESSION, "claude-code", RESUMED_CLAUDE)
    assert WorkStore(root).active() == ([], [])


def test_any_hook_from_the_new_process_continues_the_run(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    claude_run(root)

    # A session resumed elsewhere first reaches the run's Worktree on the
    # PostToolUse that follows its EnterWorktree.
    resume(
        root,
        CLAUDE_SESSION,
        "claude-code",
        RESUMED_CLAUDE,
        ONLY_RESUMED,
        event="PostToolUse",
    )

    (after,) = WorkStore(root).active()[0]
    assert after.session_process is not None
    assert after.session_process.pid == RESUMED_CLAUDE.pid


@pytest.mark.parametrize(
    "lookup",
    [
        pytest.param(unobservable("ps-timeout"), id="recorded-process-unknown"),
        pytest.param(
            table_lookup({CLAUDE.pid: CLAUDE, RESUMED_CLAUDE.pid: RESUMED_CLAUDE}),
            id="recorded-process-live",
        ),
    ],
)
def test_a_run_whose_process_is_not_proved_gone_is_not_continued(
    tmp_path: Path, lookup: ProcessLookup
) -> None:
    root = repository(tmp_path / "repo").resolve()
    claude_run(root)
    before = WorkStore(root).active()

    publication = resume(root, CLAUDE_SESSION, "claude-code", RESUMED_CLAUDE, lookup)

    assert (publication.work, publication.issue_id) == ("unchanged", None)
    assert WorkStore(root).active() == before


def test_a_resume_at_another_worktree_leaves_the_run_where_it_is(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    claude_run(a)
    before = WorkStore(a).active()

    resume(b, CLAUDE_SESSION, "claude-code", RESUMED_CLAUDE, ONLY_RESUMED)

    assert WorkStore(a).active() == before
    assert WorkStore(b).active() == ([], [])


def test_a_forked_session_does_not_continue_its_parents_run(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    claude_run(root)
    before = WorkStore(root).active()

    # ``--fork-session`` publishes a new Agent Session Identity.
    forked = "0f0f0f0f-2990-4f83-ad33-290ac22eb4d1"
    resume(root, forked, "claude-code", RESUMED_CLAUDE, ONLY_RESUMED)

    assert WorkStore(root).active() == before


def test_the_first_of_two_resumed_clients_keeps_the_run(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    claude_run(root)
    second = ProcessIdentity(9999, 1, "claude", "Wed Aug 26 09:05:00 2026")
    both = table_lookup({RESUMED_CLAUDE.pid: RESUMED_CLAUDE, second.pid: second})

    resume(root, CLAUDE_SESSION, "claude-code", RESUMED_CLAUDE, both)
    resume(root, CLAUDE_SESSION, "claude-code", second, both)

    (after,) = WorkStore(root).active()[0]
    assert after.session_process is not None
    assert after.session_process.pid == RESUMED_CLAUDE.pid


def test_codex_runs_are_not_continued_by_a_new_process(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    hook_record(root, CODEX_SESSION, "codex", CODEX)
    start_issue_work(root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON)
    before = WorkStore(root).active()
    resumed = ProcessIdentity(5252, 1, "codex", "Sat Sep 05 05:20:00 2026")

    # A daemon-hosted Codex process serves many threads, so a new one proves
    # nothing about this session's old runtime.
    resume(root, CODEX_SESSION, "codex", resumed, table_lookup({resumed.pid: resumed}))

    assert WorkStore(root).active() == before


def test_the_sessions_own_process_leaves_its_run_as_it_is(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    claude_run(root)
    before = WorkStore(root).active()

    resume(root, CLAUDE_SESSION, "claude-code", CLAUDE, present(CLAUDE), "Stop")

    assert WorkStore(root).active() == before


@pytest.mark.parametrize("method", ["active", "replace_current"])
def test_an_unwritable_work_store_never_breaks_the_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    root = repository(tmp_path / "repo").resolve()
    claude_run(root)
    before = WorkStore(root).active()

    def refuse(*_args: object) -> NoReturn:
        raise OSError("read-only file system")

    with monkeypatch.context() as patched:
        patched.setattr(WorkStore, method, refuse)
        resume(root, CLAUDE_SESSION, "claude-code", RESUMED_CLAUDE, ONLY_RESUMED)

    assert WorkStore(root).active() == before


# --- A supervised Claude Code worker hosts its session (ADR 0053) ------------

# The processes Claude Code's background supervisor runs, as ``ps`` reported
# them at 2.1.285 (docs/spikes/measurements/issue-326-claude-trace.jsonl): each named
# after its version, and told apart only by its argument vector.
EXECUTABLE = "/home/person/.local/share/claude/versions/2.1.285"
TRANSCRIPT = f"/home/person/.claude/projects/-repo/{CLAUDE_SESSION}.jsonl"
DIRECT_WORKER = ProcessIdentity(
    5100,
    5090,
    "2.1.285",
    "Thu Oct 01 09:00:00 2026",
    f"{EXECUTABLE} --session-id {CLAUDE_SESSION} fix the crash --name fixture",
)
# The supervisor's replacement for a worker that died, resumed from its
# transcript as measured. A replacement in a pre-warmed spare is inferred, not
# measured: ``claude respawn`` after ``claude stop`` landed in one.
RESUMED_WORKER = ProcessIdentity(
    5200,
    5190,
    "2.1.285",
    "Thu Oct 01 09:05:00 2026",
    f"{EXECUTABLE} --resume {TRANSCRIPT} --name fixture",
)
SPARE_WORKER = ProcessIdentity(
    5300,
    5290,
    "2.1.285",
    "Thu Oct 01 09:05:00 2026",
    "claude bg-spare --bg-spare /tmp/cc-daemon-1000/b4bd083d/spare/c8d0aec7.claim.sock",
)
SUPERVISOR = ProcessIdentity(
    5000,
    1,
    "2.1.285",
    "Thu Oct 01 08:59:00 2026",
    f'{EXECUTABLE} daemon run --origin transient --spawned-by {{"label":"claude --bg"}}',
)
# A PTY host's arguments carry its worker's whole command after ``--``.
PTY_HOST = ProcessIdentity(
    5190,
    5000,
    "2.1.285",
    "Thu Oct 01 09:05:00 2026",
    "claude bg-pty-host --bg-pty-host /tmp/cc-daemon-1000/b4bd083d/pty/01c7192b.sock "
    f"200 50 -- {EXECUTABLE} --resume {TRANSCRIPT}",
)
UNRELATED = ProcessIdentity(
    5400, 1, "1.4.2", "Thu Oct 01 09:05:00 2026", "/opt/sync/1.4.2 --session-id 7"
)
# The hook or shell's own parent: a shell below the harness process.
SHELL_PID = 10
WORKER_ENVIRON = {
    "CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION,
    "CLAUDE_PID": str(DIRECT_WORKER.pid),
}


@pytest.fixture
def shell_below(monkeypatch: pytest.MonkeyPatch) -> Callable[..., ProcessLookup]:
    """Build a lookup whose ancestry walk meets ``host`` just above a shell.

    ``running`` are the other processes still alive; every other PID is gone.
    """
    monkeypatch.setattr("dashpot.sessions.processes.os.getppid", lambda: SHELL_PID)

    def lookup(host: ProcessIdentity, *running: ProcessIdentity) -> ProcessLookup:
        shell = ProcessIdentity(SHELL_PID, host.pid, "bash", host.started_at)
        return table_lookup(
            {process.pid: process for process in (shell, host, *running)}
        )

    return lookup


def worker_hook(
    root: Path,
    lookup: ProcessLookup,
    event: str = "SessionStart",
    settle: Settler = spawn_settler,
) -> HookPublication:
    """Publish ``event`` as Claude Code's hook command below a worker would."""
    return publish_hook_event(
        {"session_id": CLAUDE_SESSION, "cwd": str(root), "hook_event_name": event},
        harness="claude-code",
        lookup=lookup,
        settle=settle,
    )


def worker_run(root: Path, lookup: ProcessLookup) -> None:
    """Start Issue work from a shell of the directly spawned worker."""
    worker_hook(root, lookup)
    start_issue_work(root, "build-observer", lookup=lookup, environ=WORKER_ENVIRON)


@pytest.mark.parametrize(
    "replacement",
    [
        pytest.param(RESUMED_WORKER, id="resumed-from-its-transcript"),
        pytest.param(SPARE_WORKER, id="replaced-in-a-spare"),
    ],
)
def test_a_replaced_worker_continues_its_orphaned_run(
    tmp_path: Path,
    shell_below: Callable[..., ProcessLookup],
    replacement: ProcessIdentity,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    worker_run(root, shell_below(DIRECT_WORKER, SUPERVISOR))
    (before,) = WorkStore(root).active()[0]
    assert before.session_process == SessionProcess(
        pid=DIRECT_WORKER.pid, started_at=DIRECT_WORKER.started_at
    )
    # The worker is killed; until the supervisor replaces it, the run is
    # orphaned.
    orphaned, _ = observe_agent_runs(
        {"project:test": [target(root)]},
        state_directory(),
        lookup=table_lookup({SUPERVISOR.pid: SUPERVISOR}),
    )
    assert [run.orphaned for run in orphaned] == [True]

    # Its replacement publishes SessionStart ``resume`` from a new pid at the
    # same Worktree.
    replaced = shell_below(replacement, SUPERVISOR)
    publication = worker_hook(root, replaced)

    assert (publication.work, publication.issue_id) == ("continued", before.issue_id)
    runs, diagnostics = observe_agent_runs(
        {"project:test": [target(root)]}, state_directory(), lookup=replaced
    )
    assert diagnostics == []
    assert [(run.id, run.issue_id, run.orphaned) for run in runs] == [
        (before.run_id, before.issue_id, False)
    ]
    (after,) = WorkStore(root).active()[0]
    assert after.session_process == SessionProcess(
        pid=replacement.pid, started_at=replacement.started_at
    )


@pytest.mark.parametrize(
    "nearest",
    [
        pytest.param(UNRELATED, id="unrelated-version-named-process"),
        pytest.param(PTY_HOST, id="pty-host-naming-its-worker"),
        pytest.param(SUPERVISOR, id="supervisor"),
    ],
)
def test_a_version_named_process_that_is_no_worker_continues_nothing(
    tmp_path: Path,
    shell_below: Callable[..., ProcessLookup],
    nearest: ProcessIdentity,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    worker_run(root, shell_below(DIRECT_WORKER))
    (before,) = WorkStore(root).active()[0]

    # The same identity reaches the Worktree from below a process named like
    # a version whose arguments are no worker's, so no host is located.
    elsewhere = shell_below(nearest, SUPERVISOR)
    publication = worker_hook(root, elsewhere)

    assert (publication.work, publication.issue_id) == ("unchanged", None)
    runs, _ = observe_agent_runs(
        {"project:test": [target(root)]}, state_directory(), lookup=elsewhere
    )
    # The run stays orphaned; the hook with no host is a session of its own.
    assert [(run.id, run.orphaned) for run in runs if run.issue_id] == [
        (before.run_id, True)
    ]
    assert WorkStore(root).active()[0] == [before]


def test_another_processs_session_end_leaves_a_located_workers_run(
    tmp_path: Path, shell_below: Callable[..., ProcessLookup]
) -> None:
    root = repository(tmp_path / "repo").resolve()
    worker_run(root, shell_below(DIRECT_WORKER))
    (before,) = WorkStore(root).active()[0]
    # ``claude -p --resume <id>`` against the running worker is refused, yet
    # publishes SessionEnd for the worker's session from its own process.
    refused = ProcessIdentity(9100, 1, "claude", "Thu Oct 01 09:10:00 2026")

    publication = worker_hook(root, shell_below(refused, DIRECT_WORKER), "SessionEnd")

    assert (publication.work, publication.issue_id) == ("unchanged", None)
    runs, _ = observe_agent_runs(
        {"project:test": [target(root)]},
        state_directory(),
        lookup=table_lookup({DIRECT_WORKER.pid: DIRECT_WORKER}),
    )
    assert [(run.id, run.orphaned) for run in runs] == [(before.run_id, False)]
    # The worker's own SessionEnd is the one a settler ends it by (ADR 0187).
    ends: list[DeferredEnd] = []
    worker_hook(root, shell_below(DIRECT_WORKER), "SessionEnd", ends.append)
    (deferred,) = ends
    ticks = count(0.0, RETURN_SECONDS)
    settle_session_end(
        deferred,
        table_lookup({}),
        clock=lambda: next(ticks),
        sleep=lambda _seconds: None,
    )
    assert WorkStore(root).active() == ([], [])

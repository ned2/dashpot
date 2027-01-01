"""A restarted session is told that its Agent Run is orphaned (ADR 0255, ADR 0265).

Each Codex test replays what the pinned release publishes once its managed
daemon has been restarted (#942): the first turn of a reloaded thread begins
with a ``SessionStart``, from a daemon that is not the run's Host Process. Each
Claude Code test resumes a session whose process is gone away from its run's
Worktree (#1014). OpenCode's are in ``test_opencode.py``.
"""

from __future__ import annotations

import io
import json
from dataclasses import replace
from pathlib import Path

import pytest

from dashpot import hook
from dashpot.core.event_log import EventLogDestination
from dashpot.core.harness_names import Harness
from dashpot.sessions import processes
from dashpot.sessions.deferred_end import Settlement
from dashpot.sessions.ended_run_notices import (
    EndedRunNotices,
    leave_ended_run_notices,
)
from dashpot.sessions.hook_publish import HookPublication, publish_hook_event
from dashpot.sessions.orphaned_runs import OrphanedRun, orphaned_session_run
from dashpot.sessions.processes import (
    ProcessIdentity,
    ProcessLookup,
    ProcessObservation,
    ProcessUnobservable,
)
from dashpot.sessions.work import relocate_issue_work, start_issue_work
from dashpot.sessions.work_store import ActiveWork, WorkerAssignment, WorkStore
from factories import CLAUDE, hook_record
from helpers import present, table_lookup
from test_deferred_session_end import (
    CLIENT,
    DAEMON,
    REPLACEMENT,
    SIBLING,
    Settlers,
    bind,
    session_end,
    settle,
)
from test_work import CLAUDE_SESSION, CODEX_SESSION, repository, two_worktrees

# After a restart only the replacement daemon runs.
RESTARTED = table_lookup({REPLACEMENT.pid: REPLACEMENT})


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


def event(
    root: Path,
    name: str = "SessionStart",
    *,
    host: ProcessIdentity = REPLACEMENT,
    lookup: ProcessLookup = RESTARTED,
    session_id: str = CODEX_SESSION,
    harness: Harness = "codex",
    **fields: object,
) -> HookPublication:
    """Publish one hook event of a session on the replacement daemon."""
    payload = {"session_id": session_id, "cwd": str(root), "hook_event_name": name}
    if name == "SessionStart":
        payload["source"] = "resume"
    return publish_hook_event(
        {**payload, **fields}, process=host, harness=harness, lookup=lookup
    )


def restarted(tmp_path: Path) -> tuple[Path, ActiveWork]:
    """A bound thread whose daemon a restart has replaced."""
    root = repository(tmp_path / "repo").resolve()
    work = bind(root, CODEX_SESSION, DAEMON, "build-observer")
    settlers = Settlers()
    session_end(root, CODEX_SESSION, DAEMON, settlers)
    (deferred,) = settlers.started
    # The settler leaves the run once its daemon is gone (ADR 0086).
    assert settle(deferred, RESTARTED) == Settlement()
    return root, work


def test_a_restarted_session_is_told_its_run_is_orphaned(tmp_path: Path) -> None:
    root, work = restarted(tmp_path)

    publication = event(root)

    assert publication.orphaned == OrphanedRun(root, work)
    # It is a message, not a run: nothing is bound, and the orphan is as it was.
    assert (publication.work, publication.continued) == ("unchanged", None)
    assert WorkStore(root).active() == ([work], [])


def test_a_session_whose_turn_was_cut_off_is_told(tmp_path: Path) -> None:
    """A daemon forced to stop runs no ``SessionEnd`` for the thread it cut off."""
    root = repository(tmp_path / "repo").resolve()
    work = bind(root, CODEX_SESSION, DAEMON, "build-observer")

    assert event(root).orphaned == OrphanedRun(root, work)


def test_the_session_is_told_at_every_start_until_it_works_again(
    tmp_path: Path,
) -> None:
    root, work = restarted(tmp_path)

    assert event(root).orphaned is not None
    assert event(root, source="compact").orphaned is not None
    start_issue_work(
        root,
        work.issue_reference,
        lookup=RESTARTED,
        environ={"CODEX_THREAD_ID": CODEX_SESSION},
    )
    assert event(root).orphaned is None


@pytest.mark.parametrize(
    "name", ["UserPromptSubmit", "PostToolUse", "PostModelRequest", "Stop"]
)
def test_no_other_event_tells_the_session(tmp_path: Path, name: str) -> None:
    root, _work = restarted(tmp_path)

    assert event(root, name).orphaned is None


def cannot_observe(hidden: ProcessIdentity) -> ProcessLookup:
    """The process table after the restart, which cannot say whether ``hidden`` runs."""

    def lookup(pid: int) -> ProcessObservation:
        if pid == hidden.pid:
            return ProcessUnobservable(pid, "denied")
        return RESTARTED(pid)

    return lookup


def test_a_run_whose_host_process_may_be_running_is_not_told(tmp_path: Path) -> None:
    root, _work = restarted(tmp_path)

    assert event(root, lookup=cannot_observe(DAEMON)).orphaned is None


def test_a_run_held_by_a_live_process_is_not_told(tmp_path: Path) -> None:
    """A second client of the thread leaves the first one's run alone."""
    root = repository(tmp_path / "repo").resolve()
    bind(root, CODEX_SESSION, DAEMON, "build-observer")
    both = table_lookup({DAEMON.pid: DAEMON, REPLACEMENT.pid: REPLACEMENT})

    assert event(root, host=DAEMON, lookup=both).orphaned is None
    assert event(root, lookup=both).orphaned is None


def test_a_run_without_a_recorded_host_process_is_not_told(tmp_path: Path) -> None:
    root, work = restarted(tmp_path)
    WorkStore(root).replace_current(work, replace(work, session_process=None))

    assert event(root).orphaned is None


@pytest.mark.parametrize("at_target", [True, False])
def test_a_relocating_run_is_not_told(tmp_path: Path, at_target: bool) -> None:
    a, b = two_worktrees(tmp_path)
    bind(a, CODEX_SESSION, DAEMON, "build-observer")
    relocate_issue_work(
        a, b, lookup=present(DAEMON), environ={"CODEX_THREAD_ID": CODEX_SESSION}
    )

    assert event(b if at_target else a).orphaned is None


def test_a_sub_agents_own_event_tells_nothing(tmp_path: Path) -> None:
    root, _work = restarted(tmp_path)

    assert event(root, agent_id=SIBLING).orphaned is None


def test_another_session_is_not_told(tmp_path: Path) -> None:
    root, _work = restarted(tmp_path)

    assert event(root, session_id=SIBLING).orphaned is None


# A Claude Code session's process after a crash, and the one before it.
RESUMED = ProcessIdentity(7575, 1, "claude", "Thu Oct 01 09:30:00 2026")
CRASHED = table_lookup({RESUMED.pid: RESUMED})
CLAUDE_ENVIRON = {"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION, "CLAUDECODE": "1"}


def left_orphaned(tmp_path: Path) -> tuple[Path, Path, ActiveWork]:
    """The Worktree of a Claude Code run whose process is gone, and another."""
    root, elsewhere = two_worktrees(tmp_path)
    hook_record(root, CLAUDE_SESSION, "claude-code", CLAUDE)
    start_issue_work(
        root, "build-observer", lookup=present(CLAUDE), environ=CLAUDE_ENVIRON
    )
    (work,) = WorkStore(root).active()[0]
    return root, elsewhere, work


def claude(
    at: Path,
    name: str = "UserPromptSubmit",
    *,
    host: ProcessIdentity = RESUMED,
    lookup: ProcessLookup = CRASHED,
    **fields: object,
) -> HookPublication:
    """Publish one hook event of the resumed Claude Code session."""
    return event(
        at,
        name,
        host=host,
        lookup=lookup,
        session_id=CLAUDE_SESSION,
        harness="claude-code",
        **fields,
    )


def test_a_claude_code_session_resumed_elsewhere_is_told_at_its_first_prompt(
    tmp_path: Path,
) -> None:
    root, elsewhere, work = left_orphaned(tmp_path)

    started = claude(elsewhere, "SessionStart")
    prompted = claude(elsewhere)

    # Its start may name the directory a background session was dispatched from.
    assert (started.work, started.orphaned) == ("unchanged", None)
    assert prompted.orphaned == OrphanedRun(root, work)
    assert (prompted.work, prompted.continued) == ("unchanged", None)
    assert WorkStore(root).active() == ([work], [])
    assert WorkStore(elsewhere).active() == ([], [])


def test_a_claude_code_session_is_told_once_each_time_it_starts_again(
    tmp_path: Path,
) -> None:
    _root, elsewhere, _work = left_orphaned(tmp_path)
    claude(elsewhere, "SessionStart")
    assert claude(elsewhere).orphaned is not None

    for name in ("PostToolUse", "Stop", "UserPromptSubmit"):
        assert claude(elsewhere, name).orphaned is None
    # A compaction starts the session in the same process.
    claude(elsewhere, "SessionStart", source="compact")
    assert claude(elsewhere).orphaned is None

    again = ProcessIdentity(7676, 1, "claude", "Thu Oct 01 10:30:00 2026")
    lookup = table_lookup({again.pid: again})
    claude(elsewhere, "SessionStart", host=again, lookup=lookup)
    assert claude(elsewhere, host=again, lookup=lookup).orphaned is not None


def test_a_claude_code_session_that_works_again_is_not_told(tmp_path: Path) -> None:
    root, elsewhere, work = left_orphaned(tmp_path)
    claude(elsewhere, "SessionStart")
    start_issue_work(
        elsewhere, work.issue_reference, lookup=CRASHED, environ=CLAUDE_ENVIRON
    )

    assert claude(elsewhere).orphaned is None
    assert WorkStore(root).active() == ([], [])


def test_a_replaced_background_session_that_continues_its_run_is_not_told(
    tmp_path: Path,
) -> None:
    """Its process starts where it was dispatched, and prompts where its run is (ADR 0075)."""
    root, dispatched_from, work = left_orphaned(tmp_path)

    started = claude(dispatched_from, "SessionStart")
    prompted = claude(root)

    assert (started.work, started.orphaned) == ("unchanged", None)
    assert (prompted.work, prompted.orphaned) == ("continued", None)
    assert prompted.continued is not None
    assert prompted.continued.issue_id == work.issue_id
    assert claude(root).orphaned is None


def test_a_prompt_whose_start_was_another_processs_tells_nothing(
    tmp_path: Path,
) -> None:
    """Without the process's own start, nothing shows that the prompt is its first."""
    _root, elsewhere, _work = left_orphaned(tmp_path)
    assert claude(elsewhere).orphaned is None

    older = ProcessIdentity(7474, 1, "claude", "Thu Oct 01 09:20:00 2026")
    claude(elsewhere, "SessionStart", host=older)
    assert claude(elsewhere).orphaned is None


def test_a_claude_code_run_whose_process_may_be_running_is_not_told(
    tmp_path: Path,
) -> None:
    _root, elsewhere, _work = left_orphaned(tmp_path)

    def lookup(pid: int) -> ProcessObservation:
        if pid == CLAUDE.pid:
            return ProcessUnobservable(pid, "denied")
        return CRASHED(pid)

    claude(elsewhere, "SessionStart", lookup=lookup)
    assert claude(elsewhere, lookup=lookup).orphaned is None


def test_a_claude_code_run_whose_worktree_is_taken_over_is_not_told(
    tmp_path: Path,
) -> None:
    root, elsewhere, _work = left_orphaned(tmp_path)
    bind(root, SIBLING, REPLACEMENT, "build-observer")
    lookup = table_lookup({RESUMED.pid: RESUMED, REPLACEMENT.pid: REPLACEMENT})

    claude(elsewhere, "SessionStart", lookup=lookup)
    assert claude(elsewhere, lookup=lookup).orphaned is None


def test_a_claude_code_sub_agents_own_event_tells_nothing(tmp_path: Path) -> None:
    _root, elsewhere, _work = left_orphaned(tmp_path)

    claude(elsewhere, "SessionStart")
    assert claude(elsewhere, agent_id="a0123456789abcdef").orphaned is None


def test_the_claude_code_hook_names_the_command_that_recovers_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, elsewhere, work = left_orphaned(tmp_path)
    claude(elsewhere, "SessionStart")
    published = claude(elsewhere)
    monkeypatch.setattr(hook, "publish_hook_event", lambda *_a, **_k: published)

    output = hook.publish_event({"hook_event_name": "UserPromptSubmit"}, "claude-code")

    assert output is not None
    told = json.loads(output)["hookSpecificOutput"]
    assert told["hookEventName"] == "UserPromptSubmit"
    context = told["additionalContext"]
    assert "the Claude Code process that ran it is gone" in context
    assert f"at {root}, is still listed" in context
    command = context.split("run 'dashpot work start ")[1].split("'")[0]
    start_issue_work(elsewhere, command, lookup=CRASHED, environ=CLAUDE_ENVIRON)
    (recovered,) = WorkStore(elsewhere).active()[0]
    assert recovered.issue_id == work.issue_id
    assert WorkStore(root).active() == ([], [])


@pytest.mark.parametrize(
    ("holder", "lookup", "is_told"),
    [
        (REPLACEMENT, RESTARTED, False),
        (CLIENT, cannot_observe(CLIENT), False),
        (DAEMON, RESTARTED, True),
    ],
    ids=["live", "unknown", "gone"],
)
def test_a_worktree_another_session_has_taken_over_is_not_told(
    tmp_path: Path, holder: ProcessIdentity, lookup: ProcessLookup, is_told: bool
) -> None:
    """Another thread of the same restart is orphaned too, and holds nothing."""
    root, work = restarted(tmp_path)
    bind(root, SIBLING, holder, "build-observer")
    orphaned = event(root, lookup=lookup).orphaned

    assert orphaned == (OrphanedRun(root, work) if is_told else None)


def test_another_sessions_run_with_no_recorded_process_is_not_told_over(
    tmp_path: Path,
) -> None:
    root, _work = restarted(tmp_path)
    other = bind(root, SIBLING, DAEMON, "build-observer")
    WorkStore(root).replace_current(other, replace(other, session_process=None))

    assert event(root).orphaned is None


def test_the_run_is_found_from_another_worktree(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    work = bind(a, CODEX_SESSION, DAEMON, "build-observer")

    assert event(b).orphaned == OrphanedRun(a, work)


@pytest.mark.parametrize("newer_first", [True, False])
def test_of_two_orphaned_runs_the_latest_is_told(
    tmp_path: Path, newer_first: bool
) -> None:
    a, b = two_worktrees(tmp_path)
    work = bind(a, CODEX_SESSION, DAEMON, "build-observer")
    older = replace(work, started_at="2026-01-01T00:00:00.000000Z")
    newer = replace(work, started_at="2026-01-02T00:00:00.000000Z")
    at_a, at_b = (newer, older) if newer_first else (older, newer)
    WorkStore(a).replace_current(work, at_a)
    WorkStore(b).start(at_b)

    assert event(a).orphaned == OrphanedRun(*((a, at_a) if newer_first else (b, at_b)))


def test_a_run_held_live_elsewhere_silences_an_orphaned_one(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    work = bind(a, CODEX_SESSION, DAEMON, "build-observer")
    current = bind(b, CODEX_SESSION, REPLACEMENT, "build-observer")
    WorkStore(a).start(work)
    assert WorkStore(b).active()[0] == [current]

    assert event(b).orphaned is None


def test_a_record_that_cannot_be_read_gives_no_message(tmp_path: Path) -> None:
    """It may be a run the session holds, and ``work start`` refuses beside it."""
    a, b = two_worktrees(tmp_path)
    bind(a, CODEX_SESSION, DAEMON, "build-observer")
    unreadable = WorkStore(b).record_path("codex-session-" + "0" * 64)
    unreadable.parent.mkdir(parents=True, exist_ok=True)
    unreadable.write_text('{"version": 99}')

    assert event(a).orphaned is None
    unreadable.unlink()
    assert event(a).orphaned is not None


def test_a_legacy_run_that_names_no_session_gives_no_message(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    work = bind(a, CODEX_SESSION, DAEMON, "build-observer")
    WorkStore(b).start(replace(work, session_key="codex-4242-legacy", session_id=None))

    assert event(a).orphaned is None


def test_a_work_store_that_cannot_be_listed_never_fails_the_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _work = restarted(tmp_path)

    def refuse(_store: WorkStore) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(WorkStore, "active", refuse)

    assert orphaned_session_run("codex", CODEX_SESSION, [root], RESTARTED) is None


def test_a_notice_and_this_message_are_never_both_given(tmp_path: Path) -> None:
    """A notice left beside an orphaned run is dropped for the run's own message."""
    root, work = restarted(tmp_path)
    leave_ended_run_notices([(root, work)], ended_at="2026-12-27T11:00:00Z")

    publication = event(root)

    assert publication.notice is None
    assert publication.orphaned == OrphanedRun(root, work)
    directory = EndedRunNotices(root).directory
    assert list(directory.iterdir()) == []


@pytest.mark.parametrize("workers", [0, 2])
@pytest.mark.parametrize("elsewhere", [False, True])
def test_running_the_command_the_hook_names_recovers_the_run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    elsewhere: bool,
    workers: int,
) -> None:
    a, b = two_worktrees(tmp_path)
    work = bind(a, CODEX_SESSION, DAEMON, "build-observer")
    assigned = tuple(
        WorkerAssignment(f"w{n}", "I_1", "example#1", str(a), "2026-12-27T10:00:00Z")
        for n in range(workers)
    )
    WorkStore(a).replace_current(work, replace(work, workers=assigned))
    here = b if elsewhere else a
    # The hook command asks this machine, where the run's daemon never ran.
    # In a container it could not tell, as the run names no PID namespace.
    monkeypatch.setattr(processes, "process_namespace_is_isolated", lambda: False)
    payload = {
        "session_id": CODEX_SESSION,
        "cwd": str(here),
        "hook_event_name": "SessionStart",
        "source": "resume",
    }
    out = io.StringIO()
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    monkeypatch.setattr("sys.stdout", out)
    assert hook.main(event_log=EventLogDestination(tmp_path / "events")) == 0

    output = json.loads(out.getvalue())["hookSpecificOutput"]
    assert output["hookEventName"] == "SessionStart"
    context = output["additionalContext"]
    assert f"at {a}, is still listed" in context
    assert ("2 Worker Assignments" in context) == bool(workers)
    command = context.split("run 'dashpot work start ")[1].split("'")[0]
    assert command == work.issue_reference

    event(here)
    start_issue_work(
        here, command, lookup=RESTARTED, environ={"CODEX_THREAD_ID": CODEX_SESSION}
    )

    (recovered,) = WorkStore(here).active()[0]
    assert recovered.issue_id == work.issue_id
    assert recovered.session_process is not None
    assert recovered.session_process.pid == REPLACEMENT.pid
    assert recovered.workers == ()
    if elsewhere:
        assert WorkStore(a).active()[0] == []

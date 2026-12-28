"""A Codex session that starts again is told its Agent Run ended (#753, ADR 0176).

Each test replays the hooks in the order the pinned release publishes them:
the ``SessionEnd`` that ends the run, at once or through a settler, then the
events of the turn the session runs when it is resumed.
"""

from __future__ import annotations

import io
import json
import os
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dashpot import hook
from dashpot.core.event_log import EventLogDestination
from dashpot.core.harness_names import Harness
from dashpot.sessions.deferred_end import Settlement, settle_session_end
from dashpot.sessions.ended_run_notices import (
    EndedRunNotice,
    EndedRunNotices,
    leave_ended_run_notices,
)
from dashpot.sessions.hook_publish import HookPublication, publish_hook_event
from dashpot.sessions.hook_records import session_directory
from dashpot.sessions.processes import ProcessIdentity
from dashpot.sessions.work import start_issue_work, stop_issue_work
from dashpot.sessions.work_store import WorkerAssignment, WorkStore
from factories import CLAUDE
from helpers import absent, present
from test_deferred_session_end import (
    BOTH_LIVE,
    CLIENT,
    DAEMON,
    SIBLING,
    During,
    Settlers,
    bind,
    deferred_end,
    session_end,
    session_start,
    settle,
)
from test_work import CLAUDE_SESSION, CODEX_SESSION, repository, two_worktrees


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


def event(
    root: Path,
    name: str,
    *,
    host: ProcessIdentity = CLIENT,
    session_id: str = CODEX_SESSION,
    harness: Harness = "codex",
    **fields: object,
) -> HookPublication:
    """Publish one hook event of a session's turn."""
    return publish_hook_event(
        {
            "session_id": session_id,
            "cwd": str(root),
            "hook_event_name": name,
            **fields,
        },
        process=host,
        harness=harness,
        lookup=BOTH_LIVE,
    )


def waiting(root: Path) -> list[Path]:
    """Every file the notice store of ``root`` holds."""
    directory = EndedRunNotices(root).directory
    return sorted(directory.iterdir()) if directory.is_dir() else []


@pytest.mark.parametrize("host", [DAEMON, CLIENT], ids=["daemon", "client"])
def test_a_session_resumed_after_the_window_is_told_its_run_ended(
    tmp_path: Path, host: ProcessIdentity
) -> None:
    root, work, deferred = deferred_end(tmp_path)
    settle(deferred, BOTH_LIVE)

    publication = session_start(root, host)

    assert publication.notice == EndedRunNotice(
        harness="codex",
        session_id=CODEX_SESSION,
        issue_reference=work.issue_reference,
        started_at=work.started_at,
        worktree=str(root),
        ended_at=deferred.ended_at,
    )
    # It is a message, not a run: the session stays unbound until it asks.
    assert publication.work == "unchanged"
    assert WorkStore(root).active() == ([], [])


def test_the_session_is_told_once(tmp_path: Path) -> None:
    root, _work, deferred = deferred_end(tmp_path)
    settle(deferred, BOTH_LIVE)

    assert session_start(root, CLIENT).notice is not None
    assert event(root, "UserPromptSubmit").notice is None
    assert waiting(root) == []


def test_a_client_that_ended_its_own_run_is_told_when_it_is_resumed(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    work = bind(root, CODEX_SESSION, CLIENT, "build-observer")
    settlers = Settlers()
    assert session_end(root, CODEX_SESSION, CLIENT, settlers).work == "ended"
    assert settlers.started == []

    notice = session_start(root, DAEMON).notice

    assert notice is not None
    assert notice.issue_reference == work.issue_reference
    assert notice.ended_at is not None


def test_a_session_resumed_elsewhere_in_the_window_is_told_at_its_next_prompt(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    bind(a, CODEX_SESSION, DAEMON, "build-observer")
    settlers = Settlers()
    session_end(a, CODEX_SESSION, DAEMON, settlers)
    (deferred,) = settlers.started
    # The run has not ended yet, so this turn has nothing to be told.
    assert session_start(b, DAEMON).notice is None
    assert event(b, "UserPromptSubmit", host=DAEMON).notice is None

    settle(deferred, BOTH_LIVE)

    assert event(b, "Stop", host=DAEMON).notice is None
    assert event(b, "UserPromptSubmit", host=DAEMON).notice is not None


def test_a_run_ended_after_its_hand_over_leaves_a_notice(tmp_path: Path) -> None:
    root, work, deferred = deferred_end(tmp_path)
    session_start(root, CLIENT)

    def quit_as_it_is_handed_over() -> None:
        # The client's end looked before the hand-over and ended nothing, so
        # all it did was remove its record.
        session_directory(root).joinpath(f"{CODEX_SESSION}.json").unlink()

    clock = During(happen=quit_as_it_is_handed_over)

    settled = settle_session_end(deferred, BOTH_LIVE, clock=clock, sleep=clock.sleep)

    assert clock.happened
    assert settled.change == "ended"
    notice = session_start(root, DAEMON).notice
    assert notice is not None
    assert notice.issue_reference == work.issue_reference


def test_a_run_kept_inside_the_window_leaves_no_notice(tmp_path: Path) -> None:
    root, _work, deferred = deferred_end(tmp_path)
    clock = During(after=5.0, happen=lambda: session_start(root, CLIENT))

    settled = settle_session_end(deferred, BOTH_LIVE, clock=clock, sleep=clock.sleep)

    assert settled.change == "continued"
    assert waiting(root) == []
    assert event(root, "UserPromptSubmit").notice is None


def test_an_orphaned_run_leaves_no_notice(tmp_path: Path) -> None:
    root, _work, deferred = deferred_end(tmp_path)

    assert settle(deferred, absent()) == Settlement()

    assert waiting(root) == []


def test_a_start_that_races_the_settler_is_told_by_a_later_event(
    tmp_path: Path,
) -> None:
    root, _work, deferred = deferred_end(tmp_path)
    settled = settle(deferred, BOTH_LIVE)
    # Replay the first hook looking before the settler has left its notice.
    notice = EndedRunNotices(root).take("codex", CODEX_SESSION)
    assert notice is not None
    assert session_start(root, CLIENT).notice is None
    leave_ended_run_notices(settled.runs, ended_at=deferred.ended_at)

    assert event(root, "UserPromptSubmit").notice == notice


def test_an_event_that_cannot_reach_the_agent_keeps_the_notice(tmp_path: Path) -> None:
    root, _work, deferred = deferred_end(tmp_path)
    settle(deferred, BOTH_LIVE)

    assert event(root, "Stop").notice is None
    assert event(root, "PostToolUse", agent_id=SIBLING).notice is None
    assert event(root, "UserPromptSubmit").notice is not None


def test_a_session_working_again_is_not_told(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    bind(a, CODEX_SESSION, DAEMON, "build-observer")
    settlers = Settlers()
    session_end(a, CODEX_SESSION, DAEMON, settlers)
    (deferred,) = settlers.started
    settle(deferred, BOTH_LIVE)
    # It started work at another Worktree before any hook took the notice.
    bind(b, CODEX_SESSION, CLIENT, "build-observer")

    assert event(b, "UserPromptSubmit").notice is None
    # The notice is out of date, so it is dropped rather than kept for later.
    assert waiting(a) == []


def test_a_session_resumed_at_another_worktree_is_told_where_its_run_was(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    bind(a, CODEX_SESSION, DAEMON, "build-observer")
    settlers = Settlers()
    session_end(a, CODEX_SESSION, DAEMON, settlers)
    (deferred,) = settlers.started
    settle(deferred, BOTH_LIVE)

    notice = session_start(b, CLIENT).notice

    assert notice is not None
    assert notice.worktree == str(a)
    assert waiting(a) == []


def test_another_session_is_not_told(tmp_path: Path) -> None:
    root, _work, deferred = deferred_end(tmp_path)
    settle(deferred, BOTH_LIVE)

    assert session_start(root, CLIENT, SIBLING).notice is None
    assert session_start(root, CLIENT).notice is not None


def test_the_latest_of_two_ended_runs_is_told(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    work = bind(a, CODEX_SESSION, DAEMON, "build-observer")
    leave_ended_run_notices([(a, work)], ended_at="2026-12-27T10:00:00Z")
    WorkStore(b).start(work)
    leave_ended_run_notices([(b, work)], ended_at="2026-12-27T11:00:00Z")
    for worktree in (a, b):
        WorkStore(worktree).stop_current(work)

    notice = session_start(a, DAEMON).notice

    assert notice is not None
    assert notice.worktree == str(b)
    assert waiting(a) == waiting(b) == []


def test_a_stopped_run_leaves_no_notice(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    bind(root, CODEX_SESSION, CLIENT, "build-observer")
    environ = {"CODEX_THREAD_ID": CODEX_SESSION}
    stop_issue_work(root, lookup=present(CLIENT), environ=environ)
    session_end(root, CODEX_SESSION, CLIENT, Settlers())

    assert session_start(root, CLIENT).notice is None


def test_a_claude_code_end_leaves_no_notice(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    event(
        root,
        "SessionStart",
        host=CLAUDE,
        session_id=CLAUDE_SESSION,
        harness="claude-code",
    )
    start_issue_work(
        root,
        "build-observer",
        lookup=present(CLAUDE),
        environ={"CLAUDE_CODE_SESSION_ID": CLAUDE_SESSION},
    )

    ended = session_end(root, CLAUDE_SESSION, CLAUDE, Settlers(), harness="claude-code")

    assert ended.work == "ended"
    assert waiting(root) == []


@pytest.mark.parametrize(
    "content",
    [b"{", b"[" * 200_000, b"[]", b"\xff", b'{"version": 2}', None],
    ids=["not-json", "nested", "not-an-object", "not-text", "newer", "another-session"],
)
def test_an_unusable_notice_is_dropped(tmp_path: Path, content: bytes | None) -> None:
    root, _work, deferred = deferred_end(tmp_path)
    settle(deferred, BOTH_LIVE)
    (path,) = (one for one in waiting(root) if one.suffix == ".json")
    if content is None:
        content = json.dumps(
            {**json.loads(path.read_text()), "sessionId": SIBLING}
        ).encode()
    path.write_bytes(content)

    assert session_start(root, CLIENT).notice is None
    assert waiting(root) == []


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root removes from any directory",
)
def test_a_notice_that_cannot_be_removed_waits(tmp_path: Path) -> None:
    root, _work, deferred = deferred_end(tmp_path)
    settle(deferred, BOTH_LIVE)
    directory = EndedRunNotices(root).directory
    directory.chmod(0o555)
    try:
        assert session_start(root, CLIENT).notice is None
    finally:
        directory.chmod(0o755)

    assert event(root, "UserPromptSubmit").notice is not None


def test_a_notice_another_hook_took_first_is_not_told_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, _work, deferred = deferred_end(tmp_path)
    settle(deferred, BOTH_LIVE)
    locked = EndedRunNotices.locked

    @contextmanager
    def lost_race(
        self: EndedRunNotices, key: str, *, create: bool = True
    ) -> Generator[bool]:
        self.record_path(key).unlink()
        with locked(self, key, create=create) as held:
            yield held

    monkeypatch.setattr(EndedRunNotices, "locked", lost_race)

    assert session_start(root, CLIENT).notice is None


def test_a_notice_that_cannot_be_written_does_not_fail_the_end(tmp_path: Path) -> None:
    root, work, deferred = deferred_end(tmp_path)
    EndedRunNotices(root).directory.write_text("in the way")

    assert settle(deferred, BOTH_LIVE) == Settlement("ended", ((root, work),))
    assert session_start(root, CLIENT).notice is None


def test_no_notice_brings_back_a_removed_worktree(tmp_path: Path) -> None:
    _root, work, _deferred = deferred_end(tmp_path)
    gone = tmp_path / "removed"

    leave_ended_run_notices([(gone, work)], ended_at=None)

    assert not gone.exists()


def told(
    root: Path, name: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> dict[str, Any] | None:
    """What the Codex hook command prints for one event, parsed."""
    payload = {"session_id": CODEX_SESSION, "cwd": str(root), "hook_event_name": name}
    out = io.StringIO()
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    monkeypatch.setattr("sys.stdout", out)
    assert hook.main(event_log=EventLogDestination(tmp_path / "events")) == 0
    text = out.getvalue()
    if not text:
        return None
    output: dict[str, Any] = json.loads(text)["hookSpecificOutput"]
    return output


@pytest.mark.parametrize("workers", [0, 2])
def test_the_hook_tells_the_agent_how_to_start_its_work_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workers: int
) -> None:
    root, work, _deferred = deferred_end(tmp_path)
    assigned = tuple(
        WorkerAssignment(f"w{n}", "I_1", "example#1", str(root), "2026-12-27T10:00:00Z")
        for n in range(workers)
    )
    WorkStore(root).stop_current(work)
    leave_ended_run_notices(
        [(root, replace(work, workers=assigned))], ended_at="2026-12-27T11:00:00Z"
    )

    assert told(root, "Stop", monkeypatch, tmp_path) is None
    output = told(root, "SessionStart", monkeypatch, tmp_path)

    assert output is not None
    assert output["hookEventName"] == "SessionStart"
    context = str(output["additionalContext"])
    assert f"'dashpot work start {work.issue_reference}'" in context
    assert "ended at 2026-12-27T11:00:00Z" in context
    assert str(root) in context
    assert ("2 Worker Assignments" in context) == bool(workers)
    assert told(root, "UserPromptSubmit", monkeypatch, tmp_path) is None

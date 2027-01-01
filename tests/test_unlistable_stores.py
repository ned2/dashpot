"""A Work Store or hook store that cannot be listed is never read as empty (#1028).

Cleanup refuses a removal it has no evidence for, and observation and the
``work`` commands say what they could not read. Each test drives a public
seam over a disposable Repository. Most take a store's permissions away,
which stops nobody as root, and give them back before the test ends.
"""

from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Callable, Generator
from pathlib import Path

import pytest

from dashpot.core.state_paths import project_state_directory
from dashpot.repository.cleanup import (
    CHANGED_SINCE_PREVIEW,
    WorktreeCleanupRequest,
    describe_cleanup_report,
    inspect_cleanup,
    perform_cleanup,
)
from dashpot.repository.cleanup.sub_agents import RecordedRuns
from dashpot.repository.worktrees.removability import (
    check_worktree,
    describe_removability,
)
from dashpot.sessions.agent_runs import observe_agent_runs
from dashpot.sessions.hook_records import session_directory, state_directory
from dashpot.sessions.hook_scan import locate_agent_session
from dashpot.sessions.session_identity import IssueWorkError
from dashpot.sessions.work import (
    relocate_issue_work,
    show_issue_work,
    start_issue_work,
    stop_issue_work,
)
from dashpot.sessions.work_store import WORK_STORE_UNLISTABLE, WorkStore
from factories import CODEX, EARLIER, hook_record
from helpers import absent, scan_of
from test_cleanup import (
    PARENT,
    PARENT_SESSION,
    confirm,
    kinds,
    publish_subagent,
    sub_agent_worktrees,
)
from test_finished_worktree_list import Finished, left_out
from test_live_relocation import OTHER_CODEX, codex_run, publish
from test_sub_agent_blocker import LIVE, bind_lead
from test_work import (
    CODEX_ENVIRON,
    CODEX_SESSION,
    codex_lookup,
    issue_ids,
    repository,
    table_lookup,
    target,
    two_worktrees,
)

not_as_root = pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root lists a directory whatever its mode",
)


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


@contextlib.contextmanager
def mode(directory: Path, bits: int) -> Generator[None]:
    """Hold ``directory`` at the permissions ``bits`` for a while."""
    before = directory.stat().st_mode
    directory.chmod(bits)
    try:
        yield
    finally:
        directory.chmod(before)


# --- Cleanup -----------------------------------------------------------------

# Who occupies the Worktree, by the one store that says so.
Occupy = Callable[[Path, Path], Path]


def _session_in_the_global_store(_root: Path, worktree: Path) -> Path:
    hook_record(
        worktree, PARENT_SESSION, "claude-code", PARENT, store=state_directory()
    )
    return state_directory()


def _sub_agent_at_the_main_worktree(root: Path, _worktree: Path) -> Path:
    publish_subagent(session_directory(root), root, "SubagentStart", "a1")
    return session_directory(root)


def _session_in_its_own_store(_root: Path, worktree: Path) -> Path:
    hook_record(worktree, PARENT_SESSION, "claude-code", PARENT)
    return session_directory(worktree)


def _run_in_its_work_store(_root: Path, worktree: Path) -> Path:
    bind_lead(worktree)
    return WorkStore(worktree).directory


OCCUPANTS = [
    pytest.param(_session_in_the_global_store, "agent-session", "hook-store", id="g"),
    pytest.param(_sub_agent_at_the_main_worktree, "sub-agent", "hook-store", id="m"),
    pytest.param(_session_in_its_own_store, "agent-session", "hook-store", id="own"),
    pytest.param(_run_in_its_work_store, "agent-run", "work-store", id="work"),
]


@not_as_root
@pytest.mark.parametrize("bits", [0, 0o111, 0o300, 0o444], ids=oct)
@pytest.mark.parametrize(("occupy", "readable", "unlistable"), OCCUPANTS)
def test_a_store_that_cannot_be_listed_blocks_the_removal_it_had_evidence_against(
    tmp_path: Path, occupy: Occupy, readable: str, unlistable: str, bits: int
) -> None:
    root, worktree, _sibling = sub_agent_worktrees(tmp_path)
    store = occupy(root, worktree)
    request = WorktreeCleanupRequest(root, worktree)
    preview = inspect_cleanup(request, lookup=LIVE, scan=scan_of())
    assert kinds(preview.targets[0]) == {readable}

    with mode(store, bits):
        report = check_worktree(root, worktree, lookup=LIVE, scan=scan_of())
        preview = inspect_cleanup(request, lookup=LIVE, scan=scan_of())
        refused = perform_cleanup(
            confirm(request, preview, preview.targets[0].identity, delete_ignored=True),
            lookup=LIVE,
            scan=scan_of(),
        )

    assert report.removable is False
    (obstacle,) = report.obstacles
    assert obstacle.kind == unlistable
    assert f"at {store}: Permission denied" in obstacle.detail
    assert "To repair it" in obstacle.detail
    assert ("Every Repository" in obstacle.detail) == (store == state_directory())
    assert preview.targets[0].blockers == (obstacle,)
    assert refused.performed is False
    assert worktree.exists()


@not_as_root
@pytest.mark.parametrize("above", [".dashpot", ".dashpot/state"])
def test_an_inaccessible_directory_above_the_stores_blocks_without_a_traceback(
    tmp_path: Path, above: str
) -> None:
    root, worktree, _sibling = sub_agent_worktrees(tmp_path)
    _run_in_its_work_store(root, worktree)

    with mode(worktree / above, 0):
        report = check_worktree(root, worktree, lookup=LIVE, scan=scan_of())
        runs, diagnostics = observe_agent_runs(
            {"project:test": [target(worktree)]}, state_directory(), lookup=LIVE
        )

    assert {obstacle.kind for obstacle in report.obstacles} >= {
        "hook-store",
        "work-store",
    }
    assert any("Permission denied" in line for line in describe_removability(report))
    assert runs == []
    assert {one.code for one in diagnostics} == {
        "agent-session-store-unlistable",
        WORK_STORE_UNLISTABLE,
    }


def test_a_file_where_a_store_belongs_blocks_too(tmp_path: Path) -> None:
    root, worktree, _sibling = sub_agent_worktrees(tmp_path)
    for store in (session_directory(worktree), WorkStore(worktree).directory):
        store.parent.mkdir(parents=True, exist_ok=True)
        store.write_text("")

    report = check_worktree(root, worktree, lookup=LIVE, scan=scan_of())

    assert [obstacle.kind for obstacle in report.obstacles] == [
        "hook-store",
        "work-store",
    ]
    assert all("Not a directory" in one.detail for one in report.obstacles)


def test_a_store_below_a_file_is_absent(tmp_path: Path) -> None:
    # A file now stands where the sibling Worktree was.
    root, worktree, sibling = sub_agent_worktrees(tmp_path)
    sibling.rename(tmp_path / "moved")
    sibling.write_text("")

    assert check_worktree(root, worktree, lookup=LIVE, scan=scan_of()).removable


@pytest.mark.parametrize("named", ["/x\0y", "/x\ud800y"], ids=["nul", "surrogate"])
def test_a_gone_record_naming_an_impossible_path_does_not_stop_observation(
    tmp_path: Path, named: str
) -> None:
    root = repository(tmp_path / "repo").resolve()
    path = hook_record(root, CODEX_SESSION, "codex", CODEX, store=state_directory())
    path.write_text(
        json.dumps(json.loads(path.read_text()) | {"repositoryRoot": named})
    )

    assert observe_agent_runs({}, state_directory(), lookup=absent()) == ([], [])


@pytest.mark.parametrize("present", [False, True], ids=["absent", "empty"])
def test_an_absent_or_empty_store_reads_as_empty(tmp_path: Path, present: bool) -> None:
    root, worktree, _sibling = sub_agent_worktrees(tmp_path)
    if present:
        for store in (
            state_directory(),
            session_directory(root),
            session_directory(worktree),
            WorkStore(worktree).directory,
        ):
            store.mkdir(parents=True)

    assert check_worktree(root, worktree, lookup=LIVE, scan=scan_of()).removable
    assert WorkStore(worktree).active() == ([], [])
    assert observe_agent_runs(
        {"project:test": [target(worktree)]}, state_directory(), lookup=LIVE
    ) == ([], [])


@not_as_root
def test_a_store_closed_after_the_preview_refuses_the_confirmation(
    tmp_path: Path,
) -> None:
    root, worktree, _sibling = sub_agent_worktrees(tmp_path)
    state_directory().mkdir()
    request = WorktreeCleanupRequest(root, worktree)
    preview = inspect_cleanup(request, lookup=LIVE, scan=scan_of())
    tree = preview.targets[0]
    assert tree.available is True

    with mode(state_directory(), 0):
        refused = perform_cleanup(
            confirm(request, preview, tree.identity), lookup=LIVE, scan=scan_of()
        )

    assert refused.refusals == (CHANGED_SINCE_PREVIEW,)
    assert kinds(refused.preview.targets[0]) == {"hook-store"}
    assert any(
        str(state_directory()) in one for one in describe_cleanup_report(refused)
    )
    assert worktree.exists()


@not_as_root
def test_the_finished_list_says_an_unlistable_hook_store_once(tmp_path: Path) -> None:
    finished = Finished(tmp_path, "one", "two")
    state_directory().mkdir()

    with mode(state_directory(), 0):
        found = finished.list()

    assert found.worktrees == ()
    (note,) = found.notes
    assert f"{state_directory()} (Permission denied)" in note
    assert left_out(found) == {"one": (), "two": ()}


@not_as_root
def test_recorded_runs_name_the_worktree_whose_work_store_was_not_read(
    tmp_path: Path,
) -> None:
    root, worktree, sibling = sub_agent_worktrees(tmp_path)
    bind_lead(worktree)

    with mode(WorkStore(worktree).directory, 0):
        recorded = RecordedRuns.read([root, worktree, sibling])

    assert (recorded.runs, recorded.complete) == ((), False)
    assert recorded.unlistable == (worktree,)


# --- Observation -------------------------------------------------------------


@not_as_root
def test_observation_reports_each_store_it_could_not_list(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    codex_run(root)
    state_directory().mkdir()
    targets = {"project:test": [target(root)]}

    with mode(WorkStore(root).directory, 0), mode(state_directory(), 0):
        runs, diagnostics = observe_agent_runs(
            targets, state_directory(), lookup=codex_lookup
        )

    # The session's own store was read, so it is shown, without its Issue.
    assert [run.issue_id for run in runs] == [None]
    assert [(one.code, one.severity) for one in diagnostics] == [
        ("agent-session-store-unlistable", "warning"),
        (WORK_STORE_UNLISTABLE, "warning"),
    ]
    assert str(state_directory()) in diagnostics[0].message
    assert str(WorkStore(root).directory) in diagnostics[1].message


@not_as_root
def test_a_gone_sessions_record_is_kept_while_its_run_cannot_be_read(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    codex_run(root)
    (record,) = session_directory(root).glob("*.json")
    targets = {"project:test": [target(root)]}

    with mode(WorkStore(root).directory, 0):
        observe_agent_runs(targets, state_directory(), lookup=absent())

    assert record.exists()
    (run,), diagnostics = observe_agent_runs(
        targets, state_directory(), lookup=absent()
    )
    assert (run.orphaned, diagnostics) == (True, [])
    assert run.last_activity_at is not None


# --- The work commands and the hooks -----------------------------------------


@not_as_root
def test_stop_by_session_key_says_the_work_store_was_not_read(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    codex_run(root)
    (session_key,) = issue_ids(root)

    with (
        mode(WorkStore(root).directory, 0),
        pytest.raises(IssueWorkError, match=r"Cannot list the Work Store.*unknown"),
    ):
        stop_issue_work(root, session_key=session_key, lookup=absent())

    assert list(issue_ids(root)) == [session_key]


@not_as_root
def test_stop_does_not_call_a_session_unbound_while_a_work_store_is_closed(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    codex_run(root)

    with (
        mode(WorkStore(root).directory, 0),
        pytest.raises(IssueWorkError, match=r"Cannot list the Work Store.*unknown"),
    ):
        stop_issue_work(root, lookup=codex_lookup, environ=CODEX_ENVIRON)

    assert len(issue_ids(root)) == 1


@not_as_root
def test_stop_names_the_other_work_store_that_may_hold_the_sessions_run(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    codex_run(a)
    WorkStore(b).directory.mkdir(parents=True)

    with (
        mode(WorkStore(b).directory, 0),
        pytest.raises(IssueWorkError, match=r"Cannot list.*nothing was removed"),
    ):
        stop_issue_work(a, lookup=codex_lookup, environ=CODEX_ENVIRON)

    assert len(issue_ids(a)) == 1


@not_as_root
def test_show_says_what_it_could_not_read_and_refuses_nothing(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    codex_run(root)
    state_directory().mkdir()

    with mode(state_directory(), 0):
        run, unread = show_issue_work(root, lookup=codex_lookup)
    with mode(WorkStore(root).directory, 0):
        (unlisted,) = show_issue_work(root, lookup=codex_lookup)

    assert "build-observer" in run
    assert unread.startswith(f"Cannot list the hook store at {state_directory()}")
    assert unlisted.startswith("Cannot list the Work Store at ")


@not_as_root
def test_a_session_its_records_place_works_beside_an_unlistable_store(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    state_directory().mkdir()

    with mode(state_directory(), 0):
        codex_run(root)

    assert len(issue_ids(root)) == 1


@not_as_root
@pytest.mark.parametrize("ended", [False, True], ids=["no-record", "ended"])
def test_a_session_is_not_called_over_while_a_store_cannot_be_listed(
    tmp_path: Path, ended: bool
) -> None:
    root = repository(tmp_path / "repo").resolve()
    if ended:
        hook_record(root, CODEX_SESSION, "codex", None, state="ended", at=EARLIER)
    state_directory().mkdir()
    stores = [session_directory(root), state_directory()]

    with (
        mode(state_directory(), 0),
        pytest.raises(ValueError, match="Cannot list the hook store"),
    ):
        locate_agent_session(
            stores, codex_lookup, session_id=CODEX_SESSION, harness="codex"
        )
    with (
        mode(state_directory(), 0),
        pytest.raises(IssueWorkError, match="Cannot list the hook store"),
    ):
        start_issue_work(
            root, "build-observer", lookup=codex_lookup, environ=CODEX_ENVIRON
        )

    assert issue_ids(root) == {}


# The global store itself, or what it is in, loses its permissions.
CLOSED = pytest.mark.parametrize(
    ("closed", "bits"),
    [
        pytest.param(lambda store: store, 0o300, id="write-only"),
        pytest.param(lambda store: store, 0, id="closed"),
        pytest.param(lambda store: store.parent, 0, id="parent-closed"),
    ],
)


@pytest.fixture
def _nested_global_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Put the global store in a directory of its own, which a test can close."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "state-home" / "dashpot"))


@not_as_root
@CLOSED
@pytest.mark.usefixtures("_nested_global_store")
def test_a_live_carry_waits_for_a_store_that_may_hold_a_fresher_record(
    tmp_path: Path, closed: Callable[[Path], Path], bits: int
) -> None:
    a, b = two_worktrees(tmp_path)
    codex_run(a)
    state_directory().mkdir(parents=True, exist_ok=True)

    with mode(closed(state_directory()), bits):
        held = publish(b, "UserPromptSubmit")

    assert held.work == "unchanged"
    assert len(issue_ids(a)) == 1
    assert publish(b, "UserPromptSubmit").work == "relocated"


def test_a_store_that_is_a_link_to_nothing_holds_back_no_carry(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    codex_run(a)
    state_directory().symlink_to(tmp_path / "unmounted")

    assert publish(b, "UserPromptSubmit").work == "relocated"


@not_as_root
@CLOSED
@pytest.mark.usefixtures("_nested_global_store")
def test_a_session_end_is_published_beside_a_store_that_cannot_be_listed(
    tmp_path: Path, closed: Callable[[Path], Path], bits: int
) -> None:
    a, _b = two_worktrees(tmp_path)
    codex_run(a)
    state_directory().mkdir(parents=True, exist_ok=True)

    with mode(closed(state_directory()), bits):
        ended = publish(a, "SessionEnd")

    assert ended.work == "ended"
    assert issue_ids(a) == {}


@not_as_root
@CLOSED
@pytest.mark.usefixtures("_nested_global_store")
def test_a_relocation_waits_for_a_store_that_may_place_the_client_elsewhere(
    tmp_path: Path, closed: Callable[[Path], Path], bits: int
) -> None:
    a, b = two_worktrees(tmp_path)
    codex_run(a)
    relocate_issue_work(a, b, lookup=codex_lookup, environ=CODEX_ENVIRON)
    publish(a, "SessionEnd")
    state_directory().mkdir(parents=True, exist_ok=True)
    resumed = table_lookup({OTHER_CODEX.pid: OTHER_CODEX})

    with mode(closed(state_directory()), bits):
        held = publish(b, "SessionStart", process=OTHER_CODEX, lookup=resumed)

    assert held.work == "unchanged"
    assert len(issue_ids(a)) == 1
    moved = publish(b, "UserPromptSubmit", process=OTHER_CODEX, lookup=resumed)
    assert moved.work == "relocated"


@not_as_root
def test_a_work_store_that_stays_closed_never_breaks_the_hook(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    codex_run(a)
    before = WorkStore(a).active()

    with mode(project_state_directory(a) / "work", 0):
        publication = publish(b, "UserPromptSubmit")

    assert publication.work == "unchanged"
    assert WorkStore(a).active() == before


@not_as_root
def test_a_sub_agents_stop_is_published_beside_a_store_that_cannot_be_listed(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    state_directory().mkdir()

    def boundary(event: str) -> None:
        publish(
            root,
            event,
            session=PARENT_SESSION,
            harness="claude-code",
            process=PARENT,
            lookup=LIVE,
            agent_id="a1",
        )

    def listed() -> list[str]:
        (path,) = session_directory(root).glob("*.json")
        return list(json.loads(path.read_text())["liveSubagents"])

    boundary("SubagentStart")
    assert listed() == ["a1"]

    with mode(state_directory(), 0):
        boundary("SubagentStop")

    assert listed() == []

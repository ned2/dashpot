"""A ``sub-agent`` blocker explains itself by its Lead, its Workers and the rest (#478).

One live sub-agent blocks the removal of every Worktree of its Repository
(ADR 0066), so the person refused is often told of work on another Issue.
Each test drives a public seam (the Cleanup preview, ``worktree check``, the
``worktree remove`` refusal, or the shipped dashboard's dialog) with the
Lead's Agent Run and Worker Assignments in its Work Store, as ``work start``
and ``work assign`` leave them.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from textual.containers import VerticalScroll
from textual.widgets import Collapsible, Static

from app_harness import (
    SequenceCollector,
    await_screen,
    dashboard_app,
    first_load_landed,
    settle_screen,
)
from dashpot.observation.issue_list import row_key
from dashpot.repository.cleanup import (
    CleanupBlocker,
    CleanupConfirmation,
    WorktreeCleanupRequest,
    describe_cleanup_preview,
    describe_cleanup_report,
    explain_sub_agents,
    inspect_cleanup,
    override_offer,
    perform_cleanup,
)
from dashpot.repository.worktrees.removability import (
    check_worktree,
    describe_removability,
)
from dashpot.serialization import cleanup_preview_document, removability_document
from dashpot.sessions.hook_publish import publish_hook_event
from dashpot.sessions.hook_records import session_directory
from dashpot.sessions.session_matching import session_storage_key
from dashpot.sessions.work_store import (
    ActiveWork,
    SessionProcess,
    WorkerAssignment,
    WorkStore,
)
from dashpot.ui.cleanup_view import CleanupScreen, SubagentBlockerView
from helpers import table_lookup, unobservable, wait_until
from test_cleanup import (
    PARENT,
    PARENT_SESSION,
    publish_subagent,
    sub_agent_worktrees,
)
from test_dashboard_cleanup import (
    PROJECT,
    InspectingCleaner,
    details,
    focus_row,
    local,
    observed,
)

ARC = "example/project#470"
LIVE = table_lookup({PARENT.pid: PARENT})
# The way out of a listing Claude Code never clears, and the override pointer.
WAY_OUT = (
    "A Claude Code sub-agent waiting on background work of its own is not listed "
    "until it resumes. Dashpot lists a sub-agent until Claude Code reports that it "
    "stopped, which one that was stopped or interrupted may never do, so if none is "
    "still working, end that session."
)
POINTER = (
    "Only a person who has checked that none of these sub-agents works in this "
    "Worktree may remove it despite them: its Cleanup preview (in the "
    "dashboard, or dashpot worktree remove with --dry-run) can offer that once "
    "nothing else blocks it."
)
UNTRACED = "1 sub-agent of unknown parentage, which a Worker may have started"
UNPLACED = "Dashpot cannot tell which Worktree a sub-agent works in, so one may be "
DECLARED = (
    "A declared Worktree is what the Lead stated, not where Dashpot observed the "
    "Worker. "
)


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


def assignment(worker: str, number: int, worktree: Path) -> WorkerAssignment:
    return WorkerAssignment(
        worker_id=worker,
        issue_id=f"I_{number}",
        issue_reference=f"example/project#{number}",
        worktree=str(worktree),
        assigned_at="2026-08-30T03:30:00Z",
    )


def bind_lead(root: Path, *workers: WorkerAssignment, issue: int = 470) -> None:
    """Record the parent session's Agent Run on ``issue`` at ``root``, with its Workers."""
    WorkStore(root).start(
        ActiveWork(
            session_key=session_storage_key("claude-code", PARENT_SESSION),
            harness="claude-code",
            session_label=f"claude-code pid {PARENT.pid}",
            session_process=SessionProcess(
                pid=PARENT.pid, started_at=PARENT.started_at
            ),
            issue_id=f"I_{issue}",
            issue_reference=f"example/project#{issue}",
            binding_provenance="explicit-reference",
            started_at="2026-08-30T03:00:00Z",
            working_directory=str(root),
            branch="main",
            session_id=PARENT_SESSION,
            workers=workers,
        )
    )


def write_unnamed_run(root: Path, process: SessionProcess | None) -> None:
    """Leave at ``root`` a run recorded before runs named their session."""
    bind_lead(root)
    (path,) = WorkStore(root).directory.glob("*.json")
    document = json.loads(path.read_text())
    document["sessionId"] = None
    document["sessionProcess"] = process.model_dump(by_alias=True) if process else None
    path.unlink()
    document["sessionKey"] = "claude-code-legacy"
    (path.parent / "claude-code-legacy.json").write_text(json.dumps(document))


def list_agents(at: Path, *agents: str) -> None:
    """Have the parent session's hooks list ``agents`` as working at ``at``."""
    for minute, agent in enumerate(agents, 10):
        publish_subagent(
            session_directory(at), at, "SubagentStart", agent, minute=minute
        )


def end_session(at: Path) -> None:
    """End the parent session at ``at``, which keeps its sub-agents listed (ADR 0095)."""
    publish_hook_event(
        {
            "session_id": PARENT_SESSION,
            "cwd": str(at),
            "hook_event_name": "SessionEnd",
        },
        directory=session_directory(at),
        process=PARENT,
        harness="claude-code",
        lookup=LIVE,
    )


def led_arc(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A Lead at the main Worktree with one Worker elsewhere and one sub-agent of unknown parentage.

    Returned as the main Worktree, the finished Issue's Worktree a person
    wants to remove, and the Worktree the Worker was sent to.
    """
    root, finished, sibling = sub_agent_worktrees(tmp_path)
    bind_lead(
        root, assignment("aworker", 472, sibling), assignment("adone", 9, finished)
    )
    list_agents(root, "aworker", "areviewer")
    return root, finished, sibling


def blocker_of(root: Path, path: Path) -> CleanupBlocker:
    """The one blocker that holds the Worktree at ``path``."""
    preview = inspect_cleanup(WorktreeCleanupRequest(root, path), lookup=LIVE)
    (blocker,) = preview.targets[0].blockers
    assert blocker.kind == "sub-agent"
    return blocker


# --- The preview, worktree check and the refusal ------------------------------


def test_the_preview_names_the_lead_its_worker_and_counts_the_rest(
    tmp_path: Path,
) -> None:
    root, finished, sibling = led_arc(tmp_path)

    preview = inspect_cleanup(WorktreeCleanupRequest(root, finished), lookup=LIVE)

    lines = describe_cleanup_preview(preview)
    start = next(i for i, line in enumerate(lines) if "blocked: sub-agent" in line)
    # The assigned Worker that is not listed as working blocks nothing, so
    # the blocker does not name it, though its declared Worktree is this one:
    # it is warned of apart (ADR 0206).
    assert lines[start : start + 7] == [
        f"      blocked: sub-agent: Claude Code session {PARENT_SESSION} at {root} "
        f"(live, bound to {ARC}) has 2 sub-agents listed as working:",
        "          - a Worker assigned to example/project#472, declared Worktree: "
        f"{sibling}",
        f"          - {UNTRACED}",
        f"          {DECLARED}{UNPLACED}working here: wait for them to finish.",
        f"          {WAY_OUT}",
        # The preview offers the override, so it is given in place of the pointer.
        "      only a person who has checked that none of these sub-agents works in "
        "this Worktree may remove it despite them, with:",
        f"          --despite-subagents {PARENT_SESSION}:areviewer,aworker",
    ]


def test_the_json_explains_the_same_facts_beside_the_agent_ids(tmp_path: Path) -> None:
    root, finished, sibling = led_arc(tmp_path)

    preview = inspect_cleanup(WorktreeCleanupRequest(root, finished), lookup=LIVE)

    (blocker,) = cleanup_preview_document(preview)["targets"][0]["blockers"]
    assert blocker["agents"] == ["areviewer", "aworker"]
    assert blocker["listing"] == {
        "worktree": str(root),
        "liveness": "live",
        "issueId": "I_470",
        "issueReferenceHint": ARC,
        "workers": [
            {
                "workerId": "aworker",
                "issueId": "I_472",
                "issueReferenceHint": "example/project#472",
                "declaredWorktree": str(sibling),
                "listed": True,
                "subAgents": [],
            }
        ],
        "unknownParentage": ["areviewer"],
        "runKnown": True,
        "managedDaemon": False,
        "hosts": ["session"],
        "forgetByName": False,
        "mayRunElsewhere": False,
    }
    assert blocker["detail"] == (
        f"Claude Code session {PARENT_SESSION} at {root} (live, bound to {ARC}) has "
        "2 sub-agents listed as working: a Worker assigned to example/project#472, "
        f"declared Worktree: {sibling}; {UNTRACED}. "
        f"{DECLARED}{UNPLACED}working here: wait for them to finish. {WAY_OUT} "
        f"{POINTER}"
    )
    # An agent reads the detail too: it names no flag to copy (ADR 0112).
    assert "--despite-subagents" not in blocker["detail"]


def test_worktree_check_explains_it_and_points_to_the_preview(tmp_path: Path) -> None:
    root, finished, sibling = led_arc(tmp_path)

    report = check_worktree(root, finished, lookup=LIVE)

    lines = describe_removability(report)
    start = lines.index("Obstacles")
    assert lines[start + 1 : start + 7] == [
        f"  - sub-agent: Claude Code session {PARENT_SESSION} at {root} "
        f"(live, bound to {ARC}) has 2 sub-agents listed as working:",
        f"      - a Worker assigned to example/project#472, declared Worktree: {sibling}",
        f"      - {UNTRACED}",
        f"      {DECLARED}{UNPLACED}working here: wait for them to finish.",
        f"      {WAY_OUT}",
        f"      {POINTER}",
    ]
    assert "aworker" not in "\n".join(lines)
    (obstacle,) = removability_document(report)["obstacles"]
    assert obstacle["listing"]["workers"][0]["workerId"] == "aworker"


def test_a_refused_removal_says_who_blocks_it_and_how_a_person_may_go_on(
    tmp_path: Path,
) -> None:
    root, finished, sibling = led_arc(tmp_path)
    request = WorktreeCleanupRequest(root, finished)
    preview = inspect_cleanup(request, lookup=LIVE)
    confirmation = CleanupConfirmation(
        request, preview.fingerprint, (preview.targets[0].identity,)
    )

    report = perform_cleanup(confirmation, lookup=LIVE)

    assert report.refusals == (
        f"Worktree is unavailable: Claude Code session {PARENT_SESSION} has "
        "2 sub-agents listed as working",
    )
    indent = " " * 16
    assert describe_cleanup_report(report)[2:] == [
        f"Refused         {report.refusals[0]}",
        f"{indent}Claude Code session {PARENT_SESSION} at {root} (live, bound to "
        f"{ARC}) has 2 sub-agents listed as working:",
        f"{indent}  - a Worker assigned to example/project#472, declared Worktree: "
        f"{sibling}",
        f"{indent}  - {UNTRACED}",
        f"{indent}  {DECLARED}{UNPLACED}working here: wait for them to finish.",
        f"{indent}  {WAY_OUT}",
        f"{indent}only a person who has checked that none of these sub-agents works "
        "in this Worktree may remove it despite them, with:",
        f"{indent}    --despite-subagents {PARENT_SESSION}:areviewer,aworker",
        f"{indent}A Worker assigned to example/project#9 was declared to work in this "
        "Worktree, and is not listed as working. It may have finished, or may be "
        "waiting on background work of its own. Check with its Lead, Claude Code "
        f"session {PARENT_SESSION} at {root}, before removing the Worktree.",
    ]
    assert finished.exists()


def test_a_worker_declared_in_this_worktree_is_named_first(tmp_path: Path) -> None:
    root, _finished, sibling = sub_agent_worktrees(tmp_path)
    bind_lead(
        root,
        assignment("a1", 9, tmp_path / "wt"),
        assignment("a2", 472, sibling),
    )
    list_agents(root, "a1", "a2")

    explanation = explain_sub_agents(blocker_of(root, sibling), sibling)

    assert explanation is not None
    assert explanation.groups == (
        "a Worker assigned to example/project#472, declared Worktree: this one",
        f"a Worker assigned to example/project#9, declared Worktree: {tmp_path / 'wt'}",
    )


def test_a_session_with_no_assignments_counts_its_sub_agents(tmp_path: Path) -> None:
    root, finished, _sibling = sub_agent_worktrees(tmp_path)
    list_agents(root, "a1", "a2", "a3")

    blocker = blocker_of(root, finished)

    assert blocker.detail == (
        f"Claude Code session {PARENT_SESSION} at {root} (live, bound to no Issue) "
        "has 3 sub-agents listed as working: 3 sub-agents assigned to no Issue. "
        f"{UNPLACED}working here: wait for them to finish. {WAY_OUT} {POINTER}"
    )


def test_an_ended_session_says_its_assignments_ended_with_its_run(
    tmp_path: Path,
) -> None:
    root, finished, _sibling = sub_agent_worktrees(tmp_path)
    list_agents(root, "a1")
    end_session(root)

    blocker = blocker_of(root, finished)

    assert blocker.listing is not None
    assert blocker.listing.liveness == "ended"
    assert blocker.detail.startswith(
        f"Claude Code session {PARENT_SESSION} at {root} ended with 1 sub-agent "
        "listed as working: 1 sub-agent assigned to no Issue: an assignment ends "
        f"with its Lead's Agent Run. {UNPLACED}working here: wait for it to finish."
    )
    assert "run dashpot work forget-subagents" in blocker.detail
    assert blocker.command == (
        f"cd {finished} && dashpot work forget-subagents {PARENT_SESSION} "
        "--harness claude-code"
    )


def test_an_ended_session_whose_run_is_being_settled_keeps_its_workers_named(
    tmp_path: Path,
) -> None:
    root, finished, sibling = sub_agent_worktrees(tmp_path)
    list_agents(root, "a1")
    end_session(root)
    # The run a deferred end has not settled yet still holds its assignments.
    bind_lead(root, assignment("a1", 472, sibling))

    assert blocker_of(root, finished).detail.startswith(
        f"Claude Code session {PARENT_SESSION} at {root} (bound to {ARC}) ended with "
        "1 sub-agent listed as working: a Worker assigned to example/project#472, "
        f"declared Worktree: {sibling}. "
    )


def test_a_lead_of_unknown_liveness_is_said_to_be_so(tmp_path: Path) -> None:
    root, finished, _sibling = led_arc(tmp_path)

    preview = inspect_cleanup(
        WorktreeCleanupRequest(root, finished),
        lookup=unobservable("ps is unavailable"),
    )

    (blocker,) = preview.targets[0].blockers
    assert f"(liveness unknown, bound to {ARC})" in blocker.detail


def test_an_unreadable_work_store_claims_no_missing_assignment(tmp_path: Path) -> None:
    root, finished, sibling = sub_agent_worktrees(tmp_path)
    list_agents(root, "a1")
    store = WorkStore(sibling)
    store.directory.mkdir(parents=True)
    (store.directory / "claude-code-1.json").write_text("{")

    blocker = blocker_of(root, finished)

    assert blocker.listing is not None
    assert blocker.listing.run_known is False
    assert "(live, Issue Binding unknown)" in blocker.detail
    assert (
        "1 sub-agent with no assignment Dashpot could confirm: an Agent Run record "
        "in this Repository cannot be read, names no session, or conflicts with "
        "another." in blocker.detail
    )
    assert "assigned to no Issue" not in blocker.detail


def test_an_ended_session_with_an_unreadable_work_store_has_an_unknown_binding(
    tmp_path: Path,
) -> None:
    root, finished, sibling = sub_agent_worktrees(tmp_path)
    list_agents(root, "a1")
    end_session(root)
    store = WorkStore(sibling)
    store.directory.mkdir(parents=True)
    (store.directory / "claude-code-1.json").write_text("{")

    detail = blocker_of(root, finished).detail

    assert f"at {root} (Issue Binding unknown) ended with 1 sub-agent" in detail
    assert "an assignment ends" not in detail


def test_an_unreadable_record_leaves_the_binding_a_lead_does_have(
    tmp_path: Path,
) -> None:
    root, finished, sibling = led_arc(tmp_path)
    store = WorkStore(sibling)
    store.directory.mkdir(parents=True)
    (store.directory / "codex-1.json").write_text("{")

    detail = blocker_of(root, finished).detail

    assert f"(live, bound to {ARC})" in detail
    assert "a Worker assigned to example/project#472" in detail
    assert "1 sub-agent with no assignment Dashpot could confirm: " in detail
    assert "assigned to no Issue" not in detail


def test_runs_bound_to_two_issues_name_neither_binding(tmp_path: Path) -> None:
    root, finished, sibling = sub_agent_worktrees(tmp_path)
    bind_lead(root, assignment("a1", 472, sibling))
    bind_lead(sibling, issue=9)
    list_agents(root, "a1", "a2")

    blocker = blocker_of(root, finished)

    assert blocker.listing is not None
    assert (blocker.listing.issue_id, blocker.listing.run_known) == (None, False)
    assert "(live, Issue Binding unknown)" in blocker.detail
    assert (
        f"a Worker assigned to example/project#472, declared Worktree: {sibling}; "
        "1 sub-agent with no assignment Dashpot could confirm: " in blocker.detail
    )


@pytest.mark.parametrize(
    ("process", "known"),
    [
        (SessionProcess(pid=PARENT.pid, started_at=PARENT.started_at), False),
        (None, False),
        (SessionProcess(pid=PARENT.pid + 1, started_at=PARENT.started_at), True),
    ],
    ids=["same-process", "no-process", "another-process"],
)
def test_a_run_that_names_no_session_leaves_the_binding_unknown_where_it_could_be_its(
    tmp_path: Path, process: SessionProcess | None, known: bool
) -> None:
    root, finished, _sibling = sub_agent_worktrees(tmp_path)
    write_unnamed_run(root, process)
    list_agents(root, "a1")

    blocker = blocker_of(root, finished)

    assert blocker.listing is not None
    assert (blocker.listing.issue_id, blocker.listing.run_known) == (None, known)
    binding = "bound to no Issue" if known else "Issue Binding unknown"
    assert f"(live, {binding})" in blocker.detail


def test_a_gone_session_names_the_process_that_still_runs_its_sub_agent(
    tmp_path: Path,
) -> None:
    # The session resumed in another process, which then exited, while the
    # first still runs the sub-agent (ADR 0107).
    root, finished, _sibling = sub_agent_worktrees(tmp_path)
    list_agents(root, "a1")
    second = replace(PARENT, pid=PARENT.pid + 1)
    publish_hook_event(
        {
            "session_id": PARENT_SESSION,
            "cwd": str(root),
            "hook_event_name": "SessionStart",
        },
        directory=session_directory(root),
        process=second,
        harness="claude-code",
        lookup=table_lookup({PARENT.pid: PARENT, second.pid: second}),
    )

    blocker = blocker_of(root, finished)

    assert "(its process gone, bound to no Issue) has 1 sub-agent" in blocker.detail
    # That process may also run one that waits and is not listed (ADR 0188).
    assert (
        "wait for it to finish. A Claude Code sub-agent waiting on background work of "
        "its own is not listed until it resumes. "
        "The session's own process is gone, but another process may still run what it "
        "lists: Dashpot lists a sub-agent there until Claude Code reports that it "
        "stopped, which one that was stopped or interrupted may never do, or until "
        "that process exits." in blocker.detail
    )
    assert "end that session" not in blocker.detail
    brief = explain_sub_agents(blocker, finished, brief=True)
    assert brief is not None
    assert brief.way_out == (
        "Wait for it to finish, or for the other process that may run it to exit."
    )


def test_a_refusal_for_another_reason_does_not_explain_the_acknowledged_sub_agents(
    tmp_path: Path,
) -> None:
    root, finished, _sibling = led_arc(tmp_path)
    exclude = root / ".git" / "info" / "exclude"
    exclude.write_text("build\n")
    (finished / "build").write_text("output\n")
    request = WorktreeCleanupRequest(root, finished)
    preview = inspect_cleanup(request, lookup=LIVE)

    report = perform_cleanup(
        CleanupConfirmation(
            request,
            preview.fingerprint,
            (preview.targets[0].identity,),
            despite_subagents=override_offer(preview),
        ),
        lookup=LIVE,
    )

    (refusal,) = report.refusals
    assert "ignored" in refusal
    assert "wait for them to finish" not in "\n".join(describe_cleanup_report(report))


def test_a_refusal_with_another_blocker_keeps_the_pointer(tmp_path: Path) -> None:
    root, finished, _sibling = led_arc(tmp_path)
    (finished / "draft").write_text("unsaved\n")
    request = WorktreeCleanupRequest(root, finished)
    preview = inspect_cleanup(request, lookup=LIVE)

    report = perform_cleanup(
        CleanupConfirmation(
            request, preview.fingerprint, (preview.targets[0].identity,)
        ),
        lookup=LIVE,
    )

    lines = describe_cleanup_report(report)
    assert f"{' ' * 18}{POINTER}" in lines
    assert "--despite-subagents" not in "\n".join(lines)


def test_another_blocker_leaves_the_pointer_and_offers_nothing(tmp_path: Path) -> None:
    root, finished, _sibling = led_arc(tmp_path)
    (finished / "draft").write_text("unsaved\n")

    preview = inspect_cleanup(WorktreeCleanupRequest(root, finished), lookup=LIVE)

    text = "\n".join(describe_cleanup_preview(preview))
    assert not override_offer(preview)
    assert f"          {POINTER}" in text
    assert "--despite-subagents" not in text


def test_an_assignment_changes_only_the_explanation(tmp_path: Path) -> None:
    """What blocks and what a confirmation compares rest on the listed sub-agents."""
    root, finished, sibling = sub_agent_worktrees(tmp_path)
    list_agents(root, "a1")
    request = WorktreeCleanupRequest(root, finished)
    before = inspect_cleanup(request, lookup=LIVE)
    bind_lead(root, assignment("a1", 472, sibling))

    after = inspect_cleanup(request, lookup=LIVE)

    (one,), (other,) = before.targets[0].blockers, after.targets[0].blockers
    assert one.listing != other.listing
    assert after.fingerprint == before.fingerprint
    assert override_offer(after) == override_offer(before)


# --- The dashboard's Cleanup dialog -------------------------------------------


@pytest.mark.asyncio
async def test_the_dialog_points_an_ended_sessions_sub_agents_to_the_command(
    tmp_path: Path,
) -> None:
    root, finished, _sibling = sub_agent_worktrees(tmp_path)
    list_agents(root, "a1")
    end_session(root)
    snapshot = observed(
        local("main"), local("feat"), anchor=str(root), worktree=str(finished)
    )
    app = dashboard_app(
        SequenceCollector(snapshot), refresh_seconds=0, cleaner=InspectingCleaner(LIVE)
    )

    async with app.run_test(size=(100, 60)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(
            app, pilot, "worktrees-pane", row_key("worktree", PROJECT, str(finished))
        )
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)

        shown = [
            str(one.render())
            for one in screen.query_one(SubagentBlockerView).query(Static)
        ]
        assert shown == [
            f"Claude Code session {PARENT_SESSION} at {root.name} ended with "
            "1 sub-agent listed as working:",
            "•",
            "1 sub-agent assigned to no Issue: an assignment ends with its Lead's "
            "Agent Run",
            "One may be working here: Dashpot cannot tell where a sub-agent works. "
            "Wait for it to finish, or run the command under Details once none is "
            "still working.",
        ]
        assert "dashpot work forget-subagents" in details(app)
        await pilot.press("escape")


@pytest.mark.asyncio
@pytest.mark.parametrize("width", [100, 48])
async def test_the_dialog_names_the_lead_and_its_workers_at_any_width(
    tmp_path: Path, width: int
) -> None:
    root, finished, sibling = led_arc(tmp_path)
    snapshot = observed(
        local("main"), local("feat"), anchor=str(root), worktree=str(finished)
    )
    app = dashboard_app(
        SequenceCollector(snapshot), refresh_seconds=0, cleaner=InspectingCleaner(LIVE)
    )

    async with app.run_test(size=(width, 60)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(
            app, pilot, "worktrees-pane", row_key("worktree", PROJECT, str(finished))
        )
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")

        view = screen.query_one(SubagentBlockerView)
        shown = [str(one.render()) for one in view.query(Static)]
        assert shown == [
            f"Claude Code session {PARENT_SESSION} at {root.name} (live, bound to "
            f"{ARC}) has 2 sub-agents listed as working:",
            "•",
            "a Worker assigned to example/project#472, declared Worktree: "
            f"{sibling.name}",
            "•",
            UNTRACED,
            "One may be working here: Dashpot cannot tell where a sub-agent works, "
            "and a declared Worktree is only what its Lead stated. Wait for them to "
            "finish, or end that session if none is still working.",
        ]
        # Each line is laid out whole within the dialog: it wraps, never clips.
        body = screen.query_one("#cleanup-body", VerticalScroll)
        assert body.max_scroll_x == 0
        texts = list(view.query(".cleanup-sub-agent-text"))
        for one in view.query(Static):
            assert one.region.width > 0
            assert one.region.right <= body.region.right
            assert one.region.height == one.virtual_size.height
        # A group's wrapped lines keep clear of its bullet.
        bullets = list(view.query(".cleanup-sub-agent-bullet"))
        for bullet, text in zip(bullets, texts, strict=True):
            assert text.region.x == bullet.region.right
            assert text.region.y == bullet.region.y
        if width < 60:
            assert texts[0].region.height > 1

        # The IDs are in the Details alone, each beside its assigned Issue.
        assert "aworker" not in "".join(shown)
        assert "aworker" not in str(
            screen.query_one("#cleanup-despite-sessions", Static).render()
        )
        assert (
            "areviewer (unknown parentage)\naworker (Worker assigned to example/project#472)"
            in (details(app))
        )
        assert screen.query_one("#cleanup-evidence-0", Collapsible).collapsed
        await pilot.press("escape")

"""Warn of a Worker declared to work in a Worktree and not listed as working (#773).

A Claude Code sub-agent waiting on background work of its own is not listed
(ADR 0188), so no ``sub-agent`` blocker covers the Worktree its Lead sent it
to. The Lead's Worker Assignment names that Worktree, so the surfaces that
offer to remove it say so, and what blocks a Cleanup stays as it was
(ADR 0206). Each test drives a public seam with the Lead's hook records and
Agent Run as the publisher, ``work start`` and ``work assign`` leave them.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from textual.containers import VerticalScroll
from textual.widgets import Button, Static

from app_harness import (
    SequenceCollector,
    await_screen,
    dashboard_app,
    first_load_landed,
    settle_screen,
)
from dashpot.observation.issue_list import row_key
from dashpot.repository.cleanup import (
    CleanupConfirmation,
    CleanupPreview,
    WorktreeCleanupRequest,
    describe_cleanup_preview,
    describe_cleanup_report,
    inspect_cleanup,
    override_offer,
    perform_cleanup,
)
from dashpot.repository.worktrees.removability import (
    check_worktree,
    describe_removability,
)
from dashpot.serialization import cleanup_preview_document, removability_document
from dashpot.sessions.hook_records import session_directory
from dashpot.sessions.session_matching import session_storage_key
from dashpot.sessions.work_store import WorkStore
from dashpot.sessions.worker_assignments import unassign_worker
from dashpot.ui.cleanup_view import CleanupScreen
from helpers import table_lookup, unobservable, wait_until
from test_cleanup import PARENT_SESSION, publish_subagent, sub_agent_worktrees
from test_dashboard_cleanup import (
    PROJECT,
    InspectingCleaner,
    focus_row,
    local,
    observed,
)
from test_sub_agent_blocker import LIVE, assignment, bind_lead, list_agents

WORKER = "aworker"


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


def warning(root: Path, reference: str = "example/project#472") -> str:
    """What each surface says of the Worker the Lead at ``root`` assigned here."""
    return (
        f"A Worker assigned to {reference} was declared to work in this Worktree, "
        "and is not listed as working. It may have finished, or may be waiting on "
        "background work of its own. Check with its Lead, Claude Code session "
        f"{PARENT_SESSION} at {root}, before removing the Worktree."
    )


def stop_agent(at: Path, agent: str) -> None:
    """Publish the stop a waiting sub-agent reports, as a finished one does."""
    publish_subagent(session_directory(at), at, "SubagentStop", agent, minute=50)


def waiting_worker(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A Lead whose one Worker, sent to the first linked Worktree, reported a stop."""
    root, target, sibling = sub_agent_worktrees(tmp_path)
    bind_lead(root, assignment(WORKER, 472, target))
    list_agents(root, WORKER)
    stop_agent(root, WORKER)
    return root, target, sibling


def preview_of(root: Path, path: Path) -> CleanupPreview:
    return inspect_cleanup(WorktreeCleanupRequest(root, path), lookup=LIVE)


def warned(preview: CleanupPreview) -> list[str]:
    """The warnings a preview's text gives, wherever they stand."""
    return [
        line.strip()
        for line in describe_cleanup_preview(preview)
        if "not listed as working" in line
    ]


# --- Which Worker is warned of ------------------------------------------------


def test_every_text_surface_warns_beside_the_worktree_and_still_offers_it(
    tmp_path: Path,
) -> None:
    root, target, _sibling = waiting_worker(tmp_path)

    preview = preview_of(root, target)
    report = check_worktree(root, target, lookup=LIVE)

    assert preview.targets[0].available
    lines = describe_cleanup_preview(preview)
    at = lines.index(f"      {warning(root)}")
    # Beside the Worktree, after the general note and before its Branch.
    assert "are not checked." in lines[at - 1]
    assert "Local Branch" in lines[at + 1]
    assert report.removable
    checked = describe_removability(report)
    at = checked.index(f"           {warning(root)}")
    assert "are not checked." in checked[at - 1]
    assert checked[at + 1] == "Remove with"


def test_the_json_names_the_worker_and_its_lead(tmp_path: Path) -> None:
    root, target, _sibling = waiting_worker(tmp_path)

    expected = [
        {
            "workerId": WORKER,
            "issueId": "I_472",
            "issueReferenceHint": "example/project#472",
            "harness": "claude-code",
            "sessionId": PARENT_SESSION,
            "leadWorktree": str(root),
        }
    ]

    document = cleanup_preview_document(preview_of(root, target))
    assert document["unlistedWorkers"] == expected
    checked = removability_document(check_worktree(root, target, lookup=LIVE))
    assert checked["unlistedWorkers"] == expected
    assert checked["removable"] is True


def test_only_the_declared_worktree_is_warned_of(tmp_path: Path) -> None:
    root, target, sibling = waiting_worker(tmp_path)

    assert warned(preview_of(root, target)) == [warning(root)]
    other = preview_of(root, sibling)
    assert warned(other) == []
    assert other.unlisted_workers == ()
    assert other.targets[0].available
    assert check_worktree(root, sibling, lookup=LIVE).unlisted_workers == ()


def test_a_listed_worker_is_the_blockers_to_explain(tmp_path: Path) -> None:
    root, target, sibling = sub_agent_worktrees(tmp_path)
    bind_lead(root, assignment(WORKER, 472, target))
    list_agents(root, WORKER)

    preview = preview_of(root, target)

    assert [one.kind for one in preview.targets[0].blockers] == ["sub-agent"]
    assert preview.unlisted_workers == ()
    assert check_worktree(root, target, lookup=LIVE).unlisted_workers == ()
    # The declaration clears no other Worktree: the sibling is blocked too.
    assert [one.kind for one in preview_of(root, sibling).targets[0].blockers] == [
        "sub-agent"
    ]


def test_a_resumed_worker_is_no_longer_warned_of(tmp_path: Path) -> None:
    root, target, _sibling = waiting_worker(tmp_path)
    publish_subagent(session_directory(root), root, "SubagentStart", WORKER, minute=55)

    preview = preview_of(root, target)

    assert preview.unlisted_workers == ()
    assert not preview.targets[0].available


def test_an_orphaned_leads_worker_is_not_warned_of(tmp_path: Path) -> None:
    root, target, _sibling = waiting_worker(tmp_path)
    # The Lead's Host Process is gone, and its run is left behind.
    gone = table_lookup({})

    preview = inspect_cleanup(WorktreeCleanupRequest(root, target), lookup=gone)

    assert preview.unlisted_workers == ()
    assert warned(preview) == []
    assert check_worktree(root, target, lookup=gone).unlisted_workers == ()


def test_a_lead_of_unknown_liveness_still_warns(tmp_path: Path) -> None:
    root, target, _sibling = waiting_worker(tmp_path)

    preview = inspect_cleanup(
        WorktreeCleanupRequest(root, target), lookup=unobservable("ps is unavailable")
    )

    assert warned(preview) == [warning(root)]


@pytest.mark.parametrize("harness", ["codex", "opencode"])
def test_another_harnesss_worker_is_not_warned_of(tmp_path: Path, harness: str) -> None:
    # Only Claude Code was measured to stop listing a sub-agent that waits.
    root, target, _sibling = waiting_worker(tmp_path)
    store = WorkStore(root)
    ((run,), _diagnostics) = store.active()
    assert store.stop_current(run)
    session_key = session_storage_key(harness, PARENT_SESSION)
    store.start(replace(run, harness=harness, session_key=session_key))

    assert preview_of(root, target).unlisted_workers == ()


def test_an_unassigned_worker_is_no_longer_warned_of(tmp_path: Path) -> None:
    root, target, _sibling = waiting_worker(tmp_path)
    lead = {"CLAUDE_CODE_SESSION_ID": PARENT_SESSION}
    unassign_worker(root, WORKER, lookup=LIVE, environ=lead)

    assert preview_of(root, target).unlisted_workers == ()


def test_a_relaunched_worker_on_one_issue_is_warned_of_once(tmp_path: Path) -> None:
    root, target, _sibling = sub_agent_worktrees(tmp_path)
    bind_lead(
        root,
        assignment("afirst", 472, target),
        assignment("asecond", 472, target),
        assignment("athird", 9, target),
    )

    preview = preview_of(root, target)

    assert [one.worker_id for one in preview.unlisted_workers] == [
        "afirst",
        "asecond",
        "athird",
    ]
    assert warned(preview) == [warning(root), warning(root, "example/project#9")]


# --- It warns and never blocks ------------------------------------------------


def test_an_assignment_made_after_the_preview_does_not_make_it_stale(
    tmp_path: Path,
) -> None:
    root, target, _sibling = sub_agent_worktrees(tmp_path)
    request = WorktreeCleanupRequest(root, target)
    before = preview_of(root, target)
    assert before.unlisted_workers == ()
    bind_lead(root, assignment(WORKER, 472, target))
    after = preview_of(root, target)
    assert after.unlisted_workers
    assert after.targets == before.targets
    assert after.fingerprint == before.fingerprint

    report = perform_cleanup(
        CleanupConfirmation(request, before.fingerprint, (before.targets[0].identity,)),
        lookup=LIVE,
    )

    assert report.succeeded
    assert not target.exists()


def test_the_sub_agent_override_is_offered_and_lifts_as_before(tmp_path: Path) -> None:
    root, target, _sibling = sub_agent_worktrees(tmp_path)
    list_agents(root, "areviewer")
    without = preview_of(root, target)
    bind_lead(root, assignment(WORKER, 472, target))

    preview = preview_of(root, target)

    # Another sub-agent holds the Worktree; the unlisted Worker adds nothing
    # to the set a person vouches for, and is still warned of.
    assert override_offer(preview) == override_offer(without)
    assert preview.fingerprint == without.fingerprint
    assert warned(preview) == [warning(root)]
    report = perform_cleanup(
        CleanupConfirmation(
            WorktreeCleanupRequest(root, target),
            preview.fingerprint,
            (preview.targets[0].identity,),
            despite_subagents=override_offer(preview),
        ),
        lookup=LIVE,
    )
    assert report.succeeded


def test_a_worktree_another_blocker_holds_is_not_warned_of(tmp_path: Path) -> None:
    root, target, _sibling = waiting_worker(tmp_path)
    (target / "draft").write_text("unsaved\n")

    preview = preview_of(root, target)
    report = check_worktree(root, target, lookup=LIVE)

    # It is not offered, so nothing is said; the JSON holds the fact.
    assert [one.kind for one in preview.targets[0].blockers] == ["dirty"]
    assert warned(preview) == []
    assert not [one for one in describe_removability(report) if "Lead" in one]
    assert preview.unlisted_workers == report.unlisted_workers
    assert len(preview.unlisted_workers) == 1

    refused = perform_cleanup(
        CleanupConfirmation(
            WorktreeCleanupRequest(root, target),
            preview.fingerprint,
            (preview.targets[0].identity,),
        ),
        lookup=LIVE,
    )

    assert refused.refusals
    assert refused.preview.unlisted_workers == preview.unlisted_workers
    assert not [
        one for one in describe_cleanup_report(refused) if "not listed as" in one
    ]


def test_a_dry_run_and_a_refusal_warn_before_the_command_that_removes(
    tmp_path: Path,
) -> None:
    root, target, _sibling = waiting_worker(tmp_path)
    request = WorktreeCleanupRequest(root, target)
    preview = preview_of(root, target)
    confirmation = CleanupConfirmation(
        request, preview.fingerprint, (preview.targets[0].identity,)
    )

    planned = perform_cleanup(confirmation, lookup=LIVE, dry_run=True)

    assert describe_cleanup_report(planned)[-1] == f"     {warning(root)}"

    # Refused only for want of --delete-ignored, which the next try may add.
    (root / ".git" / "info" / "exclude").write_text("build\n")
    (target / "build").write_text("output\n")
    fresh = preview_of(root, target)
    refused = perform_cleanup(
        replace(confirmation, fingerprint=fresh.fingerprint), lookup=LIVE
    )

    (refusal,) = refused.refusals
    assert "ignored" in refusal
    assert describe_cleanup_report(refused)[-1] == f"{' ' * 16}{warning(root)}"
    assert target.exists()


# --- The dashboard's Cleanup dialog -------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("width", [100, 48])
async def test_the_dialog_warns_beside_the_worktree_in_plain_text(
    tmp_path: Path, width: int
) -> None:
    # A path or an Issue reference may hold what Textual reads as markup.
    base = tmp_path / "[red]lead"
    base.mkdir()
    root, target, _sibling = sub_agent_worktrees(base)
    reference = "example/[bold]project#472"
    bind_lead(root, replace(assignment(WORKER, 472, target), issue_reference=reference))
    snapshot = observed(
        local("main"), local("feat"), anchor=str(root), worktree=str(target)
    )
    app = dashboard_app(
        SequenceCollector(snapshot), refresh_seconds=0, cleaner=InspectingCleaner(LIVE)
    )

    async with app.run_test(size=(width, 60)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(
            app, pilot, "worktrees-pane", row_key("worktree", PROJECT, str(target))
        )
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")

        (shown,) = screen.query(".cleanup-warning").results(Static)
        assert str(shown.render()) == warning(root, reference)
        # Beneath the Worktree and above its Branch, whole at any width.
        assert shown.region.y > screen.query_one(".cleanup-primary").region.y
        assert shown.region.y < screen.query_one("#cleanup-also").region.y
        assert shown.region.height == shown.virtual_size.height > 1
        body = screen.query_one("#cleanup-body", VerticalScroll)
        assert body.max_scroll_x == 0
        assert shown.region.right <= body.region.right
        # A warning, so the Worktree is still offered.
        assert not screen.query(".cleanup-blocker")
        assert not screen.query_one("#cleanup-confirm", Button).disabled
        await pilot.press("escape")


@pytest.mark.asyncio
async def test_the_dialog_does_not_warn_of_a_worktree_another_blocker_holds(
    tmp_path: Path,
) -> None:
    root, target, _sibling = waiting_worker(tmp_path)
    (target / "draft").write_text("unsaved\n")
    snapshot = observed(
        local("main"), local("feat"), anchor=str(root), worktree=str(target)
    )
    app = dashboard_app(
        SequenceCollector(snapshot), refresh_seconds=0, cleaner=InspectingCleaner(LIVE)
    )

    async with app.run_test(size=(100, 60)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(
            app, pilot, "worktrees-pane", row_key("worktree", PROJECT, str(target))
        )
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")

        assert screen.query(".cleanup-blocker")
        assert not screen.query(".cleanup-warning")
        await pilot.press("escape")

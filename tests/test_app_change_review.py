"""Asking for a review of a Worktree's changes with ``d`` on the dashboard."""

from __future__ import annotations

from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
from textual.widgets._toast import Toast

from app_harness import (
    PROJECT_ID,
    RELEASE_TIMEOUT,
    SequenceCollector,
    dashboard_app,
    first_load_landed,
    footer_showing,
    settle_screen,
    snapshot_of,
    toasts,
    with_first_project_snapshot,
    with_first_target,
    workspace_snapshot,
)
from dashpot.core.model import WorkspaceSnapshot
from dashpot.repository.change_review import ChangeReviewError
from dashpot.ui.review_table import ReviewTable
from dashpot.ui.session_table import SessionTable
from dashpot.ui.worktree_table import WorktreeTable
from factories import agent_run
from helpers import reread, wait_until

WORKTREE = "/work/fix[bold]x"


def observed(session_project: str = PROJECT_ID) -> WorkspaceSnapshot:
    """One Worktree, and one Agent Session there as ``session_project`` sees it."""
    run = agent_run("work:one", session_project, harness="codex", target_path=WORKTREE)
    return with_first_target(workspace_snapshot(runs=[run]), path=WORKTREE)


@pytest.mark.asyncio
@pytest.mark.parametrize("pane", [SessionTable, WorktreeTable])
async def test_d_reviews_the_rows_worktree_and_a_click_never_does(
    pane: type[ReviewTable[object]],
) -> None:
    reviewer = Mock(return_value="feat[bold] since main")
    app = dashboard_app(SequenceCollector(observed()), reviewer=reviewer)
    async with app.run_test(size=(150, 55), notifications=True) as pilot:
        await wait_until(lambda: first_load_landed(app))
        table = app.query_one(pane)
        table.focus()
        shown = await footer_showing(app, {"d"})
        assert shown["d"] == "Review changes"
        await pilot.click(table, offset=(3, 1))
        await pilot.click(table, offset=(3, 1))
        await pilot.pause()
        reviewer.assert_not_called()
        await pilot.press("d")
        await wait_until(lambda: bool(app.screen.query(Toast)))
        reviewer.assert_called_once_with(Path(WORKTREE))
        # What is compared names a Branch, shown as written.
        toast = str(app.screen.query_one(Toast).render())
        assert toast == "Review opened: feat[bold] since main"
        assert not table.reviewing


@pytest.mark.asyncio
async def test_one_review_opens_at_a_time_whichever_pane_asks() -> None:
    release = Event()
    asked: list[Path] = []

    def reviewer(path: Path) -> str:
        asked.append(path)
        release.wait(timeout=RELEASE_TIMEOUT)
        return "feat since main"

    app = dashboard_app(SequenceCollector(observed()), reviewer=reviewer)
    try:
        async with app.run_test(size=(150, 55)) as pilot:
            await wait_until(lambda: first_load_landed(app))
            sessions, worktrees = (
                app.query_one(SessionTable),
                app.query_one(WorktreeTable),
            )
            sessions.focus()
            await pilot.press("d")
            await wait_until(lambda: len(asked) == 1)
            worktrees.focus()
            await pilot.press("d")
            assert not app.screen.active_bindings["d"].enabled
            # A request already on its way when the first began is refused too.
            app.request_review(Path("/work/other"))
            release.set()
            await wait_until(lambda: not (sessions.reviewing or worktrees.reviewing))
            assert asked == [Path(WORKTREE)]
            assert reread(lambda: app.screen.active_bindings["d"].enabled)
    finally:
        release.set()


@pytest.mark.asyncio
async def test_a_session_outside_the_project_opens_nothing() -> None:
    reviewer = Mock()
    app = dashboard_app(
        SequenceCollector(observed("project:elsewhere")), reviewer=reviewer
    )
    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        app.query_one(SessionTable).focus()
        await pilot.press("d")
        await wait_until(lambda: bool(toasts(app)))
        assert "outside the Project" in toasts(app)[-1]
        reviewer.assert_not_called()


@pytest.mark.asyncio
async def test_a_refused_review_says_why_as_written_and_d_is_offered_again() -> None:
    # As markup, the bracketed path would end the dashboard.
    reason = "No Worktree is checked out at [/work/app]"
    app = dashboard_app(
        SequenceCollector(observed()),
        reviewer=Mock(side_effect=ChangeReviewError(reason)),
    )
    async with app.run_test(size=(150, 55), notifications=True) as pilot:
        await wait_until(lambda: first_load_landed(app))
        app.query_one(WorktreeTable).focus()
        await pilot.press("d")
        await wait_until(lambda: bool(app.screen.query(Toast)))
        toast = str(app.screen.query_one(Toast).render())
        assert toast == f"Review changes\n{reason}"
        assert app.screen.active_bindings["d"].enabled


@pytest.mark.asyncio
async def test_a_dashboard_without_a_reviewer_says_its_worktree_is_gone() -> None:
    app = dashboard_app(SequenceCollector(observed()))
    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        app.query_one(WorktreeTable).focus()
        await pilot.press("d")
        await wait_until(lambda: bool(toasts(app)))
        assert toasts(app)[-1] == f"Worktree directory is unavailable: {WORKTREE}"


@pytest.mark.asyncio
async def test_an_empty_pane_offers_no_review() -> None:
    reviewer = Mock()
    app = dashboard_app(SequenceCollector(workspace_snapshot()), reviewer=reviewer)
    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        app.query_one(SessionTable).focus()
        await pilot.press("d")
        await pilot.pause()
        assert not app.screen.active_bindings["d"].enabled
        reviewer.assert_not_called()


@pytest.mark.asyncio
async def test_the_worktree_is_the_one_the_row_named_at_the_key_press() -> None:
    reviewer = Mock(return_value="feat since main")
    snapshot = with_first_target(workspace_snapshot(), path=WORKTREE)
    (first,) = snapshot_of(snapshot.projects[0]).observation_targets
    second = first.model_copy(update={"id": "target:other", "path": "/work/other"})
    snapshot = with_first_project_snapshot(
        snapshot, observation_targets=(first, second)
    )
    app = dashboard_app(SequenceCollector(snapshot), reviewer=reviewer)
    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        table = app.query_one(WorktreeTable)
        table.focus()
        await settle_screen(app, pilot, "the dashboard")
        assert table.row_count == 2 and table.cursor_row == 0
        # The selection moves before the request is handled.
        table.action_review_changes()
        table.move_cursor(row=1)
        await wait_until(lambda: reviewer.called)
        reviewer.assert_called_once_with(Path(WORKTREE))

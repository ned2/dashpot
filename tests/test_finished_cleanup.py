"""The ``X`` key: mark, list, confirm once, remove, and report (#818).

The pane marks and counts from what is observed; the list, the removals and
their report are the dialogs'. A fake adapter answers for all but the test
that drives the shipped adapter over a throwaway Repository.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path
from threading import Event
from typing import Any, Literal
from unittest import mock

import pytest
from rich.text import Text
from textual.pilot import Pilot
from textual.widgets import Button, Collapsible, Static

import factories
from app_harness import (
    RELEASE_TIMEOUT,
    SequenceCollector,
    await_screen,
    dashboard_app,
    first_load_landed,
    footer_showing,
    legend_keys_text,
    pane_title,
    settle_screen,
    toasts,
    with_first_project,
    with_first_project_snapshot,
    workspace_snapshot,
)
from dashpot.core.commands import RunningCommands
from dashpot.core.model import (
    AssignedWorker,
    Branch,
    SourceStatus,
    WorkspaceSnapshot,
)
from dashpot.github.github import LatestRateLimit
from dashpot.issues.merged_pull_requests import MergedPullRequest
from dashpot.observation.issue_list import row_key
from dashpot.observation.observation_store import WorkspaceObservationStore
from dashpot.observation.paged_store import PagedObservationStore
from dashpot.queries.pages import ProjectTotals, SourceContext
from dashpot.repository.cleanup import (
    SUB_AGENT_SCOPE,
    CleanupPreview,
    FinishedWorktree,
    FinishedWorktreeList,
    SubagentWarning,
    UnfinishedWorktree,
    Vacate,
    WorktreeCleanupRequest,
    WorktreeRemoval,
    adapter,
)
from dashpot.repository.cleanup.adapter import GitFinishedCleanupAdapter
from dashpot.repository.cleanup.finished_worktrees import (
    list_finished_worktrees,
    remove_finished_worktrees,
)
from dashpot.repository.cleanup.targets import FinishedVerdict, SubagentListing
from dashpot.ui import launch
from dashpot.ui.app import DashpotApp, current_screen
from dashpot.ui.cleanup_view import CleanupChoice, elsewhere_warning
from dashpot.ui.finished_view import (
    FinishedRemovalScreen,
    FinishedWorktreesScreen,
    FinishedWorktreeView,
    unfetched_hint,
)
from dashpot.ui.legend import LegendScreen
from dashpot.ui.messages import FinishedRemovalEnded, FinishedWorktreesFound
from dashpot.ui.worktree_cells import worktree_cells
from factories import session, workspace
from helpers import scan_of, wait_until
from test_dashboard_cleanup import (
    ANCHOR,
    ATTACHED,
    ELSEWHERE,
    PROJECT,
    REMOTE,
    TIP,
    TREE,
    FakeCleaner,
    focus_row,
    local,
    observed,
    remote,
)
from test_finished_worktree_list import Finished
from test_sub_agent_blocker import LIVE

SNAPSHOT = observed(local("main"), remote("main"), local("feat"))
MAIN_KEY = row_key("worktree", PROJECT, ANCHOR)


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


def finished_worktree(
    name: str,
    *,
    ignored: tuple[str, ...] = (),
    warnings: tuple[SubagentWarning, ...] = (),
) -> FinishedWorktree:
    path = f"/repo.worktrees/{name}"
    tree = TREE.model_copy(update={"identity": f"worktree:{path}", "path": path})
    branch = ATTACHED.model_copy(update={"requires": tree.identity})
    preview = CleanupPreview(
        kind="worktree",
        subject=path,
        anchor=ANCHOR,
        targets=(tree, branch, REMOTE),
        ignored=ignored,
        fingerprint=name,
        sub_agent_warnings=warnings,
        finished=FinishedVerdict(
            unmet=(),
            pull_request=MergedPullRequest(
                number=12,
                url="https://github.com/example/project/pull/12",
                head_commit=TIP,
                base_branch="main",
                landing_commit=None,
            ),
        ),
    )
    return FinishedWorktree(
        WorktreeCleanupRequest(Path(ANCHOR), Path(path)),
        preview,
        (tree.identity, branch.identity),
    )


class FakeFinishedCleaner:
    """Answer one scripted list, and remove each Worktree once ``release`` allows it."""

    def __init__(self, found: FinishedWorktreeList | Exception) -> None:
        self.found = found
        self.listed: list[tuple[Path, ...]] = []
        self.protected: list[tuple[Path, ...]] = []
        self.confirmed: list[tuple[FinishedWorktree, ...]] = []
        self.vacated: Vacate | None = None
        self.failure: Exception | None = None
        # Set, every removal goes ahead; a test clears it to hold one open.
        self.release = Event()
        self.release.set()
        self.begun = Event()

    def list(
        self, anchors: Sequence[Path], *, protected: Sequence[Path]
    ) -> FinishedWorktreeList:
        self.listed.append(tuple(anchors))
        self.protected.append(tuple(protected))
        if isinstance(self.found, Exception):
            raise self.found
        return self.found

    def remove(
        self,
        confirmed: Sequence[FinishedWorktree],
        *,
        protected: Sequence[Path],
        stopping: Callable[[], bool],
        progress: Callable[[WorktreeRemoval], None],
        vacated: Vacate,
    ) -> tuple[WorktreeRemoval, ...]:
        self.confirmed.append(tuple(confirmed))
        self.vacated = vacated
        self.protected.append(tuple(protected))
        removals: list[WorktreeRemoval] = []
        for one in confirmed:
            if stopping():
                removal = WorktreeRemoval(one.path, "not-attempted", "stopped")
            else:
                self.begun.set()
                self.release.wait(timeout=RELEASE_TIMEOUT)
                if self.failure is not None:
                    raise self.failure
                removal = WorktreeRemoval(one.path, "removed")
            removals.append(removal)
            progress(removal)
        return tuple(removals)


def found(*names: str, **options: Any) -> FinishedWorktreeList:
    return FinishedWorktreeList(
        tuple(finished_worktree(name) for name in names), **options
    )


async def open_list(
    app: DashpotApp, pilot: Pilot[None], key: str = MAIN_KEY
) -> FinishedWorktreesScreen:
    """Press ``X`` on the row ``key`` and wait for the list to settle."""
    await wait_until(lambda: first_load_landed(app))
    await focus_row(app, pilot, "worktrees-pane", key)
    await pilot.press("X")
    screen = await await_screen(app, FinishedWorktreesScreen)
    await settle_screen(app, pilot, "the finished Worktrees")
    return screen


async def confirm(app: DashpotApp, pilot: Pilot[None]) -> FinishedRemovalScreen:
    """Confirm the open list and wait for the removals' own screen."""
    app.screen.query_one("#finished-confirm", Button).press()
    return await await_screen(app, FinishedRemovalScreen)


def text_of(app: DashpotApp, selector: str = "Static") -> str:
    return "\n".join(
        str(one.render()) for one in app.screen.query(selector).results(Static)
    )


# --- The dialog ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_one_confirmation_removes_exactly_what_is_left_selected() -> None:
    cleaner = FakeFinishedCleaner(found("one", "two", "zed"))
    collector = SequenceCollector(SNAPSHOT, SNAPSHOT)
    app = dashboard_app(collector, refresh_seconds=0, finished_cleaner=cleaner)

    async with app.run_test(size=(120, 50)) as pilot:
        screen = await open_list(app, pilot)

        assert cleaner.listed == [(Path(ANCHOR),)]
        assert cleaner.protected == [(Path.cwd().resolve(), Path(ANCHOR))]
        assert app.cleanups.cleaning == {PROJECT: "finished Worktrees"}
        assert [one.value for one in screen.query(CleanupChoice)] == [True] * 3
        assert text_of(app, "#finished-count") == "3 of 3 Worktrees selected"
        # A stray Enter after the key changes a choice and confirms nothing.
        assert isinstance(app.focused, CleanupChoice)
        shown = text_of(app)
        assert "Deletes local Branch feat." in shown
        assert "Keeps Branch feat at origin: 2 commits not reachable" in shown

        await pilot.press("down", "space")
        await wait_until(
            lambda: text_of(app, "#finished-count") == "2 of 3 Worktrees selected"
        )
        removing = await confirm(app, pilot)
        await wait_until(lambda: removing.finished)

        ((first, last),) = cleaner.confirmed
        assert cleaner.vacated == app.vacated
        assert (first.path, last.path) == (
            "/repo.worktrees/one",
            "/repo.worktrees/zed",
        )
        # The checkouts a Cleanup never removes are protected again.
        assert cleaner.protected[1] == cleaner.protected[0]
        assert text_of(app, "#finished-progress") == "Removed 2 of 2 Worktrees."
        report = text_of(app, "#finished-report")
        assert "removed  /repo.worktrees/one" in report
        assert "two" not in report
        assert app.cleanups.cleaning == {}
        # What it changed is observed the passive way.
        await wait_until(lambda: collector.calls == 2)

        await pilot.press("enter")
        await wait_until(lambda: current_screen(app) is app.dashboard)


@pytest.mark.asyncio
async def test_a_selected_branch_at_a_remote_names_its_push_destination() -> None:
    worktree = finished_worktree("one")
    tree, branch, _blocked = worktree.preview.targets
    shown = worktree.preview.model_copy(update={"targets": (tree, branch, ELSEWHERE)})
    listed = FinishedWorktreeList(
        (
            replace(worktree, preview=shown),
            replace(
                worktree,
                preview=shown,
                selected=(*worktree.selected, ELSEWHERE.identity),
            ),
        )
    )
    app = dashboard_app(
        SequenceCollector(SNAPSHOT),
        refresh_seconds=0,
        finished_cleaner=FakeFinishedCleaner(listed),
    )

    async with app.run_test(size=(80, 50)) as pilot:
        screen = await open_list(app, pilot)
        kept, gone = screen.query(FinishedWorktreeView)

        # A Branch that is kept goes nowhere.
        assert not kept.query(".cleanup-warning")
        (warning,) = gone.query(".cleanup-warning").results(Static)
        assert str(warning.render()) == elsewhere_warning(ELSEWHERE)
        lines = [str(one.render()) for one in gone.query(".cleanup-summary")]
        destination = f"Push destination: {ELSEWHERE.push_destination}"
        assert lines[0].endswith(f"\n{destination}")
        assert destination not in str(
            kept.query(".cleanup-summary").first(Static).render()
        )


@pytest.mark.asyncio
async def test_cancelling_removes_nothing_and_lets_the_project_go() -> None:
    cleaner = FakeFinishedCleaner(found("one"))
    app = dashboard_app(
        SequenceCollector(SNAPSHOT), refresh_seconds=0, finished_cleaner=cleaner
    )

    async with app.run_test(size=(120, 50)) as pilot:
        await open_list(app, pilot)
        await pilot.press("escape")
        await wait_until(lambda: current_screen(app) is app.dashboard)

        assert cleaner.confirmed == []
        assert app.cleanups.cleaning == {}


@pytest.mark.asyncio
async def test_all_or_none_and_nothing_selected_cannot_be_confirmed() -> None:
    cleaner = FakeFinishedCleaner(found("one", "two"))
    app = dashboard_app(
        SequenceCollector(SNAPSHOT), refresh_seconds=0, finished_cleaner=cleaner
    )

    async with app.run_test(size=(120, 50)) as pilot:
        screen = await open_list(app, pilot)
        button = screen.query_one("#finished-confirm", Button)

        await pilot.press("a")
        await wait_until(lambda: button.disabled)
        assert screen.selected() == ()
        assert text_of(app, "#finished-count") == "0 of 2 Worktrees selected"
        await pilot.press("space")
        await wait_until(lambda: len(screen.selected()) == 1)
        # With only some selected, all of them comes first.
        await pilot.press("a")
        await wait_until(lambda: len(screen.selected()) == 2)
        assert not button.disabled


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(120, 50), (80, 24), (60, 16)])
async def test_thirty_worktrees_scroll_beneath_a_count_and_button_in_view(
    size: tuple[int, int],
) -> None:
    names = [f"issue-{number}" for number in range(30)]
    cleaner = FakeFinishedCleaner(
        found(*names, notes=("One note.",), unfetched=2, left_out=())
    )
    app = dashboard_app(
        SequenceCollector(SNAPSHOT), refresh_seconds=0, finished_cleaner=cleaner
    )

    async with app.run_test(size=size) as pilot:
        screen = await open_list(app, pilot)
        body = screen.query_one("#finished-body")

        def in_view() -> None:
            for selector in ("#finished-count", "#finished-confirm"):
                region = screen.query_one(selector).region
                assert region.height >= 1
                assert screen.region.contains_region(region), selector
                assert not region.overlaps(body.region), selector

        assert body.max_scroll_y > 0
        assert body.region.height >= 3
        in_view()
        # Up from the first choice is the last: focus scrolls it into view.
        await pilot.press("up")
        await settle_screen(app, pilot, "the last choice")
        last = screen.query_one("#finished-choice-29", CleanupChoice)
        assert app.focused is last
        assert body.region.contains_region(last.region)
        in_view()
        assert text_of(app, "#finished-count") == "30 of 30 Worktrees selected"


@pytest.mark.asyncio
async def test_ignored_content_is_shown_for_each_worktree_and_in_full() -> None:
    many = (".venv/", "a [b]/", "c", "d", "e")
    listed = FinishedWorktreeList(
        (finished_worktree("one", ignored=many), finished_worktree("two"))
    )
    app = dashboard_app(
        SequenceCollector(SNAPSHOT),
        refresh_seconds=0,
        finished_cleaner=FakeFinishedCleaner(listed),
    )

    async with app.run_test(size=(120, 50)) as pilot:
        screen = await open_list(app, pilot)

        assert (
            "Deletes 5 ignored paths and their contents: .venv/, a [b]/, c, …"
            in text_of(app)
        )
        assert text_of(app, "#finished-count") == (
            "2 of 2 Worktrees selected, 1 with ignored content"
        )
        details = screen.query(Collapsible).first()
        details.collapsed = False
        await settle_screen(app, pilot, "the details")
        shown = "\n".join(
            str(one.render()) for one in details.query(Static).results(Static)
        )
        assert "\n".join(many) in shown
        assert "Pull Request #12 merged its Branch" in shown


@pytest.mark.asyncio
async def test_listed_sub_agents_are_said_once_for_the_whole_list() -> None:
    warning = SubagentWarning(
        session_id="s-1",
        harness="claude-code",
        agents=("aone",),
        detail="1 sub-agent is listed as working",
        listing=SubagentListing(
            worktree=ANCHOR,
            liveness="live",
            issue_id=None,
            issue_reference_hint=None,
        ),
    )
    # Another Repository of the Project lists a sub-agent of its own.
    elsewhere = warning.model_copy(update={"session_id": "s-2", "agents": ("other",)})
    listed = FinishedWorktreeList(
        (
            finished_worktree("one", warnings=(warning,)),
            finished_worktree("two", warnings=(warning,)),
            finished_worktree("clone", warnings=(elsewhere,)),
        )
    )
    app = dashboard_app(
        SequenceCollector(SNAPSHOT),
        refresh_seconds=0,
        finished_cleaner=FakeFinishedCleaner(listed),
    )

    async with app.run_test(size=(120, 50)) as pilot:
        screen = await open_list(app, pilot)

        assert len(screen.query("SubagentBlockerView")) == 2
        assert text_of(app).count(SUB_AGENT_SCOPE) == 1


@pytest.mark.asyncio
async def test_an_empty_list_says_why_and_offers_nothing_to_confirm() -> None:
    cleaner = FakeFinishedCleaner(
        FinishedWorktreeList(
            left_out=(
                UnfinishedWorktree("/repo.worktrees/[wip]", ("dirty: a draft",)),
                UnfinishedWorktree("/repo.worktrees/two", ()),
            ),
            notes=("GitHub was [not] asked.",),
            unfetched=1,
        )
    )
    app = dashboard_app(
        SequenceCollector(SNAPSHOT), refresh_seconds=0, finished_cleaner=cleaner
    )

    async with app.run_test(size=(120, 50)) as pilot:
        screen = await open_list(app, pilot)

        shown = text_of(app)
        assert "No finished Worktree to remove." in shown
        assert "GitHub was [not] asked." in shown
        assert "/repo.worktrees/[wip]\n  dirty: a draft" in shown
        assert unfetched_hint(1) in shown
        left_out = screen.query_one("#finished-left-out", Collapsible)
        assert left_out.collapsed is False
        assert str(left_out.title) == "2 other Worktrees not listed"
        assert not screen.query("#finished-confirm")
        assert app.focused is screen.query_one("#finished-cancel", Button)
        await pilot.press("a", "enter")
        await wait_until(lambda: current_screen(app) is app.dashboard)
        assert app.cleanups.cleaning == {}


def test_the_hint_agrees_in_number() -> None:
    assert unfetched_hint(1).startswith("1 more Worktree has a merged Pull Request ")
    assert unfetched_hint(2).startswith("2 more Worktrees have merged Pull Requests ")
    assert unfetched_hint(2).endswith("close this, press f, and open it again.")


# --- While the removals run ---------------------------------------------------


@pytest.mark.asyncio
async def test_leaving_while_removals_run_stops_after_the_one_in_progress() -> None:
    cleaner = FakeFinishedCleaner(found("one", "two", "zed"))
    cleaner.release.clear()
    app = dashboard_app(
        SequenceCollector(SNAPSHOT, SNAPSHOT),
        refresh_seconds=0,
        finished_cleaner=cleaner,
    )

    async with app.run_test(size=(120, 50)) as pilot:
        await open_list(app, pilot)
        screen = await confirm(app, pilot)
        await wait_until(cleaner.begun.is_set)
        await wait_until(
            lambda: text_of(app, "#finished-progress") == "Removing 1 of 3: one…"
        )

        await pilot.press("escape")
        await wait_until(lambda: screen.stopping)
        # It stays open: what happened to each must still be shown.
        assert current_screen(app) is screen
        assert text_of(app, "#finished-progress") == (
            "Removing 1 of 3: one; stopping after it"
        )
        assert app.cleanups.cleaning == {PROJECT: "finished Worktrees"}
        await pilot.press("escape")
        assert current_screen(app) is screen
        cleaner.release.set()
        await wait_until(lambda: screen.finished)

        assert text_of(app, "#finished-progress") == (
            "Removed 1 of 3 Worktrees, 2 not attempted."
        )
        assert "left     /repo.worktrees/zed" in text_of(app, "#finished-report")
        assert str(screen.query_one("#finished-leave", Button).label) == "Close"
        await pilot.press("escape")
        await wait_until(lambda: current_screen(app) is app.dashboard)


@pytest.mark.asyncio
async def test_an_adapter_that_fails_is_reported_with_what_was_not_reached() -> None:
    cleaner = FakeFinishedCleaner(found("one", "two"))
    cleaner.failure = RuntimeError("no [space] left")
    app = dashboard_app(
        SequenceCollector(SNAPSHOT, SNAPSHOT),
        refresh_seconds=0,
        finished_cleaner=cleaner,
    )

    async with app.run_test(size=(120, 50)) as pilot:
        await open_list(app, pilot)
        screen = await confirm(app, pilot)
        await wait_until(lambda: screen.finished)

        assert text_of(app, "#finished-progress") == (
            "no [space] left\nRemoved 0 of 2 Worktrees, 2 not attempted."
        )
        assert app.cleanups.cleaning == {}


@pytest.mark.asyncio
async def test_quitting_finishes_the_one_in_progress_and_reports_afterwards() -> None:
    cleaner = FakeFinishedCleaner(found("one", "two"))
    cleaner.release.clear()
    app = dashboard_app(
        SequenceCollector(SNAPSHOT), refresh_seconds=0, finished_cleaner=cleaner
    )

    async with app.run_test(size=(120, 50)) as pilot:
        await open_list(app, pilot)
        await confirm(app, pilot)
        await wait_until(cleaner.begun.is_set)

    said: list[str] = []

    def say(line: str) -> None:
        # The first line comes before the wait, or a slow one looks hung.
        said.append(line)
        cleaner.release.set()

    app.finished_cleanups.settle(say)

    assert said == [
        "Test Repository: finishing the removal of the Worktree in progress; "
        "any after it is left in place.",
        "Removed 1 of 2 Worktrees, 1 not attempted.",
        "removed  /repo.worktrees/one",
        "left     /repo.worktrees/two",
        "    stopped",
    ]
    app.finished_cleanups.settle(pytest.fail)


@pytest.mark.asyncio
async def test_quitting_leaves_the_next_worktree_before_anything_settles() -> None:
    cleaner = FakeFinishedCleaner(found("one", "two"))
    cleaner.release.clear()
    app = dashboard_app(
        SequenceCollector(SNAPSHOT), refresh_seconds=0, finished_cleaner=cleaner
    )

    async with app.run_test(size=(120, 50)) as pilot:
        await open_list(app, pilot)
        await confirm(app, pilot)
        await wait_until(cleaner.begun.is_set)
    ((run, _screen),) = app.finished_cleanups.runs.values()
    cleaner.release.set()
    run.wait()

    assert [one.outcome for one in run.outcomes] == ["removed", "not-attempted"]
    # The dashboard is gone: a message still on its way changes nothing.
    app.finished_cleanups.show_list(FinishedWorktreesFound(PROJECT, found("one")))
    app.finished_cleanups.finish(FinishedRemovalEnded(PROJECT))
    assert PROJECT in app.finished_cleanups.runs


@pytest.mark.asyncio
async def test_an_interrupt_after_quitting_does_not_lose_the_report() -> None:
    cleaner = FakeFinishedCleaner(found("one"))
    cleaner.release.clear()
    app = dashboard_app(
        SequenceCollector(SNAPSHOT), refresh_seconds=0, finished_cleaner=cleaner
    )

    async with app.run_test(size=(120, 50)) as pilot:
        await open_list(app, pilot)
        await confirm(app, pilot)
        await wait_until(cleaner.begun.is_set)
    ((run, _screen),) = app.finished_cleanups.runs.values()
    waiting = run.wait
    said: list[str] = []

    def interrupted() -> None:
        run.wait = waiting
        cleaner.release.set()
        raise KeyboardInterrupt

    run.wait = interrupted
    app.finished_cleanups.settle(said.append)

    assert said[1:] == [
        "Test Repository: still finishing that removal; its result follows.",
        "Removed 1 of 1 Worktree.",
        "removed  /repo.worktrees/one",
    ]


@pytest.mark.asyncio
async def test_a_second_press_of_the_button_confirms_nothing_more() -> None:
    cleaner = FakeFinishedCleaner(found("one"))
    app = dashboard_app(
        SequenceCollector(SNAPSHOT, SNAPSHOT),
        refresh_seconds=0,
        finished_cleaner=cleaner,
    )

    async with app.run_test(size=(120, 50)) as pilot:
        screen = await open_list(app, pilot)
        screen.query_one("#finished-confirm", Button).press()
        removing = await confirm(app, pilot)
        await wait_until(lambda: removing.finished)

        assert len(cleaner.confirmed) == 1
        # Closing the report holds to the same.
        close = removing.query_one("#finished-leave", Button)
        close.press()
        close.press()
        await wait_until(lambda: current_screen(app) is app.dashboard)
        await pilot.pause()


@pytest.mark.asyncio
async def test_quitting_reports_a_failure_nothing_was_left_to_show() -> None:
    cleaner = FakeFinishedCleaner(found("one"))
    cleaner.release.clear()
    cleaner.failure = RuntimeError("no space left")
    app = dashboard_app(
        SequenceCollector(SNAPSHOT), refresh_seconds=0, finished_cleaner=cleaner
    )

    async with app.run_test(size=(120, 50)) as pilot:
        await open_list(app, pilot)
        await confirm(app, pilot)
        await wait_until(cleaner.begun.is_set)
    cleaner.release.set()
    said: list[str] = []
    app.finished_cleanups.settle(said.append)

    assert "no space left" in said


def test_the_command_settles_the_removals_once_the_dashboard_is_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    order: list[str] = []
    built: dict[str, Any] = {}

    class Dashboard:
        return_code = 0
        running_commands = RunningCommands()
        code_map_screen = mock.Mock()

        def __init__(self, _collector: object, **options: object) -> None:
            built.update(options)
            self.finished_cleanups = mock.Mock()
            self.finished_cleanups.settle.side_effect = lambda _say: order.append(
                "settled"
            )

        def run(self) -> None:
            order.append("ran")

    monkeypatch.setattr(launch, "DashpotApp", Dashboard)
    launch.run_dashboard(
        mock.Mock(),
        {},
        rate_limit=LatestRateLimit(),
        refresh_seconds=0,
        query_refresh_seconds=0,
        unattended_seconds=None,
        timeout=7,
        event_log=None,
    )

    assert order == ["ran", "settled"]
    # One check serves both, so both hold to one Rate Limit Pause.
    assert built["finished_cleaner"].finished is built["cleaner"].finished
    assert built["finished_cleaner"].finished.merged_together is not None


# --- Refusals -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_failed_list_is_reported_and_lets_the_project_go() -> None:
    cleaner = FakeFinishedCleaner(RuntimeError("git [is] missing"))
    app = dashboard_app(
        SequenceCollector(SNAPSHOT), refresh_seconds=0, finished_cleaner=cleaner
    )

    async with app.run_test(size=(120, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "worktrees-pane", MAIN_KEY)
        await pilot.press("X")
        await wait_until(lambda: len(toasts(app)) == 2)

        assert toasts(app) == [
            "Test Repository: checking which Worktrees are finished…",
            "Test Repository: git [is] missing",
        ]
        assert app.cleanups.cleaning == {}


@pytest.mark.asyncio
async def test_a_held_project_a_lost_row_and_a_view_without_it_refuse_the_key() -> None:
    cleaner = FakeFinishedCleaner(found("one"))
    app = dashboard_app(
        SequenceCollector(SNAPSHOT),
        refresh_seconds=0,
        cleaner=FakeCleaner(),
        finished_cleaner=cleaner,
    )

    async with app.run_test(size=(120, 50)):
        await wait_until(lambda: first_load_landed(app))
        app.cleanups.cleaning[PROJECT] = "feat"
        app.request_finished_cleanup(MAIN_KEY)
        app.cleanups.release(PROJECT)
        app.fetches.fetching[PROJECT] = ANCHOR
        app.request_finished_cleanup(MAIN_KEY)
        app.fetches.fetching.clear()
        app.request_finished_cleanup("worktree:gone")
        app.finished_cleanups.cleaner = None
        app.request_finished_cleanup(MAIN_KEY)
        await wait_until(lambda: len(toasts(app)) == 4)

        assert toasts(app) == [
            "Already cleaning up Test Repository",
            "Fetching Test Repository; delete after it finishes",
            "The highlighted row is no longer observed",
            "Deleting is not available in this view",
        ]
        assert cleaner.listed == []


# --- The key ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_key_is_in_the_footer_and_the_legend_under_a_stable_id() -> None:
    app = dashboard_app(
        SequenceCollector(SNAPSHOT),
        refresh_seconds=0,
        finished_cleaner=FakeFinishedCleaner(found("one")),
    )

    async with app.run_test(size=(200, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "worktrees-pane", MAIN_KEY)
        shown = await footer_showing(app, {"X"})
        assert shown["X"] == "Remove finished"
        bindings = app.dashboard.worktrees_pane().table._bindings
        (binding,) = bindings.get_bindings_for_key("X")
        assert binding.id == "worktrees.remove-finished"

        await pilot.press("question_mark")
        await await_screen(app, LegendScreen)
        assert "Remove finished" in legend_keys_text(app)


# --- The mark -----------------------------------------------------------------


def _branch(name: str, **facts: Any) -> Branch:
    return local(name).model_copy(update=facts)


LANDED = _branch("feat", unintegrated_commits=2, content_integrated=True)
FAST_FORWARDED = _branch("feat", unintegrated_commits=0)


def _snapshot(*branches: Branch, **facts: Any) -> WorkspaceSnapshot:
    linked = factories.target("/wt/feat", role="linked", branch="feat")
    return workspace(
        factories.project(
            PROJECT,
            targets=(
                factories.target("/repo"),
                linked.model_copy(update=facts),
            ),
            anchors=("/repo",),
            branches=branches,
        )
    )


def looks(snapshot: WorkspaceSnapshot) -> dict[str, bool]:
    rows = WorkspaceObservationStore(snapshot).query_worktrees().rows
    return {row.target.path: row.looks_finished for row in rows}


@pytest.mark.parametrize(
    ("branches", "marked"),
    [
        ((LANDED,), True),
        ((FAST_FORWARDED, remote("feat")), True),
        ((_branch("feat", unintegrated_commits=0, upstream_gone=True),), True),
        # A Branch nobody has committed to or pushed yet reads as integrated.
        ((FAST_FORWARDED,), False),
        ((_branch("feat", unintegrated_commits=2, content_integrated=False),), False),
        ((_branch("feat"),), False),
        ((), False),
    ],
)
def test_the_mark_follows_the_branch_as_observed(
    branches: tuple[Branch, ...], marked: bool
) -> None:
    assert looks(_snapshot(*branches)) == {"/repo": False, "/wt/feat": marked}


@pytest.mark.parametrize(
    "facts",
    [
        {"dirty": True},
        {"dirty": None},
        {"availability": "unavailable"},
        {"role": "main"},
        {"branch": None},
    ],
)
def test_what_is_observed_against_it_leaves_a_worktree_unmarked(
    facts: dict[str, Any],
) -> None:
    assert looks(_snapshot(LANDED, **facts))["/wt/feat"] is False


def test_a_worktree_on_the_integration_branch_is_not_marked() -> None:
    main = _branch("main", unintegrated_commits=0)
    plain = _snapshot(main, remote("main"), branch="main")
    (project,) = plain.projects
    assert project.snapshot is not None
    compared = project.model_copy(
        update={
            "snapshot": project.snapshot.model_copy(
                update={"integration_ref": remote("main").refname}
            )
        }
    )

    assert looks(workspace(compared))["/wt/feat"] is False


def test_a_session_a_worker_a_nested_worktree_and_an_anchor_leave_it_unmarked() -> None:
    plain = _snapshot(LANDED)
    (project,) = plain.projects
    inside = session("one", PROJECT, "/wt/feat", "unknown")
    worker = AssignedWorker.model_construct(worktree="/wt/feat")
    lead = session("two", PROJECT, "/repo").model_copy(update={"workers": (worker,)})
    snapshot = project.snapshot
    assert snapshot is not None
    nested = project.model_copy(
        update={
            "snapshot": snapshot.model_copy(
                update={
                    "observation_targets": (
                        *snapshot.observation_targets,
                        factories.target("/wt/feat/inner", role="linked", branch=None),
                    )
                }
            )
        }
    )
    anchored = project.model_copy(update={"anchors": ("/repo", "/wt/feat")})
    stale = project.model_copy(
        update={"snapshot": snapshot.model_copy(update={"target_status": "stale"})}
    )

    assert looks(plain)["/wt/feat"] is True
    for held in (
        workspace(project, runs=[inside]),
        workspace(project, runs=[lead]),
        workspace(nested),
        workspace(anchored),
        workspace(stale),
    ):
        assert looks(held)["/wt/feat"] is False


@pytest.mark.parametrize(
    ("source", "status", "marked"),
    [
        ("local-markdown", "unavailable", False),
        ("github", "fresh", True),
        # As in a GitHub Project: the mark is Git's, and a Cleanup asks GitHub.
        ("github", "stale", True),
        ("github", "unavailable", True),
    ],
)
def test_a_local_markdown_project_marks_only_with_a_pull_request_source(
    source: Literal["github", "local-markdown"], status: SourceStatus, marked: bool
) -> None:
    store = PagedObservationStore(_snapshot(LANDED))
    assert [row.looks_finished for row in store.query_worktrees().rows] == [False, True]

    # The Issues are local either way, which says nothing of the Pull Requests.
    for kind, asked in (("issues", "local-markdown"), ("pull-requests", source)):
        store.accept_totals(
            ProjectTotals(
                context=SourceContext(
                    project_id=PROJECT,
                    repository_id="repository",
                    source=asked,
                    location="somewhere",
                ),
                kind=kind,
                open_count=0,
                closed_count=0,
                status="fresh" if kind == "issues" else status,
                attempted_at="2026-08-25T00:00:00Z",
                last_good_at="2026-08-25T00:00:00Z",
            )
        )

    assert any(row.looks_finished for row in store.query_worktrees().rows) is marked


def test_the_mark_is_a_shape_and_not_only_a_colour() -> None:
    main, linked = WorkspaceObservationStore(_snapshot(LANDED)).query_worktrees().rows

    for dark in (True, False):
        mark = worktree_cells(linked, dark=dark)[1]
        blank = worktree_cells(main, dark=dark)[1]
        assert isinstance(mark, Text) and mark.plain == "⚑"
        assert isinstance(blank, Text) and blank.plain == ""


@pytest.mark.asyncio
async def test_the_pane_counts_the_marked_and_asks_nothing() -> None:
    cleaner = FakeFinishedCleaner(found())
    app = dashboard_app(
        SequenceCollector(observed(local("main"), LANDED)),
        refresh_seconds=0,
        finished_cleaner=cleaner,
    )

    async with app.run_test(size=(120, 50)):
        await wait_until(lambda: first_load_landed(app))
        await wait_until(
            lambda: (
                pane_title(app, "#worktrees-pane") == "WORKTREES · 2 · 1 looks finished"
            )
        )
        assert cleaner.listed == []


# --- The shipped adapter ------------------------------------------------------


@pytest.mark.asyncio
async def test_the_dashboard_removes_real_finished_worktrees_together(
    tmp_path: Path,
) -> None:
    several = Finished(tmp_path, "one", "two", "zed")
    snapshot = with_first_project(
        with_first_project_snapshot(
            workspace_snapshot(),
            observation_targets=(
                factories.target(str(several.root)),
                *(
                    factories.target(str(several.path(name)), role="linked")
                    for name in several.names
                ),
            ),
        ),
        anchors=(str(several.root),),
        primary_anchor=str(several.root),
    )
    app = dashboard_app(
        SequenceCollector(snapshot, snapshot),
        refresh_seconds=0,
        finished_cleaner=GitFinishedCleanupAdapter(10, several.check),
    )

    with (
        mock.patch.object(
            adapter,
            "list_finished_worktrees",
            partial(list_finished_worktrees, lookup=LIVE, scan=scan_of()),
        ),
        mock.patch.object(
            adapter,
            "remove_finished_worktrees",
            partial(remove_finished_worktrees, lookup=LIVE, scan=scan_of()),
        ),
    ):
        async with app.run_test(size=(140, 50)) as pilot:
            await open_list(app, pilot, row_key("worktree", PROJECT, str(several.root)))
            # One changes while the list is open.
            (several.path("two") / "draft").write_text("unsaved\n")
            screen = await confirm(app, pilot)
            await wait_until(lambda: screen.finished)

            assert text_of(app, "#finished-progress") == (
                "Removed 2 of 3 Worktrees, 1 skipped."
            )
            assert "dirty: " in text_of(app, "#finished-report")
    assert not several.path("one").exists()
    assert not several.path("zed").exists()
    assert (several.path("two") / "draft").is_file()

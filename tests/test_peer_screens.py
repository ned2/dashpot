"""The two long-lived peer screens and their shared navigation chrome."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

import pytest
from textual.geometry import Region
from textual.pilot import Pilot
from textual.screen import Screen
from textual.widget import AwaitMount, Widget
from textual.widgets import DataTable, Footer, Input, Static
from textual.widgets._footer import FooterKey

import factories
from app_harness import (
    SequenceCollector,
    await_issue_page,
    dashboard_app,
    first_load_landed,
    footer_entries,
    footer_showing,
    issue,
    observation_landed,
    open_information,
    open_legend,
    serve_snapshot,
    settle_screen,
    show_issue_states,
    workspace_snapshot,
)
from dashpot.queries.pages import QueryRequest
from dashpot.ui.app import (
    DashboardScreen,
    DashpotApp,
    IssuesPullRequestsScreen,
    current_screen,
)
from dashpot.ui.information_screen import InformationScreen
from dashpot.ui.issue_table import COLUMN_KEYS
from dashpot.ui.issue_view import IssueScreen
from helpers import required, settled, wait_until


@pytest.mark.asyncio
async def test_number_keys_switch_long_lived_peers_with_their_own_content() -> None:
    app = dashboard_app(
        SequenceCollector(
            workspace_snapshot(
                issue("test/repo#1", "Issue"),
                pull_requests=(factories.pull_request(1),),
            )
        ),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        assert isinstance(current_screen(app), DashboardScreen)
        assert app.screen.query_one("#sessions").has_focus
        assert not app.screen.query("#pull-requests-pane")
        assert not app.screen.query("#issues-pane")
        dashboard_selector = app.screen.query_one("#peer-dashboard")
        issues_selector = app.screen.query_one("#peer-issues-pull-requests")
        assert str(dashboard_selector.render()) == "1 Dashboard"
        assert dashboard_selector.has_class("-active")
        assert not issues_selector.has_class("-active")
        assert dashboard_selector.styles.text_style.bold
        assert not issues_selector.styles.text_style.bold
        active_background = dashboard_selector.styles.background
        inactive_background = issues_selector.styles.background
        assert active_background != inactive_background
        assert issues_selector.region.x - dashboard_selector.region.right == 1

        await pilot.press("2")
        await wait_until(
            lambda: isinstance(current_screen(app), IssuesPullRequestsScreen)
        )
        assert app.screen.query_one("#pull-requests").has_focus
        assert app.screen.query_one("#pull-requests", DataTable).row_count == 1
        assert app.screen.query_one("#issues", DataTable).row_count == 1
        assert not app.screen.query("#sessions-pane")
        dashboard_selector = app.screen.query_one("#peer-dashboard")
        issues_selector = app.screen.query_one("#peer-issues-pull-requests")
        assert str(issues_selector.render()) == "2 Issues & Pull Requests"
        assert not dashboard_selector.has_class("-active")
        assert issues_selector.has_class("-active")
        assert not dashboard_selector.styles.text_style.bold
        assert issues_selector.styles.text_style.bold
        assert dashboard_selector.styles.background == inactive_background
        assert issues_selector.styles.background == active_background

        await pilot.press("1")
        await wait_until(lambda: isinstance(current_screen(app), DashboardScreen))
        assert app.screen.query_one("#sessions").has_focus


@pytest.mark.asyncio
async def test_status_bar_is_identical_across_peers_and_labels_are_clickable() -> None:
    app = dashboard_app(
        SequenceCollector(
            workspace_snapshot(
                issue("test/repo#1", "Issue"),
                pull_requests=(factories.pull_request(1),),
            )
        ),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        dashboard_summary = str(app.screen.query_one("#peer-summary", Static).render())
        assert dashboard_summary == "Open PRs: 1 | Open Issues: 1 | ◆"

        assert await pilot.click("#peer-issues-pull-requests")
        await wait_until(
            lambda: isinstance(current_screen(app), IssuesPullRequestsScreen)
        )
        assert str(app.screen.query_one("#peer-summary", Static).render()) == (
            dashboard_summary
        )

        assert await pilot.click("#peer-dashboard")
        await wait_until(lambda: isinstance(current_screen(app), DashboardScreen))


@pytest.mark.asyncio
async def test_number_keys_type_into_query_inputs_instead_of_switching() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "Issue"))),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.press("2")
        await wait_until(
            lambda: isinstance(current_screen(app), IssuesPullRequestsScreen)
        )
        search = app.screen.query_one("#issue-search", Input)
        search.focus()

        await pilot.press("1", "2")

        assert current_screen(app) is app.query_screen
        assert search.value == "12"
        # The Footer recomposes once the search has focus.
        await footer_showing(
            app, {"ctrl+p"}, without={"1", "2", "c", "o", "n", "p", "g", "slash"}
        )


@pytest.mark.asyncio
async def test_modified_arrows_cycle_peers_with_wrap_from_query_inputs() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "Issue"))),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))

        await pilot.press("ctrl+shift+left")
        await wait_until(lambda: current_screen(app) is app.code_map_screen)
        await pilot.press("ctrl+shift+left")
        await wait_until(lambda: current_screen(app) is app.query_screen)
        search = app.query_screen.issue_filter_bar.search
        search.focus()

        await pilot.press("ctrl+shift+right")
        await wait_until(lambda: current_screen(app) is app.code_map_screen)
        await pilot.press("ctrl+shift+right")
        await wait_until(lambda: current_screen(app) is app.dashboard)
        await pilot.press("ctrl+shift+right")
        await wait_until(lambda: current_screen(app) is app.query_screen)
        await pilot.press("ctrl+shift+left")
        await wait_until(lambda: current_screen(app) is app.dashboard)


@pytest.mark.asyncio
async def test_switching_preserves_each_peers_native_focus_cursor_and_draft() -> None:
    app = dashboard_app(
        SequenceCollector(
            workspace_snapshot(
                issue("test/repo#1", "First"),
                issue("test/repo#2", "Second"),
                pull_requests=(factories.pull_request(1), factories.pull_request(2)),
            )
        ),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.press("2")
        await wait_until(lambda: current_screen(app) is app.query_screen)
        issues = app.query_screen.issue_table()
        draft = app.query_screen.issue_filter_bar.search
        draft.value = "not submitted"
        issues.focus()
        await pilot.press("down")
        await pilot.pause()
        assert issues.cursor_row == 1

        await pilot.press("1")
        await wait_until(lambda: current_screen(app) is app.dashboard)
        worktrees = app.dashboard.worktrees_pane().table
        worktrees.focus()
        await pilot.pause()

        await pilot.press("2")
        await wait_until(lambda: current_screen(app) is app.query_screen)
        assert issues.has_focus
        assert issues.cursor_row == 1
        assert draft.value == "not submitted"

        await pilot.press("1")
        await wait_until(lambda: current_screen(app) is app.dashboard)
        assert worktrees.has_focus


@pytest.mark.asyncio
async def test_switching_preserves_the_complete_query_presentation_state() -> None:
    snapshot = workspace_snapshot(
        *(issue(f"test/repo#{number}", f"Issue {number}") for number in range(1, 71))
    )
    app = dashboard_app(SequenceCollector(snapshot), refresh_seconds=0)
    app.queries.navigation["issues"].request = QueryRequest(page_size=30)

    async with app.run_test(size=(80, 20)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.press("2")
        await wait_until(lambda: current_screen(app) is app.query_screen)

        search = app.query_screen.issue_filter_bar.search
        search.value = "Issue"
        search.focus()
        await pilot.press("enter")
        await await_issue_page(app, lambda request: request.query == "Issue")
        await show_issue_states(app, "all")
        issues = app.query_screen.issue_table()
        issues.focus()
        await pilot.press("n")
        await wait_until(lambda: app.queries.navigation["issues"].index == 1)

        app.query_screen.issue_table_controller.apply_issue_columns(COLUMN_KEYS)
        search.value = "unsubmitted draft"
        issues.focus()
        issues.move_cursor(row=20, animate=False)
        await wait_until(lambda: issues.scroll_y == issues.scroll_target_y > 0)
        scroll_y = issues.scroll_y

        await pilot.press("1")
        await wait_until(lambda: current_screen(app) is app.dashboard)
        await pilot.press("2")
        await wait_until(lambda: current_screen(app) is app.query_screen)

        navigation = app.queries.navigation["issues"]
        assert navigation.request.query == "Issue"
        assert navigation.request.state == "all"
        assert navigation.index == 1
        assert len(navigation.history) == 2
        assert navigation.page is not None
        assert navigation.page.issues[0].number == 31
        assert app.query_screen.issue_table_controller.issue_view.columns == COLUMN_KEYS
        assert search.value == "unsubmitted draft"
        assert issues.has_focus
        assert issues.cursor_row == 20
        assert issues.scroll_y == scroll_y


@pytest.mark.asyncio
async def test_temporary_screens_return_to_origin_and_disable_peer_keys() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "Issue"))),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.press("2")
        await open_information(app, pilot)

        await pilot.press("1", "2", "ctrl+shift+left", "ctrl+shift+right")
        assert isinstance(current_screen(app), InformationScreen)
        await pilot.press("escape")
        await wait_until(lambda: current_screen(app) is app.query_screen)
        legend = await open_legend(app)
        await pilot.press("1", "2", "ctrl+shift+left", "ctrl+shift+right", "e", "s")
        assert current_screen(app) is legend
        await pilot.press("escape")
        await wait_until(lambda: current_screen(app) is app.query_screen)

        app.query_screen.issue_table().focus()
        await pilot.press("enter")
        await wait_until(lambda: isinstance(current_screen(app), IssueScreen))
        await pilot.press("1", "ctrl+shift+left", "ctrl+shift+right")
        assert isinstance(current_screen(app), IssueScreen)
        await pilot.press("escape")
        await wait_until(lambda: current_screen(app) is app.query_screen)


@pytest.mark.asyncio
async def test_refresh_updates_the_inactive_peer_and_both_status_bars() -> None:
    first = workspace_snapshot(
        issue("test/repo#1", "First"),
        pull_requests=(factories.pull_request(1),),
    )
    second = workspace_snapshot(
        issue("test/repo#1", "First"),
        issue("test/repo#2", "Second"),
        pull_requests=(factories.pull_request(1), factories.pull_request(2)),
    )
    app = dashboard_app(SequenceCollector(first, second), refresh_seconds=0)

    async with app.run_test(size=(120, 32)):
        await wait_until(lambda: first_load_landed(app))
        assert current_screen(app) is app.dashboard
        serve_snapshot(app, second)
        app.request_refresh("manual")
        await wait_until(lambda: observation_landed(app, 2))
        await wait_until(lambda: app.query_screen.issue_table().row_count == 2)
        await wait_until(
            lambda: (
                str(app.dashboard.query_one("#peer-summary", Static).render())
                == "Open PRs: 2 | Open Issues: 2 | ◆"
            )
        )
        assert str(app.query_screen.query_one("#peer-summary", Static).render()) == (
            "Open PRs: 2 | Open Issues: 2 | ◆"
        )


@pytest.mark.asyncio
async def test_status_bar_wraps_without_hiding_labels_or_summary() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "Issue"))),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        bar = app.dashboard.status_bar()
        screens = bar.query_one("#peer-status-screens")
        summary = bar.query_one("#peer-summary", Static)

        def regions() -> tuple[Region, Region, Region]:
            return bar.region, screens.region, summary.region

        bar_region, screens_region, summary_region = await settled(
            pilot, regions, "the wide peer status bar"
        )
        assert bar_region.height == 1
        assert screens_region.y == summary_region.y

        # The breakpoint class lands before the bar is laid out beneath it.
        await pilot.resize_terminal(60, 24)
        await wait_until(lambda: app.screen.has_class("-compact"))
        bar_region, screens_region, summary_region = await settled(
            pilot, regions, "the compact peer status bar"
        )
        assert bar_region.height == 2
        assert summary_region.y == screens_region.bottom
        assert "Issues & Pull Requests" in str(
            bar.query_one("#peer-issues-pull-requests").render()
        )
        assert "Open PRs: 0 | Open Issues: 1" in str(summary.render())


@pytest.mark.asyncio
async def test_footer_tracks_the_active_peer_and_focused_query_pane() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "Issue"))),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        keys = await footer_showing(app, {"f", "x"})
        assert {"c", "o", "n", "p", "g", "slash"}.isdisjoint(keys)

        await pilot.press("2")
        await wait_until(lambda: current_screen(app) is app.query_screen)
        keys = await footer_showing(app, {"o", "n", "p", "g", "slash"})
        assert {"f", "x", "c", "enter"}.isdisjoint(keys)

        app.query_screen.issue_table().focus()
        await footer_showing(app, {"c", "enter"})


@pytest.fixture
def switch_work(monkeypatch: pytest.MonkeyPatch) -> Counter[str]:
    """Count the Footer rebuilds and whole-screen restyles the dashboard does."""
    work: Counter[str] = Counter()
    mount_all = Footer.mount_all
    update_node_styles = Screen.update_node_styles

    def counted_mount(self: Footer, widgets: list[Widget]) -> AwaitMount:
        work["footer"] += 1
        return mount_all(self, widgets)

    def counted_restyle(self: Screen[object], animate: bool = True) -> None:
        work["restyle"] += 1
        update_node_styles(self, animate=animate)

    monkeypatch.setattr(Footer, "mount_all", counted_mount)
    monkeypatch.setattr(Screen, "update_node_styles", counted_restyle)
    return work


async def switch_peer(app: DashpotApp, pilot: Pilot[None], key: str) -> None:
    """Press a peer's number key and wait for its screen and Footer to settle."""
    peer = {"1": app.dashboard, "2": app.query_screen}[key]
    await pilot.press(key)
    await wait_until(lambda: current_screen(app) is peer)
    await settle_screen(app, pilot, "the resumed peer")
    await pilot.pause()


def one_issue_app() -> DashpotApp:
    return dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "Issue"))),
        refresh_seconds=0,
    )


@pytest.mark.asyncio
async def test_switching_unchanged_peers_rebuilds_no_footer_and_restyles_no_screen(
    switch_work: Counter[str],
) -> None:
    app = one_issue_app()

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        dashboard_keys = await footer_showing(app, {"f"})
        await pilot.pause()
        # Without this the counts below could read zero for want of a counter.
        assert switch_work["footer"] > 0
        assert switch_work["restyle"] > 0
        switch_work.clear()

        # Counted from the first switch, which startup prepares both peers for.
        for _ in range(2):
            await switch_peer(app, pilot, "2")
            assert "slash" in footer_entries(app)
            await switch_peer(app, pilot, "1")
            assert footer_entries(app) == dashboard_keys

        assert switch_work == Counter()


@pytest.mark.asyncio
async def test_footer_composed_before_the_app_has_a_screen_shows_its_keys() -> None:
    # The suite's eager tasks, which a real start has too, compose the Footer
    # while its screen is still being put on the stack.
    app = one_issue_app()

    async with app.run_test(size=(120, 32)):
        await wait_until(lambda: first_load_landed(app))
        await footer_showing(app, {"f", "x"})


@pytest.mark.asyncio
async def test_footer_follows_an_enabled_state_that_changes_without_its_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = one_issue_app()

    async with app.run_test(size=(120, 32)):
        await wait_until(lambda: first_load_landed(app))
        await footer_showing(app, {"f"})
        check_action = app.dashboard.check_action

        def dimmed(action: str, parameters: tuple[object, ...]) -> bool | None:
            return None if action == "fetch" else check_action(action, parameters)

        def fetch_key() -> FooterKey | None:
            return next(
                (key for key in app.screen.query(FooterKey) if key.key == "f"), None
            )

        assert not required(fetch_key()).has_class("-disabled")
        monkeypatch.setattr(app.dashboard, "check_action", dimmed)
        app.dashboard.refresh_bindings()

        await wait_until(
            lambda: (key := fetch_key()) is not None and key.has_class("-disabled")
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["description", "tooltip"])
async def test_footer_follows_a_label_or_tooltip_that_changes_without_its_key(
    field: str,
) -> None:
    app = one_issue_app()

    async with app.run_test(size=(120, 32)):
        await wait_until(lambda: first_load_landed(app))
        await footer_showing(app, {"f"})
        bindings = app.dashboard._bindings.key_to_bindings
        bindings["f"] = [
            replace(binding, **{field: "Changed"}) for binding in bindings["f"]
        ]
        app.dashboard.refresh_bindings()

        await wait_until(
            lambda: any(
                key.key == "f" and getattr(key, field) == "Changed"
                for key in app.screen.query(FooterKey)
            )
        )


@pytest.mark.asyncio
async def test_a_removed_footer_ignores_a_rebuild_it_was_still_waiting_for() -> None:
    app = one_issue_app()

    async with app.run_test(size=(120, 32)):
        await wait_until(lambda: first_load_landed(app))
        await footer_showing(app, {"f"})
        footer = app.dashboard.query_one(Footer)
        await footer.remove()

        await footer.recompose()

        assert not footer.is_attached


@pytest.mark.asyncio
async def test_a_theme_changed_while_a_peer_is_inactive_shows_when_it_resumes() -> None:
    app = one_issue_app()

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        app.theme = "textual-dark"
        await switch_peer(app, pilot, "2")
        await switch_peer(app, pilot, "1")
        dark = app.dashboard.styles.background

        await switch_peer(app, pilot, "2")
        app.theme = "textual-light"
        await wait_until(lambda: app.query_screen.styles.background != dark)
        light = app.query_screen.styles.background
        await switch_peer(app, pilot, "1")

        assert app.dashboard.styles.background == light
        table = app.dashboard.sessions_pane().table
        assert table.get_component_styles("datatable--related-activity").background == (
            app.query_screen.pull_requests_pane()
            .table.get_component_styles("datatable--related-activity")
            .background
        )


@pytest.mark.asyncio
async def test_an_application_class_changed_while_a_peer_is_inactive_restyles_it(
    switch_work: Counter[str],
) -> None:
    app = one_issue_app()

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await switch_peer(app, pilot, "2")
        app.add_class("-changed")
        await pilot.pause()
        switch_work.clear()

        await switch_peer(app, pilot, "1")

        assert switch_work["restyle"] == 1

        # Changed after the switch but before the peer it leaves handles it.
        app.show_peer("issues-pull-requests")
        app.remove_class("-changed")
        await wait_until(lambda: current_screen(app) is app.query_screen)
        await pilot.pause()
        switch_work.clear()

        await switch_peer(app, pilot, "1")

        assert switch_work["restyle"] == 1


@pytest.mark.asyncio
async def test_a_breakpoint_crossed_while_a_peer_is_inactive_shows_when_it_resumes() -> (
    None
):
    app = one_issue_app()

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        summary = app.dashboard.query_one("#peer-summary", Static)
        assert app.dashboard.has_class("-wide")
        wide = summary.styles.text_align

        await switch_peer(app, pilot, "2")
        await pilot.resize_terminal(80, 32)
        await wait_until(lambda: app.query_screen.has_class("-compact"))
        compact = app.query_screen.query_one("#peer-summary", Static).styles.text_align
        assert compact != wide
        await switch_peer(app, pilot, "1")

        await wait_until(lambda: app.dashboard.has_class("-compact"))
        assert not app.dashboard.has_class("-wide")
        assert summary.styles.text_align == compact

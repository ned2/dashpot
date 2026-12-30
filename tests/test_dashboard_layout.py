"""The dashboard's pane geometry: stacking, breakpoints, fit and spread."""

from __future__ import annotations

from itertools import pairwise
from threading import Event
from typing import Any

import pytest
from rich.text import Text
from textual.geometry import Region
from textual.screen import Screen
from textual.widgets import DataTable, Footer, Input, Static

import factories
from app_harness import (
    SequenceCollector,
    assert_panes_stack_above_full_width_issues_pane,
    dashboard_app,
    first_load_landed,
    footer_showing,
    issue,
    list_rows,
    pane_chrome,
    pane_subtitle,
    pane_title,
    prepare_pane,
    settle_screen,
    show_query_peer,
    workspace_snapshot,
)
from dashpot.queries.page_navigation import PageTicket
from dashpot.ui.app import DashpotApp, current_screen
from dashpot.ui.item_filter import ItemFilterBar
from dashpot.ui.list_pane import ListColumn, ListPane, ListRow
from dashpot.ui.pane_layout import PANE_MARGIN
from helpers import required, settled, wait_until


def assert_top_gutters(app: DashpotApp, panes: tuple[Any, ...]) -> None:
    """Every pane follows the Peer Status Bar or its predecessor by one row."""
    status_bar = app.screen.query_one("#peer-status")
    assert panes[0].region.y - status_bar.region.bottom == PANE_MARGIN
    for previous, pane in pairwise(panes):
        assert pane.region.y - previous.region.bottom == PANE_MARGIN


@pytest.mark.asyncio
async def test_every_peer_pane_owns_the_same_top_gutter() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First"))),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        assert_top_gutters(app, app.dashboard.list_panes())

        await show_query_peer(app, pilot)
        assert_top_gutters(
            app,
            (
                *app.query_screen.list_panes(),
                app.query_screen.query_one("#issues-pane"),
            ),
        )

        await pilot.resize_terminal(60, 24)
        await wait_until(lambda: app.screen.has_class("-compact"))
        await settle_screen(app, pilot, "the compact query peer")
        assert_top_gutters(
            app,
            (
                *app.query_screen.list_panes(),
                app.query_screen.query_one("#issues-pane"),
            ),
        )


@pytest.mark.asyncio
async def test_dashboard_tables_do_not_use_zebra_stripes() -> None:
    snapshot = workspace_snapshot(issue("test/repo#1", "First"))
    app = dashboard_app(SequenceCollector(snapshot), refresh_seconds=0)

    async with app.run_test(size=(80, 24)):
        await wait_until(lambda: first_load_landed(app))
        tables = (
            *(
                app.query_one(f"#{table_id}", DataTable)
                for table_id in ("sessions", "worktrees", "branches")
            ),
            *(
                app.query_screen.query_one(f"#{table_id}", DataTable)
                for table_id in ("pull-requests", "issues")
            ),
        )

        assert all(not table.zebra_stripes for table in tables)


@pytest.mark.asyncio
async def test_layout_switches_at_horizontal_breakpoint() -> None:
    snapshot = workspace_snapshot(issue("test/repo#1", "First"))
    app = dashboard_app(SequenceCollector(snapshot), refresh_seconds=0)

    page_summary = "1 shown · 1 matches · fresh"

    def assert_counts_share_the_search_row(expected_summary: str) -> None:
        search = app.query_screen.query_one("#issue-search", Input)
        count = app.query_screen.query_one("#issue-count", Static)
        assert str(count.render()) == expected_summary
        assert count.region.y == search.region.y
        assert count.region.x >= search.region.right
        assert (
            pane_title(app.query_screen, "#issues-pane") == "ISSUES · Open 1 · Closed 0"
        )

    async with app.run_test(size=(60, 20)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        assert app.screen.has_class("-compact")
        assert_counts_share_the_search_row("1/1 matches · fresh")

        # The breakpoint class lands before the panes are laid out for it.
        await pilot.resize_terminal(120, 32)
        await wait_until(lambda: app.screen.has_class("-wide"))
        await settle_screen(app, pilot, "the wide query peer")
        assert_panes_stack_above_full_width_issues_pane(app)
        assert_counts_share_the_search_row(page_summary)
        assert_search_row_fits_the_issues_pane(app, page_summary)

        await pilot.resize_terminal(60, 20)
        await wait_until(lambda: app.screen.has_class("-compact"))
        await settle_screen(app, pilot, "the compact query peer")
        assert_counts_share_the_search_row("1/1 matches · fresh")
        assert_search_row_fits_the_issues_pane(app, "1/1 matches · fresh")


def assert_search_row_fits_the_issues_pane(app: DashpotApp, page_summary: str) -> None:
    issues_pane = app.query_screen.query_one("#issues-pane")
    search = app.query_screen.query_one("#issue-search", Input)
    count = app.query_screen.query_one("#issue-count", Static)
    assert count.region.width >= len(page_summary)
    assert count.region.right <= issues_pane.region.right - 1
    assert search.region.width >= len(search.placeholder)


@pytest.mark.asyncio
async def test_compact_search_row_fits_the_issues_pane() -> None:
    snapshot = workspace_snapshot(issue("test/repo#1", "First"))
    app = dashboard_app(SequenceCollector(snapshot), refresh_seconds=0)
    page_summary = "1/1 matches · fresh"

    async with app.run_test(size=(60, 20)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        assert app.screen.has_class("-compact")
        count = app.query_screen.query_one("#issue-count", Static)
        assert str(count.render()) == page_summary
        assert count.tooltip == "1 shown · 1 matches · fresh"
        assert_search_row_fits_the_issues_pane(app, page_summary)

        # A fresh page names no observation at either detail, so only a stale
        # one shows what the tooltip is for: the narrow summary drops the
        # observation entirely while the tooltip still carries the timestamp.
        navigation = app.queries.navigation["issues"]
        accepted = required(navigation.page)
        observed = "2026-08-27T00:00:00Z"
        navigation.accept(
            PageTicket(generation=navigation.generation, request=navigation.request),
            accepted.model_copy(update={"status": "stale", "last_good_at": observed}),
        )
        app.query_screen.issue_table_controller.update_page_summary()
        await pilot.pause()
        assert str(count.render()) == "1/1 matches · stale"
        assert count.tooltip == f"1 shown · 1 matches · stale · observed {observed}"

        app.query_screen.issue_table().focus()
        await pilot.press("p")
        # The notice is rendered before the search row is laid out around it.
        await wait_until(lambda: "Already at first page" in str(count.render()))
        await settle_screen(app, pilot, "the paging notice")
        assert count.tooltip is not None
        assert "Already at first page" in str(count.tooltip)
        assert (
            count.region.right
            <= app.query_screen.query_one("#issues-pane").region.right - 1
        )
        search = app.query_screen.query_one("#issue-search", Input)
        assert search.region.width >= len(search.placeholder)


@pytest.mark.asyncio
async def test_list_columns_align_their_headers_and_values() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First"))),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        pane = app.dashboard.sessions_pane()
        pane.declare_columns((ListColumn("value", "VALUE", justify="center"),))
        pane.show_rows((ListRow("row", (Text("styled", style="red"),)),))
        await pilot.pause()

        header = next(iter(pane.table.columns.values())).label
        value = pane.table.get_row_at(0)[0]
        assert isinstance(header, Text)
        assert header.justify == "center"
        assert isinstance(value, Text)
        assert value.justify == "center"
        assert str(value.style) == "red"


@pytest.mark.asyncio
async def test_footer_distributes_key_bindings_across_its_width() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First"))),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.pause()

        # The Footer recomposes its keys after the bindings settle and the
        # compositor lays them out on a later pass, so wait for the last
        # composed key to have a region rather than for one pause.
        footer = app.query_one(Footer)
        await wait_until(
            lambda: any(
                child.has_class("-command-palette") and child.region.width > 0
                for child in footer.children
            )
        )
        binding_items = [
            child
            for child in footer.children
            # A key the focused pane cannot offer now is composed but hidden.
            if child.display and not child.has_class("-command-palette")
        ]
        command_palette = next(
            child for child in footer.children if child.has_class("-command-palette")
        )

        assert binding_items[0].region.x == footer.region.x
        assert all(
            left.region.right == right.region.x
            for left, right in pairwise(binding_items)
        )
        assert binding_items[-1].region.right == command_palette.region.x
        assert (
            max(item.region.width for item in binding_items)
            - min(item.region.width for item in binding_items)
            <= 1
        )
        assert all(item.styles.text_align == "center" for item in binding_items)


@pytest.mark.asyncio
async def test_each_peer_stacks_only_its_own_full_width_panes() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First"))),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 32)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await settle_screen(app, pilot, "the Dashboard")

        sessions = app.query_one("#sessions-pane", ListPane)
        worktrees = app.query_one("#worktrees-pane", ListPane)
        branches = app.query_one("#branches-pane", ListPane)
        # One blank line separates back-to-back panes.
        assert sessions.region.bottom + 1 == worktrees.region.y
        assert worktrees.region.bottom + 1 == branches.region.y
        assert not app.dashboard.query("#pull-requests-pane")
        assert not app.dashboard.query("#issues-pane")
        assert pane_title(app, "#sessions-pane") == "SESSIONS · 0"
        assert pane_title(app, "#worktrees-pane") == "WORKTREES · 1"
        # Remote freshness sits apart from the label and count, aligned to the
        # lower-right pane border. Dashpot never fetches, and this repository
        # never has.
        assert pane_title(app, "#branches-pane") == "BRANCHES · 0"
        assert pane_subtitle(app, "#branches-pane") == (
            "integration unavailable · remote never fetched"
        )
        branches = app.query_one("#branches-pane", ListPane)
        assert branches.styles.border_subtitle_align == "right"
        # An empty pane is one honest line inside its frame, not a blank box.
        assert sessions.region.height == 3
        assert worktrees.region.height == pane_chrome(worktrees) + 1
        assert branches.region.height == 3
        empty_messages = [
            str(message.render())
            for message in app.query(".list-pane-empty").results(Static)
            if message.display
        ]
        assert empty_messages == [
            "no active sessions",
            "no branches observed yet",
        ]
        assert not app.query_one("#worktrees-pane .list-pane-empty").display
        assert app.query_one("#sessions", DataTable).has_focus

        await show_query_peer(app, pilot)
        pull_requests = app.query_screen.query_one("#pull-requests-pane", ListPane)
        issues_pane = app.query_screen.query_one("#issues-pane")
        assert_panes_stack_above_full_width_issues_pane(app)
        assert not app.query_screen.query("#sessions-pane")
        assert (
            pane_title(app.query_screen, "#pull-requests-pane")
            == "PULL REQUESTS · Open 0 · Closed 0"
        )
        assert pull_requests.region.height == 3 + ItemFilterBar.HEIGHT
        assert (
            str(pull_requests.query_one(".list-pane-empty", Static).render())
            == "No matching Pull Requests"
        )
        assert issues_pane.region.height >= 6
        assert {
            "1",
            "2",
            "ctrl+shift+left",
            "ctrl+shift+right",
            "3",
            "4",
            "shift+r",
        }.isdisjoint(await footer_showing(app, {"o", "n", "p", "g", "slash"}))


@pytest.mark.asyncio
async def test_dashboard_pane_grows_to_show_its_records_when_height_allows() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First"))),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 43)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await settle_screen(app, pilot, "the Dashboard")
        pane = prepare_pane(app, "sessions-pane")

        def other_panes_height() -> int:
            return sum(
                other.region.height
                for other in app.dashboard.list_panes()
                if other is not pane
            )

        def stack_margins() -> int:
            """Each pane carries its top gutter inside `#list-row`."""
            return PANE_MARGIN * len(app.dashboard.list_panes())

        list_row = app.query_one("#list-row")
        initial_row_height = list_row.region.height

        pane.show_rows(list_rows(3))
        # The pane reaches its height before the row holding it is refitted.
        await wait_until(lambda: pane.region.height == pane_chrome(pane) + 3)
        await settle_screen(app, pilot, "three Sessions")
        assert pane_title(app, "#sessions-pane") == "SESSIONS · 3"
        # Frame, header and three records on the Dashboard peer alone.
        assert pane.region.height == pane_chrome(pane) + 3
        assert list_row.region.height == (
            pane.region.height + other_panes_height() + stack_margins()
        )
        assert not pane.table.show_vertical_scrollbar
        assert not app.query_one("#sessions-pane .list-pane-empty").display
        assert list_row.region.height > initial_row_height

        pane.show_rows(list_rows(12))
        await wait_until(lambda: pane.region.height == pane_chrome(pane) + 12)
        await settle_screen(app, pilot, "twelve Sessions")
        assert pane_title(app, "#sessions-pane") == "SESSIONS · 12"
        assert pane.region.height == pane_chrome(pane) + 12
        assert list_row.region.height == (
            pane.region.height + other_panes_height() + stack_margins()
        )
        assert pane.content_height_cap > 8
        assert not pane.table.show_vertical_scrollbar

        pane.show_rows(())
        await wait_until(lambda: pane.region.height == 3)
        await settle_screen(app, pilot, "no Sessions")
        assert pane_title(app, "#sessions-pane") == "SESSIONS · 0"
        assert pane.region.height == 3
        assert list_row.region.height == initial_row_height


@pytest.mark.asyncio
async def test_dashboard_panes_share_live_height_and_keep_native_positions() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First"))),
        refresh_seconds=0,
    )

    async with app.run_test(size=(120, 30)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        panes = app.dashboard.list_panes()
        for index, pane in enumerate(panes):
            prepare_pane(app, str(pane.id)).show_rows(
                list_rows(30, prefix=f"pane-{index}")
            )
        await wait_until(
            lambda: all(pane.table.show_vertical_scrollbar for pane in panes)
        )

        def caps() -> tuple[int, ...]:
            return tuple(pane.content_height_cap for pane in panes)

        # Each wait below is on a proxy for a change beginning; the panes are
        # fitted over the frames after it, so the caps and scroll offsets are
        # read once they settle rather than the moment the proxy holds.
        initial_caps = await settled(pilot, caps, "the fitted caps")
        assert max(initial_caps) - min(initial_caps) <= 1

        selected = panes[1]
        selected.table.focus()
        selected.table.move_cursor(row=29, animate=False)
        await wait_until(
            lambda: (
                selected.table.cursor_row == 29
                and selected.table.scroll_y == selected.table.scroll_target_y > 0
            )
        )

        def caps_and_scroll() -> tuple[tuple[int, ...], float, int]:
            return caps(), selected.table.scroll_y, selected.table.cursor_row

        _caps, initial_scroll, _row = await settled(
            pilot, caps_and_scroll, "the selected pane's scroll"
        )

        await pilot.resize_terminal(120, 50)
        await wait_until(
            lambda: all(
                pane.content_height_cap > initial
                for pane, initial in zip(panes, initial_caps, strict=True)
            )
        )
        await wait_until(lambda: selected.table.scroll_y > 0)
        grown_caps, grown_scroll, row = await settled(
            pilot, caps_and_scroll, "the panes grown to 50 rows"
        )
        assert row == 29
        assert grown_scroll <= initial_scroll
        assert any(cap > 8 for cap in grown_caps)

        await pilot.resize_terminal(120, 24)
        await wait_until(
            lambda: all(
                pane.content_height_cap < grown
                for pane, grown in zip(panes, grown_caps, strict=True)
            )
        )
        await wait_until(lambda: selected.table.scroll_y > 0)
        _caps, shrunk_scroll, row = await settled(
            pilot, caps_and_scroll, "the panes shrunk to 24 rows"
        )
        assert row == 29
        assert shrunk_scroll >= grown_scroll
        assert selected.table.show_vertical_scrollbar


def focusable_beneath(screen: Screen[None], alert: Static) -> set[str]:
    """Every focusable widget the alert's row hides, by its id or class name.

    The compositor reports every widget on every layer, each clipped by its
    containers rather than by what overlays it, so a control under the alert
    is counted while one a pane's frame already clips out is not.
    """
    row = alert.region
    return {
        widget.id or type(widget).__name__
        for x in range(row.x, row.right)
        for widget, _region in screen.get_widgets_at(x, row.y)
        if widget is not alert and widget.focusable
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("peer", ["dashboard", "queries"])
@pytest.mark.parametrize(
    "size",
    # The compact layout's two-row Peer Status Bar moves the cramped heights.
    [(120, 9), (120, 10), (120, 11), (120, 12), (120, 30), (80, 10), (80, 12)],
    ids=lambda size: "x".join(map(str, size)),
)
async def test_the_refreshing_alert_never_moves_a_peer_screen(
    peer: str, size: tuple[int, int]
) -> None:
    """The refresh indicator floats over the body instead of taking a row from it.

    The alert appears on every refresh that outlasts the indicator delay and
    goes away when the observation lands. Were it in the body's flow, each
    appearance would shorten the height the panes are fitted into and shift
    the records a person is reading; it is docked on the body's own readout
    layer so the geometry never moves. Both peers are checked, because only
    the Dashboard reflows visibly and a regression on the query peer would
    otherwise go unnoticed.

    Floating, it overlays whatever the body's last row holds, so that row must
    be a frame rather than a control or a record a person can still focus. The
    cramped heights are where the query peer's stack once overflowed its body
    and handed the filter controls (120x9, 80x10) and the Issue table (120x11,
    80x12) that row.
    """
    snapshot = workspace_snapshot(issue("test/repo#1", "First"))
    release = Event()
    release.set()
    app = dashboard_app(
        SequenceCollector(snapshot, snapshot, release=release),
        refresh_seconds=0,
        refresh_indicator_seconds=0.01,
    )

    async with app.run_test(size=size) as pilot:
        await wait_until(lambda: first_load_landed(app))
        if peer == "queries":
            screen = await show_query_peer(app, pilot)
            body = screen.query_one("#query-body")
            row = screen.query_one("#query-list-row")
        else:
            screen = app.dashboard
            body = screen.query_one("#body")
            row = screen.query_one("#list-row")
        # The row's own children, rather than every ListPane: the query peer
        # absorbs a body height change in #issues-pane, which is a Vertical, so
        # tracking only ListPanes would watch the one widget there whose region
        # a lost row never moves.
        tracked = tuple(row.children)

        def geometry() -> tuple[Region, tuple[Region, ...]]:
            return (body.region, tuple(pane.region for pane in tracked))

        # The first observation lands a moment before the panes are fitted to
        # it, so settle on the geometry the alert is measured against.
        fitted = await settled(pilot, geometry, f"the {peer} panes")

        # Hold the next observation open so the indicator is on screen.
        release.clear()
        await app.run_action("refresh")
        alert = screen.query_one("#alert", Static)
        # The alert is shown a frame or more before it is laid out.
        await wait_until(lambda: alert.has_class("-visible"))
        shown, (body_region, pane_regions) = await settled(
            pilot, lambda: (alert.region, geometry()), "the shown alert"
        )
        assert shown.height == 1
        # The full width, so the row checked for hidden controls is all of it.
        assert shown.width == body_region.width
        # It overlays the body's last row rather than following it.
        assert shown.bottom == body_region.bottom
        assert (body_region, pane_regions) == fitted
        assert focusable_beneath(screen, alert) == set()

        release.set()
        await wait_until(lambda: not alert.has_class("-visible"))
        assert await settled(pilot, geometry, "the hidden alert") == fitted


@pytest.mark.asyncio
async def test_pull_requests_pane_scrolls_vertically_and_horizontally_at_narrow_width() -> (
    None
):
    pull_requests = tuple(
        factories.pull_request(
            number,
            title=f"A deliberately long Pull Request title number {number}",
        )
        for number in range(1, 13)
    )
    app = dashboard_app(
        SequenceCollector(
            workspace_snapshot(
                issue("test/repo#1", "First"), pull_requests=pull_requests
            )
        ),
        refresh_seconds=0,
    )

    async with app.run_test(size=(60, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        pane = app.query_screen.pull_requests_pane()

        assert pane.count == 12
        assert (
            pane.region.width == app.query_screen.query_one("#query-body").region.width
        )
        assert pane.table.show_vertical_scrollbar
        assert pane.table.show_horizontal_scrollbar
        assert app.query_screen.query_one("#issues-pane").region.height >= 6


@pytest.mark.asyncio
async def test_pull_requests_keep_their_eight_record_ceiling_when_wide() -> None:
    pull_requests = tuple(
        factories.pull_request(number, title=f"Pull Request {number}")
        for number in range(1, 13)
    )
    app = dashboard_app(
        SequenceCollector(
            workspace_snapshot(
                issue("test/repo#1", "First"), pull_requests=pull_requests
            )
        ),
        refresh_seconds=0,
    )

    async with app.run_test(size=(200, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        pane = app.query_screen.pull_requests_pane()
        await wait_until(lambda: pane.table.show_vertical_scrollbar)

        assert pane.count == 12
        assert pane.content_height_cap == 8
        assert pane.table.size.height == 1 + 8
        assert not pane.table.show_horizontal_scrollbar
        assert app.query_screen.query_one("#issues-pane").region.height >= 6


@pytest.mark.asyncio
async def test_panes_stack_full_width_at_every_breakpoint() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First"))),
        refresh_seconds=0,
    )

    async with app.run_test(size=(80, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.pause()
        assert app.screen.has_class("-compact")
        sessions = prepare_pane(app, "sessions-pane")
        worktrees = prepare_pane(app, "worktrees-pane")
        sessions.show_rows(list_rows(12, prefix="session"))
        worktrees.show_rows(
            list_rows(2, prefix="/very/long/path/to/a/linked/worktree/checkout/name")
        )
        # The Sessions pane growing past its three-row empty frame is the
        # first of the frames that fit both panes to their records.
        await wait_until(lambda: sessions.region.height > 3)
        await settle_screen(app, pilot, "the compact Dashboard")
        body = app.query_one("#body")
        assert sessions.region.width == worktrees.region.width == body.region.width
        assert sessions.region.bottom <= worktrees.region.y
        assert sessions.region.height == pane_chrome(sessions) + 12
        assert worktrees.region.height == pane_chrome(worktrees) + 2
        assert not app.dashboard.query("#issues-pane")

        await pilot.resize_terminal(120, 50)
        await wait_until(lambda: app.screen.has_class("-wide"))
        await wait_until(lambda: sessions.region.width == body.region.width)
        await settle_screen(app, pilot, "the wide Dashboard")
        await show_query_peer(app, pilot)
        await settle_screen(app, pilot, "the wide query peer")
        assert_panes_stack_above_full_width_issues_pane(app)
        assert sessions.region.height == pane_chrome(sessions) + 12
        assert worktrees.region.height == pane_chrome(worktrees) + 2


@pytest.mark.asyncio
async def test_panes_yield_height_before_the_issue_table_loses_its_minimum() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First"))),
        refresh_seconds=0,
    )

    # The Pull Requests cap shrinks before the Issue pane loses its minimum.
    async with app.run_test(size=(80, 25)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        pull_requests = app.query_screen.pull_requests_pane()
        pull_requests.show_rows(list_rows(12, prefix="pull-request"))
        issues_pane = app.query_screen.query_one("#issues-pane")
        footer = app.query_screen.query_one(Footer)

        def pull_requests_fit() -> tuple[int, Region, Region]:
            return pull_requests.content_height_cap, issues_pane.region, footer.region

        # The scrollbar appears on the frame the records land, before the
        # panes are fitted to them: a cap read then is a passing value, which
        # the resize below can fail to shrink below.
        await wait_until(lambda: pull_requests.table.show_vertical_scrollbar)
        initial_cap, issues_region, footer_region = await settled(
            pilot, pull_requests_fit, "the Pull Requests cap at 25 rows"
        )
        assert issues_region.height >= 6
        assert issues_region.bottom <= footer_region.y
        assert pull_requests.table.show_vertical_scrollbar

        await pilot.resize_terminal(80, 19)
        await wait_until(lambda: pull_requests.content_height_cap < initial_cap)
        cap, issues_region, footer_region = await settled(
            pilot, pull_requests_fit, "the Pull Requests cap at 19 rows"
        )
        assert cap < initial_cap
        assert issues_region.height >= 6
        assert issues_region.bottom <= footer_region.y


@pytest.mark.asyncio
async def test_an_issue_pane_below_its_minimum_collapses_to_its_frame() -> None:
    """A body too short for the Issue pane's minimum drops its contents whole.

    The pane's frame would clip the filter bar and the table anyway. Hiding
    them keeps every focus path off them: Textual's focus chain, and the
    peer's own table cycle that `Tab` and `Down` at a boundary take, so
    `Enter` never opens an Issue a person could not see.
    """
    snapshot = workspace_snapshot(
        issue("test/repo#1", "First"),
        pull_requests=(factories.pull_request(1), factories.pull_request(2)),
    )
    app = dashboard_app(SequenceCollector(snapshot), refresh_seconds=0)

    async with app.run_test(size=(120, 30)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        screen = await show_query_peer(app, pilot)
        issues_pane = screen.query_one("#issues-pane")
        issues = screen.issue_table()
        pull_requests = screen.pull_requests_pane().table
        contents = (screen.issue_filter_bar, issues)
        issue_focus = {"issue-search", "issue-state", "issues"}

        def focusable() -> set[str | None]:
            return {widget.id for widget in screen.focus_chain}

        issues.focus()
        await wait_until(lambda: issues.has_focus)

        # One row short: the Pull Requests pane is already a bare frame.
        await pilot.resize_terminal(120, 11)
        await wait_until(lambda: not any(widget.display for widget in contents))
        await settle_screen(app, pilot, "the collapsed Issue pane")
        assert issues_pane.region.height == 5
        assert not focusable() & issue_focus
        assert not issues.has_focus

        pull_requests.focus()
        await wait_until(lambda: pull_requests.has_focus)
        for key in ("tab", "down", "down", "down", "shift+tab", "enter"):
            await pilot.press(key)
            await pilot.pause()
            # The only shown table keeps focus rather than losing it.
            assert pull_requests.has_focus, key
        assert current_screen(app) is screen

        await pilot.resize_terminal(120, 12)
        await wait_until(lambda: all(widget.display for widget in contents))
        await settle_screen(app, pilot, "the Issue pane at its minimum")
        assert issues_pane.region.height == 6
        assert focusable() >= issue_focus
        await pilot.press("tab")
        await wait_until(lambda: issues.has_focus)


def column_widths(table: DataTable[Any]) -> list[int]:
    return [column.get_render_width(table) for column in table.columns.values()]


@pytest.mark.asyncio
async def test_issue_table_spreads_its_columns_to_the_pane_edge() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First"))),
        refresh_seconds=0,
    )

    async with app.run_test(size=(160, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        issues = app.query_screen.query_one("#issues", DataTable)
        await wait_until(
            lambda: sum(column_widths(issues)) == issues.scrollable_content_region.width
        )
        columns = list(issues.columns.values())
        assert all(not column.auto_width for column in columns)
        shares = {
            str(column.key.value): column.width - column.content_width
            for column in columns
        }
        # Every column keeps its content; the surplus goes in proportion to
        # it, except the one-glyph icon columns, which opt out.
        assert min(shares.values()) >= 0
        assert shares["issue_state"] == shares["agent_state"] == 0
        assert shares["title"] > shares["agent_state"] > 0 or shares["title"] > 0
        for column in columns:
            for other in columns:
                if column.content_width < other.content_width:
                    assert shares[str(column.key.value)] <= shares[str(other.key.value)]

        # The list panes stay content-sized.
        sessions = prepare_pane(app, "sessions-pane")
        sessions.show_rows(list_rows(2, prefix="session"))
        list_tables = [
            app.query_one(f"#{table_id}", DataTable)
            for table_id in ("sessions", "worktrees", "branches")
        ]
        # A table measures the columns of new records while it is idle, which
        # can come a frame or more after the records land.
        fits = await settled(
            pilot,
            lambda: [
                (column_widths(table), table.scrollable_content_region.width)
                for table in list_tables
            ],
            "the list panes' columns",
        )
        for table, (widths, visible) in zip(list_tables, fits, strict=True):
            assert not table.ordered_columns[0].auto_width
            assert all(column.auto_width for column in table.ordered_columns[1:])
            assert sum(widths) < visible

        # Too narrow to spread: the columns are their content and the table
        # scrolls sideways instead of squeezing anything.
        await pilot.resize_terminal(30, 50)
        await wait_until(
            lambda: all(column.auto_width for column in issues.ordered_columns[1:])
        )
        widths, visible = await settled(
            pilot,
            lambda: (column_widths(issues), issues.scrollable_content_region.width),
            "the Issue table's columns at 30 cells",
        )
        assert sum(widths) > visible

        await pilot.resize_terminal(160, 50)
        await wait_until(
            lambda: sum(column_widths(issues)) == issues.scrollable_content_region.width
        )

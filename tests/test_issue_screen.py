"""The full-screen Issue view, its metadata, the column editor and Legend."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from rich.text import Text
from textual.containers import VerticalScroll
from textual.content import Content
from textual.dom import DOMNode
from textual.style import Style
from textual.widget import Widget
from textual.widgets import DataTable, Input, Markdown, Static

from app_harness import (
    NOW,
    SequenceCollector,
    await_screen,
    dashboard_app,
    first_load_landed,
    footer_showing,
    issue,
    issue_metadata_text,
    issue_rows,
    observation_landed,
    open_issue_view,
    pane_title,
    serve_snapshot,
    settle_screen,
    show_issue_states,
    show_query_peer,
    with_first_project_snapshot,
    workspace_snapshot,
)
from dashpot.core.issue_profile import IssueProfile, MarkdownIssueOrigin
from dashpot.core.model import AgentRun, IssueActivity, LinkedPullRequest
from dashpot.observation.issue_list import IssueListQuery, row_key, row_open_blockers
from dashpot.ui.app import DashpotApp, current_screen, legend_keys
from dashpot.ui.column_editor import IssueColumnEditor
from dashpot.ui.detail_fields import DetailFields, detail_items_text
from dashpot.ui.glyphs import (
    DONE_COLORS,
    GOOD_COLORS,
    MUTED_COLORS,
    SESSION_STATE_GLYPHS,
)
from dashpot.ui.issue_table import COLUMN_SPECS
from dashpot.ui.issue_view import (
    IssueScreen,
    issue_byline,
    issue_location,
    issue_metadata_items,
    issue_state_class,
)
from dashpot.ui.key_actions import DEFAULT_KEYS
from dashpot.ui.legend import LEGEND, LegendScreen, legend_glyphs, section_heading
from dashpot.ui.list_pane import ISSUE_PANE_LABEL
from dashpot.ui.marked_widgets import MarkedSelectionList
from dashpot.ui.panes import LIST_PANE_SPECS
from helpers import required, settled, wait_until


@pytest.mark.parametrize(
    ("state", "reason", "state_class", "dark_color", "light_color", "block_colors"),
    [
        ("open", None, "-issue-open", "#238636", "#1f883d", GOOD_COLORS),
        ("closed", "completed", "-issue-completed", "#8957e5", "#8250df", DONE_COLORS),
        (
            "closed",
            "not-planned",
            "-issue-not-planned",
            "#656c76",
            "#59636e",
            MUTED_COLORS,
        ),
        (
            "closed",
            "duplicate",
            "-issue-duplicate",
            "#656c76",
            "#59636e",
            MUTED_COLORS,
        ),
    ],
)
@pytest.mark.asyncio
async def test_issue_view_tracks_github_issue_state_colors(
    state: str,
    reason: str | None,
    state_class: str,
    dark_color: str,
    light_color: str,
    block_colors: tuple[str, str],
) -> None:
    selected_issue = issue(
        "test/repo#1",
        "Stateful",
        state=state,
        stateReason=reason,
        closedAt=NOW if state == "closed" else None,
    )
    app = dashboard_app(SequenceCollector(workspace_snapshot(selected_issue)))

    async with app.run_test(size=(120, 36)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        await show_issue_states(app, "all")
        await pilot.pause()
        table = app.query_screen.query_one("#issues", DataTable)
        issue_key = row_key("issue", selected_issue.id)
        state_cell = table.get_cell(issue_key, "issue_state")
        assert isinstance(state_cell, Text)
        assert state_cell.plain == "■"
        assert str(state_cell.style) == block_colors[1]

        view = await open_issue_view(app, pilot)
        body = view.query_one("#issue-view-body")
        metadata = view.query_one("#issue-view-metadata")

        assert issue_state_class(selected_issue) == state_class
        assert view.query_one("#issue-view").has_class(state_class)
        # Both border lines carry the state colour: in full on the focused
        # pane and dimmed on the other, so focus still reads without a bar.
        assert body.has_focus
        assert border_color(body) == dark_color
        assert body.styles.border_top[1].a == 1
        assert border_color(metadata) == dark_color
        assert 0 < metadata.styles.border_top[1].a < 1
        # The titles keep the ordinary text colour, and the State value is a
        # chip on the state colour.
        for pane in (body, metadata):
            assert pane.styles.border_title_color.a == 1
            assert pane.styles.border_title_color.hex.casefold() != dark_color
        assert state_chip_background(view) == dark_color
        assert state_chip_text(view).startswith(state)

        await pilot.press("tab")
        assert metadata.has_focus
        assert border_color(metadata) == dark_color
        assert metadata.styles.border_top[1].a == 1
        assert 0 < body.styles.border_top[1].a < 1

        app.theme = "textual-light"
        await wait_until(lambda: border_color(metadata) == light_color)

        assert border_color(body) == light_color
        assert state_chip_background(view) == light_color
        light_state_cell = table.get_cell(issue_key, "issue_state")
        assert isinstance(light_state_cell, Text)
        assert light_state_cell.plain == "■"
        assert str(light_state_cell.style) == block_colors[0]


def border_color(pane: Widget) -> str:
    """The pane's border colour without its alpha."""
    return pane.styles.border_top[1].hex.casefold()[:7]


def state_chip(view: DOMNode) -> Text:
    row = next(
        row
        for row in view.query_one("#issue-view-metadata", DetailFields).rows
        if row.item.label == "State"
    )
    assert isinstance(row.item.value, Text)
    return row.item.value


def state_chip_text(view: DOMNode) -> str:
    return state_chip(view).plain.strip()


def state_chip_background(view: DOMNode) -> str:
    return str(state_chip(view).style).casefold().split(" on ")[1]


@pytest.mark.asyncio
async def test_issue_view_color_follows_the_opened_issue() -> None:
    open_issue = issue("test/repo#1", "Open")
    completed_issue = issue(
        "test/repo#2",
        "Completed",
        state="closed",
        stateReason="completed",
        closedAt=NOW,
    )
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(open_issue, completed_issue))
    )

    async with app.run_test(size=(120, 36)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        await show_issue_states(app, "all")
        await pilot.pause()

        app.query_screen.open_issue(row_key("issue", open_issue.id))
        screen = await await_screen(app, IssueScreen)
        await pilot.pause()
        view = screen.query_one("#issue-view")
        assert view.has_class("-issue-open")
        assert border_color(screen.query_one("#issue-view-body")) == "#238636"

        await pilot.press("escape")
        await wait_until(lambda: not isinstance(current_screen(app), IssueScreen))
        app.query_screen.open_issue(row_key("issue", completed_issue.id))
        screen = await await_screen(app, IssueScreen)
        await pilot.pause()
        view = screen.query_one("#issue-view")
        assert view.has_class("-issue-completed")
        assert not view.has_class("-issue-open")
        assert border_color(screen.query_one("#issue-view-body")) == "#8957e5"


@pytest.mark.asyncio
async def test_column_editor_applies_visibility_and_order_without_losing_selection() -> (
    None
):
    snapshot = workspace_snapshot(
        issue("test/repo#1", "First"),
        issue("test/repo#2", "Second"),
    )
    app = dashboard_app(SequenceCollector(snapshot))

    async with app.run_test(size=(100, 30)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        table = app.query_screen.query_one("#issues", DataTable)
        selected_key = row_key("issue", "I_test/repo#2")
        table.move_cursor(row=table.get_row_index(selected_key), animate=False)
        await wait_until(
            lambda: (
                app.query_screen.issue_table_controller.selected_row_key == selected_key
            )
        )

        table.focus()
        await pilot.press("c")
        editor = await await_screen(app, IssueColumnEditor)
        await settle_screen(app, pilot, "the column editor")
        selections = editor.query_one("#column-editor-list", MarkedSelectionList)
        selected_line = selections.render_line(editor.column_order.index("title"))
        unselected_line = selections.render_line(editor.column_order.index("project"))
        assert selected_line.text.startswith("▐X▌")
        assert unselected_line.text.startswith("▐ ▌")
        assert (
            required(list(selected_line)[1].style).color
            == required(list(unselected_line)[1].style).color
        )
        selections.select("project")
        selections.highlighted = editor.column_order.index("last_action")
        assert await pilot.click("#column-up")
        await pilot.pause()
        assert await pilot.click("#column-apply")
        await pilot.pause()

        assert app.query_screen.issue_table_controller.issue_view.columns == (
            "agent_state",
            "issue_state",
            "number",
            "title",
            "waiting_on",
            "priority",
            "last_action",
            "labels",
            "project",
        )
        # WAITING ON stays chosen, but no row waits, so the table leaves it out.
        assert [key.value for key in table.columns] == [
            key
            for key in app.query_screen.issue_table_controller.issue_view.columns
            if key != "waiting_on"
        ]
        assert app.query_screen.issue_table_controller.selected_row_key == selected_key
        selected = table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
        assert selected == selected_key


def test_issue_byline_frames_the_issue_as_opened_by_its_author() -> None:
    now = datetime(2026, 8, 29, 5, 33, 4, tzinfo=UTC)
    selected_issue = issue(
        "test/repo#12",
        "Byline",
        createdAt="2026-08-26T05:33:04Z",
    )

    assert issue_byline(selected_issue, now=now) == "opened 3d ago by ned2"

    anonymous_issue = issue(
        "test/repo#12",
        "Byline",
        author=None,
        createdAt="2026-08-29T05:20:00Z",
    )

    assert issue_byline(anonymous_issue, now=now) == "opened 13m ago"


def test_issue_location_is_the_url_or_the_local_file_line() -> None:
    hosted = issue("test/repo#12", "Hosted")
    assert hosted.location.kind == "github"
    assert issue_location(hosted) == hosted.location.url

    local = issue(
        "test/repo#13",
        "Local",
        location={"kind": "markdown", "path": "TASKS.md", "line": 7},
    )
    assert issue_location(local) == "TASKS.md:7"


def test_issue_metadata_excludes_labels_used_as_priority() -> None:
    selected_issue = issue(
        "test/repo#1",
        "First",
        labels=[
            "bug",
            "priority/p0",
            "priority/p1",
            "priority/p2",
            "priority/p3",
            "critical",
            "high",
            "medium",
            "low",
        ],
    )
    context = issue_rows(workspace_snapshot(selected_issue)).rows[0]

    detail = issue_metadata_text(context)

    assert "Priority: P0" in detail
    assert "Labels: bug" in detail
    assert "priority/" not in detail
    assert "critical" not in detail
    assert "high" not in detail
    assert "medium" not in detail
    assert "low" not in detail
    # Without a recognized label the priority is absent, never a default.
    unprioritised = issue(
        "test/repo#2",
        "Second",
        labels=["bug"],
    )
    context = issue_rows(workspace_snapshot(unprioritised)).rows[0]

    assert "Priority: -" in issue_metadata_text(context)


def detail_plain(root: DOMNode, selector: str) -> str:
    return root.query_one(selector, DetailFields).plain


@pytest.mark.asyncio
async def test_issue_view_uses_one_current_store_projection() -> None:
    selected_issue = issue("test/repo#1", "First")
    snapshot = workspace_snapshot(selected_issue)
    app = dashboard_app(SequenceCollector(snapshot))
    observed_run = AgentRun(
        id="codex-session:current",
        harness="codex",
        process_or_session="current",
        state="running",
        observation_target="/repo",
        observation_project_id="project:test-repo",
        branch="issue/current",
        issue_id=selected_issue.id,
        issue_reference_hint=selected_issue.reference,
    )

    async with app.run_test(size=(80, 24)) as pilot:
        selected_key = row_key("issue", selected_issue.id)
        await wait_until(
            lambda: (
                app.query_screen.issue_table_controller.selected_row_key == selected_key
            )
        )
        await pilot.pause()

        app.store.replace_agent_runs(
            [observed_run], {selected_issue.id: [observed_run.id]}
        )
        app.query_screen.open_issue(selected_key)
        screen = await await_screen(app, IssueScreen)
        await pilot.pause()

        assert "codex-session:current (running, issue/current)" in detail_plain(
            screen, "#issue-view-metadata"
        )


def _issue_view_app(
    *issues: IssueProfile, runs: list[AgentRun] | None = None
) -> DashpotApp:
    return dashboard_app(SequenceCollector(workspace_snapshot(*issues, runs=runs)))


@pytest.mark.asyncio
async def test_enter_opens_the_issue_view_and_escape_restores_the_table() -> None:
    first = issue("test/repo#1", "First")
    second = issue(
        "test/repo#2",
        "Second",
        body=(
            "# Heading\n\nSome *emphasis* and a [link](https://example.test).\n\n"
            "- one\n- two\n"
        ),
    )
    app = _issue_view_app(first, second)

    async with app.run_test(size=(120, 36)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        table = app.query_screen.query_one("#issues", DataTable)
        search = app.query_screen.query_one("#issue-search", Input)
        selected_key = row_key("issue", second.id)
        table.focus()
        await pilot.pause()
        table.move_cursor(row=table.get_row_index(selected_key), animate=False)
        await wait_until(
            lambda: (
                app.query_screen.issue_table_controller.selected_row_key == selected_key
            )
        )
        search.value = "s"
        await pilot.pause()
        table.focus()

        view = await open_issue_view(app, pilot)
        assert not view.query("#issue-view-title")
        # One heading line: where the Issue lives pushed left, and when it
        # was opened pushed right.
        location_widget = view.query_one("#issue-view-location", Static)
        subtitle_widget = view.query_one("#issue-view-subtitle", Static)
        assert second.location.kind == "github"
        assert str(location_widget.render()) == second.location.url
        subtitle = str(subtitle_widget.render())
        assert subtitle.startswith("opened ")
        assert subtitle.endswith(" by ned2")
        assert " · " not in subtitle
        assert subtitle_widget.styles.text_align == "right"
        assert subtitle_widget.styles.text_style.italic
        heading = view.query_one("#issue-view-heading")
        assert heading.region.height == 1
        assert location_widget.region.y == subtitle_widget.region.y
        assert location_widget.region.x == heading.region.x
        assert location_widget.region.right <= subtitle_widget.region.x
        assert subtitle_widget.region.right == heading.region.right
        markdown = view.query_one("#issue-view-markdown", Markdown)
        assert markdown.region.y == heading.region.bottom
        assert markdown.query("MarkdownH1")
        assert markdown.query("MarkdownBulletList")
        assert not view.query_one("#issue-view-empty").display
        # Both panes share the main screen's thin inline-title border.
        body = view.query_one("#issue-view-body")
        metadata = view.query_one("#issue-view-metadata")
        assert (
            body.styles.border_title_color
            == metadata.styles.border_title_color
            == app.query_screen.query_one("#issues-pane").styles.border_title_color
        )
        assert body.styles.border_top[0] == metadata.styles.border_top[0] == "round"
        assert not view.stacked

        await pilot.press("escape")
        await wait_until(lambda: not isinstance(current_screen(app), IssueScreen))
        assert app.query_screen.issue_table_controller.selected_row_key == selected_key
        # Typed but unsubmitted text is still there to submit or clear.
        assert app.query_screen.query_one("#issue-search", Input).value == "s"
        assert app.queries.navigation["issues"].request.query == ""
        assert table.cursor_row == table.get_row_index(selected_key)
        assert table.has_focus


# Opening an Issue resolves the identities it relates to, and the view
# updates its panes when they land; the chrome its mount set must survive that.
@pytest.mark.asyncio
async def test_the_issue_view_keeps_its_chrome_after_its_identities_resolve() -> None:
    app = _issue_view_app(issue("test/repo#1", "First"))

    async with app.run_test(size=(70, 30)) as pilot:
        await wait_until(
            lambda: app.query_screen.issue_table_controller.selected_row_key is not None
        )
        view = await open_issue_view(app, pilot)
        body = view.query_one("#issue-view-body")
        metadata = view.query_one("#issue-view-metadata")

        assert body.has_focus
        assert pane_title(view, "#issue-view-body") == "#1: First"
        assert pane_title(view, "#issue-view-metadata") == "DETAILS"
        # Focus is cued by the border colour rather than a heavier bar.
        assert body.styles.border_top[1] != metadata.styles.border_top[1]
        await pilot.press("tab")
        assert metadata.has_focus
        assert metadata.styles.border_top[1] != body.styles.border_top[1]
        await pilot.press("shift+tab")
        assert body.has_focus
        # A compact terminal stacks the details under the body.
        assert view.stacked
        await wait_until(
            lambda: metadata.region.y >= body.region.y + body.region.height
        )
        assert metadata.region.width == body.region.width


@pytest.mark.asyncio
async def test_a_newer_projection_keeps_the_pane_a_person_is_reading() -> None:
    app = _issue_view_app(issue("test/repo#1", "First"))

    async with app.run_test(size=(120, 36)) as pilot:
        await wait_until(
            lambda: app.query_screen.issue_table_controller.selected_row_key is not None
        )
        view = await open_issue_view(app, pilot)
        await pilot.press("tab")
        metadata = view.query_one("#issue-view-metadata")
        assert metadata.has_focus

        related = issue("test/repo#2", "Second")
        view.show(replace(view.context, related_issues=(related,)))
        await pilot.pause()

        # The panes are updated in place, so focus never leaves them.
        assert view.query_one("#issue-view-metadata") is metadata
        assert view.context.related_issues == (related,)
        assert metadata.has_focus
        assert pane_title(view, "#issue-view-body") == "#1: First"
        assert pane_title(view, "#issue-view-metadata") == "DETAILS"
        assert not view.stacked


LONG_BODY = "\n\n".join(f"Paragraph {number}." for number in range(80))


@pytest.mark.parametrize("body_changes", [False, True])
@pytest.mark.asyncio
async def test_a_refresh_keeps_the_place_a_person_is_reading(
    body_changes: bool,
) -> None:
    long_issue = issue(
        "test/repo#1",
        "Long",
        body=LONG_BODY,
        relationships={
            "parent": None,
            "subIssues": [f"I_child{number}" for number in range(30)],
            "blockedBy": [],
            "blocking": [],
        },
    )
    before = workspace_snapshot(long_issue)
    # The newer observation took longer, which the view never renders; a
    # changed body is rendered, and still keeps the reader's place.
    revised = (
        long_issue.model_copy(update={"body": LONG_BODY + "\n\nRevised ending."})
        if body_changes
        else long_issue
    )
    after = workspace_snapshot(revised, elapsed_ms=34)
    app = dashboard_app(SequenceCollector(before, after))

    async with app.run_test(size=(120, 24)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        view = await open_issue_view(app, pilot)
        body = view.query_one("#issue-view-body", VerticalScroll)
        metadata = view.query_one("#issue-view-metadata", DetailFields)
        markdown = view.query_one("#issue-view-markdown", Markdown)
        assert body.max_scroll_y > 20
        assert metadata.max_scroll_y > 5
        body.scroll_to(y=20, animate=False, immediate=True)
        metadata.scroll_to(y=5, animate=False, immediate=True)
        await wait_until(lambda: body.scroll_y == 20 and metadata.scroll_y == 5)
        blocks = list(markdown.children)

        serve_snapshot(app, after)
        await app.run_action("refresh")
        await wait_until(lambda: observation_landed(app, 2))
        # The next query period renders the open Issue against the newer
        # observation, as every period does once a local one has landed.
        app.timer_query_refresh()
        await wait_until(
            lambda: view.context.project.elapsed_ms == 34 and not app.queries.busy
        )
        if body_changes:
            await wait_until(
                lambda: any(
                    "Revised ending." in str(block.render())
                    for block in markdown.query("MarkdownParagraph").results(Static)
                )
            )
        await settle_screen(app, pilot, "the refreshed Issue view")
        # The body is parsed again only when it changed.
        assert (list(markdown.children) == blocks) is not body_changes

        assert current_screen(app) is view
        assert view.query_one("#issue-view-body") is body
        assert view.query_one("#issue-view-metadata") is metadata
        assert view.query_one("#issue-view-markdown") is markdown
        assert body.scroll_y == 20
        assert metadata.scroll_y == 5
        assert body.has_focus


@pytest.mark.asyncio
async def test_a_newer_projection_updates_every_pane_it_changes() -> None:
    first = issue("test/repo#1", "First")
    app = _issue_view_app(first)

    async with app.run_test(size=(120, 36)) as pilot:
        await wait_until(
            lambda: app.query_screen.issue_table_controller.selected_row_key is not None
        )
        view = await open_issue_view(app, pilot)
        assert str(
            view.query_one("#issue-view-location", Static).render()
        ) == issue_location(first)

        moved = "https://github.com/ned2/dashpot/issues/10"
        closed = issue(
            "test/repo#1",
            "Closed",
            body="  ",
            state="closed",
            stateReason="completed",
            closedAt=NOW,
            author="someone",
            location={"kind": "github", "url": moved},
        )
        view.show(replace(view.context, issue=closed))
        markdown = view.query_one("#issue-view-markdown", Markdown)
        empty = view.query_one("#issue-view-empty", Static)
        await wait_until(lambda: empty.display and not markdown.display)

        assert view.query_one("#issue-view").has_class("-issue-completed")
        assert not view.query_one("#issue-view").has_class("-issue-open")
        assert pane_title(view, "#issue-view-body") == "#1: Closed"
        assert str(view.query_one("#issue-view-location", Static).render()) == moved
        assert str(view.query_one("#issue-view-subtitle", Static).render()).endswith(
            " by someone"
        )
        assert "State: closed as completed" in detail_plain(
            view, "#issue-view-metadata"
        )

        view.show(replace(view.context, issue=first))
        await wait_until(lambda: markdown.display and not empty.display)
        assert markdown.source == first.body
        assert view.query_one("#issue-view").has_class("-issue-open")


@pytest.mark.asyncio
async def test_a_projection_after_the_view_closed_is_a_no_op() -> None:
    app = _issue_view_app(issue("test/repo#1", "First"))

    async with app.run_test(size=(120, 36)) as pilot:
        await wait_until(
            lambda: app.query_screen.issue_table_controller.selected_row_key is not None
        )
        view = await open_issue_view(app, pilot)
        await pilot.press("escape")
        await wait_until(lambda: not isinstance(current_screen(app), IssueScreen))

        # A projection landing after Escape must not touch the dismissed view.
        view.show(
            replace(view.context, issue=view.issue.model_copy(update={"title": "Late"}))
        )
        await pilot.pause()

        assert not view.is_attached
        assert not view.query("#issue-view-body")


@pytest.mark.asyncio
async def test_the_issue_view_stacks_its_details_when_the_terminal_narrows() -> None:
    app = _issue_view_app(issue("test/repo#1", "Compact"))

    async with app.run_test(size=(120, 36)) as pilot:
        await wait_until(
            lambda: app.query_screen.issue_table_controller.selected_row_key is not None
        )
        view = await open_issue_view(app, pilot)
        body = view.query_one("#issue-view-body")
        metadata = view.query_one("#issue-view-metadata")
        assert not view.stacked
        assert metadata.region.x >= body.region.right

        await pilot.resize_terminal(70, 30)

        # Stacking is decided before the details are laid out beneath the body.
        await wait_until(lambda: view.stacked)
        body_region, metadata_region = await settled(
            pilot,
            lambda: (body.region, metadata.region),
            "the stacked Issue Detail",
        )
        assert metadata_region.y >= body_region.bottom
        assert metadata_region.width == body_region.width


@pytest.mark.asyncio
async def test_issue_view_shows_an_intentional_empty_state_for_a_blank_body() -> None:
    blank = issue(
        "test/repo#1",
        "Blank",
        body="   \n",
    )
    app = _issue_view_app(blank)

    async with app.run_test(size=(120, 36)) as pilot:
        await wait_until(
            lambda: (
                app.query_screen.issue_table_controller.selected_row_key
                == row_key("issue", blank.id)
            )
        )
        view = await open_issue_view(app, pilot)
        assert not view.query_one("#issue-view-markdown").display
        assert view.query_one("#issue-view-empty").display
        assert (
            str(view.query_one("#issue-view-empty", Static).render())
            == "This Issue has no description."
        )


@pytest.mark.asyncio
async def test_issue_view_does_nothing_without_an_issue_row() -> None:
    app = _issue_view_app()

    async with app.run_test(size=(120, 36)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        assert app.query_screen.issue_table_controller.selected_row_key is None
        app.query_screen.issue_table().focus()
        await pilot.press("enter")
        await pilot.pause()
        assert not isinstance(current_screen(app), IssueScreen)


@pytest.mark.asyncio
async def test_refresh_while_the_issue_view_is_open_reaches_both_screens() -> None:
    before = workspace_snapshot(issue("test/repo#1", "Before"))
    after = workspace_snapshot(
        issue("test/repo#1", "Renamed"), issue("test/repo#2", "Arrived")
    )
    app = dashboard_app(SequenceCollector(before, after))

    async with app.run_test(size=(120, 36)) as pilot:
        await wait_until(
            lambda: app.query_screen.issue_table_controller.selected_row_key is not None
        )
        view = await open_issue_view(app, pilot)
        assert view.issue.title == "Before"

        serve_snapshot(app, after)
        await app.run_action("refresh")
        await wait_until(
            lambda: app.query_screen.query_one("#issues", DataTable).row_count == 2
        )
        assert current_screen(app) is view
        # The open Issue follows the page it came from.
        await wait_until(lambda: view.issue.title == "Renamed")

        await pilot.press("escape")
        await wait_until(lambda: not isinstance(current_screen(app), IssueScreen))
        assert app.query_screen.query_one("#issues", DataTable).row_count == 2


def test_issue_metadata_names_each_related_issue_with_its_state() -> None:
    open_blocker = issue("test/repo#1", "Schema")
    closed_blocker = issue(
        "test/repo#2",
        "Parser",
        state="closed",
        stateReason="completed",
        closedAt="2026-08-27T00:00:00Z",
    )
    blocked = issue("test/repo#4", "Report")
    subject = issue(
        "test/repo#3",
        "Migrate",
        relationships={
            "parent": None,
            "subIssues": [],
            "blockedBy": [open_blocker.id, closed_blocker.id, "I_elsewhere"],
            "blocking": [blocked.id],
        },
    )
    snapshot = workspace_snapshot(open_blocker, closed_blocker, blocked, subject)
    context = next(
        row
        for row in issue_rows(snapshot, IssueListQuery(lifecycle="all")).rows
        if row.issue.id == subject.id
    )

    lines = detail_items_text(issue_metadata_items(context)).splitlines()
    related = lines[lines.index("Relationships:") + 1 : lines.index("Agent sessions:")]

    # A blocker Dashpot does not hold is named by its identity alone.
    assert related == [
        "  Blocked by: I_elsewhere",
        "  Blocked by: #1 Schema (open)",
        "  Blocked by: #2 Parser (closed)",
        "  Blocking: #4 Report (open)",
    ]


@pytest.mark.parametrize("kind", ["markdown", "github"])
def test_a_local_issue_is_also_blocked_by_one_only_the_blocking_issue_names(
    kind: str,
) -> None:
    nothing = {"parent": None, "subIssues": [], "blockedBy": [], "blocking": []}
    subject = issue(
        "test/repo#3",
        "Migrate",
        relationships=nothing | {"blockedBy": ["I_test/repo#2"]},
    )
    if kind == "markdown":
        subject = subject.model_copy(
            update={"origin": MarkdownIssueOrigin(kind="markdown")}
        )
    # Both blockers name the subject, which names only the second in return.
    first, second = (
        issue(
            f"test/repo#{number}",
            title,
            relationships=nothing | {"blocking": [subject.id]},
        )
        for number, title in ((1, "Schema"), (2, "Parser"))
    )
    rows = issue_rows(workspace_snapshot(first, second, subject)).rows
    [context] = [row for row in rows if row.issue.id == subject.id]
    assert len(row_open_blockers(context) or ()) == 2

    lines = detail_items_text(issue_metadata_items(context)).splitlines()

    named = [line for line in lines if "Blocked by" in line]
    # GitHub keeps both sides in step, so its Issue's own profile is the whole.
    assert named == [
        *(["  Blocked by: #1 Schema (open)"] if kind == "markdown" else []),
        "  Blocked by: #2 Parser (open)",
    ]


def test_issue_metadata_covers_the_profile_and_marks_absent_values() -> None:
    now = datetime(2026, 8, 29, 12, 0, tzinfo=UTC)
    parent = issue("test/repo#1", "Parent")
    child = issue(
        "test/repo#2",
        "Child",
        relationships={
            "parent": parent.id,
            "subIssues": [],
            "blockedBy": ["I_elsewhere"],
            "blocking": [],
        },
        labels=["priority/p1", "bug"],
        assignees=["ned2"],
        createdAt="2026-08-26T12:00:00Z",
        updatedAt="2026-08-29T11:30:00Z",
    )
    run = AgentRun(
        id="run-1",
        harness="codex",
        process_or_session="1",
        state="running",
        observation_target="/repo",
        observation_project_id="project:test-repo",
        branch="feature/child",
        issue_id=child.id,
        issue_reference_hint=None,
    )
    snapshot = workspace_snapshot(parent, child, runs=[run])
    snapshot = snapshot.model_copy(
        update={"issue_runs": {**snapshot.issue_runs, child.id: (run.id,)}}
    )
    snapshot = with_first_project_snapshot(
        snapshot,
        issue_activity={
            child.id: IssueActivity(
                comment_count=2,
                linked_pull_requests=[
                    LinkedPullRequest(
                        number=9,
                        url="https://github.com/test/repo/pull/9",
                        state="merged",
                    )
                ],
                unlisted_pull_request_count=2,
            )
        },
    )
    context = next(row for row in issue_rows(snapshot).rows if row.issue is child)

    text = detail_items_text(issue_metadata_items(context, now=now))

    assert text == "\n".join(
        [
            "State: open",
            "Author: ned2",
            "Assignees: ned2",
            "Labels: bug",
            "Priority: P1",
            "Type: Feature",
            "Milestone: v1",
            "Created: 2026-08-26 (3d ago)",
            "Updated: 2026-08-29 (30m ago)",
            "Closed: -",
            "Comments: 2",
            "Pull requests:",
            "  #9 merged https://github.com/test/repo/pull/9",
            "  and 2 more",
            "Relationships:",
            "  Parent: #1 Parent (open)",
            "  Blocked by: I_elsewhere",
            "Agent sessions:",
            "  run-1 (running, feature/child)",
        ]
    )

    bare = issue(
        "test/repo#3",
        "Bare",
        author=None,
        issueType=None,
        milestone=None,
        labels=[],
        relationships={
            "parent": None,
            "subIssues": [],
            "blockedBy": [],
            "blocking": [],
        },
        state="closed",
        stateReason="not-planned",
        closedAt="2026-08-29T11:00:00Z",
    )
    # Observed with no comments and no Linked Pull Requests.
    observed = with_first_project_snapshot(
        workspace_snapshot(bare), issue_activity={bare.id: IssueActivity()}
    )
    bare_context = issue_rows(observed, IssueListQuery(lifecycle="closed")).rows[0]

    bare_text = detail_items_text(issue_metadata_items(bare_context, now=now))

    assert "State: closed as not-planned" in bare_text
    assert "Author: -" in bare_text
    assert "Assignees: unassigned" in bare_text
    assert "Labels: -" in bare_text
    assert "Type: -\nMilestone: -" in bare_text
    assert "Closed: 2026-08-29 (1h ago)" in bare_text
    assert (
        "Comments: 0\nPull requests:\n  -\nRelationships:\n  -\nAgent sessions:\n  -"
    ) in bare_text


def test_issue_view_renders_labels_as_tracker_coloured_chips() -> None:
    labelled = issue(
        "test/repo#1",
        "Labelled",
        labels=["bug", "priority/p1"],
    )
    snapshot = with_first_project_snapshot(
        workspace_snapshot(labelled), label_colors={"bug": "d73a4a"}
    )
    context = issue_rows(snapshot).rows[0]

    items = issue_metadata_items(context)
    labels = next(item for item in items if item.label == "Labels")
    assert isinstance(labels.value, Text)
    assert labels.value.plain == " bug "
    assert [str(span.style) for span in labels.value.spans] == ["#ffffff on #d73a4a"]
    assert "Labels: bug" in detail_items_text(items)


@pytest.mark.asyncio
async def test_question_mark_opens_the_legend_and_escape_closes_it() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First")))
    )

    async with app.run_test(size=(100, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        await footer_showing(app, {"question_mark"})

        await pilot.press("question_mark")
        screen = await await_screen(app, LegendScreen)
        headings = [
            str(heading.render()) for heading in screen.query(".legend-heading")
        ]
        assert headings[:2] == ["STATUS BAR · freshness", "SESSIONS · ◈"]
        assert headings[: len(LEGEND)] == [
            section_heading(section) for section in LEGEND
        ]
        # The keys follow the Glyphs, grouped by where they are pressed.
        assert headings[len(LEGEND) :] == [
            f"KEYS · {group.label}" for group in legend_keys()
        ]
        assert headings[len(LEGEND)] == "KEYS · global"
        rendered = "\n".join(
            str(section.render()) for section in screen.query(".legend-section")
        )
        for glyph in legend_glyphs():
            assert glyph.symbol in rendered
            assert glyph.meaning in rendered
        keys = rendered.splitlines()
        assert any(line.startswith("?") and line.endswith("Legend") for line in keys)
        assert any(line.startswith("q") and line.endswith("Quit") for line in keys)
        # A dashboard key proves the screen's bindings reach the Legend too.
        assert any(line.startswith("o") and line.endswith("Lifecycle") for line in keys)
        # A colour-bearing Glyph shows the swatch the cell would.
        asking = SESSION_STATE_GLYPHS["asking"]
        sessions_index = next(
            index for index, section in enumerate(LEGEND) if asking in section.glyphs
        )
        sessions = screen.query_one(f"#legend-section-{sessions_index}", Static)
        content = sessions.render()
        assert isinstance(content, Content)
        span_style = content.spans[0].style
        assert isinstance(span_style, Style)
        swatch = span_style.foreground
        assert swatch is not None
        assert swatch.hex6.casefold() == asking.style(dark=app.current_theme.dark)

        # A second ? is absorbed by the Legend rather than stacking another.
        await pilot.press("question_mark")
        await wait_until(lambda: not isinstance(current_screen(app), LegendScreen))
        await pilot.press("question_mark")
        await wait_until(lambda: isinstance(current_screen(app), LegendScreen))
        await pilot.press("escape")
        await wait_until(lambda: not isinstance(current_screen(app), LegendScreen))
        assert app.query_one("#sessions", DataTable).has_focus


@pytest.mark.asyncio
async def test_the_legend_scrolls_through_every_column_description() -> None:
    """The keyboard reads every column's help without a mouse to hover with."""
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First")))
    )

    async with app.run_test(size=(100, 30)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        await pilot.press("question_mark")
        screen = await await_screen(app, LegendScreen)
        # The Legend mounts before it is laid out, and its scroll extent
        # with it.
        await settle_screen(app, pilot, "the Legend")
        dialog = screen.query_one("#legend-dialog", VerticalScroll)
        sections = list(screen.query(".legend-section"))
        rendered = [str(section.render()) for section in sections]

        # Every column of every pane, shown or not, is explained in its own
        # section under its pane and column, as its header tooltip is.
        for pane, columns in (
            *((spec.label, spec.columns) for spec in LIST_PANE_SPECS),
            (ISSUE_PANE_LABEL, COLUMN_SPECS),
        ):
            for column in columns:
                index = LEGEND.index(
                    next(
                        section
                        for section in LEGEND
                        if section.pane == pane and section.column == column.label
                    )
                )
                assert rendered[index].endswith(
                    DEFAULT_KEYS.fill(required(column.description))
                ), (
                    pane,
                    column.label,
                )
        # More than fits, so the dialog scrolls; End reaches the keys at the
        # bottom and Home returns to the first pane.
        assert dialog.has_focus
        assert dialog.max_scroll_y > 0
        assert dialog.scroll_y == 0
        await pilot.press("end")
        await wait_until(lambda: dialog.scroll_y == dialog.max_scroll_y)
        last = screen.query(".legend-heading").last()
        assert str(last.render()).startswith("KEYS")
        assert last.region.y < dialog.region.bottom
        await pilot.press("home")
        await wait_until(lambda: dialog.scroll_y == 0)
        await pilot.press("escape")
        await wait_until(lambda: not isinstance(current_screen(app), LegendScreen))


@pytest.mark.asyncio
async def test_dashboard_keys_are_not_on_the_issue_views_binding_chain() -> None:
    app = dashboard_app(
        SequenceCollector(
            workspace_snapshot(
                issue("test/repo#1", "First"), issue("test/repo#2", "Second")
            )
        )
    )

    async with app.run_test(size=(100, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        lifecycle = app.query_screen.list_queries.issues.lifecycle
        app.query_screen.issue_table().focus()
        await pilot.press("enter")
        await wait_until(lambda: isinstance(current_screen(app), IssueScreen))

        for key in ("c", "slash", "o", "enter"):
            await pilot.press(key)
            await pilot.pause()

        # Peer keys live on the covered query screen, so they are never
        # dispatched here: no editor stacked over the Issue view, the search not
        # focused, its state filter unchanged.
        assert isinstance(current_screen(app), IssueScreen)
        assert not app.query_screen.query_one("#issue-search", Input).has_focus
        assert app.query_screen.list_queries.issues.lifecycle == lifecycle
        assert len(app.screen_stack) == 2


@pytest.mark.asyncio
async def test_legend_is_reachable_from_the_issue_view() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First")))
    )

    async with app.run_test(size=(100, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await show_query_peer(app, pilot)
        app.query_screen.issue_table().focus()
        await pilot.press("enter")
        await wait_until(lambda: isinstance(current_screen(app), IssueScreen))

        await pilot.press("question_mark")
        await wait_until(lambda: isinstance(current_screen(app), LegendScreen))
        await pilot.press("escape")
        await wait_until(lambda: isinstance(current_screen(app), IssueScreen))

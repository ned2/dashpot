"""Text Dashpot did not write is shown as written, never read as markup.

Every surface is drawn by the shipped dashboard with two bracketed forms: one
Textual reads as a closing tag, which ends the dashboard with ``MarkupError``,
and one it reads as a style, which only loses the text.
"""

from __future__ import annotations

from typing import Any, override
from unittest.mock import Mock

import pytest
from textual.app import App, ComposeResult
from textual.coordinate import Coordinate
from textual.pilot import Pilot
from textual.widget import Widget
from textual.widgets import DataTable, Static, Tooltip
from textual.widgets.data_table import ColumnKey

import factories
from app_harness import (
    SequenceCollector,
    await_resolved_identities,
    dashboard_app,
    first_load_landed,
    issue,
    observation_landed,
    open_issue_view,
    serve_snapshot,
    settle_screen,
    show_query_peer,
    with_first_project,
    with_first_target,
    workspace_snapshot,
)
from dashpot.core.diagnostics import Diagnostic
from dashpot.ui.cleanup_view import CleanupScreen
from dashpot.ui.focus_table import FocusCursorTable
from helpers import settled, wait_until
from test_dashboard_cleanup import (
    BRANCH_REQUEST,
    LOCAL,
    REMOTE,
    preview,
)
from test_dashboard_panes import session_run, sessions_snapshot

CLOSING_TAG = "a[/x]b"
STYLE_TAG = "a[bold]b"
# A backslash escapes a tag and a colon pair names an emoji in Rich's markup,
# which is what a table reads a plain string as.
ESCAPES = r"a\[b] :bug: c"

bracketed = pytest.mark.parametrize("text", [CLOSING_TAG, STYLE_TAG])

# A zero delay divides by zero inside Textual's Timer; a short one is prompt.
TOOLTIP_DELAY = 0.01


def painted(widget: Widget) -> str:
    """The lines a widget paints now, as a person reads them."""
    return "\n".join(
        widget.render_line(y).text.rstrip() for y in range(widget.size.height)
    )


async def painted_row(pilot: Pilot[None], table: DataTable[Any], row: int = 0) -> str:
    """The table's painted line for ``row``, once its columns are measured."""
    lines = await settled(pilot, lambda: painted(table), f"the {table.id} table")
    return lines.splitlines()[row + 1]


async def hover_tooltip(pilot: Pilot[None], widget: Widget) -> str:
    """Rest the mouse on ``widget`` and read the box the screen shows for it."""
    tooltip = pilot.app.screen.query_one(Tooltip)
    assert await pilot.hover(None, offset=(0, 0))
    assert await pilot.hover(widget)
    await wait_until(lambda: tooltip.display)
    return str(tooltip.render())


@bracketed
@pytest.mark.asyncio
async def test_the_issue_table_shows_a_bracketed_title_as_written(text: str) -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", text)))
    )
    async with app.run_test(size=(160, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        screen = await show_query_peer(app, pilot)
        assert text in await painted_row(pilot, screen.issue_table())


@pytest.mark.asyncio
async def test_a_title_is_not_read_as_an_escape_or_an_emoji_name() -> None:
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", ESCAPES)))
    )
    async with app.run_test(size=(160, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        screen = await show_query_peer(app, pilot)
        assert ESCAPES in await painted_row(pilot, screen.issue_table())


@bracketed
@pytest.mark.asyncio
async def test_a_title_changed_in_place_is_shown_as_written(
    text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = workspace_snapshot(
        issue("test/repo#1", "First"), issue("test/repo#2", "Second")
    )
    renamed = workspace_snapshot(
        issue("test/repo#1", "First"), issue("test/repo#2", text * 4)
    )
    app = dashboard_app(SequenceCollector(first, renamed))
    async with app.run_test(size=(160, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        table = (await show_query_peer(app, pilot)).issue_table()
        table.move_cursor(row=1)
        replace = Mock(wraps=table.update_cell)
        monkeypatch.setattr(table, "update_cell", replace)

        serve_snapshot(app, renamed)
        app.request_refresh("timer")
        await wait_until(lambda: observation_landed(app, 2))

        # The replaced cell is measured by the text it shows, so none of it
        # is clipped, and the row it is in keeps the cursor.
        assert text * 4 in await painted_row(pilot, table, 1)
        assert table.cursor_row == 1
        # A string cell that did not change is not taken for a changed one.
        assert [call.args[1:] for call in replace.call_args_list] == [
            (ColumnKey("title"), text * 4)
        ]


@bracketed
@pytest.mark.asyncio
async def test_the_pull_requests_pane_shows_a_bracketed_title_as_written(
    text: str,
) -> None:
    app = dashboard_app(
        SequenceCollector(
            workspace_snapshot(pull_requests=(factories.pull_request(title=text),))
        )
    )
    async with app.run_test(size=(160, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        screen = await show_query_peer(app, pilot)
        assert text in await painted_row(pilot, screen.pull_requests_pane().table)


@bracketed
@pytest.mark.asyncio
async def test_the_sessions_pane_shows_a_bracketed_issue_title_as_written(
    text: str,
) -> None:
    # Closed, so the Sessions pane is the one table that shows the title.
    bound = issue("test/repo#1", text, state="closed", stateReason="completed")
    app = dashboard_app(
        SequenceCollector(
            sessions_snapshot(session_run("run:1", issue_id=bound.id), issues=(bound,))
        )
    )
    async with app.run_test(size=(160, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await await_resolved_identities(app, bound.id)
        row = await painted_row(pilot, app.dashboard.sessions_pane().table)
        assert f"#1 {text}" in row


@bracketed
@pytest.mark.asyncio
async def test_the_worktrees_pane_shows_a_bracketed_path_as_written(text: str) -> None:
    path = f"/work/{text}"
    app = dashboard_app(
        SequenceCollector(with_first_target(workspace_snapshot(), path=path))
    )
    async with app.run_test(size=(160, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        assert path in await painted_row(pilot, app.dashboard.worktrees_pane().table)


@bracketed
@pytest.mark.asyncio
async def test_the_diagnostics_box_shows_a_bracketed_message_as_written(
    text: str,
) -> None:
    diagnostic = Diagnostic(
        source="issue-source", severity="error", code="broken", message=text
    )
    app = dashboard_app(SequenceCollector(workspace_snapshot(diagnostics=[diagnostic])))
    async with app.run_test(size=(160, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        for screen in (app.dashboard, await show_query_peer(app, pilot)):
            box = screen.query_one("#diagnostics", Static)
            assert text in str(box.render())


@bracketed
@pytest.mark.asyncio
async def test_the_alert_box_shows_a_bracketed_project_label_as_written(
    text: str,
) -> None:
    observed = with_first_project(
        workspace_snapshot(), display_label=text, snapshot=None, status="unavailable"
    )
    app = dashboard_app(SequenceCollector(observed), snapshot=workspace_snapshot())
    async with app.run_test(size=(160, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        for screen in (app.dashboard, await show_query_peer(app, pilot)):
            box = screen.query_one("#alert", Static)
            assert f"Unavailable: {text}" in str(box.render())


@bracketed
@pytest.mark.asyncio
async def test_the_issue_count_tooltip_shows_a_bracketed_error_as_written(
    text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(App, "TOOLTIP_DELAY", TOOLTIP_DELAY)

    def failing(request: object) -> None:
        raise RuntimeError(text)

    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First")))
    )
    async with app.run_test(size=(160, 40), tooltips=True) as pilot:
        await wait_until(lambda: first_load_landed(app))
        screen = await show_query_peer(app, pilot)
        monkeypatch.setattr(app.queries.sources["issues"], "query_page", failing)
        screen.issue_table().focus()
        await pilot.pause()
        screen.action_restart_page()
        await wait_until(lambda: app.queries.navigation["issues"].error == text)
        await settle_screen(app, pilot, "the failed page")
        assert await hover_tooltip(pilot, screen.query_one("#issue-count")) == text


@bracketed
@pytest.mark.asyncio
async def test_a_table_in_an_issue_body_explains_its_cells_as_written(
    text: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(App, "TOOLTIP_DELAY", TOOLTIP_DELAY)
    body = f"| {text} | other |\n| --- | --- |\n| `{text}` | plain |\n"
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First", body=body)))
    )
    async with app.run_test(size=(160, 40), tooltips=True) as pilot:
        await wait_until(lambda: first_load_landed(app))
        screen = await open_issue_view(app, pilot)
        header, _other, cell, _plain = screen.query("MarkdownTableCellContents")
        assert [painted(each).strip() for each in (header, cell)] == [text, text]
        assert await hover_tooltip(pilot, header) == text
        assert await hover_tooltip(pilot, cell) == text


@bracketed
@pytest.mark.asyncio
async def test_a_cleanup_choice_shows_a_bracketed_label_as_written(text: str) -> None:
    label = f"Branch at {text}"
    shown = preview("branch", "feat", LOCAL, REMOTE.model_copy(update={"label": label}))
    app = dashboard_app(SequenceCollector(workspace_snapshot()))
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await app.push_screen(CleanupScreen(BRANCH_REQUEST, shown))
        await settle_screen(app, pilot, "the Cleanup preview")
        assert label in painted(app.screen.query_one("#cleanup-target-1"))


class TableApp(App[None]):
    """One list table alone on the screen."""

    @override
    def compose(self) -> ComposeResult:
        yield FocusCursorTable[Any](id="table", cursor_type="row")


@bracketed
@pytest.mark.asyncio
async def test_a_list_table_takes_a_string_literally_however_a_cell_is_set(
    text: str,
) -> None:
    app = TableApp()
    async with app.run_test(size=(60, 10)) as pilot:
        table = app.query_one(FocusCursorTable)
        table.add_column("ONE", key="one")
        table.add_rows([(text,), ("changed",), ("changed by place",)])
        second = table.ordered_rows[1].key
        table.update_cell(second, "one", text, update_width=True)
        table.update_cell_at(Coordinate(2, 0), text, update_width=True)
        table.add_column("TWO", key="two", default=text)
        lines = [await painted_row(pilot, table, row) for row in range(3)]
        assert [line.split() for line in lines] == [[text, text]] * 3
        # A row's label is drawn before its cells, and is as literal as they are.
        table.add_row("cell", "cell", label=text)
        assert (await painted_row(pilot, table, 3)).split() == [text, "cell", "cell"]

"""A Runtime Stats figure opens the Events tab on the events it counts."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from textual import events
from textual.pilot import Pilot
from textual.widgets import Select

from app_harness import (
    await_screen,
    current,
    footer_showing,
    legend_keys_text,
    settle_screen,
)
from dashpot.core.event_filter import (
    FAILED_REFRESHES,
    LAST_REFRESH_REQUESTS,
    WINDOW_REQUESTS,
    EventFilter,
    event_kind,
    program_commands,
)
from dashpot.core.event_log import EventLog
from dashpot.core.runtime_events import (
    CommandAttributes,
    GitHubRequestAttributes,
    QueryAttributes,
)
from dashpot.ui.app import DashpotApp, current_screen
from dashpot.ui.legend import LegendScreen
from dashpot.ui.marked_widgets import MarkedCheckbox
from dashpot.ui.runtime_events_view import EventsPane
from dashpot.ui.runtime_stats_view import RuntimeStatsPane, StatsSection
from dashpot.ui.runtime_view import RuntimeScreen
from helpers import reread, settled, wait_until
from test_runtime_stats import (
    HOUR,
    Clock,
    end_after,
    key,
    refresh,
    request,
    run_command,
    squeezed,
    stats_log,
)
from test_runtime_view import (
    event_table,
    follow_text,
    kinds,
    open_runtime,
    rows,
    runtime_app,
)

ODD_PROGRAM = "clang++-18.1"

# Every figure that opens events: its section, its row's key and its filter.
FIGURES = [
    pytest.param(
        "refresh-spend", "row:all operations", LAST_REFRESH_REQUESTS, id="last"
    ),
    pytest.param("window-spend", "row:all operations", WINDOW_REQUESTS, id="window"),
    pytest.param("refreshes", "failed", FAILED_REFRESHES, id="failed-refreshes"),
    pytest.param("commands", "row:git", program_commands("git"), id="git"),
    pytest.param(
        "commands",
        f"row:{ODD_PROGRAM}",
        program_commands(ODD_PROGRAM),
        id="odd-program",
    ),
]
# How many events :func:`recorded_log` holds from before the window.
OUTSIDE_WINDOW = 3
# What :func:`recorded_log` holds behind each, so no figure passes at zero.
COUNTS = {
    LAST_REFRESH_REQUESTS: 2,
    WINDOW_REQUESTS: 3,
    FAILED_REFRESHES: 1,
    program_commands("git"): 3,
    program_commands(ODD_PROGRAM): 1,
}

Select_ = Callable[[DashpotApp, Pilot[None], str, str], Awaitable[None]]


def github_refresh(
    log: EventLog, clock: Clock, *operations: str, failed: bool = False
) -> None:
    """Record one ended refresh that sent ``operations``, whose key failed or not."""
    started = refresh(log, "github")
    query = key(log, started, QueryAttributes(key="issues", outcome="landed"))
    for operation in operations:
        request(log, clock, query, operation, cost=1, remaining=4000)
    if failed:
        query.fail("GitError")
        started.fail("GitError")
    query.end()
    end_after(started, clock, 1)


def recorded_log(directory: Path, clock: Clock) -> EventLog:
    """An Event Log holding every figure's events, and one more of each outside the window.

    The buffer lets go of old events only from its front, so an event stamped
    before the window stays while a newer one stands before it.
    """
    log = stats_log(directory, clock)
    old = [
        log.start_span("refresh", parent=None),
        log.start_span(
            "github.request",
            attributes=GitHubRequestAttributes(api="rest"),
            parent=None,
        ),
        log.start_span(
            "command", attributes=CommandAttributes(program="git"), parent=None
        ),
    ]
    clock.advance(60)
    run_command(log, clock, "uv", 0.1)
    old[0].fail("GitError")
    for span in old:
        span.end()
    clock.advance(HOUR - 30)
    for program in ("git", "git", "git", "gh", ODD_PROGRAM):
        run_command(log, clock, program, 0.1)
    github_refresh(log, clock, "Old", failed=True)
    github_refresh(log, clock, "First", "Second")
    return log


def stats_section(app: DashpotApp, name: str) -> StatsSection:
    return app.screen.query_one(f"#stats-{name}", StatsSection)


def figure_text(app: DashpotApp, name: str, row_key: str) -> str:
    (text,) = [
        row.text.plain for row in stats_section(app, name).rows if row.key == row_key
    ]
    return text


def figure_count(app: DashpotApp, name: str, row_key: str) -> int:
    """The count a figure's row shows: the first number after its label."""
    label = row_key.removeprefix("row:") if ":" in row_key else "failed refreshes"
    text = figure_text(app, name, row_key)
    assert text.startswith(label)
    assert text.endswith("→")
    count = re.match(r"\s*([\d,]+)", text.removeprefix(label))
    assert count is not None
    return int(count[1].replace(",", ""))


def match_text(app: DashpotApp) -> str:
    return str(event_table(app).border_subtitle)


async def press_figure(
    app: DashpotApp, pilot: Pilot[None], name: str, row_key: str
) -> None:
    """Go down to a figure with the arrow keys alone, and open it."""
    pane = app.screen.query_one(RuntimeStatsPane)
    for _ in range(sum(len(section.rows) for section in pane.sections)):
        section = pane.section
        row = section.row
        if section.id == f"stats-{name}" and row is not None and row.key == row_key:
            break
        await pilot.press("down")
    else:
        raise AssertionError(f"the arrow keys never reached {row_key}")
    await pilot.press("enter")


async def click_figure(
    app: DashpotApp, pilot: Pilot[None], name: str, row_key: str
) -> None:
    """Scroll a figure into view and click its row."""
    section = stats_section(app, name)
    # The screen mounts before it is laid out, and scrolls only once it is.
    await settle_screen(app, pilot, "the Stats tab")
    app.screen.query_one(RuntimeStatsPane).scroll_to_widget(section, animate=False)
    await settle_screen(app, pilot, "the scrolled Stats tab")
    index = [row.key for row in section.rows].index(row_key)
    await pilot.click(section, offset=(2, index))


async def events_shown(app: DashpotApp, pilot: Pilot[None]) -> None:
    screen = current(app, RuntimeScreen)
    await wait_until(lambda: screen.tab == "events" and app.focused is event_table(app))
    await settle_screen(app, pilot, "the Events tab")


@pytest.mark.asyncio
@pytest.mark.parametrize("select", [press_figure, click_figure], ids=["key", "mouse"])
@pytest.mark.parametrize("size", [(120, 40), (80, 18)], ids=["wide", "narrow"])
@pytest.mark.parametrize(("name", "row_key", "chosen"), FIGURES)
async def test_a_figure_opens_the_events_it_counts(
    tmp_path: Path,
    name: str,
    row_key: str,
    chosen: EventFilter,
    size: tuple[int, int],
    select: Select_,
) -> None:
    log = recorded_log(tmp_path, Clock())
    app = runtime_app(log)
    # What a person had filtered by before gives way to the figure's filter.
    app.runtime_event_filter = EventFilter(show="standard", kind="query")

    async with app.run_test(size=size) as pilot:
        await open_runtime(app, pilot, "s")
        count = figure_count(app, name, row_key)
        assert count == COUNTS[chosen]
        # A table left paused on an older event follows again.
        event_table(app).set_following(False)

        await select(app, pilot, name, row_key)
        await events_shown(app, pilot)

        assert app.runtime_event_filter == chosen
        assert len(rows(app)) == count
        assert set(kinds(app)) == {chosen.kind}
        assert match_text(app).startswith(f"{count} of ")
        assert follow_text(app) == "following"
        # The filter bar shows the filter it applied.
        controls = app.screen
        assert controls.query_one("#runtime-show", Select).value == "all"
        assert controls.query_one("#runtime-kind", Select).value == chosen.kind
        assert controls.query_one("#runtime-program", Select).value == chosen.program
        assert controls.query_one("#runtime-period", Select).value == chosen.period
        errors = controls.query_one("#runtime-errors", MarkedCheckbox)
        assert errors.value == chosen.errors_only


@pytest.mark.asyncio
@pytest.mark.parametrize("select", [press_figure, click_figure], ids=["key", "mouse"])
async def test_a_figure_of_zero_opens_no_events(
    tmp_path: Path, select: Select_
) -> None:
    app = runtime_app(stats_log(tmp_path, Clock()))

    async with app.run_test(size=(100, 40)) as pilot:
        for name, row_key, chosen in [
            ("refresh-spend", "row:all operations", LAST_REFRESH_REQUESTS),
            ("window-spend", "row:all operations", WINDOW_REQUESTS),
            ("refreshes", "failed", FAILED_REFRESHES),
        ]:
            await open_runtime(app, pilot, "s")
            assert figure_count(app, name, row_key) == 0
            await select(app, pilot, name, row_key)
            await events_shown(app, pilot)
            assert app.runtime_event_filter == chosen
            assert rows(app) == []
            assert match_text(app).startswith("0 of ")
            await pilot.press("escape")
            await wait_until(lambda: current_screen(app) is app.dashboard)


@pytest.mark.asyncio
async def test_the_events_of_a_figure_move_on_with_the_buffer(tmp_path: Path) -> None:
    clock = Clock()
    log = recorded_log(tmp_path, clock)
    app = runtime_app(log)

    async with app.run_test(size=(120, 40)) as pilot:
        screen = await open_runtime(app, pilot, "s")
        await press_figure(app, pilot, "refresh-spend", "row:all operations")
        await events_shown(app, pilot)
        assert [row[6].split()[1] for row in rows(app)] == ["First", "Second"]

        # A request of a refresh still running is not the last refresh's.
        running = refresh(log, "github")
        request(log, clock, running, "Newer")
        screen.update_shown()
        assert len(rows(app)) == 2
        # Once it ends it is the last refresh, and its request takes over,
        # though the table had already passed over it.
        running.end()
        screen.update_shown()
        assert [row[6].split()[1] for row in rows(app)] == ["Newer"]

        # The window's own events age out of it, though the buffer trims
        # only from its front, where a newer event may stand.
        long = log.start_span("refresh", parent=None)
        clock.advance(HOUR - 60)
        run_command(log, clock, "git", 1)
        long.end()
        app.screen.query_one("#runtime-period", Select).value = "window"
        app.screen.query_one("#runtime-kind", Select).value = "refresh"
        await wait_until(lambda: "refresh" in kinds(app))
        clock.advance(61)
        screen.update_shown()
        assert rows(app) == []
        assert "refresh" in [event_kind(event) for event in log.recent_events()]

        # Back on Stats the figure is counted afresh, and agrees.
        run_command(log, clock, "git", 1)
        await pilot.press("s")
        await wait_until(lambda: screen.tab == "stats")
        count = figure_count(app, "commands", "row:git")
        await press_figure(app, pilot, "commands", "row:git")
        await events_shown(app, pilot)
        assert len(rows(app)) == count == 2


@pytest.mark.asyncio
async def test_a_full_buffer_still_counts_as_the_figure_does(tmp_path: Path) -> None:
    clock = Clock()
    log = stats_log(tmp_path, clock, keep_recent=30)
    app = runtime_app(log)

    async with app.run_test(size=(120, 40)) as pilot:
        screen = await open_runtime(app, pilot, "s")
        # Recorded once the dashboard is idle, they fill the whole buffer.
        for _ in range(60):
            run_command(log, clock, "git", 1)
        screen.update_shown()
        assert figure_count(app, "commands", "row:git") == 30
        await press_figure(app, pilot, "commands", "row:git")
        await events_shown(app, pilot)
        assert match_text(app) == "30 of 30"


@pytest.mark.asyncio
async def test_program_and_time_filters_are_set_and_cleared_by_hand(
    tmp_path: Path,
) -> None:
    log = recorded_log(tmp_path, Clock())
    app = runtime_app(log)

    async with app.run_test(size=(120, 40)) as pilot:
        screen = await open_runtime(app, pilot, "e")
        everything = len(rows(app))
        programs = screen.query_one("#runtime-program", Select)
        # Nothing is filtered, so there is nothing to clear.
        await footer_showing(app, ["end"], without=["c"])

        programs.focus()
        await pilot.press("enter")
        await wait_until(lambda: programs.expanded)
        # Every program, by name, below the choice of all of them.
        await pilot.press("down", "enter")
        await wait_until(lambda: programs.value == ODD_PROGRAM)
        await wait_until(lambda: len(rows(app)) == 1)
        await footer_showing(app, ["c"])
        assert match_text(app) == f"1 of {everything}"

        programs.value = None
        await wait_until(lambda: len(rows(app)) == everything)
        await footer_showing(app, ["s"], without=["c"])

        period = screen.query_one("#runtime-period", Select)
        period.value = "refresh"
        # The last refresh that sent a request, with its key and requests.
        await wait_until(
            lambda: (
                kinds(app) == ["github.request", "github.request", "query", "refresh"]
            )
        )
        # The last choice is under the cursor, and the window just above it.
        period.focus()
        await pilot.press("enter")
        await wait_until(lambda: period.expanded)
        await pilot.press("up", "enter")
        await wait_until(lambda: period.value == "window")
        # What started before the window is still buffered, and left out.
        await wait_until(lambda: len(rows(app)) == everything - OUTSIDE_WINDOW)

        screen.query_one("#runtime-errors", MarkedCheckbox).value = True
        programs.value = "git"
        await wait_until(lambda: rows(app) == [])
        await pilot.press("c")
        await wait_until(lambda: len(rows(app)) == everything)
        assert app.runtime_event_filter == EventFilter()
        assert period.value == "all"
        assert programs.value is None
        assert not screen.query_one("#runtime-errors", MarkedCheckbox).value


@pytest.mark.asyncio
async def test_the_program_list_does_not_shift_while_it_is_open(tmp_path: Path) -> None:
    clock = Clock()
    log = stats_log(tmp_path, clock, keep_recent=4)
    app = runtime_app(log)

    async with app.run_test(size=(120, 40)) as pilot:
        screen = await open_runtime(app, pilot, "e")
        for program in ("git", "gh"):
            run_command(log, clock, program, 1)
        screen.update_shown()
        pane = screen.query_one(EventsPane)
        programs = screen.query_one("#runtime-program", Select)
        await wait_until(lambda: pane.programs == {"git", "gh"})

        programs.expanded = True
        run_command(log, clock, "tmux", 1)
        screen.update_shown()
        assert pane.programs == {"git", "gh"}
        programs.expanded = False
        programs.value = "git"
        await wait_until(lambda: app.runtime_event_filter.program == "git")
        # The chosen program stays offered once its events have gone.
        for _ in range(4):
            run_command(log, clock, "uv", 1)
        screen.update_shown()
        assert pane.programs == {"git", "uv"}
        assert programs.value == "git"
        assert rows(app) == []


@pytest.mark.asyncio
async def test_the_stats_rows_take_the_keys_and_offer_enter_only_on_a_figure(
    tmp_path: Path,
) -> None:
    log = recorded_log(tmp_path, Clock())
    app = runtime_app(log)

    async with app.run_test(size=(100, 24)) as pilot:
        screen = await open_runtime(app, pilot, "s")
        pane = screen.query_one(RuntimeStatsPane)
        sections = pane.sections
        await wait_until(lambda: app.focused is sections[0])
        await footer_showing(app, ["e"], without=["enter"])
        await pilot.press("enter")
        assert screen.tab == "stats"
        # The top is as far up as the arrows go.
        await pilot.press("up")
        assert app.focused is sections[0]
        assert pane.scroll_y == 0

        await pilot.press("tab")
        assert app.focused is sections[1]
        await pilot.press("shift+tab")
        assert app.focused is sections[0]

        # Down visits every selectable row, in order, always in view.
        visited = [(pane.section.id, pane.section.highlighted)]
        for _ in range(100):
            await pilot.press("down")
            await settled(pilot, lambda: pane.scroll_y, "the scroll to the row")
            row = pane.section.row_region()
            assert row is not None
            assert pane.scroll_y <= row.y
            assert row.bottom <= pane.scroll_y + pane.scrollable_content_region.height
            at = (pane.section.id, pane.section.highlighted)
            if at == visited[-1]:
                break
            visited.append(at)
        assert visited == [
            (section.id, index) for section in sections for index in section.selectable
        ]
        assert app.focused is sections[-1]
        for _ in visited:
            await pilot.press("up")
        assert app.focused is sections[0]
        await settled(pilot, lambda: pane.scroll_y, "the scroll to the top")
        assert pane.scroll_y == 0

        await pilot.press("end")
        assert await settled(pilot, lambda: pane.scroll_y, "End") == pane.max_scroll_y
        await pilot.press("home")
        assert await settled(pilot, lambda: pane.scroll_y, "Home") == 0

        # The wheel over a section scrolls the tab, not the section.
        sections[1].post_message(
            events.MouseScrollDown(
                sections[1], 1, 1, 0, 1, 0, shift=False, meta=False, ctrl=False
            )
        )
        await wait_until(lambda: pane.scroll_y > 0)


@pytest.mark.asyncio
async def test_a_figure_offers_enter_and_a_table_header_does_nothing(
    tmp_path: Path,
) -> None:
    log = recorded_log(tmp_path, Clock())
    app = runtime_app(log)

    async with app.run_test(size=(120, 60)) as pilot:
        screen = await open_runtime(app, pilot, "s")
        section = stats_section(app, "window-spend")
        await settle_screen(app, pilot, "the Stats tab")
        await pilot.click(section, offset=(2, 0))
        await pilot.click(section, offset=(2, 1))
        await wait_until(lambda: section.highlighted == 1)
        assert screen.tab == "stats"
        await footer_showing(app, ["e"], without=["enter"])
        section.highlighted = section.selectable[-1]
        await footer_showing(app, ["enter"])

        await pilot.press("e")
        await wait_until(lambda: screen.tab == "events")
        await pilot.press("s")
        # The tab returns to the section, and the row, it was left on.
        await wait_until(lambda: app.focused is section)
        assert section.highlighted == section.selectable[-1]


@pytest.mark.asyncio
async def test_the_cursor_stays_on_its_row_as_the_figures_change(
    tmp_path: Path,
) -> None:
    clock = Clock()
    log = stats_log(tmp_path, clock)
    run_command(log, clock, "git", 1)
    app = runtime_app(log)

    async with app.run_test(size=(100, 40)) as pilot:
        screen = await open_runtime(app, pilot, "s")
        section = stats_section(app, "commands")
        section.focus()
        await wait_until(lambda: section.highlighted == 1)
        for _ in range(2):
            run_command(log, clock, "gh", 1)
        screen.update_shown()
        # The most run program leads, so git's row has moved down.
        assert [row.key for row in section.rows][1:] == ["row:gh", "row:git"]
        assert section.row is not None and section.row.key == "row:git"

        # A row that has gone leaves the cursor near its place.
        clock.advance(HOUR + 10)
        run_command(log, clock, "gh", 1)
        screen.update_shown()
        assert [row.key for row in section.rows][1:] == ["row:gh"]
        assert section.highlighted == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("keys", ["s tab down", "s down enter", "s tab up down"])
async def test_keys_typed_ahead_of_the_stats_tab_are_harmless(
    tmp_path: Path, keys: str
) -> None:
    app = runtime_app(recorded_log(tmp_path, Clock()))

    async with app.run_test(size=(100, 30)) as pilot:
        screen = await open_runtime(app, pilot, "e")
        # Posted together, so each is handled before the tab is drawn.
        for name in keys.split():
            app.post_message(events.Key(name, None))
        await wait_until(lambda: screen.tab == "stats")
        await settle_screen(app, pilot, "the Stats tab")
        assert app.is_running
        assert isinstance(app.focused, StatsSection)


@pytest.mark.asyncio
async def test_a_section_neither_filled_nor_laid_out_takes_no_cursor(
    tmp_path: Path,
) -> None:
    app = runtime_app(recorded_log(tmp_path, Clock()))

    async with app.run_test(size=(100, 30)) as pilot:
        screen = await open_runtime(app, pilot, "e")
        pane = screen.query_one(RuntimeStatsPane)
        assert not pane.sections[0].rows
        pane.action_move_row(1)
        assert pane.sections[0].highlighted is None

        # Filled while its tab is hidden, a section's rows lie nowhere yet.
        pane.update_stats()
        pane.action_move_row(1)
        assert reread(lambda: pane.sections[0].highlighted) == 0
        assert pane.sections[0].row_region() is None


@pytest.mark.asyncio
async def test_switching_to_stats_puts_the_cursor_on_its_first_row(
    tmp_path: Path,
) -> None:
    app = runtime_app(recorded_log(tmp_path, Clock()))

    async with app.run_test(size=(100, 30)) as pilot:
        screen = await open_runtime(app, pilot, "e")
        await pilot.press("s")
        await wait_until(lambda: screen.tab == "stats")
        section = stats_section(app, "allowance")
        await wait_until(lambda: app.focused is section)
        await wait_until(lambda: section.highlighted == 0)


@pytest.mark.asyncio
async def test_a_paused_cursor_moves_to_the_next_event_when_its_own_ages_out(
    tmp_path: Path,
) -> None:
    clock = Clock()
    log = stats_log(tmp_path, clock)
    for program in ("git", "gh", "tmux", "uv"):
        run_command(log, clock, program, 60)
    app = runtime_app(log)
    app.runtime_event_filter = EventFilter(kind="command", period="window")

    async with app.run_test(size=(120, 40)) as pilot:
        screen = await open_runtime(app, pilot, "e")
        await pilot.press("up", "up")
        await wait_until(lambda: follow_text(app) != "following")
        table = event_table(app)
        assert table.cursor_row == 1

        # Two leave, the one under the cursor among them.
        clock.advance(HOUR - 120)
        screen.update_shown()
        assert [row[6] for row in rows(app)] == ["tmux status", "uv status"]
        assert table.cursor_row == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("height", [14, 24])
async def test_the_filter_bar_fits_a_narrow_terminal(
    tmp_path: Path, height: int
) -> None:
    clock = Clock()
    log = recorded_log(tmp_path, clock)
    # Four digits a side, as an hour's events reach.
    for _ in range(1100):
        run_command(log, clock, "git", 0.001)
    app = runtime_app(log)

    async with app.run_test(size=(80, height)) as pilot:
        screen = await open_runtime(app, pilot, "e")
        await pilot.press("up")
        await wait_until(lambda: follow_text(app) == "paused · End follows")
        await settle_screen(app, pilot, "the narrow Events tab")
        table = event_table(app)
        status = f"{table.border_title}{table.border_subtitle}"
        assert len(match_text(app)) == len("1,100 of 1,100")
        assert table.region.width > len(status) + 6
        # Every control is on screen whole, under the header's margin.
        for control in screen.query("#runtime-event-filters Select, #runtime-errors"):
            if control.display and control.region:
                assert control.region.right <= 80
        assert screen.query_one("#runtime-source").region.x == 1
        # A short terminal still has an event row under the column names.
        assert table.scrollable_content_region.height >= 2


@pytest.mark.asyncio
async def test_the_legend_lists_the_figure_and_filter_keys(tmp_path: Path) -> None:
    app = runtime_app(stats_log(tmp_path, Clock()))

    async with app.run_test(size=(120, 60)) as pilot:
        screen = await open_runtime(app, pilot, "s")
        await pilot.press("question_mark")
        await await_screen(app, LegendScreen)
        lines = squeezed(legend_keys_text(app))
        assert any(line.endswith("Show Events") for line in lines)
        assert any(line.endswith("Clear Filters") for line in lines)
        await pilot.press("escape")
        await wait_until(lambda: current_screen(app) is screen)

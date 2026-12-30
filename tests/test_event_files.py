"""The Events tab reading a Project's Event Log files, over the shipped dashboard."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

import pytest
from textual.pilot import Pilot
from textual.widgets import Checkbox, Select, Static

from app_harness import (
    SequenceCollector,
    await_runtime_screen,
    dashboard_app,
    footer_entries,
    footer_showing,
    issue,
    legend_keys_text,
    settle_screen,
    show_query_peer,
    with_first_project,
    workspace_snapshot,
)
from dashpot.core.event_filter import EventFilter
from dashpot.core.model import ProjectObservation, WorkspaceSnapshot
from dashpot.core.runtime_events import CommandAttributes
from dashpot.ui import event_files
from dashpot.ui.app import DashpotApp, current_screen
from dashpot.ui.event_files import EventSource, first_file_day
from dashpot.ui.legend import LegendScreen
from dashpot.ui.runtime_events_view import EventsPane
from dashpot.ui.runtime_view import RuntimeScreen
from factories import init_repository, project, session, target, workspace
from helpers import settled, wait_until
from test_event_log_files import (
    Clock as WallClock,
)
from test_event_log_files import (
    events_directory,
    fallback_directory,
    repository_with_linked_worktree,
    writer,
)
from test_runtime_figures import press_figure
from test_runtime_stats import Clock, run_command, squeezed, stats_log
from test_runtime_view import (
    detail,
    event_table,
    follow_text,
    header,
    open_runtime,
    rows,
)

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)
RUNS = {name: letter * 32 for name, letter in (("a", "a"), ("b", "b"), ("c", "c"))}
FILES = EventSource("files")


def write_command(
    directory: Path,
    at: datetime,
    program: str,
    *,
    run: str = "a",
    failed: bool = False,
) -> Path:
    """Append one command span to the day file of its own ``run`` has in ``directory``."""
    with TemporaryDirectory() as scratch:
        log = writer(Path(scratch), WallClock(at), run=RUNS[run])
        span = log.start_span(
            "command",
            attributes=CommandAttributes(program=program, subcommand="status"),
        )
        if failed:
            span.fail("CommandError")
        span.end()
        (written,) = Path(scratch).iterdir()
        # The span alone: the process's own start would be a row in every test.
        line = written.read_bytes().splitlines(keepends=True)[-1]
    path = directory / f"dashboard-{RUNS[run]}-{at:%Y-%m-%d}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as stream:
        stream.write(line)
    return path


def observed(root: Path, project_id: str, label: str) -> ProjectObservation:
    return project(
        project_id, label=label, targets=[target(str(root))], anchors=(str(root),)
    )


def files_app(
    tmp_path: Path, *roots: Path, clock: Clock | None = None, refresh_seconds: float = 0
) -> DashpotApp:
    """A dashboard of the Projects at ``roots``, its Events tab already on the files."""
    app = dashboard_app(
        SequenceCollector(
            with_projects(
                *(observed(root, f"project:{root.name}", root.name) for root in roots)
            )
        ),
        event_log=stats_log(tmp_path / "own", clock or Clock()),
        runtime_stats_seconds=3600,
        refresh_seconds=refresh_seconds,
    )
    app.runtime_event_source = FILES
    return app


def with_projects(*projects: ProjectObservation) -> WorkspaceSnapshot:
    """The harness's one-Issue workspace, its Project moved to the first of ``projects``."""
    first = projects[0]
    base = with_first_project(
        workspace_snapshot(issue("test/repo#1", "First")),
        display_label=first.display_label,
        anchors=first.anchors,
        primary_anchor=first.primary_anchor,
    )
    return base.model_copy(update={"projects": (*base.projects, *projects[1:])})


def pane(app: DashpotApp) -> EventsPane:
    return app.screen.query_one(EventsPane)


def summaries(app: DashpotApp) -> list[str]:
    return [row[6] for row in rows(app)]


def status(app: DashpotApp) -> str:
    return str(app.screen.query_one("#runtime-files-status", Static).render())


def subtitle(app: DashpotApp) -> str:
    return str(event_table(app).border_subtitle)


def idle(app: DashpotApp) -> bool:
    """Whether the files on screen are as last read and filtered."""
    files = pane(app).files
    return (
        not files.reading
        and (
            files.error is not None
            or (files.newest is not None and files.newest_chosen == files.chosen)
        )
        and "reading" not in status(app)
    )


async def files_shown(app: DashpotApp, pilot: Pilot[None]) -> RuntimeScreen:
    screen = await open_runtime(app, pilot, "e")
    await wait_until(lambda: idle(app))
    await pilot.pause()
    return screen


async def reloaded(app: DashpotApp, pilot: Pilot[None]) -> None:
    await pilot.press("r")
    await wait_until(lambda: idle(app))
    await pilot.pause()


async def checked(app: DashpotApp, pilot: Pilot[None]) -> None:
    """Run the dashboard's automatic refresh, and wait for the files it reads."""
    pane(app).files.rest_until = 0
    before = pane(app).files.found
    app.timer_refresh()
    await wait_until(lambda: pane(app).files.found is not before and idle(app))
    await pilot.pause()


def choose(app: DashpotApp, control: str, value: object) -> None:
    app.screen.query_one(f"#runtime-{control}", Select).value = value


class HeldReads:
    """Holds each off-loop call of ``wanted`` that ``app`` makes, once it has run."""

    def __init__(
        self,
        app: DashpotApp,
        monkeypatch: pytest.MonkeyPatch,
        wanted: Callable[..., object] = event_files.read_scope,
    ) -> None:
        self.release = Event()
        self.holding = True
        self.held = 0
        off_loop = app.off_loop

        async def holding_off_loop[T](
            operation: Callable[[], T], **options: object
        ) -> T:
            function = getattr(operation, "func", None)
            hold = self.holding and function is wanted

            def held() -> T:
                value = operation()
                if hold:
                    self.held += 1
                    assert self.release.wait(10)
                return value

            # The options pass through as they came, whatever ``off_loop`` takes.
            return await off_loop(held, **options)  # ty: ignore[invalid-argument-type]

        monkeypatch.setattr(app, "off_loop", holding_off_loop)


def deny(monkeypatch: pytest.MonkeyPatch, owner: object, name: str, path: Path) -> None:
    """Have the call ``name`` refuse ``path``; mode bits would not stop root."""
    call = getattr(owner, name)

    def denying(asked: object, *args: object, **options: object) -> object:
        if asked == path:
            raise PermissionError(13, "Permission denied", str(path))
        return call(asked, *args, **options)

    monkeypatch.setattr(owner, name, denying)


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    return init_repository(tmp_path / "alpha").resolve()


def test_days_are_counted_back_from_the_utc_day() -> None:
    late = datetime.fromisoformat("2026-09-28T01:00:00+10:00")
    assert first_file_day("recent", late) == NOW.date() - timedelta(days=1)
    assert first_file_day("week", late) == NOW.date() - timedelta(days=6)
    assert first_file_day("all", late) is None


@pytest.mark.asyncio
async def test_the_source_control_shows_a_projects_files_with_the_same_table_and_filters(
    tmp_path: Path,
) -> None:
    main, linked = repository_with_linked_worktree(tmp_path)
    write_command(events_directory(main), NOW - timedelta(minutes=3), "git")
    write_command(events_directory(linked), NOW - timedelta(minutes=2), "gh", run="b")
    write_command(
        fallback_directory(), NOW - timedelta(minutes=1), "uv", run="c", failed=True
    )
    app = files_app(tmp_path, main)
    app.runtime_event_source = EventSource()

    async with app.run_test(size=(140, 40)) as pilot:
        await open_runtime(app, pilot, "e")
        assert "this dashboard" in header(app)
        assert summaries(app) != []
        assert not app.screen.query_one("#runtime-files").display
        await footer_showing(app, ["s"], without=["c"])

        choose(app, "source", "files")
        await wait_until(lambda: summaries(app)[:1] == ["git status"] and idle(app))
        # Every Worktree's Event Log and the machine-local one, merged by time.
        assert summaries(app) == ["git status", "gh status", "uv status"]
        assert [row[0][:5] for row in rows(app)] == ["09-27"] * 3
        assert subtitle(app) == "3 of 3"
        await wait_until(lambda: "UTC days · 3 events" in header(app))
        assert header(app).endswith("Event Log files, UTC days · 3 events · repo")
        assert "Show only narrows what was recorded" in status(app)
        assert detail(app)["process.executable.name"] == "uv"

        app.screen.query_one("#runtime-errors", Checkbox).value = True
        await wait_until(lambda: summaries(app) == ["uv status"])
        assert subtitle(app) == "1 of 3"
        await footer_showing(app, ["c", "r"])
        await pilot.press("c")
        await wait_until(lambda: len(rows(app)) == 3)
        choose(app, "program", "gh")
        await wait_until(lambda: summaries(app) == ["gh status"])
        choose(app, "kind", "refresh")
        await wait_until(lambda: summaries(app) == [])
        assert "no events match these filters" in str(detail(app))

        # The buffer comes back as it was, and the filter with it.
        choose(app, "source", "dashboard")
        await wait_until(lambda: "this dashboard" in header(app))
        assert not app.screen.query_one("#runtime-files").display


@pytest.mark.asyncio
async def test_the_days_control_reaches_back_a_week_or_through_every_file(
    tmp_path: Path, repository: Path
) -> None:
    directory = events_directory(repository)
    for days, program in ((0, "git"), (1, "gh"), (2, "uv"), (6, "tmux"), (7, "node")):
        write_command(directory, NOW - timedelta(days=days), program)
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)
        assert summaries(app) == ["gh status", "git status"]
        choose(app, "days", "week")
        await wait_until(lambda: len(rows(app)) == 4)
        assert summaries(app)[0] == "tmux status"
        choose(app, "days", "all")
        await wait_until(lambda: len(rows(app)) == 5)
        assert summaries(app)[0] == "node status"
        # The buffer's own periods are not offered for files.
        assert not app.screen.query_one("#runtime-period").display
        choose(app, "source", "dashboard")
        await wait_until(lambda: app.screen.query_one("#runtime-period").display)
        assert not app.screen.query_one("#runtime-days").display


@pytest.mark.asyncio
async def test_a_buffer_period_neither_filters_the_files_nor_offers_to_be_cleared(
    tmp_path: Path, repository: Path
) -> None:
    write_command(events_directory(repository), NOW - timedelta(hours=11), "git")
    app = files_app(tmp_path, repository)
    app.runtime_event_filter = EventFilter(period="refresh")

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)
        assert summaries(app) == ["git status"]
        await footer_showing(app, ["r"], without=["c"])
        # Clearing what does filter the files leaves the period for the buffer.
        choose(app, "kind", "command")
        await footer_showing(app, ["r", "c"])
        await pilot.press("c")
        await wait_until(
            lambda: app.runtime_event_filter == EventFilter(period="refresh")
        )


@pytest.mark.asyncio
async def test_an_unchanged_file_is_not_read_again_until_the_reload_key(
    tmp_path: Path, repository: Path
) -> None:
    path = write_command(events_directory(repository), NOW, "git")
    app = files_app(tmp_path, repository)

    def rewrite(old: str, new: str) -> None:
        """Change the file's text where neither its size nor its time shows it."""
        before = path.stat()
        with path.open("r+b") as stream:
            text = stream.read().replace(old.encode(), new.encode())
            stream.seek(0)
            stream.write(text)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert path.stat().st_size == before.st_size

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)
        assert summaries(app) == ["git status"]
        rewrite('"git"', '"hub"')

        await checked(app, pilot)
        assert summaries(app) == ["git status"]
        # Nor is it read again by a filter, or by opening the tab once more.
        choose(app, "kind", "command")
        await wait_until(lambda: idle(app))
        await pilot.press("escape")
        await files_shown(app, pilot)
        assert summaries(app) == ["git status"]

        await reloaded(app, pilot)
        assert summaries(app) == ["hub status"]


@pytest.mark.asyncio
async def test_a_file_that_grows_shrinks_goes_or_is_replaced_is_read_as_it_stands(
    tmp_path: Path, repository: Path
) -> None:
    directory = events_directory(repository)
    path = write_command(directory, NOW - timedelta(minutes=9), "git")
    one = path.read_bytes()
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)
        table = event_table(app)
        assert summaries(app) == ["git status"]

        write_command(directory, NOW - timedelta(minutes=8), "gh")
        write_command(directory, NOW - timedelta(minutes=7), "uv", run="b")
        await checked(app, pilot)
        assert summaries(app) == ["git status", "gh status", "uv status"]
        assert table.cursor_row == 2

        # Paused, the cursor stays on its event as older and newer ones land.
        await pilot.press("up")
        await wait_until(lambda: follow_text(app).startswith("paused"))
        write_command(directory, NOW - timedelta(minutes=6), "tmux", run="b")
        write_command(
            directory, NOW - timedelta(minutes=8, seconds=30), "node", run="c"
        )
        await checked(app, pilot)
        assert summaries(app) == [
            f"{program} status" for program in ("git", "node", "gh", "uv", "tmux")
        ]
        assert summaries(app)[table.cursor_row] == "gh status"

        path.write_bytes(one)
        await checked(app, pilot)
        assert "gh status" not in summaries(app)
        # Its event has gone, so the cursor is on the next one.
        assert summaries(app)[table.cursor_row] == "uv status"

        replacement = path.with_suffix(".new")
        replacement.write_bytes(one.replace(b'"git"', b'"hub"'))
        before = path.stat()
        os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
        replacement.rename(path)
        await checked(app, pilot)
        assert summaries(app)[0] == "hub status"

        for file in directory.iterdir():
            file.unlink()
        await checked(app, pilot)
        assert summaries(app) == []
        assert "the files hold no events" in str(detail(app))


@pytest.mark.asyncio
async def test_what_cannot_be_read_is_counted_beside_the_events(
    tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = events_directory(repository)
    path = write_command(directory, NOW, "git")
    with path.open("ab") as stream:
        stream.write(b'not json\n{"dashpot.event.name": "of a newer Dashpot"}\n')
    denied = write_command(directory, NOW, "gh", run="b")
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(140, 40)) as pilot:
        with monkeypatch.context() as patched:
            deny(patched, Path, "open", denied)
            await files_shown(app, pilot)
        assert summaries(app) == ["git status"]
        assert "1 unreadable file · 2 unreadable lines" in status(app)
        # A file that could not be read is tried again without having changed.
        await checked(app, pilot)
        assert "unreadable file" not in status(app)
        assert sorted(summaries(app)) == ["gh status", "git status"]


@pytest.mark.asyncio
async def test_an_event_log_that_cannot_be_listed_is_counted(
    tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = events_directory(repository)
    write_command(directory, NOW, "git")
    deny(monkeypatch, os, "scandir", directory)
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)
        assert "1 unreadable Event Log" in status(app)


@pytest.mark.asyncio
async def test_a_repository_git_cannot_read_says_why(
    tmp_path: Path, repository: Path
) -> None:
    (repository / ".git" / "HEAD").write_text("broken")
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)
        assert "cannot read the files: " in status(app)
        assert "the files could not be read" in str(detail(app))


@pytest.mark.asyncio
async def test_text_from_the_files_is_shown_as_written(
    tmp_path: Path, repository: Path
) -> None:
    write_command(events_directory(repository), NOW, "git")
    app = files_app(tmp_path, repository)
    snapshot = with_projects(observed(repository, "project:alpha", "[red]alpha[/]"))
    app = dashboard_app(
        SequenceCollector(snapshot),
        event_log=stats_log(None, Clock()),
        runtime_stats_seconds=3600,
    )
    app.runtime_event_source = FILES

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)
        await wait_until(lambda: header(app).endswith("1 event · [red]alpha[/]"))
        select = app.screen.query_one("#runtime-project", Select)
        assert "[red]alpha[/]" in str(select.query_one("#label", Static).render())


@pytest.mark.asyncio
async def test_the_newest_events_are_shown_and_the_rest_counted(
    tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(event_files, "FILE_EVENTS_SHOWN", 3)
    directory = events_directory(repository)
    for minute in range(5):
        write_command(directory, NOW + timedelta(minutes=minute), f"p{minute}")
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(160, 40)) as pilot:
        await files_shown(app, pilot)
        assert summaries(app) == ["p2 status", "p3 status", "p4 status"]
        assert "newest 3 of 5, 2 older left out" in status(app)
        assert subtitle(app) == "3 of 5"
        # A program only an event left out ran is still offered.
        choose(app, "program", "p0")
        await wait_until(lambda: summaries(app) == ["p0 status"])
        assert "left out" not in status(app)


def two_projects(tmp_path: Path) -> tuple[Path, Path]:
    roots = (tmp_path / "alpha", tmp_path / "beta")
    for root, program in zip(roots, ("git", "gh"), strict=True):
        init_repository(root)
        write_command(events_directory(root), NOW, program)
    return roots


@pytest.mark.asyncio
async def test_the_selected_rows_project_is_read_until_another_is_chosen(
    tmp_path: Path,
) -> None:
    alpha, beta = two_projects(tmp_path)
    app = files_app(tmp_path, alpha, beta)

    async with app.run_test(size=(140, 40)) as pilot:
        # No session is listed, so no Project is selected: the first is read.
        await files_shown(app, pilot)
        assert summaries(app) == ["git status"]
        await pilot.press("escape")
        await wait_until(lambda: current_screen(app) is app.dashboard)

        worktrees = app.dashboard.worktrees_pane()
        table = worktrees.table
        table.focus()
        # The rows are in path order, so where the test's directory is decides
        # which of them is beta's.
        (beta_row,) = (
            record.key
            for record in worktrees.records
            if record.project is not None
            and record.project.project_id == "project:beta"
        )
        table.move_cursor(row=table.get_row_index(beta_row))
        await wait_until(lambda: app.selected_project_id() == "project:beta")
        await files_shown(app, pilot)
        assert summaries(app) == ["gh status"]
        assert app.screen.query_one("#runtime-project", Select).value == "project:beta"
        assert app.runtime_event_source == FILES

        # A chosen Project is read from then on, whichever row is selected.
        first = app.event_projects()[0].project_id
        choose(app, "project", first)
        await wait_until(lambda: summaries(app) == ["git status"])
        await pilot.press("escape")
        await wait_until(lambda: current_screen(app) is app.dashboard)
        await files_shown(app, pilot)
        assert summaries(app) == ["git status"]


@pytest.mark.asyncio
async def test_the_issue_under_the_cursor_selects_its_project(tmp_path: Path) -> None:
    alpha, beta = two_projects(tmp_path)
    app = files_app(tmp_path, alpha, beta)

    async with app.run_test(size=(140, 40)) as pilot:
        await wait_until(lambda: app.store.has_observations)
        await show_query_peer(app, pilot)
        table = app.query_screen.issue_table()
        await wait_until(lambda: table.row_count == 1)
        table.focus()
        await wait_until(
            lambda: app.selected_project_id() == app.event_projects()[0].project_id
        )
        app.query_screen.pull_requests_pane().table.focus()
        await wait_until(lambda: app.selected_project_id() is None)


@pytest.mark.asyncio
async def test_a_session_in_no_project_selects_none(tmp_path: Path) -> None:
    alpha, _beta = two_projects(tmp_path)
    snapshot = with_projects(observed(alpha, "project:alpha", "alpha")).model_copy(
        update={"agent_runs": (session("run-1", "project:elsewhere", "/elsewhere"),)}
    )
    app = dashboard_app(SequenceCollector(snapshot), event_log=stats_log(None, Clock()))

    async with app.run_test(size=(140, 40)):
        await wait_until(lambda: app.dashboard.sessions_pane().count == 1)
        app.dashboard.sessions_pane().table.focus()
        assert app.selected_project_id() is None


@pytest.mark.asyncio
async def test_before_any_project_is_observed_the_tab_says_so(tmp_path: Path) -> None:
    app = dashboard_app(
        SequenceCollector(workspace()),
        snapshot=workspace_snapshot(),
        event_log=stats_log(None, Clock()),
        runtime_stats_seconds=3600,
    )
    app.runtime_event_source = FILES

    async with app.run_test(size=(140, 40)) as pilot:
        await wait_until(lambda: app.store.has_observations)
        await pilot.press("e")
        await await_runtime_screen(app)
        await wait_until(lambda: "no Project is observed yet" in str(detail(app)))
        assert header(app).endswith("Event Log files")
        # Nothing to reload is not a failure.
        await pilot.press("r")
        await pilot.pause()
        assert rows(app) == []


@pytest.mark.asyncio
async def test_the_dashboard_answers_keys_while_a_read_runs(
    tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_command(events_directory(repository), NOW, "git")
    app = files_app(tmp_path, repository)
    reads = HeldReads(app, monkeypatch)

    async with app.run_test(size=(140, 40)) as pilot:
        screen = await open_runtime(app, pilot, "e")
        await wait_until(lambda: reads.held == 1)
        assert status(app).startswith("reading…")
        assert "reading the Event Log files…" in str(detail(app))
        await pilot.press("s")
        await wait_until(lambda: screen.tab == "stats")
        await pilot.press("e")
        await wait_until(lambda: screen.tab == "events")
        reads.release.set()
        await wait_until(lambda: summaries(app) == ["git status"])
        assert "reading" not in status(app)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["project", "source", "days"])
async def test_an_older_read_never_replaces_a_newer_choice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    alpha, beta = two_projects(tmp_path)
    write_command(events_directory(alpha), NOW - timedelta(days=3), "uv", run="b")
    app = files_app(tmp_path, alpha, beta)
    reads = HeldReads(app, monkeypatch)

    async with app.run_test(size=(140, 40)) as pilot:
        await open_runtime(app, pilot, "e")
        await wait_until(lambda: reads.held == 1)
        reads.holding = False
        if change == "project":
            choose(app, "project", "project:beta")
            expected = ["gh status"]
        elif change == "days":
            choose(app, "days", "week")
            expected = ["uv status", "git status"]
        else:
            choose(app, "source", "dashboard")
            await wait_until(lambda: "this dashboard" in header(app))
            expected = summaries(app)
            assert "git status" not in expected
        await wait_until(lambda: summaries(app) == expected)
        reads.release.set()
        # The held thread ends and has nowhere to land.
        await pilot.pause(0.2)
        app.screen.query_one(EventsPane).update_events()
        assert summaries(app) == expected


@pytest.mark.asyncio
async def test_leaving_during_a_read_ends_it(
    tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_command(events_directory(repository), NOW, "git")
    app = files_app(tmp_path, repository)
    reads = HeldReads(app, monkeypatch)

    async with app.run_test(size=(140, 40)) as pilot:
        await open_runtime(app, pilot, "e")
        await wait_until(lambda: reads.held == 1)
        await pilot.press("escape")
        await wait_until(lambda: current_screen(app) is app.dashboard)
        reads.release.set()
        await pilot.pause(0.1)
        assert app.runtime_event_files == {}


@pytest.mark.asyncio
async def test_a_figure_opens_this_dashboards_events_whatever_the_tab_read(
    tmp_path: Path, repository: Path
) -> None:
    clock = Clock()
    write_command(events_directory(repository), NOW, "node")
    app = files_app(tmp_path, repository, clock=clock)
    run_command(app.event_log, clock, "git", 1)

    async with app.run_test(size=(140, 40)) as pilot:
        screen = await files_shown(app, pilot)
        assert summaries(app) == ["node status"]
        await pilot.press("s")
        await wait_until(lambda: screen.tab == "stats")
        # The app's own Refresh keeps its key where there are no files.
        await footer_showing(app, ["e"], without=["c"])
        await press_figure(app, pilot, "commands", "row:git")
        await wait_until(lambda: screen.tab == "events")
        await wait_until(lambda: "this dashboard" in header(app))
        assert app.runtime_event_source == EventSource()
        assert screen.query_one("#runtime-source", Select).value == "dashboard"
        assert "git status" in summaries(app)
        assert "node status" not in summaries(app)


@pytest.mark.asyncio
async def test_r_refreshes_the_dashboard_where_no_files_are_shown(
    tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = files_app(tmp_path, repository)
    app.runtime_event_source = EventSource()
    refreshed: list[str] = []
    monkeypatch.setattr(app, "action_refresh", lambda: refreshed.append("r"))

    async with app.run_test(size=(140, 40)) as pilot:
        await open_runtime(app, pilot, "e")
        assert (await footer_showing(app, ["r"]))["r"] == "Refresh"
        await pilot.press("r")
        await wait_until(lambda: refreshed == ["r"])
        choose(app, "source", "files")
        await wait_until(lambda: idle(app))
        await wait_until(lambda: footer_entries(app).get("r") == "Reload Files")
        await reloaded(app, pilot)
        assert refreshed == ["r"]


@pytest.mark.asyncio
async def test_the_dashboards_refresh_timer_reads_what_changed(
    tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A first read of over 1.25 seconds, as on a loaded machine, would be
    # followed by a rest of four times as long, which outlasts the wait
    # below. The rest has its own test.
    monkeypatch.setattr(event_files, "READ_REST", 0)
    directory = events_directory(repository)
    write_command(directory, NOW - timedelta(minutes=2), "git")
    app = files_app(tmp_path, repository, refresh_seconds=0.05)

    async with app.run_test(size=(140, 40)) as pilot:
        await open_runtime(app, pilot, "e")
        # Not ``files_shown``: with no rest, slow reads leave the reader idle
        # only from the end of one to the next tick.
        await wait_until(lambda: summaries(app) == ["git status"])
        write_command(directory, NOW - timedelta(minutes=1), "gh")
        await wait_until(lambda: summaries(app) == ["git status", "gh status"])


@pytest.mark.asyncio
async def test_coming_back_to_the_files_reads_what_changed_meanwhile(
    tmp_path: Path, repository: Path
) -> None:
    directory = events_directory(repository)
    write_command(directory, NOW - timedelta(minutes=2), "git")
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)
        choose(app, "source", "dashboard")
        await wait_until(lambda: "this dashboard" in header(app))
        write_command(directory, NOW - timedelta(minutes=1), "gh")
        pane(app).files.rest_until = 0
        choose(app, "source", "files")
        await wait_until(lambda: summaries(app) == ["git status", "gh status"])


@pytest.mark.asyncio
async def test_an_automatic_read_waits_out_the_rest_after_the_last_one(
    tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(event_files, "READ_REST", 1e9)
    directory = events_directory(repository)
    write_command(directory, NOW - timedelta(minutes=2), "git")
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)
        write_command(directory, NOW - timedelta(minutes=1), "gh")
        app.timer_refresh()
        assert not pane(app).files.reading
        # The reload key does not wait.
        await reloaded(app, pilot)
        assert summaries(app) == ["git status", "gh status"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("width", "height"), [(80, 14), (80, 24), (71, 24), (70, 24), (60, 24), (60, 16)]
)
async def test_the_filter_bar_fits_a_narrow_terminal(
    tmp_path: Path,
    repository: Path,
    monkeypatch: pytest.MonkeyPatch,
    width: int,
    height: int,
) -> None:
    monkeypatch.setattr(event_files, "FILE_EVENTS_SHOWN", 1)
    write_command(events_directory(repository), NOW, "gh")
    path = write_command(events_directory(repository), NOW, "git")
    with path.open("ab") as stream:
        stream.write(b"not json\n")
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(width, height)) as pilot:
        screen = await files_shown(app, pilot)
        await settle_screen(app, pilot, "the narrow Events tab")
        everywhere = ("source", "show", "errors", "kind", "program")

        def assert_whole(*names: str) -> None:
            for name in names:
                region = screen.query_one(f"#runtime-{name}").region
                assert region.height == 1, name
                assert region.right <= width - 1, name
                assert region.bottom <= event_table(app).region.y, name

        assert_whole(*everywhere, "days", "project")
        # What could not be read comes first, and is on screen at every size.
        said = screen.query_one("#runtime-files-status").region
        assert status(app).startswith("1 unreadable line · newest 1 of 2")
        assert said.width >= len("1 unreadable line · newest")
        if height >= 20:
            assert said.width * said.height >= len(status(app))
        assert event_table(app).scrollable_content_region.height >= 2

        # Tab goes through the controls in reading order, the hidden one aside.
        seen: list[str | None] = []
        screen.query_one("#runtime-source").focus()
        for _ in range(8):
            await pilot.pause()
            assert screen.focused is not None
            seen.append(screen.focused.id)
            await pilot.press("tab")
        assert seen == [
            "runtime-source",
            "runtime-show",
            "runtime-errors",
            "runtime-kind",
            "runtime-program",
            "runtime-days",
            "runtime-project",
            "runtime-event-table",
        ]

        choose(app, "source", "dashboard")
        await settle_screen(app, pilot, "the narrow Events tab on the buffer")
        assert_whole(*everywhere, "period")


@pytest.mark.asyncio
async def test_the_legend_lists_the_reload_key(
    tmp_path: Path, repository: Path
) -> None:
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(120, 60)) as pilot:
        await files_shown(app, pilot)
        await pilot.press("question_mark")
        await wait_until(lambda: isinstance(current_screen(app), LegendScreen))
        lines = squeezed(legend_keys_text(app))
        assert any(line.endswith("Reload Files") for line in lines)


@pytest.mark.asyncio
async def test_a_refresh_or_a_read_landing_after_the_screen_closed_finds_nothing_to_do(
    tmp_path: Path, repository: Path
) -> None:
    write_command(events_directory(repository), NOW, "git")
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(140, 40)) as pilot:
        screen = await files_shown(app, pilot)
        await pilot.press("escape")
        await wait_until(lambda: not screen.children)
        # Its widgets have gone, as they have while an exiting dashboard's
        # refresh timer still ticks.
        screen.check_files()
        screen.source_changed()


@pytest.mark.asyncio
async def test_a_filter_that_fails_says_why_and_keeps_the_events_shown(
    tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_command(events_directory(repository), NOW, "git")
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)

        def fails(*_args: object, **_options: object) -> None:
            raise MemoryError("no room")

        with monkeypatch.context() as patched:
            patched.setattr(event_files, "newest_events", fails)
            choose(app, "kind", "refresh")
            await wait_until(lambda: "cannot filter the files: " in status(app))
            assert "no room" in status(app)
            assert summaries(app) == ["git status"]
        # The next check filters again, though no file has changed.
        await checked(app, pilot)
        await wait_until(lambda: summaries(app) == [])
        assert "no room" not in status(app)


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["filter", "project"])
async def test_an_older_filter_never_replaces_a_newer_choice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    alpha, beta = two_projects(tmp_path)
    write_command(events_directory(alpha), NOW, "uv", run="b")
    app = files_app(tmp_path, alpha, beta)
    filters = HeldReads(app, monkeypatch, event_files.newest_events)
    filters.holding = False

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)
        assert summaries(app) == ["git status", "uv status"]
        filters.holding = True
        choose(app, "program", "git")
        await wait_until(lambda: filters.held == 1)
        # What was shown stays until the filter lands.
        assert summaries(app) == ["git status", "uv status"]
        filters.holding = False
        if change == "filter":
            choose(app, "program", "uv")
            expected = ["uv status"]
        else:
            app.runtime_event_filter = EventFilter()
            choose(app, "project", "project:beta")
            expected = ["gh status"]
        await wait_until(lambda: summaries(app) == expected)
        filters.release.set()
        await pilot.pause(0.2)
        pane(app).update_events()
        assert summaries(app) == expected


@pytest.mark.asyncio
async def test_a_filter_chosen_during_the_first_read_is_the_one_applied(
    tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_command(events_directory(repository), NOW, "git")
    write_command(events_directory(repository), NOW, "gh", failed=True)
    app = files_app(tmp_path, repository)
    reads = HeldReads(app, monkeypatch)

    async with app.run_test(size=(140, 40)) as pilot:
        await open_runtime(app, pilot, "e")
        await wait_until(lambda: reads.held == 1)
        app.screen.query_one("#runtime-errors", Checkbox).value = True
        await wait_until(lambda: app.runtime_event_filter.errors_only)
        reads.release.set()
        await wait_until(lambda: summaries(app) == ["gh status"])


@pytest.mark.asyncio
@pytest.mark.parametrize("arriving", [5, 150])
async def test_a_paused_table_stays_where_a_person_scrolled_as_files_grow(
    tmp_path: Path, repository: Path, monkeypatch: pytest.MonkeyPatch, arriving: int
) -> None:
    monkeypatch.setattr(event_files, "FILE_EVENTS_SHOWN", 300)
    path = write_command(events_directory(repository), NOW, "git")
    line = path.read_bytes()

    def grow(first: int, count: int) -> None:
        with path.open("ab") as stream:
            for number in range(first, first + count):
                stream.write(line.replace(b'"git"', f'"p{number}"'.encode()))

    grow(0, 400)
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)
        table = event_table(app)
        bottom = await settled(pilot, lambda: table.scroll_y, "the newest event")
        # Scrolled away from the cursor, as the mouse wheel leaves it.
        table.set_following(False)
        table.scroll_to(y=bottom - 20, animate=False)
        top = int(await settled(pilot, lambda: table.scroll_y, "the scroll back"))
        seen, under = summaries(app)[top], summaries(app)[table.cursor_row]

        # A change of the level filters nothing here, so it moves nothing.
        await pilot.press("l")
        await pilot.pause()
        assert await settled(pilot, lambda: table.scroll_y, "the level") == top

        grow(400, arriving)
        await checked(app, pilot)
        await wait_until(lambda: summaries(app)[-1] == f"p{399 + arriving} status")
        # The view scrolls a frame or more after the rows change.
        await wait_until(lambda: summaries(app)[int(table.scroll_y)] == seen)
        now = int(await settled(pilot, lambda: table.scroll_y, "the new events"))
        assert summaries(app)[now] == seen
        assert summaries(app)[table.cursor_row] == under


@pytest.mark.asyncio
async def test_a_paused_table_keeps_its_place_through_updates_before_it_scrolls(
    tmp_path: Path, repository: Path
) -> None:
    for number in range(80):
        write_command(events_directory(repository), NOW, f"p{number}")
    app = files_app(tmp_path, repository)

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)
        table = event_table(app)
        bottom = await settled(pilot, lambda: table.scroll_y, "the newest event")
        table.set_following(False)
        table.scroll_to(y=bottom - 20, animate=False)
        top = int(await settled(pilot, lambda: table.scroll_y, "the scroll back"))
        seen = summaries(app)[top]
        shown = list(table.events.items())

        def update(first: int, *, rebuild: bool = False) -> None:
            table.show_events(
                shown[first:],
                project_label=str,
                rebuild=rebuild,
            )

        # Two reads that land together update the table twice in one frame,
        # and the view has scrolled for neither when the second does.
        update(5)
        update(5)
        update(8)
        assert table.scroll_y == top
        await wait_until(lambda: table.scroll_y != top)
        now = await settled(pilot, lambda: table.scroll_y, "the updates")
        assert now == top - 8
        assert summaries(app)[int(now)] == seen

        # A rebuild scrolls to the cursor, and an update after it still does.
        update(0, rebuild=True)
        update(5)
        await wait_until(lambda: table.scroll_y > 0)
        await settled(pilot, lambda: table.scroll_y, "the rebuild")
        assert summaries(app)[table.cursor_row] == "p79 status"
        assert table.scroll_y == table.max_scroll_y > 0

        # A key pressed before the view has scrolled brings the cursor back
        # into view, whatever place was kept.
        table.scroll_to(y=0, animate=False)
        await settled(pilot, lambda: table.scroll_y, "the scroll from the cursor")
        update(8)
        table.action_cursor_up()
        await wait_until(lambda: table.scroll_y > 0)
        await settled(pilot, lambda: table.scroll_y, "the cursor")
        assert summaries(app)[table.cursor_row] == "p78 status"
        assert table.scroll_y >= table.max_scroll_y - 1

        # ``End`` before the view has scrolled wins over the place kept.
        table.scroll_to(y=0, animate=False)
        await settled(pilot, lambda: table.scroll_y, "the scroll to the top")
        update(10)
        table.action_follow()
        await wait_until(lambda: table.scroll_y > 0)
        await settled(pilot, lambda: table.scroll_y, "the newest event again")
        assert table.scroll_y == table.max_scroll_y


@pytest.mark.asyncio
async def test_the_project_list_does_not_shift_while_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    alpha, beta = two_projects(tmp_path)
    app = files_app(tmp_path, alpha, beta)

    async with app.run_test(size=(140, 40)) as pilot:
        await files_shown(app, pilot)
        select = app.screen.query_one("#runtime-project", Select)
        select.expanded = True
        offered = pane(app).projects
        monkeypatch.setattr(app, "event_projects", lambda: offered[1:])
        pane(app).update_events()
        assert pane(app).projects == offered
        select.expanded = False
        pane(app).update_events()
        assert [each.label for each in pane(app).projects] == ["beta"]

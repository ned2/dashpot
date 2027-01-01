"""The app over a local Markdown Query Source: its Query Pages, totals and identities.

The one suite that builds ``DashpotApp`` with the shipped coordinator rather
than the harness, so each kind's page is published independently and
through Textual's public seam.
"""

import threading
from datetime import UTC, datetime
from typing import override

import pytest
from textual.binding import Binding
from textual.widgets import Static

from app_harness import (
    RELEASE_TIMEOUT,
    SequenceCollector,
    SnapshotQuerySource,
    SnapshotScheduler,
    await_issue_page,
    await_screen,
    dashboard_app,
    first_load_landed,
    issue,
    legend_keys_text,
    show_query_peer,
    toasts,
    workspace_snapshot,
)
from dashpot.composition import create_query_sources
from dashpot.core.diagnostics import Diagnostic
from dashpot.core.model import RepositoryStateInventory, WorkspaceSnapshot
from dashpot.observation.collect import ObservationCoordinator
from dashpot.observation.observation_store import WorkspaceObservationStore
from dashpot.project.workspace import ResolvedProject
from dashpot.queries.cached_source import UnresolvedQuerySource
from dashpot.queries.page_navigation import PageNavigation, page_text, totals_text
from dashpot.queries.pages import QUERY_SOURCE_KEYS, QueryRequest
from dashpot.ui.app import DashpotApp
from dashpot.ui.attendance import Attendance
from dashpot.ui.legend import LegendScreen
from factories import agent_run
from helpers import required, snapshot_of, wait_until
from test_app_attendance import Clock
from test_query_pages import context, github, markdown, search


class LocalOnlyCollector:
    def observe_targets(self):
        return RepositoryStateInventory(targets=(), diagnostics=())

    def observe_issues(self, **kwargs):
        raise AssertionError("dashboard must not enumerate Issues")

    def observe_pull_requests(self):
        raise AssertionError("dashboard must not enumerate Pull Requests")


def application(
    tmp_path,
    *,
    launcher_configuration=None,
    collector=None,
    refresh_seconds=0,
    query_refresh_seconds=0,
    pull_requests=None,
    attendance=None,
) -> DashpotApp:
    source = markdown(tmp_path)
    context = source.context
    project = ResolvedProject(
        context.project_id,
        "Test",
        context.repository_id,
        (),
        (str(tmp_path),),
        str(tmp_path),
    )
    coordinator = ObservationCoordinator(
        [project],
        query_driven=True,
        factory=lambda *args, **kwargs: collector or LocalOnlyCollector(),
        agent_observer=lambda targets: ([], []),
    )
    sources = {key: markdown(tmp_path) for key in QUERY_SOURCE_KEYS}
    if pull_requests is not None:
        sources["pull-requests"] = pull_requests
    app = DashpotApp(
        coordinator,
        sources=sources,
        refresh_seconds=refresh_seconds,
        query_refresh_seconds=query_refresh_seconds,
        launcher_configuration=launcher_configuration,
        attendance=attendance,
    )
    app.queries.navigation["issues"].request = QueryRequest(page_size=1)
    return app


@pytest.mark.asyncio
async def test_first_page_navigation_and_submitted_text(tmp_path):
    app = application(tmp_path)
    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(lambda: app.query_screen.issue_table().row_count == 1)
        await show_query_peer(app, pilot)
        assert required(app.queries.navigation["issues"].page).issues[0].number == 1
        app.query_screen.issue_table().focus()
        await pilot.press("n")
        await wait_until(
            lambda: (
                required(app.queries.navigation["issues"].page).issues[0].number == 2
            )
        )
        # Restarting begins a new generation at page one instead of stepping back
        # through history.
        await pilot.press("g")
        await wait_until(
            lambda: (
                app.queries.navigation["issues"].page is not None
                and app.queries.navigation["issues"].page.issues[0].number == 1
            ),
        )
        assert len(app.queries.navigation["issues"].history) == 1
        await pilot.press("n")
        await wait_until(
            lambda: (
                required(app.queries.navigation["issues"].page).issues[0].number == 2
            )
        )
        await pilot.press("p")
        await wait_until(
            lambda: (
                required(app.queries.navigation["issues"].page).issues[0].number == 1
            )
        )
        await pilot.press("p")
        await wait_until(
            lambda: (
                "Already at first page"
                in str(app.query_screen.query_one("#issue-count", Static).render())
            )
        )
        search = app.query_screen.issue_filter_bar.search
        search.value = "Issue 3"
        await pilot.pause()
        assert app.queries.navigation["issues"].request.query == ""
        search.focus()
        await pilot.press("enter")
        await wait_until(
            lambda: (
                app.queries.navigation["issues"].page is not None
                and app.queries.navigation["issues"].page.issues[0].number == 3
            ),
        )
        assert not snapshot_of(app.store.checkpoint().projects[0]).issues


@pytest.mark.asyncio
async def test_with_no_project_resolved_the_anchor_diagnostics_are_the_only_ones():
    anchor = Diagnostic(
        source="workspace:gone",
        severity="error",
        code="workspace-anchor-missing",
        message="/gone does not exist",
    )
    coordinator = ObservationCoordinator(
        [],
        query_driven=True,
        diagnostics=[anchor],
        agent_observer=lambda targets: ([], []),
    )
    app = DashpotApp(
        coordinator,
        sources=create_query_sources(coordinator),
        refresh_seconds=0,
        query_refresh_seconds=0,
    )
    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(
            lambda: (
                not app.queries.busy
                and all(
                    app.queries.navigation[kind].error
                    for kind in ("issues", "pull-requests")
                )
            )
        )
        await pilot.pause()
        # Each page says why it is empty, in one line, and the Diagnostics
        # are the anchor's alone: nothing was asked of the working directory.
        assert app.queries.navigation["issues"].error == UnresolvedQuerySource.refusal
        assert [entry.diagnostic for entry in app.shown_diagnostics()] == [anchor]


@pytest.mark.asyncio
async def test_paging_while_a_restart_is_in_flight_keeps_loading(tmp_path, monkeypatch):
    app = application(tmp_path)
    source = app.queries.sources["issues"]
    query_page = source.query_page
    started, release = threading.Event(), threading.Event()

    def held(request):
        started.set()
        release.wait(timeout=RELEASE_TIMEOUT)
        return query_page(request)

    def issue_count_text() -> str:
        return str(app.query_screen.query_one("#issue-count", Static).render())

    try:
        async with app.run_test(size=(150, 55)) as pilot:
            await wait_until(lambda: app.query_screen.issue_table().row_count == 1)
            await show_query_peer(app, pilot)
            app.query_screen.issue_table().focus()
            monkeypatch.setattr(source, "query_page", held)
            await pilot.press("g")
            await wait_until(started.is_set)
            await pilot.press("n", "p")
            await pilot.pause()
            assert issue_count_text() == "Loading page"

            release.set()
            await await_issue_page(app, lambda request: request.cursor is None)
            for number in (2, 3):
                await pilot.press("n")
                await wait_until(
                    lambda number=number: (
                        required(app.queries.navigation["issues"].page).issues[0].number
                        == number
                    )
                )
            await pilot.press("n")
            await wait_until(lambda: issue_count_text().endswith(" · No next page"))
    finally:
        release.set()


def test_page_text_reports_the_provider_limit_and_a_navigation_error(tmp_path):
    navigation = PageNavigation(QueryRequest(page_size=1))
    page = markdown(tmp_path).query_page(navigation.request).page
    limited = page.model_copy(update={"matched_count": 2000, "result_limit": 1000})
    assert navigation.accept(navigation.restart(), limited)

    # A fixed instant, like the sibling age test: nothing here reads the age,
    # and a frozen clock keeps that true if one of these pages ever goes stale.
    now = datetime(2026, 8, 27, 3, 0, 0, tzinfo=UTC)
    text = page_text(navigation, now)
    assert text.startswith("1 shown · 2000 matches · fresh")
    assert text.endswith(" · first 1,000 accessible; narrow query")

    navigation.previous()
    assert page_text(navigation, now).endswith(" · Already at first page")


def test_page_text_dates_a_stale_page_and_leaves_a_fresh_one_undated(tmp_path):
    """Only retained records carry an age, as an age inline and exact in full."""
    navigation = PageNavigation(QueryRequest(page_size=1))
    page = markdown(tmp_path).query_page(navigation.request).page
    now = datetime(2026, 8, 27, 3, 0, 0, tzinfo=UTC)
    observed = "2026-08-27T00:00:00Z"

    # A fresh page was answered by the attempt that just landed, so its own
    # observation says nothing its status has not; both details agree.
    assert navigation.accept(navigation.restart(), page)
    fresh = page_text(navigation, now)
    assert fresh.endswith(" · fresh")
    assert page_text(navigation, now, detail="exact") == fresh

    # A stale page is retained records, and how old they are is the fact to
    # report: a reader's age inline, the observation itself where there is room.
    stale = page.model_copy(update={"status": "stale", "last_good_at": observed})
    assert navigation.accept(navigation.restart(), stale)
    assert page_text(navigation, now).endswith(" · stale · observed 3h ago")
    assert page_text(navigation, now, detail="exact").endswith(
        f" · stale · observed {observed}"
    )
    # The narrow form keeps the status and drops the observation entirely.
    assert page_text(navigation, now, detail="compact").endswith(" · stale")


def test_totals_text_marks_stale_totals_and_never_substitutes_zero(tmp_path):
    totals = markdown(tmp_path).query_page(QueryRequest()).totals
    assert totals_text(totals) == "Open 3 · Closed 0"
    stale = totals.model_copy(update={"status": "stale"})
    assert totals_text(stale) == "Open 3 · Closed 0 · stale totals"
    assert totals_text(None) == "Open ? · Closed ? · totals unavailable"


@pytest.mark.asyncio
async def test_the_legend_lists_the_shipped_screen_and_worktree_keys(tmp_path):
    app = application(tmp_path)
    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(lambda: app.query_screen.issue_table().row_count == 1)
        await pilot.press("question_mark")
        legend = await await_screen(app, LegendScreen)
        rendered = legend_keys_text(app)
        listed = {
            (binding.key, binding.description)
            for group in legend.legend_keys
            for binding in Binding.make_bindings(group.bindings)
        }

    # The paging keys belong to the screen that actually runs, the Worktrees
    # table binds its own, and the focus cycle is an override with no
    # Binding; the Legend must omit none of them.
    for key, description in (
        ("n", "Next page"),
        ("p", "Previous page"),
        ("g", "First page"),
        ("enter", "Open Worktree"),
        ("y", "Copy path"),
        ("d", "Review changes"),
        ("tab", "Next list"),
        ("shift+tab", "Previous list"),
    ):
        assert (key, description) in listed
        assert description in rendered


@pytest.mark.asyncio
async def test_pending_repository_state_does_not_report_unavailable(tmp_path):
    started, release = threading.Event(), threading.Event()

    class HeldTargetCollector(LocalOnlyCollector):
        @override
        def observe_targets(self):
            started.set()
            release.wait(5)
            return super().observe_targets()

    app = application(tmp_path, collector=HeldTargetCollector())
    try:
        async with app.run_test(size=(150, 55)) as pilot:
            await wait_until(
                lambda: (
                    started.is_set()
                    and app.queries.navigation["issues"].page is not None
                )
            )
            await pilot.pause()

            rendered = str(app.dashboard.query_one("#alert", Static).render())
            assert "Unavailable worktrees and branches" not in rendered
    finally:
        release.set()


@pytest.mark.asyncio
async def test_failing_source_query_reports_its_error_and_keeps_the_app_running(
    tmp_path,
    monkeypatch,
):
    app = application(tmp_path)
    # Square brackets, as a Pydantic validation error or a quoted identifier
    # would carry them: the text must render as typed, not parse as markup.
    error = "Issue Source exploded [type=value_error]"

    def failing(request):
        raise RuntimeError(error)

    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(lambda: app.query_screen.issue_table().row_count == 1)
        await show_query_peer(app, pilot)
        monkeypatch.setattr(app.queries.sources["issues"], "query_page", failing)
        app.query_screen.issue_table().focus()
        await pilot.pause()
        app.query_screen.action_restart_page()
        await wait_until(lambda: app.queries.navigation["issues"].error == error)
        await pilot.pause()
        assert app.is_running
        assert app.queries.navigation["issues"].page is None
        assert str(app.query_screen.query_one("#issue-count", Static).render()) == error
        # The page the failed restart replaced stays on screen with the error.
        assert app.query_screen.issue_table().row_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("content", [b"# r\n", b"---\n\xff\n---\n"])
async def test_a_bad_local_issue_file_leaves_the_loaded_issues_shown_as_stale(
    tmp_path, content
):
    app = application(tmp_path)
    app.queries.navigation["issues"].request = QueryRequest()
    bad = tmp_path / "issues" / "README.md"

    def issue_count_text() -> str:
        return str(app.query_screen.query_one("#issue-count", Static).render())

    def summary_text() -> str:
        return str(app.query_screen.query_one("#peer-summary", Static).render())

    def warnings() -> list[str]:
        return [
            entry.diagnostic.message
            for entry in app.shown_diagnostics()
            if entry.diagnostic.severity != "info"
        ]

    async with app.run_test(size=(150, 55)) as pilot:
        await show_query_peer(app, pilot)
        await wait_until(lambda: app.query_screen.issue_table().row_count == 3)
        assert not warnings()

        bad.write_bytes(content)
        await pilot.press("r")
        await wait_until(lambda: "3 shown · 3 matches · stale" in issue_count_text())
        await wait_until(lambda: not app.queries.busy)
        await pilot.pause()
        assert app.query_screen.issue_table().row_count == 3
        assert "Open Issues: 3 | ◇" in summary_text()
        [warning] = warnings()
        assert "issues/README.md" in warning

        bad.unlink()
        await pilot.press("r")
        await wait_until(lambda: "3 shown · 3 matches · fresh" in issue_count_text())
        await wait_until(lambda: not app.queries.busy)
        await pilot.pause()
        assert "Open Issues: 3 | ◆" in summary_text()
        assert not warnings()


@pytest.mark.asyncio
async def test_a_bad_local_issue_file_at_the_first_load_shows_no_issues(tmp_path):
    app = application(tmp_path)
    (tmp_path / "issues" / "README.md").write_text("# r\n")

    async with app.run_test(size=(150, 55)) as pilot:
        await show_query_peer(app, pilot)
        await wait_until(
            lambda: (
                "0 shown · ? matches · unavailable"
                in str(app.query_screen.query_one("#issue-count", Static).render())
            )
        )
        assert app.query_screen.issue_table().row_count == 0
        assert any(
            "issues/README.md" in entry.diagnostic.message
            for entry in app.shown_diagnostics()
        )


@pytest.mark.asyncio
async def test_slow_user_query_outlasting_ticks_is_accepted(tmp_path, monkeypatch):
    app = application(tmp_path)
    source = app.queries.sources["issues"]
    query_page = source.query_page
    started, release = threading.Event(), threading.Event()

    def delayed(request):
        started.set()
        release.wait(5)
        return query_page(request)

    monkeypatch.setattr(source, "query_page", delayed)
    try:
        async with app.run_test(size=(150, 55)):
            await wait_until(started.is_set)
            generation = app.queries.navigation["issues"].generation
            for _ in range(3):
                app.timer_refresh()
            assert app.queries.navigation["issues"].generation == generation
            release.set()
            await wait_until(lambda: app.queries.navigation["issues"].page is not None)
            assert required(app.queries.navigation["issues"].page).status == "fresh"
            assert required(app.queries.navigation["issues"].page).issues[0].number == 1
    finally:
        release.set()


@pytest.mark.asyncio
async def test_startup_observes_a_snapshot_collector_exactly_once():
    # Exactly one initial observation must come out of ``on_ready``, or a
    # second lands on a collector with nothing more to give and fails the
    # refresh.
    collector = SequenceCollector(workspace_snapshot(issue("test/repo#1", "First")))
    app = dashboard_app(collector, refresh_seconds=0)
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.pause()
        assert collector.calls == 1
        assert not app.observations.pending_reruns
        assert app.observations.errors == {}
        assert app.query_screen.issue_table().row_count == 1
        assert app.store.query_issues().rows[0].issue.reference == "test/repo#1"


def test_snapshot_scheduler_publishes_a_whole_checkpoint_once() -> None:
    snapshot = WorkspaceSnapshot(
        collected_at="2026-08-28T00:00:00Z", elapsed_ms=1, projects=[]
    )

    class Collector:
        def refresh(self) -> WorkspaceSnapshot:
            return snapshot

    scheduler = SnapshotScheduler(Collector())
    store = WorkspaceObservationStore()
    (old,) = scheduler.request(scheduler.keys())
    (new,) = scheduler.request(scheduler.keys())

    assert not scheduler.observe(old).accepted
    assert scheduler.publish(store) == []
    assert scheduler.observe(new).accepted
    assert len(scheduler.publish(store)) == 1
    assert scheduler.publish(store) == []
    assert store.checkpoint().collected_at == "2026-08-28T00:00:00Z"


def coordinator_of(app: DashpotApp) -> ObservationCoordinator:
    """The shipped coordinator an ``application`` observes through."""
    scheduler = app.observations.scheduler
    assert isinstance(scheduler, ObservationCoordinator)
    return scheduler


def count_queries(app) -> dict[str, int]:
    """Count each query key's requests to its Query Source."""
    counts = dict.fromkeys(QUERY_SOURCE_KEYS, 0)
    for key, source in app.queries.sources.items():
        for name in ("query_page", "resolve_identities"):
            method = getattr(source, name)

            def counted(*args, _key=key, _method=method, **kwargs):
                counts[_key] += 1
                return _method(*args, **kwargs)

            setattr(source, name, counted)
    return counts


def observe_agent_runs(app, runs) -> list[object]:
    """Serve ``runs`` as the observed Agent Runs, recording each observation."""
    calls = []

    def observer(targets):
        calls.append(targets)
        return list(runs), []

    coordinator_of(app).agent_observer = observer
    return calls


async def local_tick(app, observed) -> None:
    """Fire one local tick and wait until it and any query it caused land."""
    before = len(observed)
    app.timer_refresh()
    await wait_until(lambda: len(observed) > before and not app.observations.in_flight)
    await wait_until(lambda: not app.queries.busy)


def github_pull_requests() -> SnapshotQuerySource:
    """A Pull Request source that asks GitHub, beside the local Issues."""
    return SnapshotQuerySource(workspace_snapshot())


@pytest.mark.asyncio
async def test_each_tick_repeats_only_the_queries_of_its_own_sources(tmp_path):
    app = application(tmp_path, pull_requests=github_pull_requests())
    counts = count_queries(app)
    observed = observe_agent_runs(app, [])
    async with app.run_test(size=(150, 55)):
        await wait_until(lambda: first_load_landed(app) and bool(observed))
        await wait_until(lambda: not app.observations.in_flight)
        queried = dict(counts)

        # Reading Local Issue files is free, so it keeps the local period.
        await local_tick(app, observed)
        assert counts == {**queried, "issues": queried["issues"] + 1}

        queried, ticks = dict(counts), len(observed)
        app.timer_query_refresh()
        await wait_until(lambda: counts["pull-requests"] > queried["pull-requests"])
        await wait_until(lambda: not app.queries.busy)
        assert counts == {**queried, "pull-requests": queried["pull-requests"] + 1}
        assert len(observed) == ticks


@pytest.mark.asyncio
async def test_with_no_github_source_the_local_tick_repeats_every_query(tmp_path):
    app = application(tmp_path, query_refresh_seconds=60)
    counts = count_queries(app)
    observed = observe_agent_runs(app, [])
    async with app.run_test(size=(150, 55)):
        await wait_until(lambda: first_load_landed(app) and bool(observed))
        await wait_until(lambda: not app.observations.in_flight)
        # Nothing asks GitHub, so its period has nothing to pace.
        assert app.query_refresh_timer is None
        queried = dict(counts)

        await local_tick(app, observed)
        assert counts == {
            **queried,
            "issues": queried["issues"] + 1,
            "pull-requests": queried["pull-requests"] + 1,
        }


@pytest.mark.asyncio
async def test_a_github_project_queries_nothing_on_a_local_tick():
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First")))
    )
    counts = count_queries(app)
    async with app.run_test(size=(150, 55)):
        await wait_until(lambda: first_load_landed(app))
        await wait_until(lambda: not app.observations.in_flight)
        queried = dict(counts)

        app.timer_refresh()
        await wait_until(lambda: not app.observations.in_flight)
        assert counts == queried


@pytest.mark.asyncio
async def test_the_query_period_requeries_without_observing(tmp_path):
    app = application(
        tmp_path, query_refresh_seconds=0.05, pull_requests=github_pull_requests()
    )
    counts = count_queries(app)
    observed = observe_agent_runs(app, [])
    async with app.run_test(size=(150, 55)):
        # Queries that tick every 50ms are seldom all idle at once, so this
        # waits on the observation alone.
        await wait_until(lambda: bool(observed) and not app.observations.in_flight)
        runs = len(observed)
        queried = counts["pull-requests"]

        await wait_until(lambda: counts["pull-requests"] >= queried + 2)
        assert len(observed) == runs


@pytest.mark.asyncio
async def test_an_unattended_pause_holds_only_the_queries_that_ask_github(tmp_path):
    clock = Clock()
    app = application(
        tmp_path,
        pull_requests=github_pull_requests(),
        attendance=Attendance(idle_seconds=600, probe=None, clock=clock),
    )
    project_id = required(app.queries.sources["issues"].context).project_id
    runs = []
    counts = count_queries(app)
    observed = observe_agent_runs(app, runs)
    async with app.run_test(size=(150, 55)):
        await wait_until(lambda: first_load_landed(app) and bool(observed))
        await wait_until(lambda: not app.observations.in_flight)
        queried = dict(counts)
        clock.now += 600
        app.timer_query_refresh()
        assert app.unattended()

        # Local Issues, and a run newly bound to one, are still followed.
        runs.append(
            agent_run("one", project_id, issue_id="I_1", target_path=str(tmp_path))
        )
        await local_tick(app, observed)
        await wait_until(lambda: "I_1" in app.store.resolved)
        assert counts["issues"] == queried["issues"] + 1
        assert counts["pull-requests"] == queried["pull-requests"]

        # The resume asks GitHub again, and only GitHub.
        issues = counts["issues"]
        app.note_attended()
        await wait_until(lambda: counts["pull-requests"] > queried["pull-requests"])
        assert counts["issues"] == issues


@pytest.mark.asyncio
async def test_bound_issues_on_github_resolve_on_a_local_tick_only_when_they_change(
    tmp_path,
    monkeypatch,
):
    app = application(tmp_path)
    project_id = required(app.queries.sources["issues"].context).project_id
    runs = []
    observed = observe_agent_runs(app, runs)
    resolved = []
    identities = app.queries.sources["identities"]
    # The local source stands in for one that asks GitHub.
    context = required(identities.context).model_copy(update={"source": "github"})
    monkeypatch.setattr(identities, "context", context)
    resolve = identities.resolve_identities

    def recorded(requested):
        resolved.append(tuple(requested))
        return resolve(requested)

    monkeypatch.setattr(identities, "resolve_identities", recorded)
    async with app.run_test(size=(150, 55)):
        await wait_until(lambda: first_load_landed(app) and bool(observed))
        await wait_until(lambda: not app.observations.in_flight)
        assert resolved == []

        # An Agent Run starting Issue work is resolved without waiting for
        # the next query refresh.
        runs.append(
            agent_run("one", project_id, issue_id="I_1", target_path=str(tmp_path))
        )
        await local_tick(app, observed)
        assert resolved == [("I_1",)]

        # The same bound Issues wait for the query refresh.
        await local_tick(app, observed)
        assert resolved == [("I_1",)]
        app.timer_query_refresh()
        await wait_until(lambda: len(resolved) == 2 and not app.queries.busy)
        assert resolved == [("I_1",), ("I_1",)]

        runs.append(
            agent_run("two", project_id, issue_id="I_2", target_path=str(tmp_path))
        )
        await local_tick(app, observed)
        assert resolved[2:] == [("I_1", "I_2")]


@pytest.mark.asyncio
async def test_headers_keep_sorting_a_github_search_whose_quoted_value_says_sort(
    tmp_path,
):
    app = application(tmp_path)
    source, runner = github(tmp_path, context(), search(), search(), search())
    app.queries.sources["issues"] = source
    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        screen = await show_query_peer(app, pilot)
        label = screen.issue_table_controller.column_label

        app.submit_page("issues", query='label:"needs sort: review"', state="all")
        await wait_until(lambda: not app.queries.busy)
        screen.order_issues_by("last_action")
        await wait_until(lambda: not app.queries.busy)

        sent = (
            "searchQuery=repo:ned2/dashpot is:issue "
            '(label:"needs sort: review") sort:updated-asc'
        )
        assert sent in runner.calls[-1][0]
        assert label("last_action").plain == "LAST ACTION ↑"
        assert not toasts(app)


@pytest.mark.asyncio
async def test_headers_leave_the_order_to_a_github_search_with_its_own_sort(tmp_path):
    query = 'milestone:"v1 (beta)" sort:created-asc label:"needs review"'
    app = application(tmp_path)
    source, runner = github(tmp_path, context(), search(), search())
    app.queries.sources["issues"] = source
    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        screen = await show_query_peer(app, pilot)

        app.submit_page("issues", query=query, state="all")
        await wait_until(lambda: not app.queries.busy)
        screen.order_issues_by("last_action")
        await pilot.pause()

        sent = f"searchQuery=repo:ned2/dashpot is:issue ({query})"
        assert sent in runner.calls[-1][0]
        assert len(runner.calls) == 3
        label = screen.issue_table_controller.column_label
        assert label("last_action").plain == "LAST ACTION"
        assert toasts(app) == ["This column cannot order the submitted source query"]

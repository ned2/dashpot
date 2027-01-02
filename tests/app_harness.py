"""The Dashboard app harness the split ``test_app`` modules share.

The shipped ``DashpotApp`` under ``run_test`` needs the same scaffolding
everywhere: an Issue built on the conformance fixture, a one-Project Workspace
Snapshot with copy-with-update conveniences, a scriptable collector and the
scheduler that observes it as one key, a Query Source serving a
snapshot to the app's page queries and their totals, and small readers over the
dashboard's panes.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from threading import Event, Lock
from typing import Any, Protocol

from textual.app import App
from textual.dom import DOMNode
from textual.geometry import Region
from textual.pilot import Pilot
from textual.screen import Screen
from textual.widgets import Select
from textual.widgets._footer import FooterKey

import factories
from dashpot.core.diagnostics import Diagnostic
from dashpot.core.event_log import EventLog
from dashpot.core.issue_profile import IssueProfile, conform_issue
from dashpot.core.model import (
    AgentRun,
    ProjectObservation,
    PullRequest,
    SourceStatus,
    WorkspaceSnapshot,
)
from dashpot.github.github import LatestRateLimit
from dashpot.issues.lifecycle import collection_open_blockers, in_lifecycle
from dashpot.issues.ordering import is_issue_sort_column, sort_issues
from dashpot.issues.search import IssueSearchField, matches_issue_search, parse_search
from dashpot.observation.collect import ObservationScheduler
from dashpot.observation.issue_list import (
    IssueListQuery,
    IssueListRow,
    IssueListSummary,
)
from dashpot.observation.keys import (
    ObservationKey,
    ObservationOutcome,
    ObservationTicket,
)
from dashpot.observation.list_result import ListResult
from dashpot.observation.observation_store import StoreChange, WorkspaceObservationStore
from dashpot.observation.paged_store import PagedObservationStore
from dashpot.queries.pages import (
    QUERY_SOURCE_KEYS,
    AuxiliaryObservation,
    Continuation,
    PageObservation,
    ProjectTotals,
    QueryPage,
    QueryRequest,
    ResolvedIssue,
    ResourceKind,
    SourceContext,
    SourceEnumeration,
    context_fingerprint,
    decode_continuation,
    encode_continuation,
    verify_continuation,
)
from dashpot.repository.change_review import ChangeReviewer
from dashpot.repository.cleanup import CleanupAdapter, FinishedCleanupAdapter
from dashpot.repository.fetch import RemoteFetcher
from dashpot.repository.worktree_launcher import LauncherConfiguration
from dashpot.sessions.session_panes import PaneShower
from dashpot.ui.app import DashpotApp, IssuesPullRequestsScreen, current_screen
from dashpot.ui.attendance import Attendance
from dashpot.ui.code_map_screen import CheckoutFinder, find_nothing
from dashpot.ui.detail_fields import detail_items_text
from dashpot.ui.information_screen import InformationScreen
from dashpot.ui.issue_view import IssueScreen, issue_metadata_items, selection_title
from dashpot.ui.key_actions import DEFAULT_KEYS, EffectiveKeys
from dashpot.ui.legend import LegendScreen
from dashpot.ui.list_pane import ListPane, ListRow
from dashpot.ui.pane_layout import PANE_MARGIN
from helpers import required, settled, snapshot_of, wait_until

NOW = "2026-08-25T01:00:00Z"

# The one Project every harness snapshot observes; its Issues carry the same
# identity so a Query Page built from them belongs to it.
PROJECT_ID = "project:test-repo"

# How long a gated collector or source holds an observation the test has not
# released. The hold is a backstop against a worker hanging on a test that
# never releases it, not a delay any test waits out, and it must outlast the
# frames a test drives while holding: under CPU contention a single
# ``pilot.pause()`` has taken 1.7 s, so a 2 s hold expired while a test was
# still reading the state it held.
RELEASE_TIMEOUT = 10.0


ROOT = Path(__file__).resolve().parents[1]


ISSUE_FIXTURE = json.loads(
    (ROOT / "conformance" / "issue" / "fixtures" / "github.json").read_text()
)


def issue(
    reference: str, title: str, priority: str = "P1", **overrides: object
) -> IssueProfile:
    value = copy.deepcopy(ISSUE_FIXTURE)
    value["id"] = f"I_{reference}"
    value["projectId"] = PROJECT_ID
    number_text = reference.rpartition("#")[2]
    if number_text.isdigit() and int(number_text) > 0:
        value["number"] = int(number_text)
    value["reference"] = reference
    value["title"] = title
    value["labels"] = [f"priority/{priority.lower()}"]
    value["assignees"] = []
    # The fixture's blockers are Issues no harness snapshot holds, so they
    # would count as open and make every row wait; a test that wants a
    # waiting row names its blockers.
    value["relationships"]["blockedBy"] = []
    value.update(overrides)
    return conform_issue(value)


def workspace_snapshot(
    *issues: IssueProfile,
    runs: list[AgentRun] | None = None,
    pull_requests: tuple[PullRequest, ...] = (),
    status: SourceStatus = "fresh",
    diagnostics: list[Diagnostic] | None = None,
    elapsed_ms: int = 12,
) -> WorkspaceSnapshot:
    project = factories.project(
        PROJECT_ID,
        *issues,
        label="Test Repository",
        repository_id="repository:test-repo",
        targets=[factories.target("/repo")],
        anchors=("/repo",),
        status=status,
        pull_requests=pull_requests,
        diagnostics=diagnostics or [],
        elapsed_ms=elapsed_ms,
        now=NOW,
    )
    return factories.workspace(
        project,
        runs=runs,
        issue_runs={item.id: [] for item in issues},
        elapsed_ms=elapsed_ms,
        now=NOW,
    )


def with_first_project(
    observed: WorkspaceSnapshot, **updates: object
) -> WorkspaceSnapshot:
    """Copy the snapshot with its first Project observation updated."""
    project = observed.projects[0].model_copy(update=updates)
    return observed.model_copy(update={"projects": (project, *observed.projects[1:])})


def with_first_project_snapshot(
    observed: WorkspaceSnapshot, **updates: object
) -> WorkspaceSnapshot:
    """Copy the snapshot with its first Project Snapshot updated."""
    project = observed.projects[0]
    return with_first_project(
        observed, snapshot=snapshot_of(project).model_copy(update=updates)
    )


def with_first_target(
    observed: WorkspaceSnapshot, **updates: object
) -> WorkspaceSnapshot:
    """Copy the snapshot with its first Observation Target updated."""
    project_snapshot = snapshot_of(observed.projects[0])
    target = project_snapshot.observation_targets[0].model_copy(update=updates)
    return with_first_project_snapshot(
        observed,
        observation_targets=(target, *project_snapshot.observation_targets[1:]),
    )


# The one key a SnapshotScheduler schedules. It is the Project's Repository
# State kind, so a flow that re-observes a Project's Git state after a
# mutation re-observes the whole scripted snapshot.
HARNESS_KEY = ObservationKey("targets", PROJECT_ID)


class SnapshotCollector(Protocol):
    def refresh(self) -> WorkspaceSnapshot: ...


class SnapshotScheduler:
    """Schedule a single-shot ``refresh()`` collector as one key.

    The shipped coordinator observes each key on its own; a test scripts one
    whole snapshot per refresh instead. The checkpoint is published
    atomically, and only ticket generations are tracked so a superseded
    refresh cannot overwrite a newer one.
    """

    def __init__(self, collector: SnapshotCollector) -> None:
        self.collector = collector
        self._lock = Lock()
        self._generation = 0
        self._pending: WorkspaceSnapshot | None = None

    def keys(self, project_id: str | None = None) -> list[ObservationKey]:
        return [HARNESS_KEY]

    def follow_ups(self, changes: Sequence[StoreChange]) -> list[ObservationKey]:
        return []

    def request(self, keys: Sequence[ObservationKey]) -> list[ObservationTicket]:
        # Any key means the one harness key; no key means no ticket. A
        # single-shot collector observes everything afresh whatever is asked.
        if not keys:
            return []
        with self._lock:
            self._generation += 1
            return [ObservationTicket(HARNESS_KEY, self._generation)]

    def is_current(self, ticket: ObservationTicket) -> bool:
        with self._lock:
            return ticket.generation == self._generation

    def observe(self, ticket: ObservationTicket) -> ObservationOutcome:
        if not self.is_current(ticket):
            return ObservationOutcome(ticket, accepted=False)
        snapshot = self.collector.refresh()
        with self._lock:
            if ticket.generation != self._generation:
                return ObservationOutcome(ticket, accepted=False)
            self._pending = snapshot
        return ObservationOutcome(ticket, accepted=True)

    def publish(self, store: WorkspaceObservationStore) -> list[StoreChange]:
        with self._lock:
            snapshot, self._pending = self._pending, None
        if snapshot is None:
            return []
        return [store.replace(snapshot)]


class SequenceCollector:
    def __init__(
        self, *results: WorkspaceSnapshot | Exception, release: Event | None = None
    ) -> None:
        self.results = list(results)
        self.lock = Lock()
        self.calls = 0
        # A gated collector holds every observation until the test releases
        # it, so what the app shows before the first result is deterministic.
        self.release = release

    def refresh(self) -> WorkspaceSnapshot:
        if self.release is not None:
            self.release.wait(timeout=RELEASE_TIMEOUT)
        with self.lock:
            result = self.results.pop(0)
            self.calls += 1
        if isinstance(result, Exception):
            raise result
        return result


class SnapshotQuerySource:
    """Serve Query Pages, Project Totals and Resolved Issues from one snapshot.

    The shipped app never enumerates a Project; it asks a Query Source for
    pages. This source answers from the first Project of a Workspace Snapshot
    so a test can drive the app with the snapshot it hands the collector,
    and ``serve`` swaps that snapshot for the one a later observation carries.
    An Issue page honours the submitted search text and column ordering the
    way the local Markdown source does, and a Pull Request page a small
    stand-in for the provider's search.
    """

    def __init__(
        self, snapshot: WorkspaceSnapshot, *, release: Event | None = None
    ) -> None:
        # A gated source holds its page and totals until the test releases
        # it, so what the app shows before the first result is deterministic.
        self.release = release
        # What the source reports about itself beside every observation,
        # such as a GitHub rate limit running low.
        self.warnings: tuple[Diagnostic, ...] = ()
        self.serve(snapshot)

    def serve(self, snapshot: WorkspaceSnapshot) -> None:
        """Answer later queries from this snapshot's first Project."""
        self.project: ProjectObservation = snapshot.projects[0]
        self.context = SourceContext(
            project_id=self.project.project_id,
            repository_id=self.project.repository_id,
            source="github",
            location=self.project.primary_anchor,
        )
        self.open_blockers = collection_open_blockers(self._issues())

    def _wait_for_release(self) -> None:
        if self.release is not None:
            self.release.wait(timeout=RELEASE_TIMEOUT)

    def search_prompt(self, kind: ResourceKind) -> str:
        return "Search Issues (Enter)"

    def supports_sort(self, request: QueryRequest, column: str) -> bool:
        return is_issue_sort_column(column) and parse_search(request.query).sort is None

    def source_diagnostics(self) -> tuple[Diagnostic, ...]:
        return self.warnings

    def _freshness(self, kind: ResourceKind) -> tuple[SourceStatus, str | None]:
        """Report the status and last good time the snapshot observed one kind at."""
        snapshot = self.project.snapshot
        if snapshot is None:
            return "unavailable", None
        if kind == "issues":
            return snapshot.issue_source_status, snapshot.issue_source_last_good_at
        return snapshot.pull_request_status, snapshot.pull_request_last_good_at

    def _issues(self) -> Sequence[IssueProfile]:
        return self.project.snapshot.issues if self.project.snapshot else ()

    def _pull_requests(self) -> Sequence[PullRequest]:
        return self.project.snapshot.pull_requests if self.project.snapshot else ()

    def _auxiliary(self, issue: IssueProfile) -> AuxiliaryObservation:
        snapshot = snapshot_of(self.project)
        return AuxiliaryObservation(
            status="fresh",
            attempted_at=NOW,
            last_good_at=NOW,
            activity=snapshot.issue_activity.get(issue.id),
            label_colors=snapshot.label_colors,
            open_blockers=self.open_blockers[issue.id],
        )

    def _matching_issues(self, request: QueryRequest) -> list[IssueProfile]:
        """The Issues the submitted state, search text and ordering select."""
        parsed = parse_search(request.query)
        terms = tuple(term.casefold() for term in parsed.terms)
        found = [
            issue
            for issue in self._issues()
            if in_lifecycle(issue, request.state, self.open_blockers)
            and matches_issue_search(
                issue, self.project, frozenset(IssueSearchField), terms
            )
        ]
        ordering = request.ordering
        if parsed.sort:
            # A sort qualifier in the submitted text owns the order.
            column = "created" if parsed.sort.field == "created" else "last_action"
            ordering = column + (":desc" if parsed.sort.descending else ":asc")
        if ordering == "provider-default":
            return found
        column, _, direction = ordering.rpartition(":")
        assert is_issue_sort_column(column)
        return sort_issues(found, self.project, column, descending=direction == "desc")

    def _matching_pull_requests(self, request: QueryRequest) -> list[PullRequest]:
        """The Pull Requests the submitted state and search text select.

        A stand-in for the provider's search: plain terms match the number,
        title, Project, Branches and author, and ``draft:`` and ``author:``
        qualifiers filter as GitHub's do; newest updated first.
        """
        state = request.state
        # A Pull Request query never asks for Ready; the request refuses it.
        assert state != "ready"
        states = {"open", "closed"} if state == "all" else {state}
        terms: list[str] = []
        qualifiers: list[tuple[str, str]] = []
        for token in parse_search(request.query).terms:
            field, separator, value = token.casefold().partition(":")
            if separator and field in {"draft", "author"}:
                qualifiers.append((field, value))
            else:
                terms.append(token.casefold())
        found = [
            pull_request
            for pull_request in self._pull_requests()
            if ("open" if pull_request.state == "open" else "closed") in states
            and all(
                term in _pull_request_text(pull_request, self.project) for term in terms
            )
            and all(
                pull_request.is_draft == (value == "true")
                if field == "draft"
                else (pull_request.author or "").casefold() == value
                for field, value in qualifiers
            )
        ]
        return sorted(found, key=lambda found: found.updated_at, reverse=True)

    def query_page(self, request: QueryRequest) -> PageObservation:
        self._wait_for_release()
        return PageObservation(self._page(request), self._totals(request.kind))

    def _page(self, request: QueryRequest) -> QueryPage:
        status, last_good_at = self._freshness(request.kind)
        if status == "unavailable":
            return QueryPage(
                context=self.context,
                request=request,
                effective_ordering=request.ordering,
                status="unavailable",
                attempted_at=NOW,
                last_good_at=None,
                returned_count=0,
                matched_count=None,
                next_cursor=None,
                continuation="unavailable",
                result_limit=None,
            )
        token = decode_continuation(request.cursor) if request.cursor else None
        verify_continuation(token, self.context, request)
        offset = token.offset if token else 0
        window = slice(offset, offset + request.page_size)
        issues: Sequence[IssueProfile] = ()
        pull_requests: Sequence[PullRequest] = ()
        if request.kind == "issues":
            found_issues = self._matching_issues(request)
            matched, issues = len(found_issues), found_issues[window]
        else:
            found_pull_requests = self._matching_pull_requests(request)
            matched, pull_requests = (
                len(found_pull_requests),
                found_pull_requests[window],
            )
        end = offset + len(issues) + len(pull_requests)
        next_cursor = (
            encode_continuation(
                Continuation(
                    fingerprint=context_fingerprint(self.context, request), offset=end
                )
            )
            if end < matched
            else None
        )
        return QueryPage(
            context=self.context,
            request=request,
            effective_ordering=request.ordering,
            status=status,
            attempted_at=NOW,
            last_good_at=last_good_at,
            issues=issues,
            pull_requests=pull_requests,
            auxiliary={issue.id: self._auxiliary(issue) for issue in issues},
            returned_count=len(issues) + len(pull_requests),
            matched_count=matched,
            next_cursor=next_cursor,
            continuation="more" if next_cursor else "end",
            result_limit=None,
        )

    def _totals(self, kind: ResourceKind) -> ProjectTotals:
        status, last_good_at = self._freshness(kind)
        if status == "unavailable":
            return ProjectTotals(
                context=self.context,
                kind=kind,
                open_count=None,
                closed_count=None,
                status="unavailable",
                attempted_at=NOW,
                last_good_at=None,
            )
        states = [
            record.state
            for record in (
                self._issues() if kind == "issues" else self._pull_requests()
            )
        ]
        opened = states.count("open")
        return ProjectTotals(
            context=self.context,
            kind=kind,
            open_count=opened,
            closed_count=len(states) - opened,
            status=status,
            attempted_at=NOW,
            last_good_at=last_good_at,
        )

    def resolve_identities(
        self, identities: Sequence[str]
    ) -> tuple[ResolvedIssue, ...]:
        status, last_good_at = self._freshness("issues")
        if status == "unavailable":
            return tuple(
                ResolvedIssue(
                    context=self.context,
                    issue_id=identity,
                    outcome="unavailable",
                    status="unavailable",
                    attempted_at=NOW,
                    last_good_at=None,
                )
                for identity in dict.fromkeys(identities)
            )
        issues = {issue.id: issue for issue in self._issues()}
        return tuple(
            ResolvedIssue(
                context=self.context,
                issue_id=identity,
                outcome="resolved" if identity in issues else "not-resolved",
                issue=issues.get(identity),
                auxiliary=self._auxiliary(issues[identity])
                if identity in issues
                else None,
                status=status,
                attempted_at=NOW,
                last_good_at=last_good_at,
            )
            for identity in dict.fromkeys(identities)
        )

    def enumerate_source(self, kind: ResourceKind) -> SourceEnumeration:
        status, last_good_at = self._freshness(kind)
        return SourceEnumeration(
            context=self.context,
            kind=kind,
            issues=self._issues() if kind == "issues" else (),
            pull_requests=self._pull_requests() if kind == "pull-requests" else (),
            status=status,
            attempted_at=NOW,
            last_good_at=last_good_at,
        )


def issue_rows(
    snapshot: WorkspaceSnapshot, query: IssueListQuery | None = None
) -> ListResult[IssueListRow, IssueListSummary]:
    """List a snapshot's Issues as the dashboard lists the page ``query`` asks for.

    The first Project's Issues are served as one Query Page with its Project
    Totals, the way ``SnapshotQuerySource`` serves the app, and the store
    projects that page's rows.
    """
    query = query or IssueListQuery()
    observed = SnapshotQuerySource(snapshot).query_page(
        QueryRequest(
            kind="issues", query=query.text, state=query.lifecycle, page_size=100
        )
    )
    store = PagedObservationStore(snapshot)
    store.accept_page("issues", observed.page)
    store.accept_totals(observed.totals)
    return store.query_issues()


def _pull_request_text(pull_request: PullRequest, project: ProjectObservation) -> str:
    """The text a plain search term is matched against, casefolded."""
    return "\n".join(
        (
            f"#{pull_request.number}",
            pull_request.title,
            project.display_label,
            pull_request.head_branch,
            pull_request.base_branch,
            pull_request.author or "",
        )
    ).casefold()


def dashboard_app(
    collector: SnapshotCollector | ObservationScheduler,
    *,
    snapshot: WorkspaceSnapshot | None = None,
    refresh_seconds: float = 0,
    query_refresh_seconds: float = 0,
    refresh_indicator_seconds: float = 0.75,
    fetcher: RemoteFetcher | None = None,
    cleaner: CleanupAdapter | None = None,
    finished_cleaner: FinishedCleanupAdapter | None = None,
    launcher_configuration: LauncherConfiguration | None = None,
    pane_shower: PaneShower | None = None,
    harness_check: Callable[[], bool | None] | None = None,
    reviewer: ChangeReviewer | None = None,
    release: Event | None = None,
    event_log: EventLog | None = None,
    rate_limit: LatestRateLimit | None = None,
    attendance: Attendance | None = None,
    runtime_stats_seconds: float = 1.0,
    git_timeout: float = 10,
    effective_keys: EffectiveKeys = DEFAULT_KEYS,
    find_checkout: CheckoutFinder = find_nothing,
) -> DashpotApp:
    """Build the shipped app over a collector, its queries served from a snapshot.

    A snapshot collector is scheduled as ``HARNESS_KEY``. Without an
    explicit ``snapshot`` the Query Sources answer from the first one a
    scripted collector will observe; ``serve_snapshot`` moves them on when a
    later observation should be queried too.
    """
    if snapshot is None:
        assert isinstance(collector, SequenceCollector)
        snapshot = next(
            result
            for result in collector.results
            if isinstance(result, WorkspaceSnapshot)
        )
    app = DashpotApp(
        collector
        if isinstance(collector, ObservationScheduler)
        else SnapshotScheduler(collector),
        sources={
            key: SnapshotQuerySource(snapshot, release=release)
            for key in QUERY_SOURCE_KEYS
        },
        refresh_seconds=refresh_seconds,
        query_refresh_seconds=query_refresh_seconds,
        refresh_indicator_seconds=refresh_indicator_seconds,
        fetcher=fetcher,
        cleaner=cleaner,
        finished_cleaner=finished_cleaner,
        launcher_configuration=launcher_configuration,
        pane_shower=pane_shower,
        harness_check=harness_check,
        reviewer=reviewer,
        event_log=event_log,
        rate_limit=rate_limit,
        attendance=attendance,
        runtime_stats_seconds=runtime_stats_seconds,
        git_timeout=git_timeout,
        effective_keys=effective_keys,
        find_checkout=find_checkout,
    )
    # These tests assert settled layout and state, not intermediate animation frames.
    # Keep real rendering and Pilot synchronization while avoiding optional motion.
    app.animation_level = "none"
    return app


def serve_snapshot(app: DashpotApp, snapshot: WorkspaceSnapshot) -> None:
    """Have every Query Source answer from ``snapshot`` from now on."""
    for source in app.queries.sources.values():
        assert isinstance(source, SnapshotQuerySource)
        source.serve(snapshot)


def hold_sources(app: DashpotApp) -> Event:
    """Hold every Query Source's next answers until the returned Event is set."""
    gate = Event()
    for source in app.queries.sources.values():
        assert isinstance(source, SnapshotQuerySource)
        source.release = gate
    return gate


def page_summary(shown: int, matched: int | None = None) -> str:
    """The Issues pane's summary of a fresh page.

    A fresh page names no observation: it was answered by the attempt that
    just landed, so only a stale page says how old its records are.
    """
    matches = shown if matched is None else matched
    return f"{shown} shown · {matches} matches · fresh"


UNAVAILABLE_PAGE_SUMMARY = "0 shown · ? matches · unavailable"


def observation_landed(app: DashpotApp, revision: int) -> bool:
    """Report whether observation ``revision``, both pages and both totals rendered.

    The app waits on its page and totals queries as well as the observation,
    and a restarted page keeps showing the page it replaces until its query
    answers, so a test reads the dashboard only once every query has answered.
    """
    return (
        app.store.revision >= revision
        and set(app.store.pages) == {"issues", "pull-requests"}
        and set(app.store.totals) == {"issues", "pull-requests"}
        and not app.queries.busy
    )


def first_load_landed(app: DashpotApp) -> bool:
    """Report whether the first observation, both first pages and both totals rendered."""
    return observation_landed(app, 1)


async def settle_screen(app: DashpotApp, pilot: Pilot[None], what: str) -> None:
    """Drive the app until every region on the current screen has settled.

    Wait on a proxy for the change first, as ``settled`` asks; ``what`` names
    the layout in the failure when it does not settle.
    """

    def regions() -> tuple[Region, ...]:
        return tuple(widget.region for widget in app.screen.query("*"))

    await settled(pilot, regions, what)


async def show_query_peer(
    app: DashpotApp, pilot: Pilot[None]
) -> IssuesPullRequestsScreen:
    """Switch directly to the query peer and wait for its first layout to settle.

    The screen switches a frame or more before its panes are laid out, so a
    test reading geometry once the switch is seen could read a passing layout.
    """
    await pilot.press("2")
    await wait_until(lambda: current_screen(app) is app.query_screen)
    await settle_screen(app, pilot, "the query peer")
    return app.query_screen


async def await_issue_page(
    app: DashpotApp, matching: Callable[[QueryRequest], bool]
) -> None:
    """Wait until the Issues navigation accepts a page whose request matches.

    A restart updates the navigation's request as it dispatches the query, so
    the request alone says only that the query was issued, and the navigation
    goes on showing the page it replaces until one is accepted. A test that
    then acts on the accepted page — paging with its continuation, reading its
    rows — waits for that page rather than for the request or the shown page.
    """
    navigation = app.queries.navigation["issues"]
    await wait_until(
        lambda: (page := navigation.page) is not None and matching(page.request)
    )


async def show_issue_states(app: DashpotApp, state: str) -> None:
    """Choose an Issue lifecycle filter and wait for its page to land."""
    app.query_screen.query_one("#issue-state", Select).value = state
    await await_issue_page(app, lambda request: request.state == state)


async def open_issue_view(app: DashpotApp, pilot: Pilot[None]) -> IssueScreen:
    """Open the selected Issue with Enter and wait for its identities to settle.

    Opening an Issue resolves the identities it relates to, and the view
    updates its panes once they land; a test that read them earlier would
    read the projection before them.
    """
    if current_screen(app) is not app.query_screen:
        await show_query_peer(app, pilot)
    app.query_screen.issue_table().focus()
    await pilot.press("enter")
    screen = await await_screen(app, IssueScreen)
    await wait_until(lambda: not app.queries.busy)
    await settle_screen(app, pilot, "the Issue view")
    return screen


def current[S: Screen[Any]](app: App[Any], kind: type[S]) -> S:
    """The screen the app is showing, which the test expects to be a ``kind``."""
    screen = current_screen(app)
    assert isinstance(screen, kind)
    return screen


def mounted_screen[S: Screen[Any]](app: App[Any], kind: type[S]) -> S | None:
    """The current screen once it is a ``kind`` and has mounted, or ``None``.

    The dashboard pushes a screen without awaiting it, and Textual makes a
    pushed screen the current one before it composes its widgets and runs its
    mount handler, so a test that read the screen as soon as it was current
    could find no widget, or read it half built. Once it has mounted, so has
    every widget it composes.
    """
    screen = current_screen(app)
    return screen if isinstance(screen, kind) and screen.is_mounted else None


async def await_screen[S: Screen[Any]](app: App[Any], kind: type[S]) -> S:
    """Wait until a pushed ``kind`` is the current screen and has mounted, and return it.

    Its focus, its layout and its Footer's keys come later: wait on
    ``app.focused``, with ``settle_screen`` and with ``footer_showing``.
    """
    await wait_until(lambda: mounted_screen(app, kind) is not None)
    return required(mounted_screen(app, kind))


async def await_resolved_identities(app: DashpotApp, *issue_ids: str) -> None:
    """Request the Issues the observed Agent Runs are bound to and await them.

    The shipped scheduler publishes Agent Runs on their own key, and the app
    resolves the Issues they name when that key lands; a snapshot collector
    publishes one workspace key, so a test asks for the resolution itself.
    """
    app.request_identities()
    await wait_until(
        lambda: all(issue_id in app.store.resolved for issue_id in issue_ids)
    )


def assert_panes_stack_above_full_width_issues_pane(app: DashpotApp) -> None:
    """The Pull Requests pane stacks above the full-width Issue table."""
    body = app.query_screen.query_one("#query-body")
    list_row = app.query_screen.query_one("#query-list-row")
    pull_requests = app.query_screen.query_one("#pull-requests-pane")
    issues_pane = app.query_screen.query_one("#issues-pane")

    assert pull_requests.region.y - list_row.region.y == PANE_MARGIN
    assert issues_pane.region.y - pull_requests.region.bottom == PANE_MARGIN
    for pane in (pull_requests, issues_pane):
        assert pane.region.x == body.region.x
        assert pane.region.width == body.region.width
    assert issues_pane.region.height >= 6
    assert not app.query("#detail-row")
    assert not app.query("#project-pane")
    assert not app.query("#selection-pane")


def selected_title(app: DashpotApp) -> str:
    """The compact label of the Issue the table cursor is on."""
    assert app.query_screen.issue_table_controller.selected_row_key is not None
    return selection_title(
        app.query_screen.issue_table_controller.rows_by_key[
            app.query_screen.issue_table_controller.selected_row_key
        ]
    )


def pane_title(node: DOMNode, selector: str) -> str:
    """The border title of the pane ``selector`` names under ``node``, as plain text."""
    title = node.query_one(selector)._border_title
    assert title is not None
    return title.plain


def pane_subtitle(node: DOMNode, selector: str) -> str:
    """The border subtitle of the pane ``selector`` names under ``node``, as plain text."""
    subtitle = node.query_one(selector)._border_subtitle
    assert subtitle is not None
    return subtitle.plain


def issue_metadata_text(context: IssueListRow) -> str:
    return detail_items_text(issue_metadata_items(context))


def list_rows(
    count: int, *, prefix: str = "row", issue_id: str | None = None
) -> tuple[ListRow, ...]:
    """Generic pane records standing in for the Sessions and Worktrees rows."""
    return tuple(
        ListRow(f"{prefix}-{index}", (f"{prefix} {index}", "detail"), issue_id=issue_id)
        for index in range(count)
    )


def prepare_pane(app: DashpotApp, pane_id: str) -> ListPane:
    """A pane with the two generic columns the shell tests fill in."""
    pane = app.query_one(f"#{pane_id}", ListPane)
    if not pane.table.columns:
        pane.table.add_column("NAME", key="name")
        pane.table.add_column("DETAIL", key="detail")
    return pane


def pane_chrome(pane: ListPane) -> int:
    """The frame, header and any horizontal scrollbar around a pane's records."""
    return 2 + 1 + (1 if pane.table.show_horizontal_scrollbar else 0)


def footer_entries(app: DashpotApp) -> dict[str, str]:
    """The description of each key the rendered Footer shows, by key.

    A binding that is unavailable is still composed but hidden, so only the
    shown entries count.
    """
    return {
        widget.key: widget.description
        for widget in app.screen.query(FooterKey)
        if widget.display
    }


def footer_keys(app: DashpotApp) -> set[str]:
    """The keys the rendered Footer shows, excluding hidden bindings."""
    return set(footer_entries(app))


async def footer_showing(
    app: DashpotApp, expected: Iterable[str], *, without: Iterable[str] = ()
) -> dict[str, str]:
    """Wait for the Footer to show ``expected`` and none of ``without``.

    The Footer recomposes a frame or more after its bindings change, and
    empties itself for a frame or two while it does, so the entries returned
    are those of the reading that showed what the test expects rather than of
    one taken after a pause. An emptied Footer shows no key at all, so a key
    that should be gone is waited out with ``without`` beside a key that
    should be shown. A key in ``expected`` proves the Footer has recomposed
    only when it was not shown before the change: one shown in both states
    can be read from the Footer the change replaces.
    """
    wanted, unwanted = set(expected), set(without)
    shown: dict[str, str] = {}

    def showing() -> bool:
        nonlocal shown
        shown = footer_entries(app)
        return wanted <= shown.keys() and unwanted.isdisjoint(shown)

    try:
        await wait_until(showing)
    except AssertionError:
        raise AssertionError(
            f"the Footer never showed {sorted(wanted)} without {sorted(unwanted)}; "
            f"it last showed {sorted(shown)}"
        ) from None
    return shown


def toasts(app: DashpotApp) -> list[str]:
    """The messages of every toast the app has shown, oldest first.

    Textual keeps its notifications private; this is the one place a test
    reads them.
    """
    return [notification.message for notification in app._notifications]


def toast_titles(app: DashpotApp) -> list[str]:
    """The titles of every toast the app has shown, oldest first."""
    return [notification.title for notification in app._notifications]


async def open_legend(app: DashpotApp) -> LegendScreen:
    """Open the whole Legend as the command palette's entry does."""
    await app.run_action("legend")
    return await await_screen(app, LegendScreen)


async def open_information(app: DashpotApp, pilot: Pilot[None]) -> InformationScreen:
    """Open what ``?`` explains on the current screen."""
    await pilot.press("question_mark")
    return await await_screen(app, InformationScreen)


def legend_keys_text(app: DashpotApp) -> str:
    """Every key line the open Legend lists, across its groups."""
    return "\n".join(
        str(section.render()) for section in app.screen.query(".legend-keys")
    )

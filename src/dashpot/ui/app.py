"""Compose the application, its long-lived peer screens, and their panes."""

from __future__ import annotations

import asyncio
import signal
from collections.abc import Callable, Collection, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, suppress
from dataclasses import replace
from datetime import UTC, datetime
from functools import cache, partial
from itertools import chain
from pathlib import Path
from typing import Any, ClassVar, cast, override

from rich.console import RenderableType
from textual import events, on
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding, BindingType
from textual.containers import Container, Vertical
from textual.content import Content
from textual.geometry import Size
from textual.message import Message
from textual.screen import Screen
from textual.theme import Theme
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import DataTable, Input, Select, Static
from textual.worker import get_current_worker

from ..core.commands import RunningCommands
from ..core.diagnostics import Diagnostic
from ..core.errors import failure_text
from ..core.event_filter import EventFilter
from ..core.event_log import (
    DASHBOARD_RECENT_EVENTS,
    DASHBOARD_RECENT_WINDOW,
    EventLog,
    carry_current_span,
    unrecorded_event_log,
    use_event_log,
)
from ..core.event_log_files import event_log_large_diagnostic, event_log_size
from ..core.event_log_index import IndexedFile
from ..core.runtime_events import EventLevel, UnattendedPauseChanged
from ..github.github import LatestRateLimit
from ..observation.collect import ObservationScheduler
from ..observation.issue_list import row_blockers
from ..observation.observation_store import ObservedDiagnostic
from ..observation.paged_store import PagedObservationStore
from ..observation.related_rows import FocusedSource, query_related_rows
from ..observation.session_list import SessionListRow, resume_command
from ..observation.worktree_list import WorktreeListRow
from ..project.settings import default_settings_path
from ..queries.page_navigation import totals_text
from ..queries.pages import QUERY_SOURCE_KEYS, QuerySource, ResourceKind
from ..repository.change_review import ChangeReviewer, ReviewLauncher
from ..repository.cleanup import CleanupAdapter, FinishedCleanupAdapter
from ..repository.fetch import RemoteFetcher
from ..repository.worktree_launcher import LauncherConfiguration, WorktreeOpener
from ..sessions.session_panes import PaneShower, SessionPaneSwitcher
from .attendance import Attendance, AttendanceChange
from .change_events import (
    AgentSessionChanges,
    DiagnosticChanges,
    identify_one_project,
)
from .cleanup_flow import CleanupFlow, CleanupSelection
from .cleanup_view import CleanupReportScreen, CleanupScreen
from .code_map_screen import CheckoutFinder, CodeMapScreen, find_nothing
from .column_editor import IssueColumnEditor
from .endings import end_on
from .event_files import EventSource
from .fetch_flow import RemoteFetchFlow
from .finished_flow import FinishedCleanupFlow
from .finished_view import FinishedRemovalScreen, FinishedWorktreesScreen
from .focus_table import FocusCursorTable
from .issue_cells import issue_state_colors
from .issue_table import COLUMNS_BY_KEY, ColumnKey, IssueTable, shown_columns
from .issue_table_controller import IssueTableController
from .issue_view import IssueScreen
from .item_filter import ISSUE_LIFECYCLE_STATUSES, ItemFilterBar, next_status
from .key_actions import (
    DEFAULT_KEYS,
    PEER_SCREEN_ACTIONS,
    EffectiveKeys,
    action_binding,
)
from .key_names import NAMED_KEYS, key_character
from .keyed_table import capture_selection
from .legend import (
    DIAGNOSTICS_LABEL,
    RELATED_ROWS_LABEL,
    STATUS_BAR_LABEL,
    HasInformation,
    KeyGroup,
    LegendScreen,
    ScreenInformation,
    sections_of,
)
from .list_pane import ISSUE_PANE_LABEL, ListPane
from .list_queries import ListQueries
from .messages import (
    AttachmentProbed,
    BodyResized,
    CleanupFinished,
    CleanupInspected,
    EventLogMeasured,
    FetchFinished,
    FinishedRemovalEnded,
    FinishedWorktreeRemoved,
    FinishedWorktreesFound,
    HarnessesChecked,
    IdentitiesFinished,
    ObservationFinished,
    ObservationTrigger,
    PageFinished,
    ReviewOpened,
    SessionPaneShown,
    WorktreeLaunched,
)
from .observation_runner import (
    Acceptance,
    DroppedObservation,
    FailedObservation,
    ObservationRunner,
)
from .page_runner import PageRunner
from .pane_layout import PANE_FRAME, fit_panes, keeps_minimum
from .panes import (
    DASHBOARD_PANE_SPECS,
    QUERY_PANE_SPECS,
    ListPaneId,
    PaneContext,
    PaneSpec,
)
from .peer_screen import (
    PeerBody,
    PeerFooter,
    PeerScreen,
    peer_surfaces_mounted,
)
from .refresh_spans import Refresh, refresh_trigger
from .review_table import ReviewTable
from .runtime_events_view import EventProject
from .runtime_view import RuntimeScreen, RuntimeTab
from .session_table import SessionTable
from .status_bar import PEER_ORDER, PeerName, PeerSelected, PeerStatusBar
from .worktree_table import WorktreeTable

# The focus cycle is an override of Textual's own hidden Tab bindings, not a
# Binding of the dashboard's; the Legend lists it as the keys a person presses.
FOCUS_CYCLE_BINDINGS: tuple[BindingType, ...] = (
    ("tab", "focus_next", "Next list"),
    ("shift+tab", "focus_previous", "Previous list"),
)

# What the same keys do on a temporary screen, which has no lists to go through.
FOCUS_BINDINGS: tuple[BindingType, ...] = (
    ("tab", "focus_next", "Move the focus on"),
    ("shift+tab", "focus_previous", "Move the focus back"),
)

# The Issue pane's frame, filter bar and one table line. The fitting
# arithmetic holds this minimum against the Pull Requests pane rather than the
# stylesheet holding it against the body: a body too short for the whole stack
# then shrinks the Issue pane instead of overflowing it, so the pane's bottom
# border stays the body's last row, the one row the floating alert overlays.
ISSUE_PANE_MINIMUM = PANE_FRAME + ItemFilterBar.HEIGHT + 1


def current_screen(app: App[Any]) -> object:
    """The screen the app is showing, for a check of which one it is.

    Textual types ``App.screen`` as ``Screen[object]``, and ``Screen`` is
    invariant, so ty takes a check of ``app.screen`` against a screen with
    another result type to be impossible, and leaves what follows unchecked.
    """
    return app.screen


def cycle_table_focus(
    tables: tuple[FocusCursorTable[Any], ...], focused: Widget | None, step: int
) -> bool:
    """Move focus within one peer's table cycle when a table owns it."""
    if focused not in tables:
        return False
    tables[(tables.index(focused) + step) % len(tables)].focus()
    return True


class DashboardScreen(PeerScreen):
    """Present Sessions, Worktrees and Branches as the default long-lived peer."""

    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding("dashboard.fetch", "fetch", "Fetch & prune remotes"),
        action_binding("dashboard.cleanup", "cleanup", "Delete Branch/Worktree"),
    ]

    @classmethod
    def information(cls) -> ScreenInformation:
        """Its keys, those of its panes and dialogs, and what its panes show."""
        return ScreenInformation(
            "Dashboard",
            (
                KeyGroup("Dashboard", tuple(cls.BINDINGS)),
                KeyGroup("Sessions pane", tuple(SessionTable.BINDINGS)),
                KeyGroup("Worktrees pane", tuple(WorktreeTable.BINDINGS)),
                KeyGroup("Cleanup preview", tuple(CleanupScreen.BINDINGS)),
                KeyGroup("Cleanup report", tuple(CleanupReportScreen.BINDINGS)),
                KeyGroup("Finished Worktrees", tuple(FinishedWorktreesScreen.BINDINGS)),
                KeyGroup(
                    "Finished Worktree removals", tuple(FinishedRemovalScreen.BINDINGS)
                ),
            ),
            sections_of(
                *(spec.label for spec in DASHBOARD_PANE_SPECS), RELATED_ROWS_LABEL
            ),
        )

    @override
    def compose(self) -> ComposeResult:
        yield PeerStatusBar("dashboard")
        with PeerBody(id="body"):
            with Container(id="list-row"):
                for spec in DASHBOARD_PANE_SPECS:
                    yield ListPane.from_spec(spec)
            # The alert floats on the body's own readout layer, so appearing
            # and disappearing never changes the height the panes are fitted
            # into; see the pane stack's note in the stylesheet.
            yield Static("", id="alert", markup=False)
        yield Static("", id="diagnostics", markup=False)
        yield PeerFooter()

    def list_pane(self, pane_id: ListPaneId) -> ListPane:
        """One Dashboard list pane by its declared id."""
        return self.query_one(f"#{pane_id}", ListPane)

    def sessions_pane(self) -> ListPane:
        return self.list_pane("sessions-pane")

    def branches_pane(self) -> ListPane:
        return self.list_pane("branches-pane")

    def worktrees_pane(self) -> ListPane:
        return self.list_pane("worktrees-pane")

    def list_panes(self) -> tuple[ListPane, ...]:
        """The Dashboard panes in reading order."""
        return tuple(self.list_pane(spec.pane_id) for spec in DASHBOARD_PANE_SPECS)

    def focus_tables(self) -> tuple[FocusCursorTable[Any], ...]:
        """The Dashboard tables in composition order."""
        return tuple(self.query_one("#body").query(FocusCursorTable))

    @override
    def surfaces_mounted(self) -> bool:
        """Report whether updates can still reach every Dashboard surface."""
        return peer_surfaces_mounted(
            self, tuple(spec.pane_id for spec in DASHBOARD_PANE_SPECS)
        )

    def on_mount(self) -> None:
        self.sessions_pane().table.focus()
        self.app.theme_changed_signal.subscribe(self, self.on_theme_changed)
        self.update_status()

    def on_theme_changed(self, _theme: Theme) -> None:
        """Re-render semantic colours for the new theme brightness."""
        if self.dashpot.store.has_observations:
            self.reconcile_list_panes()
        self.update_status()

    def action_fetch(self) -> None:
        """Fetch the remotes behind the Branches pane, on explicit invocation."""
        self.dashpot.request_fetch()

    def action_cleanup(self) -> None:
        """Preview a Cleanup of the selected Branch or Worktree."""
        self.dashpot.request_cleanup(self.cleanup_selection())

    def cleanup_selection(self) -> CleanupSelection | None:
        """The selected Branch or Worktree row, when either pane owns focus."""
        for kind, pane in (
            ("branch", self.branches_pane()),
            ("worktree", self.worktrees_pane()),
        ):
            if self.focused is pane.table:
                key, _index = pane.highlighted()
                return None if key is None else CleanupSelection(kind, key)
        return None

    @override
    def selected_project_id(self) -> str | None:
        """The Project of the row under the focused table's cursor, if it has one."""
        for pane in self.list_panes():
            if self.focused is pane.table:
                key, _index = pane.highlighted()
                record = None if key is None else pane.record(key)
                project = None if record is None else record.project
                return None if project is None else project.project_id
        return None

    @override
    def cycle_list_focus(self, step: int) -> bool:
        """Move focus within the Dashboard table cycle when one owns it."""
        return cycle_table_focus(self.focus_tables(), self.focused, step)

    def on_focus_cursor_table_row_boundary_reached(
        self, event: FocusCursorTable.RowBoundaryReached
    ) -> None:
        """Move focus when the current Dashboard table reaches a row boundary."""
        if self.focused is event.control:
            self.cycle_list_focus(event.step)

    def on_body_resized(self, message: BodyResized) -> None:
        if not self.is_mounted or not self.surfaces_mounted():
            return
        self.fit_list_panes(message.size)

    def on_list_pane_rows_changed(self, _message: ListPane.RowsChanged) -> None:
        if not self.is_mounted or not self.surfaces_mounted():
            return
        self.refresh_bindings()
        self.fit_list_panes(self.query_one("#body").size)

    def fit_list_panes(self, body: Size) -> None:
        """Fit Dashboard lists to their content cap within the peer body."""
        panes = self.list_panes()
        caps = fit_panes(
            body.height,
            0,
            tuple(pane.height_wish() for pane in panes),
        )
        for pane, content_height_cap in zip(panes, caps, strict=True):
            pane.fit_rows(content_height_cap)

    def reconcile_list_panes(self) -> None:
        """Re-list every Dashboard record from the shared store."""
        context = PaneContext(
            self.dashpot.store,
            self.dashpot.queries.navigation,
            dark=self.app.current_theme.dark,
            now=datetime.now(UTC),
            any_harness_integrated=self.dashpot.any_harness_integrated,
        )
        for spec in DASHBOARD_PANE_SPECS:
            self.list_pane(spec.pane_id).show(spec.rows(context))
        self.update_related_rows()

    def records(self) -> tuple[FocusedSource, ...]:
        """The Dashboard records last rendered into its three panes."""
        return tuple(chain.from_iterable(pane.records for pane in self.list_panes()))

    def update_related_rows(self, *, clear: bool = False) -> None:
        """Emphasize relationships that stay entirely within Dashboard."""
        if not self.is_mounted or not self.surfaces_mounted():
            return
        records = self.records()
        source: FocusedSource | None = None
        focused = self.focused
        if (
            not clear
            and current_screen(self.app) is self
            and isinstance(focused, FocusCursorTable)
        ):
            key, _index = capture_selection(focused)
            source = next((record for record in records if record.key == key), None)
        related = query_related_rows(source, records)
        for spec in DASHBOARD_PANE_SPECS:
            if spec.related is not None:
                self.list_pane(spec.pane_id).table.set_related_rows(
                    spec.related(related), spec.related_columns
                )

    @on(DataTable.RowHighlighted)
    def follow_cursor(self, event: DataTable.RowHighlighted) -> None:
        """Re-emphasise Dashboard relationships when its focused cursor moves."""
        if self.is_mounted and event.data_table.has_focus:
            self.update_related_rows()

    def on_focus_cursor_table_focus_changed(
        self, _event: FocusCursorTable.FocusChanged
    ) -> None:
        self.update_related_rows()

    # These run beside the ``PeerScreen`` handlers, so neither calls ``super()``.
    @override
    def on_screen_suspend(self, _: events.ScreenSuspend) -> None:
        self.update_related_rows(clear=True)

    @override
    def on_screen_resume(self, event: events.ScreenResume) -> None:
        self.call_after_refresh(self.update_related_rows)

    def on_worktree_table_open_requested(
        self, event: WorktreeTable.OpenRequested
    ) -> None:
        """Launch the Worktree captured by keyboard activation."""
        self.dashpot.request_worktree_open(event.key)

    def on_worktree_table_copy_requested(
        self, event: WorktreeTable.CopyRequested
    ) -> None:
        """Send the complete observed Worktree path to the terminal clipboard."""
        path = self.dashpot.worktree_path(event.key)
        if path is not None:
            self.app.copy_to_clipboard(str(path))
            self.app.notify("Path sent to clipboard")

    def on_worktree_table_remove_finished_requested(
        self, event: WorktreeTable.RemoveFinishedRequested
    ) -> None:
        """List the finished Worktrees of the Project the selected row is in."""
        self.dashpot.request_finished_cleanup(event.key)

    def on_session_table_pane_requested(
        self, event: SessionTable.PaneRequested
    ) -> None:
        """Show the tmux pane of the session captured by keyboard activation."""
        self.dashpot.request_session_pane(event.key)

    def on_review_table_review_requested(
        self, event: ReviewTable.ReviewRequested
    ) -> None:
        """Review the Worktree that the Sessions or Worktrees row named."""
        self.dashpot.request_review(event.worktree)

    def on_review_table_changes_requested(
        self, event: ReviewTable.ChangesRequested
    ) -> None:
        """Show the changed functions of the Worktree that a row named."""
        self.dashpot.map_changes(event.worktree)

    def on_session_table_resume_copy_requested(
        self, event: SessionTable.ResumeCopyRequested
    ) -> None:
        """Send an Orphaned Agent Run's resume command to the terminal clipboard."""
        # The row may have changed since the key was offered for it.
        command = self.dashpot.session_resume_command(event.key)
        if command is None:
            return
        self.app.copy_to_clipboard(command)
        # The command names a path, which is text, never markup.
        self.app.notify(f"Resume command sent to clipboard: {command}", markup=False)

    @override
    def reconcile_lists(self) -> None:
        """Re-list every pane."""
        self.reconcile_list_panes()


class IssuesPullRequestsScreen(PeerScreen):
    """Own the Pull Request and Issue query panes and their contextual actions."""

    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding("issues-pull-requests.search", "focus_search", "Search"),
        action_binding("issues.columns", "columns", "Columns"),
        action_binding(
            "issues-pull-requests.lifecycle", "cycle_issue_state", "Lifecycle"
        ),
        action_binding("issues-pull-requests.next-page", "next_page", "Next page"),
        action_binding(
            "issues-pull-requests.previous-page", "previous_page", "Previous page"
        ),
        # Not Home: the focused table and the search Input both bind it, so
        # the screen would never see it. Neither owns a plain letter.
        action_binding("issues-pull-requests.first-page", "restart_page", "First page"),
    ]

    @classmethod
    def information(cls) -> ScreenInformation:
        """Its keys, those of its table and its dialog, and what its panes show."""
        return ScreenInformation(
            "Issues & Pull Requests",
            (
                KeyGroup("Issues & Pull Requests", tuple(cls.BINDINGS)),
                KeyGroup("Issues pane", tuple(IssueTable.BINDINGS)),
                KeyGroup("column editor", tuple(IssueColumnEditor.BINDINGS)),
            ),
            sections_of(*(spec.label for spec in QUERY_PANE_SPECS), ISSUE_PANE_LABEL),
        )

    def __init__(self) -> None:
        super().__init__()
        self.issue_table_controller = IssueTableController(self)
        # The app is looked up when a page is submitted, not held from here.
        self.list_queries = ListQueries(
            lambda kind, **updates: self.dashpot.submit_page(kind, **updates)
        )
        query = self.list_queries.issues
        self.issue_filter_bar = ItemFilterBar(
            "issue",
            statuses=ISSUE_LIFECYCLE_STATUSES,
            status=query.lifecycle,
            query=query.text,
            placeholder="Search Issues",
            count="Loading page",
        )
        # The filter bar of each paged kind, composed once: the Issue table's
        # own and each list pane's from its spec.
        self.filter_bars: dict[ResourceKind, ItemFilterBar] = {
            "issues": self.issue_filter_bar
        }
        for spec in QUERY_PANE_SPECS:
            if spec.controls is not None and spec.query_kind is not None:
                self.filter_bars[spec.query_kind] = spec.controls()

    def page_kind(self) -> ResourceKind:
        """The paged kind of the list pane holding focus, else the Issue table's."""
        for spec in QUERY_PANE_SPECS:
            if (
                spec.query_kind is not None
                and self.list_pane(spec.pane_id).has_focus_within
            ):
                return spec.query_kind
        return "issues"

    @override
    def selected_project_id(self) -> str | None:
        """The Project of the Issue under the cursor, unless another pane has focus."""
        if self.page_kind() != "issues":
            return None
        key, _index = capture_selection(self.issue_table())
        row = None if key is None else self.issue_table_controller.rows_by_key.get(key)
        return None if row is None else row.project.project_id

    def action_next_page(self) -> None:
        self.dashpot.queries.next_page(self.page_kind())
        self.dashpot.render_pages()

    def action_previous_page(self) -> None:
        self.dashpot.queries.previous_page(self.page_kind())
        self.dashpot.render_pages()

    def action_restart_page(self) -> None:
        self.dashpot.queries.restart_page(self.page_kind())
        self.dashpot.render_pages()

    @override
    def compose(self) -> ComposeResult:
        yield PeerStatusBar("issues-pull-requests")
        with PeerBody(id="query-body"):
            with Container(id="query-list-row"):
                for spec in QUERY_PANE_SPECS:
                    yield ListPane.from_spec(spec, controls=self.pane_controls(spec))
                with Vertical(id="issues-pane"):
                    yield self.issue_filter_bar
                    yield IssueTable(
                        id="issues", cursor_type="row", zebra_stripes=False
                    )
            yield Static("", id="alert", markup=False)
        yield Static("", id="diagnostics", markup=False)
        yield PeerFooter()

    def issue_table(self) -> IssueTable:
        """The Issue table; `query_one` cannot name the cell type itself."""
        return self.query_one("#issues", IssueTable)

    def list_pane(self, pane_id: ListPaneId) -> ListPane:
        """One list pane by its spec's id."""
        return self.query_one(f"#{pane_id}", ListPane)

    def pull_requests_pane(self) -> ListPane:
        return self.list_pane("pull-requests-pane")

    def pane_controls(self, spec: PaneSpec) -> ItemFilterBar | None:
        """The filter bar composed for a pane's paged kind, when it has one."""
        return None if spec.query_kind is None else self.filter_bars[spec.query_kind]

    def filter_kind(self, control: Widget) -> ResourceKind:
        """The paged kind whose filter bar holds ``control``."""
        return next(
            kind
            for kind, bar in self.filter_bars.items()
            if control in (bar.search, bar.state)
        )

    def list_panes(self) -> tuple[ListPane, ...]:
        """The content-sized panes in reading order."""
        return tuple(self.list_pane(spec.pane_id) for spec in QUERY_PANE_SPECS)

    def focus_tables(self) -> tuple[FocusCursorTable[Any], ...]:
        """Return the query peer's shown tables in their composed reading order.

        A collapsed Issue pane hides its table, and Textual's `focus()` checks
        visibility rather than display, so the cycle must leave it out itself.
        """
        return tuple(
            table
            for table in self.query_one("#query-body").query(FocusCursorTable)
            if table.display
        )

    @override
    def surfaces_mounted(self) -> bool:
        """Report whether dashboard updates can still reach every surface.

        Every entry point that renders into the panes, the alert or the
        diagnostics asks first: a late message can be dispatched during
        shutdown while the widgets are being unmounted one by one.
        """
        return peer_surfaces_mounted(
            self,
            tuple(spec.pane_id for spec in QUERY_PANE_SPECS),
            extra_selectors=("#issues",),
        )

    def action_focus_search(self) -> None:
        """Focus the search of the focused pane's controls, else the Issue search.

        A pane whose source has nothing to search offers no search to focus.
        """
        for pane in self.list_panes():
            if (
                pane.has_focus_within
                and pane.controls is not None
                and not pane.controls.search.disabled
            ):
                pane.controls.search.focus()
                return
        self.issue_filter_bar.search.focus()

    @override
    def cycle_list_focus(self, step: int) -> bool:
        """Move focus to the next list when a list has it; otherwise decline."""
        return cycle_table_focus(self.focus_tables(), self.focused, step)

    def on_focus_cursor_table_row_boundary_reached(
        self, event: FocusCursorTable.RowBoundaryReached
    ) -> None:
        """Move focus when the focused table cannot move its row cursor."""
        if self.focused is event.control:
            self.cycle_list_focus(event.step)

    def on_focus_cursor_table_focus_changed(
        self, _event: FocusCursorTable.FocusChanged
    ) -> None:
        self.refresh_bindings()

    def on_mount(self) -> None:
        self.query_one("#issues-pane").border_title = Content(ISSUE_PANE_LABEL)
        self.issue_table_controller.show_table_columns(
            shown_columns(self.issue_table_controller.issue_view.columns, ())
        )
        self.pull_requests_pane().table.focus()
        self.app.theme_changed_signal.subscribe(self, self.on_theme_changed)
        for kind, bar in self.filter_bars.items():
            prompt = self.dashpot.queries.sources[kind].search_prompt(kind)
            bar.offer_search(prompt)
        self.issue_table_controller.update_loading()
        self.update_status()
        self.call_after_refresh(self.update_status)

    def on_theme_changed(self, _theme: Theme) -> None:
        """Re-render semantic table colors for the new theme brightness."""

        if self.dashpot.store.has_observations:
            self.issue_table_controller.reconcile_rows()
            # The list panes render their glyphs in explicit colours chosen
            # for the theme's brightness, so they repaint with the table.
            self.reconcile_list_panes()

    def action_columns(self) -> None:
        if self.page_kind() != "issues":
            return
        self.app.push_screen(
            IssueColumnEditor(self.issue_table_controller.issue_view.columns),
            self.issue_table_controller.apply_issue_columns,
        )

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Expose only actions meaningful for the focused query pane."""
        if isinstance(self.focused, Input):
            return None
        if action == "columns":
            if not self.surfaces_mounted():
                return None
            return True if self.query_one("#issues-pane").has_focus_within else None
        return True

    @on(DataTable.HeaderSelected, "#issues")
    def submit_column_ordering(self, event: DataTable.HeaderSelected) -> None:
        """Order the Issue table by the selected column."""
        self.order_issues_by(str(event.column_key.value))

    def order_issues_by(self, column: str) -> None:
        """Submit the column's ordering to the source, or reverse it."""
        queries = self.dashpot.queries
        if not queries.supports_sort("issues", column):
            self.notify(
                "This column cannot order the submitted source query",
                severity="information",
            )
            return
        if (
            column not in COLUMNS_BY_KEY
            or not COLUMNS_BY_KEY[cast("ColumnKey", column)].sortable
        ):
            return
        ordering = queries.navigation["issues"].request.ordering
        direction = "desc" if ordering == f"{column}:asc" else "asc"
        self.dashpot.submit_page("issues", ordering=f"{column}:{direction}")

    @on(Input.Submitted, ".item-search")
    def submit_search(self, event: Input.Submitted) -> None:
        """Submit a filter bar's search on Enter, whichever paged kind it filters."""
        event.stop()
        self.list_queries.submit_search(self.filter_kind(event.input), event.value)

    @on(Select.Changed, ".item-state")
    def change_lifecycle(self, event: Select.Changed) -> None:
        """Record a filter bar's chosen lifecycle, which submits its page."""
        self.list_queries.change_lifecycle(self.filter_kind(event.select), event.value)

    def action_cycle_issue_state(self) -> None:
        kind = self.page_kind()
        bar = self.filter_bars[kind]
        # Drive the owning control so the label, query and Select agree.
        bar.state.value = next_status(bar.statuses, self.list_queries.lifecycle(kind))

    def update_issue_inventory(self) -> None:
        """Title the Issue pane with the Project's totals, never the page's length."""
        self.query_one("#issues-pane").border_title = Content(
            f"{ISSUE_PANE_LABEL} · {totals_text(self.dashpot.store.totals.get('issues'))}"
        )

    def on_body_resized(self, message: BodyResized) -> None:
        # The last layout of a closing app can report after the screen has
        # been torn down; the panes it would fit are already gone.
        if not self.is_mounted or not self.surfaces_mounted():
            return
        self.fit_list_panes(message.size)
        self.issue_table_controller.update_page_summary()

    def on_list_pane_rows_changed(self, _message: ListPane.RowsChanged) -> None:
        # A pane's share depends on what every pane wants, so any change of
        # records refits them all.
        if not self.is_mounted or not self.surfaces_mounted():
            return
        self.refresh_bindings()
        self.fit_list_panes(self.query_one("#query-body").size)

    def fit_list_panes(self, body: Size) -> None:
        """Cap each list pane to the height left after the fixed minimums.

        The Issue pane keeps `ISSUE_PANE_MINIMUM` and its top gutter, so the
        Pull Requests cap shrinks first, to a frame with a count when nothing
        else fits. Only a body too short even for that shrinks the Issue pane
        itself, and then it collapses to a frame with its count, as a list pane
        does at a cap of zero: a filter control or table its frame clipped would
        otherwise stay focusable out of sight. The arithmetic is `pane_layout`'s;
        this method only gathers the widget facts and applies the result.
        """
        issues_pane = self.query_one("#issues-pane")
        fixed_height = ISSUE_PANE_MINIMUM + issues_pane.styles.margin.top
        panes = self.list_panes()
        caps = fit_panes(
            body.height,
            fixed_height,
            tuple(pane.height_wish() for pane in panes),
            controls_heights=tuple(pane.controls_height for pane in panes),
        )
        for pane, content_height_cap in zip(panes, caps, strict=True):
            pane.fit_rows(content_height_cap)
        issue_pane_fits = keeps_minimum(body.height, fixed_height, len(panes))
        self.issue_filter_bar.display = issue_pane_fits
        self.issue_table().display = issue_pane_fits

    def reconcile_list_panes(self) -> None:
        """Re-list every observed record from the store."""
        context = PaneContext(
            self.dashpot.store,
            self.dashpot.queries.navigation,
            dark=self.app.current_theme.dark,
            now=datetime.now(UTC),
        )
        for spec in QUERY_PANE_SPECS:
            self.list_pane(spec.pane_id).show(spec.rows(context))

    @on(DataTable.RowSelected, "#issues")
    def open_selected_issue(self, event: DataTable.RowSelected) -> None:
        """Open the Issue a person selected in the Issue table."""
        self.open_issue(str(event.row_key.value))

    def open_issue(self, key: str) -> None:
        """Read the Issue full-screen; nothing happens without an Issue row."""
        row = self.issue_table_controller.rows_by_key.get(key)
        if row is None:
            return
        context = self.dashpot.store.detail_for(row)
        if context is not None and context.issue is not None:
            self.app.push_screen(IssueScreen(context))
        # The selected Issue's relationships are resolved one level deep even
        # when its details are not yet available to open.
        self.dashpot.selected_identity = row.issue.id
        self.dashpot.request_identities()

    @on(DataTable.RowHighlighted, "#issues")
    def select_highlighted_issue(self, event: DataTable.RowHighlighted) -> None:
        """Select the Issue under the cursor; other tables' cursors select nothing."""
        # Only the Issue table drives the Issue selection; a session or worktree
        # cursor is for scrolling, copying and refresh scope alone.
        if self.is_mounted:
            self.issue_table_controller.show_row(str(event.row_key.value))

    @override
    def reconcile_lists(self) -> None:
        """Re-list the Issue table, its totals and the list panes."""
        self.issue_table_controller.reconcile_rows()
        self.update_issue_inventory()
        self.reconcile_list_panes()


class DashpotApp(App[None]):
    TITLE = "Dashpot"
    CSS_PATH = "../dashpot.tcss"
    MODES: ClassVar[dict[str, str | Callable[[], Screen[Any]]]] = {
        "dashboard": "dashboard",
        "issues-pull-requests": "issues-pull-requests",
        "code-map": "code-map",
    }
    DEFAULT_MODE = "dashboard"
    # Textual declares this as an instance attribute, so ClassVar is not an
    # option; the list is never mutated.
    HORIZONTAL_BREAKPOINTS = [(0, "-compact"), (100, "-wide")]  # ruff: ignore[mutable-class-default]
    # Keep rendered detail and diagnostic text selectable. Interactive widgets
    # such as DataTable opt out independently so mouse gestures remain theirs.
    ALLOW_SELECT = True

    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding("app.show-dashboard", "show_dashboard", "Dashboard", show=False),
        action_binding(
            "app.show-issues-pull-requests",
            "show_issues_pull_requests",
            "Issues & Pull Requests",
            show=False,
        ),
        action_binding("app.show-code-map", "show_code_map", "Code Map", show=False),
        action_binding(
            "app.previous-peer",
            "previous_peer",
            "Previous Peer Screen",
            show=False,
            priority=True,
        ),
        action_binding(
            "app.next-peer",
            "next_peer",
            "Next Peer Screen",
            show=False,
            priority=True,
        ),
        action_binding("app.quit", "quit", "Quit"),
        action_binding("app.legend", "show_information", "Info"),
        action_binding("app.refresh", "refresh", "Refresh"),
        action_binding("app.runtime-events", "runtime_events", "Runtime Events"),
        action_binding("app.runtime-stats", "runtime_stats", "Runtime Stats"),
    ]

    def __init__(
        self,
        scheduler: ObservationScheduler,
        *,
        sources: Mapping[str, QuerySource],
        refresh_seconds: float = 15,
        query_refresh_seconds: float = 60,
        refresh_indicator_seconds: float = 0.75,
        fetcher: RemoteFetcher | None = None,
        cleaner: CleanupAdapter | None = None,
        finished_cleaner: FinishedCleanupAdapter | None = None,
        launcher_configuration: LauncherConfiguration | None = None,
        pane_shower: PaneShower | None = None,
        harness_check: Callable[[], bool | None] | None = None,
        reviewer: ChangeReviewer | None = None,
        event_log: EventLog | None = None,
        rate_limit: LatestRateLimit | None = None,
        attendance: Attendance | None = None,
        runtime_stats_seconds: float = 1.0,
        git_timeout: float = 10,
        effective_keys: EffectiveKeys = DEFAULT_KEYS,
        find_checkout: CheckoutFinder = find_nothing,
        endings: Collection[signal.Signals] = (),
    ) -> None:
        super().__init__()
        # The signals this closes on, where it has the process to itself.
        self._endings = endings
        # The key each Key Action has in this run, read once at the start;
        # Textual applies the overrides to every binding by its ID.
        self.effective_keys = effective_keys
        self.set_keymap(dict(effective_keys.overrides))
        self._dashboard = DashboardScreen()
        self._query_screen = IssuesPullRequestsScreen()
        self.install_screen(self._dashboard, "dashboard")
        self._code_map_screen = CodeMapScreen(find_checkout)
        self.install_screen(self._query_screen, "issues-pull-requests")
        self.install_screen(self._code_map_screen, "code-map")
        self.launcher_configuration = launcher_configuration or LauncherConfiguration()
        self.pane_shower = pane_shower or SessionPaneSwitcher(None)
        self.reviewer = reviewer or ReviewLauncher(None, None, default_settings_path())
        # This run's Event Log, given by whoever started the process; without
        # one the dashboard keeps its recent events in memory only.
        self.event_log = event_log or unrecorded_event_log(
            keep_recent=DASHBOARD_RECENT_EVENTS, recent_window=DASHBOARD_RECENT_WINDOW
        )
        # The GitHub rate limit reading the Query Sources share, which Runtime
        # Stats shows, and how often the Runtime screen redraws while open.
        self.rate_limit = rate_limit
        self.runtime_stats_seconds = runtime_stats_seconds
        # The run's ``--timeout``, for the Git reads no adapter above makes.
        self.git_timeout = git_timeout
        # The Events tab's filter and source, kept for the rest of the run so
        # the Runtime screen opens as it was left; never written to disk.
        self.runtime_event_filter = EventFilter()
        self.runtime_event_source = EventSource()
        # The Event Log files that tab last read, so opening it again reads
        # only what has changed since.
        self.runtime_event_files: dict[Path, IndexedFile] = {}
        # Whether anyone attends the dashboard, which holds automatic GitHub
        # refreshes while nobody does (ADR 0068); without one they never pause.
        self.attendance = attendance
        self.probing_attachment = False
        # The Event Log directory's size when last measured.
        self.event_log_bytes: int | None = None
        self.event_log_diagnostics: tuple[Diagnostic, ...] = ()
        # ``event-log-large`` while the Event Log directory is past its size.
        self.event_log_size_diagnostics: tuple[Diagnostic, ...] = ()
        self.measuring_event_log = False
        # Whether any harness is integrated, as the last check found it; None
        # until one lands, where it could not be told, or without a check.
        self.harness_check = harness_check
        self.any_harness_integrated: bool | None = None
        self.checking_harnesses = False
        # The loop a pool thread's write failure is reported to, once running.
        self.main_loop: asyncio.AbstractEventLoop | None = None
        self.event_log.on_write_failure = self.event_log_write_failed
        self.event_log.forward = self.forward_runtime_event
        # What the dashboard records of the sessions and Diagnostics it
        # observes: changes only, never every refresh.
        self.session_changes = AgentSessionChanges(self.event_log)
        self.diagnostic_changes = DiagnosticChanges(self.event_log)
        if self.event_log.write_failure is not None:
            self.show_event_log_unavailable(self.event_log.write_failure)
        # The observation and query commands an exit interrupts, so a pool
        # thread inside one releases before interpreter exit joins it; both
        # pools below adopt it.
        self.running_commands = RunningCommands()
        # Local observation and the GitHub queries refresh on periods of
        # their own: observing Git, the hooks and Local Issue files is free,
        # while a GitHub query spends the hourly allowance.
        self.refresh_seconds = refresh_seconds
        self.query_refresh_seconds = query_refresh_seconds
        self.refresh_timer: Timer | None = None
        self.query_refresh_timer: Timer | None = None
        self.store = PagedObservationStore()
        # The observations in flight, their reruns and their indicator, and
        # the page runner: the source queries behind the pages, totals and
        # identities, and each paged kind's navigation.
        self.observations = ObservationRunner(
            scheduler,
            self.store,
            self,
            indicator_seconds=refresh_indicator_seconds,
            running=self.running_commands,
            event_log=self.event_log,
        )
        self.queries = PageRunner(
            sources,
            self.store,
            self,
            running=self.running_commands,
            event_log=self.event_log,
        )
        # The named mutations, each holding its Projects while it runs: the
        # Remote Fetch behind ``f``, the Cleanup behind ``x``, and that of
        # every Finished Worktree of a Project behind ``X``.
        self.fetches = RemoteFetchFlow(fetcher, self.store, self.observations, self)
        self.cleanups = CleanupFlow(
            cleaner, self.store, self.observations, self.fetches, self
        )
        self.finished_cleanups = FinishedCleanupFlow(
            finished_cleaner, self.store, self.cleanups, self
        )
        self.selected_identity: str | None = None
        self.requested_identities: frozenset[str] = frozenset()
        # A local-only coordinator composes a placeholder for every Project
        # at construction; publishing it now names the Projects before their
        # first observation lands.
        scheduler.publish(self.store)

    @property
    def dashboard(self) -> DashboardScreen:
        """The installed Dashboard peer, whether active or inactive."""
        return self._dashboard

    @property
    def query_screen(self) -> IssuesPullRequestsScreen:
        """The installed Issues & Pull Requests peer."""
        return self._query_screen

    @property
    def code_map_screen(self) -> CodeMapScreen:
        """The installed Code Map peer, which has no widget until it is first shown."""
        return self._code_map_screen

    def peer_screens(self) -> tuple[PeerScreen, ...]:
        """Every long-lived peer in direct-navigation order."""
        return self.dashboard, self.query_screen, self.code_map_screen

    def mounted_peers(self) -> tuple[PeerScreen, ...]:
        """The peers an update can reach on every surface, in navigation order.

        The Code Map has nothing to update before it is first shown.
        A late message can be dispatched during shutdown while a peer's
        widgets are being unmounted one by one, so every redraw asks here.
        """
        return tuple(
            peer
            for peer in self.peer_screens()
            if peer.is_mounted and peer.surfaces_mounted()
        )

    def redraw_peers(self, *, lists: bool) -> None:
        """Redraw every mounted peer from the shared facts, recording Diagnostic changes.

        ``lists`` re-lists each peer's records as well as its status bar and
        readouts: a landing that changed records, or a page, needs it; an
        unchanged landing does not.
        """
        self.diagnostic_changes.observe(self.shown_diagnostics())
        for peer in self.mounted_peers():
            peer.redraw(lists=lists)

    def is_peer_screen(self, screen: Screen[Any] | None = None) -> bool:
        """Whether ``screen``, the active screen by default, is a Peer Screen."""
        return (self.screen if screen is None else screen) in self.peer_screens()

    def show_peer(self, peer: PeerName) -> None:
        """Replace the active peer directly without adding Back history."""
        leaving = current_screen(self)
        if not isinstance(leaving, PeerScreen):
            return
        if self.current_mode != peer:
            leaving.note_style_inputs()
            self.switch_mode(peer)

    def action_show_dashboard(self) -> None:
        """Switch directly to Dashboard when a peer is active."""
        self.show_peer("dashboard")

    def action_show_issues_pull_requests(self) -> None:
        """Switch directly to Issues & Pull Requests when a peer is active."""
        self.show_peer("issues-pull-requests")

    def action_show_code_map(self) -> None:
        """Switch directly to the Code Map when a peer is active."""
        self.show_peer("code-map")

    def cycle_peer(self, offset: int) -> None:
        """Move through the ordered Peer Screens, wrapping at either edge."""
        if (
            self.screen not in self.peer_screens()
            or self.current_mode not in PEER_ORDER
        ):
            return
        index = PEER_ORDER.index(self.current_mode)
        self.show_peer(PEER_ORDER[(index + offset) % len(PEER_ORDER)])

    def action_previous_peer(self) -> None:
        """Switch to the previous Peer Screen, wrapping to the last."""
        self.cycle_peer(-1)

    def action_next_peer(self) -> None:
        """Switch to the next Peer Screen, wrapping to the first."""
        self.cycle_peer(1)

    def on_peer_selected(self, message: PeerSelected) -> None:
        """Switch to the complete peer label a person clicked."""
        self.show_peer(message.peer)

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Expose peer navigation only where its screen-switch contract applies."""
        ahead = priority_key_actions().get(action)
        if ahead is not None and self.typed_into_focus(ahead):
            return None
        direct_actions = {
            "show_dashboard",
            "show_issues_pull_requests",
            "show_code_map",
        }
        peer_actions = {*direct_actions, "previous_peer", "next_peer"}
        if action in peer_actions:
            peer = current_screen(self)
            available = isinstance(peer, PeerScreen)
            if action in direct_actions:
                available = available and not isinstance(peer.focused, Input)
            return True if available else None
        if action in {"runtime_events", "runtime_stats"}:
            # The Runtime screen opens over a Peer Screen, never a temporary one.
            return self.is_peer_screen()
        return True

    def typed_into_focus(self, action_id: str) -> bool:
        """Whether a Key Override's key is text to the focused control.

        A priority binding is matched ahead of the focused control, so a letter
        given to one would otherwise never reach a filter.
        """
        key = self.effective_keys.key(action_id)
        focused = self.focused
        return focused is not None and focused.check_consume_key(
            key, key_character(key)
        )

    @override
    def get_key_display(self, binding: Binding) -> str:
        """Show the character a key types where Textual would show its name."""
        shown = super().get_key_display(binding)
        name = binding.parse_key()[1]
        # Space types a character too, but is read by its name.
        typed = None if name in NAMED_KEYS else key_character(name)
        if typed is None or not typed.isprintable() or not shown.endswith(name):
            return shown
        return f"{shown.removesuffix(name)}{typed}"

    @override
    def get_system_commands(self, screen: Screen[Any]) -> Iterable[SystemCommand]:
        """Add the Legend, and on a Peer Screen the Runtime screen's two tabs.

        The palette's own key is fixed, so the Legend can be read even when
        the key configured for it never reaches the terminal.
        """
        yield from super().get_system_commands(screen)
        if not screen.is_modal:
            yield SystemCommand(
                "Legend",
                "The columns, symbols and keys of all screens",
                self.action_legend,
            )
        if not self.is_peer_screen(screen):
            return
        yield SystemCommand(
            "Runtime Events",
            "Recent Runtime Events of this dashboard or a Project's Event Log files",
            self.action_runtime_events,
        )
        yield SystemCommand(
            "Runtime Stats",
            "What this dashboard spends on GitHub and how its refreshes run",
            self.action_runtime_stats,
        )

    @override
    def get_css_variables(self) -> dict[str, str]:
        """Add the Issue state colours for the current theme's brightness."""
        return {
            **super().get_css_variables(),
            **issue_state_colors(dark=self.current_theme.dark),
        }

    @override
    def action_focus_next(self) -> None:
        # Textual's tab binding names `app.focus_next`, so list-focus cycling
        # is forwarded to the dashboard whenever it is the visible screen.
        screen = current_screen(self)
        if isinstance(screen, PeerScreen) and screen.cycle_list_focus(1):
            return
        super().action_focus_next()

    @override
    def action_focus_previous(self) -> None:
        screen = current_screen(self)
        if isinstance(screen, PeerScreen) and screen.cycle_list_focus(-1):
            return
        super().action_focus_previous()

    def on_text_selected(self, event: events.TextSelected) -> None:
        """Copy arbitrary rendered-text selections when the drag finishes."""

        selected_text = self.screen.get_selected_text()
        if selected_text:
            self.copy_to_clipboard(selected_text)

    def action_legend(self) -> None:
        """Explain every screen at once, from the command palette."""
        if isinstance(current_screen(self), LegendScreen):
            return
        self.push_screen(LegendScreen(legend_keys()))

    def action_show_information(self) -> None:
        """Explain the screen that is shown, and nothing of the others.

        The Code Map answers the key itself, with what is known of its map.
        """
        screen = current_screen(self)
        if not isinstance(screen, HasInformation):
            return
        # Nobody may ever ask, so the dashboard's start does not pay for it.
        from .information_screen import InformationScreen
        from .screen_information import information_parts

        about = screen.information()
        parts = information_parts(
            about,
            shared_information(on_peer=isinstance(screen, PeerScreen)),
            self.effective_keys,
            self.get_key_display,
        )
        self.push_screen(InformationScreen(about.title, parts))

    def action_runtime_events(self) -> None:
        """Show this run's recent Runtime Events."""
        self.open_runtime("events")

    def action_runtime_stats(self) -> None:
        """Show what this run spends and how it runs."""
        self.open_runtime("stats")

    def open_runtime(self, tab: RuntimeTab) -> None:
        """Open the Runtime screen on ``tab`` over a Peer Screen, and nowhere else."""
        if not self.is_peer_screen():
            return
        self.push_screen(
            RuntimeScreen(self, tab=tab, update_seconds=self.runtime_stats_seconds)
        )

    def event_projects(self) -> tuple[EventProject, ...]:
        """Every observed Project, at the Repository Anchor its Event Logs are found from."""
        return tuple(
            EventProject(
                project.project_id, project.display_label, Path(project.primary_anchor)
            )
            for project in self.store.projects()
        )

    def selected_project_id(self) -> str | None:
        """The Project of the row selected on the current Peer Screen, if any."""
        peers: dict[str, PeerScreen] = dict(
            zip(PEER_ORDER, self.peer_screens(), strict=True)
        )
        return peers[self.current_mode].selected_project_id()

    def project_label(self, project_id: str) -> str:
        """The Project's label, or its identity when it is no longer observed."""
        project = self.store.project(project_id)
        return project_id if project is None else project.display_label

    async def on_ready(self) -> None:
        self.main_loop = asyncio.get_running_loop()
        end_on(self._endings, self)
        # Mount the two peers that list what is observed before collection starts,
        # then restore the default one. Their long-lived widgets can accept every
        # result even before a person first switches screens. The Code Map shows
        # none of it, so it costs nothing until it is first shown (ADR 0298).
        await self.switch_mode("issues-pull-requests")
        # Noted as ``show_peer`` notes it, so the first switch there is cheap too.
        self.query_screen.note_style_inputs()
        await self.switch_mode("dashboard")
        dashboard = self.dashboard
        dashboard.query_one(WorktreeTable).launch_available = (
            self.launcher_configuration.opener is not None
        )
        self.request_refresh("initial")
        if self.refresh_seconds > 0:
            self.refresh_timer = self.set_interval(
                self.refresh_seconds,
                self.timer_refresh,
                name="workspace refresh",
            )
        if self.query_refresh_seconds > 0 and self.queries.keys_asking(github=True):
            self.query_refresh_timer = self.set_interval(
                self.query_refresh_seconds,
                self.timer_query_refresh,
                name="query refresh",
            )

    @override
    def exit(
        self,
        result: None = None,
        return_code: int = 0,
        message: RenderableType | None = None,
    ) -> None:
        """End, and begin nothing more, as it can take a while to stop a server."""
        self.code_map_screen.stop_listening()
        self.finished_cleanups.stop()
        super().exit(result, return_code, message)

    def on_unmount(self) -> None:
        # The process outlives the app and ends its Event Log itself; nothing
        # it writes after this has an app to report to.
        self.event_log.on_write_failure = None
        self.event_log.forward = None
        # A run of removals outlives the app: it ends after the Worktree in
        # progress, and whoever ran the app reports what came of it.
        self.finished_cleanups.stop()
        self.observations.shutdown()
        self.queries.shutdown()
        # Shutting a pool down leaves a running command to finish; the
        # command itself is what holds the thread, so it is told to stop.
        self.running_commands.interrupt()

    async def off_loop[T](
        self, operation: Callable[[], T], *, executor: ThreadPoolExecutor | None = None
    ) -> T:
        """Run one blocking operation on an executor thread and return its value."""
        # Off-loop work without an executor of its own shares the
        # observation pool, which ``refresh_pool_size`` sizes for all of it.
        # The operation keeps the current span but runs in its thread's own
        # context, where the command registry the thread adopted lives; its
        # commands are recorded to this run's Event Log even outside a span.
        with use_event_log(self.event_log):
            carried = carry_current_span(operation)
        return await asyncio.get_running_loop().run_in_executor(
            executor or self.observations.executor, carried
        )

    def vacated(self, worktree: Path) -> AbstractContextManager[None]:
        """Have the Code Map run nothing in a Worktree for a block that removes it."""
        return self.code_map_screen.vacated(worktree)

    @property
    def closing(self) -> bool:
        """Whether shutdown has begun, when a late result has nowhere to go."""
        return self._closing or self._closed or not self.screen_stack

    def update_alert(self) -> None:
        """Redraw the alert readout, the one path every change of its state takes."""
        # A stopped timer can already have queued a redraw; shutdown marks
        # the app not running before it removes screens or closes messages.
        if not self.is_running or self.closing:
            return
        for peer in self.mounted_peers():
            peer.update_alert()

    def set_event_level(self, level: EventLevel) -> None:
        """Change what this run records for the rest of it, never its settings."""
        self.event_log.set_level(level)

    def event_log_write_failed(self, error: str) -> None:
        """Report a dropped write from whichever thread made it, on the loop."""
        loop = self.main_loop
        if loop is None:
            self.show_event_log_unavailable(error)
            return
        with suppress(RuntimeError):  # The loop closed: nothing left to show it.
            loop.call_soon_threadsafe(self.show_event_log_unavailable, error)

    def show_event_log_unavailable(self, error: str) -> None:
        """Raise the one ``event-log-unavailable`` Diagnostic, on the first failure."""
        if self.event_log_diagnostics:
            return
        destination = self.event_log.destination
        where = "" if destination is None else f" in {destination.directory}"
        self.event_log_diagnostics = (
            Diagnostic(
                source="event-log",
                severity="warning",
                code="event-log-unavailable",
                message=(
                    f"Cannot write the Event Log{where} ({error}); Runtime Events "
                    f"are dropped and the dashboard carries on"
                ),
            ),
        )
        if self.is_running and not self.closing:
            self.update_diagnostics()

    def measure_event_log(self) -> None:
        """Measure this run's Event Log directory off the loop, unless already measuring."""
        destination = self.event_log.destination
        if destination is None or self.measuring_event_log:
            return
        self.measuring_event_log = True
        self.run_off_loop(
            "measure Event Log",
            "event-log-size",
            partial(event_log_size, destination.directory),
            EventLogMeasured,
        )

    def on_event_log_measured(self, message: EventLogMeasured) -> None:
        self.finish_event_log_measurement(message)

    def finish_event_log_measurement(self, message: EventLogMeasured) -> None:
        """End the measurement: raise ``event-log-large`` past its size, clear it below.

        The Diagnostic acts on nothing. A directory that could not be measured
        leaves it as it was, and the next refresh measures again.
        """
        self.measuring_event_log = False
        destination = self.event_log.destination
        if message.size is None or destination is None:
            return
        self.event_log_bytes = message.size
        large = event_log_large_diagnostic(destination, message.size)
        shown = () if large is None else (large,)
        if shown == self.event_log_size_diagnostics:
            return
        self.event_log_size_diagnostics = shown
        if not self.closing:
            self.update_diagnostics()

    def check_harnesses(self) -> None:
        """Ask off the loop whether any harness is integrated, unless already asking."""
        if self.harness_check is None or self.checking_harnesses:
            return
        self.checking_harnesses = True
        self.run_off_loop(
            "check harness integrations",
            "harness-check",
            self.harness_check,
            HarnessesChecked,
        )

    def on_harnesses_checked(self, message: HarnessesChecked) -> None:
        self.finish_harness_check(message)

    def finish_harness_check(self, message: HarnessesChecked) -> None:
        """Keep the check's answer, and re-list the panes when it changed.

        A check that failed could not tell, which the Sessions pane does not
        report as no harness being integrated.
        """
        self.checking_harnesses = False
        if message.integrated is self.any_harness_integrated:
            return
        self.any_harness_integrated = message.integrated
        if self.store.has_observations and self.dashboard in self.mounted_peers():
            self.dashboard.reconcile_list_panes()

    def forward_runtime_event(self, line: str) -> None:
        """Show a recorded Runtime Event in Textual's console while one is attached."""
        devtools = self.devtools
        loop = self.main_loop
        if devtools is None or not devtools.is_connected or loop is None:
            return
        with suppress(RuntimeError):
            loop.call_soon_threadsafe(self.log.info, line)

    def shown_diagnostics(self) -> tuple[ObservedDiagnostic, ...]:
        """Every Diagnostic the Diagnostics box shows, each with its code and Project.

        The box and the ``diagnostic.changed`` events both read this, so
        neither shows a Diagnostic the other misses.
        """
        return (*self.own_diagnostics(), *self.observed_diagnostics())

    def own_diagnostics(self) -> tuple[ObservedDiagnostic, ...]:
        """The dashboard's own Diagnostics: failed refreshes and Remote Fetches, its settings and Event Log."""
        return tuple(
            self._labelled(entry)
            for entry in (
                *self.observations.failure_diagnostics(),
                *(
                    ObservedDiagnostic(diagnostic)
                    for diagnostic in (
                        *self.launcher_configuration.diagnostics,
                        *self.effective_keys.diagnostics,
                        *self.event_log_diagnostics,
                        *self.event_log_size_diagnostics,
                    )
                ),
                *self.fetches.failure_diagnostics(),
            )
        )

    def observed_diagnostics(self) -> tuple[ObservedDiagnostic, ...]:
        """The Diagnostics observed for a source: an Unattended Pause's, then every Project's."""
        return (
            *(
                ObservedDiagnostic(diagnostic)
                for diagnostic in self.attendance_diagnostics()
            ),
            *self.store.diagnostics(),
        )

    def _labelled(self, entry: ObservedDiagnostic) -> ObservedDiagnostic:
        if entry.project_label is not None or entry.project_id is None:
            return entry
        # A Project no longer observed, whose failure is still shown, is
        # named by its identity rather than not at all.
        return replace(entry, project_label=self.project_label(entry.project_id))

    def update_diagnostics(self) -> None:
        """Redraw the diagnostics readout after a flow recorded a failure."""
        self.diagnostic_changes.observe(self.shown_diagnostics())
        for peer in self.mounted_peers():
            peer.update_diagnostics()

    def run_off_loop[T](
        self,
        name: str,
        group: str,
        operation: Callable[[], T],
        on_done: Callable[[T | None, str | None], Message],
        *,
        executor: ThreadPoolExecutor | None = None,
    ) -> None:
        """Start a worker that runs ``operation`` off the loop and posts its outcome.

        ``on_done`` makes the message from the value, or from the failure's
        text: the one error boundary for off-loop work, where a failure is a
        message and never an exit. A worker cancelled at shutdown posts
        nothing, and every worker is a partial rather than a coroutine
        object, so one cancelled before it starts leaves no coroutine never
        awaited.
        """
        self.run_worker(
            partial(self._post_off_loop, operation, on_done, executor),
            name=name,
            group=group,
            exit_on_error=False,
        )

    async def _post_off_loop[T](
        self,
        operation: Callable[[], T],
        on_done: Callable[[T | None, str | None], Message],
        executor: ThreadPoolExecutor | None,
    ) -> None:
        worker = get_current_worker()
        try:
            value = await self.off_loop(operation, executor=executor)
        except Exception as exc:  # UI boundary: an off-loop failure must not exit.
            message = on_done(None, failure_text(exc))
        else:
            message = on_done(value, None)
        if not worker.is_cancelled:
            self.post_message(message)

    def worktree_path(self, key: str) -> Path | None:
        """The observed path of a listed Worktree row, from the pane's own records."""
        record = self.dashboard.worktrees_pane().record(key)
        if not isinstance(record, WorktreeListRow):
            return None
        return Path(record.target.path)

    def session_resume_command(self, key: str) -> str | None:
        """The resume command of a listed Orphaned Agent Run's session row."""
        record = self.dashboard.sessions_pane().record(key)
        if not isinstance(record, SessionListRow):
            return None
        return resume_command(record.session)

    def request_session_pane(self, key: str) -> None:
        """Ask once for the tmux pane of a listed Agent Session."""
        table = self.dashboard.query_one(SessionTable)
        record = self.dashboard.sessions_pane().record(key)
        if table.showing or not isinstance(record, SessionListRow):
            return
        table.showing = True
        self.run_off_loop(
            "show session pane",
            "session-pane",
            partial(self.pane_shower, record.session),
            SessionPaneShown,
        )

    def on_session_pane_shown(self, message: SessionPaneShown) -> None:
        self.finish_session_pane(message)

    def finish_session_pane(self, message: SessionPaneShown) -> None:
        """Offer the key again, and say why when the pane was not shown."""
        if self.dashboard.is_mounted:
            self.dashboard.query_one(SessionTable).showing = False
        if message.error is not None:
            # The reason can quote a tmux session's name, which is not markup.
            self.notify(
                message.error,
                title="Show tmux pane",
                severity="warning",
                markup=False,
            )

    def request_review(self, worktree: Path | None) -> None:
        """Ask once for a review of the changes at ``worktree``."""
        tables = self.review_tables()
        if any(table.reviewing for table in tables):
            return
        if worktree is None:
            self.notify(
                "This session is outside the Project, so there is no Worktree to "
                "review",
                title="Review changes",
                severity="warning",
            )
            return
        for table in tables:
            table.reviewing = True
        self.run_off_loop(
            "review changes",
            "change-review",
            partial(self.reviewer, worktree),
            ReviewOpened,
        )

    def map_changes(self, worktree: Path | None) -> None:
        """Show what changed at ``worktree`` in the Code Map."""
        if worktree is None:
            self.notify(
                "This session is outside the Project, so there is no Worktree to map",
                title="Map changes",
                severity="warning",
            )
            return
        # The screen is told first, or it would look for another checkout as it opens.
        self.run_worker(partial(self._map_changes, worktree), exit_on_error=False)

    async def _map_changes(self, worktree: Path) -> None:
        await self.code_map_screen.show_changes(worktree)
        if current_screen(self) is self.dashboard:
            self.show_peer("code-map")

    def review_tables(self) -> tuple[SessionTable, WorktreeTable]:
        """The tables that offer a review; one request at a time serves both."""
        return (
            self.dashboard.query_one(SessionTable),
            self.dashboard.query_one(WorktreeTable),
        )

    def on_review_opened(self, message: ReviewOpened) -> None:
        self.finish_review(message)

    def finish_review(self, message: ReviewOpened) -> None:
        """Offer the key again, then say what the review compares or why none opened."""
        if self.dashboard.is_mounted:
            for table in self.review_tables():
                table.reviewing = False
        # Both can quote a Branch or a path, and an error a command's stderr:
        # text, never markup.
        if message.error is not None:
            self.notify(
                message.error, title="Review changes", severity="error", markup=False
            )
        else:
            self.notify(f"Review opened: {message.title}", markup=False)

    def request_worktree_open(self, key: str) -> None:
        """Capture one Worktree launch and exclude duplicate dispatch."""
        table = self.dashboard.query_one(WorktreeTable)
        opener = self.launcher_configuration.opener
        path = self.worktree_path(key)
        if table.opening or opener is None or path is None:
            return
        table.opening = True
        # A path is text, never markup.
        self.notify(f"Opening Worktree: {path}", markup=False)
        self.run_off_loop(
            "open Worktree",
            "worktree-launch",
            partial(launch_worktree, opener, path),
            WorktreeLaunched,
        )

    def on_worktree_launched(self, message: WorktreeLaunched) -> None:
        self.finish_worktree_launch(message)

    def finish_worktree_launch(self, message: WorktreeLaunched) -> None:
        """Release the Worktree row, then say whether its launch request completed."""
        if self.dashboard.is_mounted:
            self.dashboard.query_one(WorktreeTable).opening = False
        if message.error is not None:
            # The error can quote a path or the command's stderr, never markup.
            self.notify(
                message.error, title="Open Worktree", severity="error", markup=False
            )
        else:
            self.notify("Worktree launch request completed")

    def action_refresh(self) -> None:
        """Refresh every observation in the Workspace.

        A Rate Limit Pause is lifted first, so a person asking for GitHub's
        state gets one attempt, which explains itself if GitHub refuses it
        again and shows whether the limit has lifted.
        """
        for timer in (self.refresh_timer, self.query_refresh_timer):
            if timer is not None:
                timer.reset()
        if self.rate_limit is not None:
            self.rate_limit.lift()
        self.request_refresh("manual")

    def timer_refresh(self) -> None:
        """One automatic local tick: coalesce onto whatever is still in flight.

        It repeats the queries that read files too. One refresh span covers both.
        """
        refresh = Refresh(self.event_log, refresh_trigger("timer"))
        self.observations.refresh("timer", refresh=refresh)
        local = self.queries.keys_asking(github=False)
        if local:
            self.refresh_queries(restart=False, refresh=refresh, keys=local)
        refresh.seal()
        self.measure_event_log()
        # Until one is integrated, the pane tells the person to do it, so it
        # notices by itself that they have.
        if self.any_harness_integrated is False:
            self.check_harnesses()
        if not self.closing and isinstance(
            screen := current_screen(self), RuntimeScreen
        ):
            screen.check_files()

    def timer_query_refresh(self) -> None:
        """One automatic GitHub tick, repeating each displayed page that asks GitHub.

        While an Unattended Pause holds, the tick sends nothing; it still
        checks whether anyone has come back, or has gone.
        """
        attendance = self.attendance
        if attendance is not None:
            self.probe_attachment()
            self.attendance_changed(attendance.check_idle())
            if self.unattended():
                return
        self.query_tick()

    def query_tick(self) -> None:
        """Repeat the queries that ask GitHub, as a GitHub refresh."""
        refresh = Refresh(self.event_log, "github")
        self.refresh_queries(
            restart=False, refresh=refresh, keys=self.queries.keys_asking(github=True)
        )
        refresh.seal()

    def unattended(self) -> bool:
        """Whether an Unattended Pause holds automatic GitHub refreshes."""
        return self.attendance is not None and self.attendance.pause is not None

    def attendance_diagnostics(self) -> tuple[Diagnostic, ...]:
        """The Unattended Pause's Diagnostic line while one holds."""
        return () if self.attendance is None else self.attendance.diagnostics()

    def probe_attachment(self) -> None:
        """Ask the tmux session off the loop whether a client is attached, unless asking."""
        probe = None if self.attendance is None else self.attendance.probe
        if probe is None or self.probing_attachment:
            return
        self.probing_attachment = True
        self.run_off_loop(
            "probe tmux attachment", "attendance", probe, AttachmentProbed
        )

    def on_attachment_probed(self, message: AttachmentProbed) -> None:
        self.finish_attachment_probe(message)

    def finish_attachment_probe(self, message: AttachmentProbed) -> None:
        """Take the probe's answer: every client detached pauses, one reattaching resumes."""
        self.probing_attachment = False
        if self.attendance is not None:
            self.attendance_changed(self.attendance.probed(message.attached))

    @override
    async def on_event(self, event: events.Event) -> None:
        # Unlike a message handler, ``on_event`` is the dispatch itself and
        # runs once, so the base must still run to deliver the event.
        # Every key resumes with its own GitHub refresh, ``r`` too: whether a
        # key reaches its binding is only known after dispatch, and a resume
        # that waited on a binding a focused Input consumed would refresh
        # nothing. Pressing ``r`` to resume spends one more refresh.
        if isinstance(event, events.InputEvent) and not event.is_forwarded:
            self.note_attended()
            is_used = isinstance(event, events.Key | events.MouseDown)
            if is_used and self.code_map_screen.is_current:
                self.code_map_screen.used()
        await super().on_event(event)

    def on_app_focus(self, event: events.AppFocus) -> None:
        # Reattaching a tmux client reports focus where the terminal sends
        # focus events, which resumes sooner than the next probe.
        self.note_attended()

    def note_attended(self) -> None:
        """Note someone attending the dashboard, ending an Unattended Pause if one holds."""
        if self.attendance is not None:
            self.attendance_changed(self.attendance.attended())

    def attendance_changed(self, change: AttendanceChange | None) -> None:
        """Record an Unattended Pause starting or ending; an ending refreshes GitHub.

        The resumed refresh restarts the GitHub Refresh Period from now. A
        Rate Limit Pause in force still holds its requests.
        """
        if change is None:
            return
        self.event_log.record(
            UnattendedPauseChanged(change=change.change, signal=change.pause.signal)
        )
        if self.closing:
            return
        self.update_diagnostics()
        if change.change == "ended":
            if self.query_refresh_timer is not None:
                self.query_refresh_timer.reset()
            self.query_tick()

    def request_refresh(self, trigger: ObservationTrigger) -> None:
        """Observe every key and re-query the pages, totals and identities.

        A manual refresh restarts each navigation at page one; any other
        trigger repeats the displayed page unless its query is still running.
        One refresh span covers both, ending when the last of them lands.
        """
        refresh = Refresh(self.event_log, refresh_trigger(trigger))
        self.observations.refresh(trigger, refresh=refresh)
        self.refresh_queries(restart=trigger == "manual", refresh=refresh)
        refresh.seal()
        self.measure_event_log()
        self.check_harnesses()

    def refresh_queries(
        self,
        *,
        restart: bool,
        refresh: Refresh | None = None,
        keys: Collection[str] = QUERY_SOURCE_KEYS,
    ) -> None:
        """Re-query the pages, totals and identities among ``keys``, as part of ``refresh``."""
        self.queries.refresh(restart=restart, refresh=refresh, keys=keys)
        if "identities" in keys:
            self.request_identities(refresh=refresh)
        self.render_pages()

    def submit_page(self, kind: ResourceKind, **updates: str) -> None:
        """Submit a new query context, which redraws the pages as loading."""
        self.queries.submit(kind, **updates)
        self.render_pages()

    def request_identities(
        self, *, changed_only: bool = False, refresh: Refresh | None = None
    ) -> None:
        """Resolve the bound Issues, those Workers are assigned to, and the selected one.

        The selected one brings its direct relationships, an Open Blocker that
        only the other Local Issue names among them. All of them go in one
        query, so a Worker adds an identity to it and no request of its own.

        With ``changed_only`` they are resolved only when they differ from the
        ones last requested; the same ones wait for the next query refresh.
        Outside a refresh — a selection, a change of bound or assigned Issues
        — the query's span is a root.
        """
        ids: list[str] = []
        for run in self.store.checkpoint().agent_runs:
            if run.issue_id:
                ids.append(run.issue_id)
            ids.extend(worker.issue_id for worker in run.workers)
        if self.selected_identity:
            ids.append(self.selected_identity)
            row = self.store.row_for(self.selected_identity)
            if row:
                relationships = row.issue.relationships
                ids.extend(
                    (
                        *relationships.sub_issues,
                        *row_blockers(row),
                        *relationships.blocking,
                    )
                )
                if relationships.parent:
                    ids.append(relationships.parent)
        requested = tuple(dict.fromkeys(ids))
        if changed_only and frozenset(requested) == self.requested_identities:
            return
        self.requested_identities = frozenset(requested)
        # Asking for none still lands: the store forgets the outcomes of
        # identities no longer requested.
        self.queries.request_identities(requested, refresh=refresh)

    def on_page_finished(self, message: PageFinished) -> None:
        self.queries.finish_page(message)
        self.render_pages()

    def on_identities_finished(self, message: IdentitiesFinished) -> None:
        self.queries.finish_identities(message)
        self.render_pages()

    def render_pages(self) -> None:
        """Publish pages and redraw every mounted peer that reads them."""
        self.queries.publish()
        if not self.is_running:
            return
        self.redraw_peers(lists=True)
        screen = current_screen(self)
        if isinstance(screen, IssueScreen):
            context = self.store.detail_for(screen.context)
            if context:
                screen.show(context)

    def request_fetch(self) -> None:
        """Fetch every observed Project's remotes, except where a Cleanup holds one."""
        self.fetches.request(held=self.cleanups.cleaning)

    def on_fetch_finished(self, message: FetchFinished) -> None:
        self.fetches.record(message)

    def request_cleanup(self, selection: CleanupSelection | None) -> None:
        """Preview a Cleanup of the highlighted row; nothing is deleted here."""
        self.cleanups.request(selection)

    def on_cleanup_inspected(self, message: CleanupInspected) -> None:
        self.cleanups.finish_inspection(message)

    def on_cleanup_screen_fetch_requested(
        self, message: CleanupScreen.FetchRequested
    ) -> None:
        self.cleanups.fetch_requested(message.screen)

    def on_cleanup_finished(self, message: CleanupFinished) -> None:
        self.cleanups.finish_cleanup(message)

    def request_finished_cleanup(self, key: str) -> None:
        """List the Finished Worktrees of a row's Project; nothing is deleted here."""
        self.finished_cleanups.request(key)

    def on_finished_worktrees_found(self, message: FinishedWorktreesFound) -> None:
        self.finished_cleanups.show_list(message)

    def on_finished_worktree_removed(self, message: FinishedWorktreeRemoved) -> None:
        self.finished_cleanups.show_progress(message)

    def on_finished_removal_ended(self, message: FinishedRemovalEnded) -> None:
        self.finished_cleanups.finish(message)

    def on_observation_finished(self, message: ObservationFinished) -> None:
        # A late completion can be dispatched during shutdown while widgets
        # are being unmounted one by one; any missing widget means the result
        # has nowhere to go and is dropped.
        if self.closing:
            return
        self.observations.finish(message, partial(self._accept_observation, message))

    def _accept_observation(
        self, message: ObservationFinished, landed: Acceptance
    ) -> None:
        identify_one_project(self.event_log, self.store)
        self.session_changes.observe(self.store.agent_runs())
        self.show_observation(landed)
        # Agent Runs are observed on the local period; resolving their Issues
        # again follows their source's period unless which Issues are bound,
        # or assigned to a Worker, changed. While an Unattended Pause holds,
        # Issues on GitHub wait for the resume, which resolves them all.
        held = self.unattended() and "identities" in self.queries.keys_asking(
            github=True
        )
        if message.ticket.key.kind == "agent-runs" and not held:
            self.request_identities(changed_only=True)

    def show_observation(self, landed: Acceptance) -> None:
        """Render what a landed observation changed; a dropped one changes nothing."""
        if isinstance(landed, DroppedObservation):
            return
        if isinstance(landed, FailedObservation):
            self.update_diagnostics()
            if landed.announced:
                # The error can quote Git's or GitHub's own words, never markup.
                self.notify(
                    landed.error,
                    severity="error",
                    title="Dashpot refresh",
                    markup=False,
                )
            return
        if landed.announced:
            self.notify(
                "Refresh succeeded", severity="information", title="Dashpot refresh"
            )
        self.redraw_peers(lists=bool(landed.changes))


def launch_worktree(opener: WorktreeOpener, path: Path) -> Path:
    """Run one captured Worktree launch and name the Worktree it was for."""
    opener(path)
    return path


@cache
def priority_key_actions() -> Mapping[str, str]:
    """The Key Action ID behind each action matched ahead of the focused control."""
    return {
        # Textual asks about an action by its name, without its parameters.
        binding.action.partition("(")[0]: binding.id
        for binding in Binding.make_bindings(DashpotApp.BINDINGS)
        if binding.priority and binding.id is not None
    }


def shared_information(*, on_peer: bool) -> ScreenInformation:
    """What ``?`` explains on every screen, after what is the screen's own.

    A temporary screen has neither the status bar nor the keys that a Peer Screen
    alone offers, and no lists for Tab to go through.
    """
    keys = tuple(
        binding
        for binding in Binding.make_bindings(DashpotApp.BINDINGS)
        if on_peer or binding.id not in PEER_SCREEN_ACTIONS
    )
    focus = FOCUS_CYCLE_BINDINGS if on_peer else FOCUS_BINDINGS
    return ScreenInformation(
        "every Peer Screen" if on_peer else "every screen",
        (KeyGroup("global", (*keys, *focus), include_hidden=True),),
        sections_of(*((STATUS_BAR_LABEL,) if on_peer else ()), DIAGNOSTICS_LABEL),
    )


def legend_keys() -> tuple[KeyGroup, ...]:
    """Every shipped key, grouped by where it is pressed, for the Legend.

    The global group is the app's keys and the focus cycle. Each screen gives its
    own keys, those of its tables and those of its dialogs, each under its own name,
    so Enter on a Worktree is never confused with Enter on an Issue.
    """
    # Only the Legend needs these before the Code Map is first shown (ADR 0298).
    from .code_map import CodeMapView
    from .import_map import ImportMapView

    return (
        *shared_information(on_peer=True).keys,
        *DashboardScreen.information().keys,
        *IssuesPullRequestsScreen.information().keys,
        KeyGroup("Code Map", (*ImportMapView.BINDINGS, *CodeMapView.BINDINGS)),
        *IssueScreen.information().keys,
        *RuntimeScreen.information().keys,
        KeyGroup("Legend", tuple(LegendScreen.BINDINGS)),
    )

"""The Runtime screen's Events tab: Runtime Events, one per row, newest last.

It reads one of two sources. *This dashboard* is the dashboard's in-memory
buffer, every level whatever the level in force. *Event Log files* are those
of one Project's Repository, as ``dashpot events`` reads them, which hold what
hooks, commands and other dashboards recorded too (ADR 0216). Either is
filtered by level, by kind, by program and to failures; the buffer also by
period, and the files by how many days are read. A Runtime Stats figure opens
the buffer on the filters that keep the events the figure counts.
The table follows the newest event until a person moves its cursor or
scrolls up, and ``End`` follows again. The selected event's every field is
shown beside it, its stored UTC time among them, so a row can be matched to
its line in the Event Log.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import ClassVar, Protocol, cast, get_args, override

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import BindingType
from textual.containers import Horizontal, Vertical
from textual.content import Content
from textual.message import Message
from textual.scrollbar import ScrollTo, ScrollUp
from textual.widgets import Checkbox, DataTable, Select, Static

from ..core.event_filter import (
    ALL_KINDS,
    EventFilter,
    EventPeriod,
    EventShow,
    event_kind,
    is_failure,
    settle_file_filter,
    settle_filter,
)
from ..core.event_log import EventLog
from ..core.event_log_files import event_fields, event_instant
from ..core.event_log_index import IndexedFile
from ..core.runtime_events import (
    AgentSessionChanged,
    CommandAttributes,
    CommandOutcome,
    DiagnosticChanged,
    EventKind,
    EventLogWriteFailed,
    GitHubRequestAttributes,
    HookOutcome,
    LevelChanged,
    ObservationAttributes,
    ProcessEnd,
    ProcessFacts,
    QueryAttributes,
    RateLimitPauseChanged,
    RefreshAttributes,
    RuntimeEvent,
    SpanEnded,
    SubagentsAcknowledged,
    UnattendedPauseChanged,
)
from ..core.runtime_stats import command_program
from ..core.text import counted
from ..core.timestamps import local_clock_text, observed_instant
from .detail_fields import DetailFields, DetailItem
from .event_files import (
    EventFilesReader,
    EventFilesScope,
    EventSource,
    EventSourceName,
    FileDays,
)
from .focus_table import literal_cell
from .key_actions import action_binding, effective_keys_of
from .marked_widgets import MarkedCheckbox
from .runtime_stats_view import buffer_since, duration_text

SOURCE_OPTIONS: tuple[tuple[str, EventSourceName], ...] = (
    ("This dashboard", "dashboard"),
    ("Event Log files", "files"),
)
SHOW_OPTIONS: tuple[tuple[str, EventShow], ...] = (
    ("All levels", "all"),
    ("Recorded at current level", "recorded"),
    ("Standard only", "standard"),
)
# A fixed list rather than the kinds in the buffer, so the options do not
# shift while the list is open.
EVENT_KINDS: tuple[str, ...] = tuple(sorted(str(kind) for kind in get_args(EventKind)))
KIND_OPTIONS: tuple[tuple[str, str], ...] = (
    ("All kinds", ALL_KINDS),
    *((kind, kind) for kind in EVENT_KINDS),
)
PERIOD_OPTIONS: tuple[tuple[str, EventPeriod], ...] = (
    ("Any time", "all"),
    ("Stats window", "window"),
    ("Last GitHub refresh", "refresh"),
)
# The files are named for UTC days, so these are too.
DAYS_OPTIONS: tuple[tuple[str, FileDays], ...] = (
    ("Today and yesterday", "recent"),
    ("Last 7 days", "week"),
    ("All days", "all"),
)
# The summary's length varies most, so it comes last and the fixed columns
# stay in view.
COLUMNS = ("time", "level", "kind", "project", "outcome", "duration", "summary")
# Below this width the detail pane stacks under the table, as the Issue
# view's metadata does.
STACK_BELOW_WIDTH = 90
# The least width that holds a whole row of the filter bar. Below it the last
# control of each row takes a row of its own.
WRAP_FILTERS_BELOW_WIDTH = 71
FOLLOWING = "following"
# How the outcome column marks a failure. It swaps the row's own two colours
# rather than naming one: Textual turns a colour into a grey of its brightness
# under ``NO_COLOR``, and red into one too dark to read.
FAILURE_STYLE = "bold reverse"
PAUSED = "paused · {runtime.follow-newest} follows"
# Taking a row out of the table costs as much as adding a hundred, so past
# this many it is emptied and filled again.
REBUILD_ROWS = 100


@dataclass(frozen=True, slots=True)
class EventProject:
    """A Project whose Event Log files the tab can read, at its Repository Anchor."""

    project_id: str
    label: str
    anchor: Path


def project_options(
    projects: Sequence[EventProject],
) -> list[tuple[Text, str | None]]:
    """The Project control's choices, or the one that says there are none."""
    # A label is text a person wrote, never markup.
    return [(Text(project.label), project.project_id) for project in projects] or [
        (Text("No Project observed"), None)
    ]


def program_options(programs: frozenset[str]) -> list[tuple[Text, str | None]]:
    """The Program filter's choices: every program, then each by name."""
    # Unlike a kind, a program is a name read from an event: never markup.
    return [
        (Text("All programs"), None),
        *((Text(program), program) for program in sorted(programs)),
    ]


def event_project_id(event: RuntimeEvent) -> str | None:
    """The Project the event names, as its process or its observation key does."""
    attributes = event.body.attributes if isinstance(event.body, SpanEnded) else None
    if isinstance(attributes, ObservationAttributes) and attributes.project_id:
        return attributes.project_id
    return event.process.project_id


def local_time(event: RuntimeEvent, *, dated: bool = False) -> str:
    """When the event happened, or its span started, on the local clock to the millisecond.

    ``dated`` leads with the month and day, for events of more than one day.
    """
    instant = event_instant(event).astimezone()
    day = f"{instant:%m-%d} " if dated else ""
    return f"{day}{instant:%H:%M:%S}.{instant.microsecond // 1000:03d}"


def _words(*parts: object) -> str:
    return " ".join(str(part) for part in parts if part is not None and part != "")


def span_summary(span: SpanEnded) -> str:
    """What one span's work was, by its kind's attributes."""
    attributes = span.attributes
    if isinstance(attributes, CommandAttributes):
        return _words(attributes.program, attributes.subcommand)
    if isinstance(attributes, GitHubRequestAttributes):
        cost = None if attributes.cost is None else f"· cost {attributes.cost}"
        left = (
            None if attributes.remaining is None else f"· {attributes.remaining:,} left"
        )
        return _words(attributes.api, attributes.operation, cost, left)
    if isinstance(attributes, RefreshAttributes):
        return f"trigger {attributes.trigger}"
    if isinstance(attributes, ObservationAttributes):
        return attributes.kind
    if isinstance(attributes, QueryAttributes):
        return attributes.key
    return ""


def event_summary(event: RuntimeEvent) -> str:
    """A short phrase for what the event says, or its fields where none is written."""
    body = event.body
    if isinstance(body, SpanEnded):
        return span_summary(body)
    if isinstance(body, AgentSessionChanged):
        session = event.process.session_id
        return _words(
            body.change, event.process.harness, None if session is None else session[:8]
        )
    if isinstance(body, SubagentsAcknowledged):
        session = event.process.session_id
        return _words(
            body.outcome,
            "despite",
            f"{counted(len(body.agents), 'sub-agent')} of",
            event.process.harness,
            None if session is None else session[:8],
        )
    if isinstance(body, DiagnosticChanged):
        code = body.code if body.source is None else f"{body.source}:{body.code}"
        return _words(body.change, code, f"({body.severity})")
    if isinstance(body, RateLimitPauseChanged):
        until = event_instant_text(body.until)
        return _words(body.change, body.limit, f"until {until}")
    if isinstance(body, UnattendedPauseChanged):
        return _words(body.change, body.signal)
    if isinstance(body, LevelChanged):
        return f"{body.previous} → {body.current}"
    if isinstance(body, ProcessFacts):
        return _words(body.version, body.install_kind, f"pid {body.pid}")
    if isinstance(body, ProcessEnd):
        return f"exit {body.exit_code}"
    if isinstance(body, EventLogWriteFailed):
        return body.error_type
    fields = body.model_dump(mode="json", by_alias=True, exclude_none=True)
    fields.pop("event.name", None)
    return " ".join(f"{name}={value}" for name, value in flattened(fields))


def event_instant_text(stamp: str) -> str:
    """A stored UTC stamp on the local clock, to the second."""
    return local_clock_text(observed_instant(stamp))


def event_outcome(event: RuntimeEvent) -> Text:
    """How the event's work ended: a span's status, exit code or key outcome, or a recorded result.

    A hook run's or management command's result reads as a span's status
    does, so one word marks a failure of any without its style. A refusal is
    named as one and not marked, since it is no failure.
    """
    body = event.body
    if isinstance(body, EventLogWriteFailed):
        return Text("dropped", style=FAILURE_STYLE)
    if not isinstance(body, SpanEnded | HookOutcome | CommandOutcome):
        return Text("")
    if is_failure(event):
        return Text(_words("ERROR", body.error_type), style=FAILURE_STYLE)
    if isinstance(body, HookOutcome | CommandOutcome):
        if body.result == "refused":
            return Text(_words("refused", body.error_type))
        return Text("OK")
    attributes = body.attributes
    if isinstance(attributes, CommandAttributes) and attributes.exit_code:
        return Text(f"exit {attributes.exit_code}")
    if isinstance(attributes, ObservationAttributes | QueryAttributes):
        return Text(attributes.outcome or "OK")
    return Text("OK")


def event_duration(event: RuntimeEvent) -> str:
    """How long a span or a process took, blank for an instant."""
    body = event.body
    if isinstance(body, SpanEnded | ProcessEnd):
        return duration_text(body.duration_seconds)
    return ""


def event_row(
    event: RuntimeEvent, project_label: Callable[[str], str], *, dated: bool = False
) -> list[str | Text]:
    """The table's cells for one event, in the order of ``COLUMNS``."""
    project = event_project_id(event)
    return [
        local_time(event, dated=dated),
        "std" if event.level == "standard" else "full",
        event_kind(event),
        "" if project is None else project_label(project),
        event_outcome(event),
        event_duration(event),
        event_summary(event),
    ]


def flattened(fields: Mapping[str, object]) -> Iterator[tuple[str, str]]:
    """Every field and its value as text, a nested group's fields in its place."""
    for name, value in fields.items():
        if isinstance(value, Mapping):
            yield from flattened(value)
        elif isinstance(value, bool):
            yield name, "true" if value else "false"
        else:
            yield name, str(value)


def event_detail(event: RuntimeEvent) -> tuple[DetailItem, ...]:
    """Every field the event's line holds, under its on-disk name, its UTC time first."""
    return tuple(
        DetailItem(value, label=name) for name, value in flattened(event_fields(event))
    )


@dataclass(frozen=True, slots=True, eq=False)
class HeldPlace:
    """Where a paused table's view belongs until its scroll there lands.

    ``top`` is the row the view starts at, or ``None`` to have the cursor in
    view. Each is compared by identity, so only the latest one lands.
    """

    top: float | None


class EventTable(DataTable[str | Text]):
    """Events newest last, following the newest until a person looks back.

    A row's key names its event for as long as its source holds it: its
    number in the buffer, or its place in its file. So the table adds only
    events it has not seen and lets go of those the source let go of.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding("runtime.follow-newest", "follow", "Follow Newest"),
    ]

    def __init__(self, *, id: str | None = None) -> None:
        super().__init__(id=id, cursor_type="row", zebra_stripes=True)
        self.following = True
        self.events: dict[str, RuntimeEvent] = {}
        # The number of the next event the table has not been offered.
        self.next_number: int | None = None
        # Set from an update of a paused table until its view has moved, as
        # ``scroll_y`` still belongs to the rows before the update.
        self.held_place: HeldPlace | None = None

    @property
    def view_top(self) -> float:
        """The row the view starts at, once the last update's scroll has landed."""
        held = self.held_place
        return self.scroll_y if held is None or held.top is None else held.top

    @override
    def on_mount(self) -> None:
        for column in COLUMNS:
            self.add_column(column, key=column)

    def sync(
        self,
        first: int,
        buffered: tuple[RuntimeEvent, ...],
        *,
        accept: Callable[[RuntimeEvent], bool],
        project_label: Callable[[str], str],
        rebuild: bool,
        recheck: bool = False,
    ) -> None:
        """Show the buffer as it stands: ``buffered`` from event number ``first``.

        ``recheck`` asks ``accept`` again about the events already shown, for
        a filter whose answer changes as time passes.
        """
        kept = None if self.following else self.cursor_key()
        top = self.view_top
        if rebuild or self.next_number is None:
            self.clear()
            self.events.clear()
            self.next_number = first
        # Rows are added in number order, so the buffer's losses lead.
        removed_above = 0
        for index, (key, event) in enumerate(list(self.events.items())):
            if int(key) >= first:
                if not recheck:
                    break
                if accept(event):
                    continue
            self.remove_row(key)
            del self.events[key]
            removed_above += index < top
        for number in range(max(self.next_number, first), first + len(buffered)):
            event = buffered[number - first]
            if accept(event):
                key = str(number)
                self.add_event(key, event_row(event, project_label), event)
        self.next_number = first + len(buffered)
        # A rebuild shows other events, among which none is nearest.
        self.restore_place(
            None
            if kept is None or (rebuild and kept not in self.events)
            else self.nearest_key(kept),
            top - removed_above,
            rebuild=rebuild,
        )

    def show_events(
        self,
        shown: Sequence[tuple[str, RuntimeEvent]],
        *,
        project_label: Callable[[str], str],
        rebuild: bool,
    ) -> None:
        """Show the events of ``shown``, each under its key, changing only what differs.

        Events read from files arrive anywhere near the end, since a span is
        stamped when it started, so the rows past the first difference are
        put in again. ``rebuild`` says they answer another choice.
        """
        self.next_number = None
        present = {key for key, _event in shown}
        old = list(self.events.items())

        def still_shown(place: int) -> str | None:
            """The event at row ``place``, or the next one that is still shown."""
            return next((key for key, _ in old[place:] if key in present), None)

        paused = not self.following and bool(old)
        kept = None
        if paused and (not rebuild or self.cursor_key() in present):
            kept = still_shown(self.cursor_row)
        first_seen = still_shown(int(self.view_top)) if paused else None
        gone = next(
            (place for place, (key, _) in enumerate(old) if key in present), len(old)
        )
        same = 0
        for held, new in zip(old[gone:], shown, strict=False):
            if held != new:
                break
            same += 1
        removed = [*old[:gone], *old[gone + same :]]
        if len(removed) > REBUILD_ROWS or rebuild:
            self.clear()
            self.events.clear()
            same = 0
        else:
            for key, _event in removed:
                self.remove_row(key)
                del self.events[key]
        for key, event in shown[same:]:
            self.add_event(key, event_row(event, project_label, dated=True), event)
        top = 0 if first_seen is None else self.get_row_index(first_seen)
        self.restore_place(kept, top, rebuild=rebuild)

    def add_event(
        self, key: str, cells: Iterable[str | Text], event: RuntimeEvent
    ) -> None:
        """Add one event's row at the end."""
        self.events[key] = event
        # A label or a field's value is text, never markup.
        self.add_row(*(literal_cell(cell) for cell in cells), key=key)

    def restore_place(self, kept: str | None, top: float, *, rebuild: bool) -> None:
        """Go to the newest event while following, else back to the row ``kept``."""
        held, self.held_place = self.held_place, None
        if self.following:
            self.move_to_newest()
        elif kept is not None:
            # Until a rebuild has scrolled to the cursor, the view is on no
            # row a person chose, so there is none to keep.
            to_cursor = rebuild or (held is not None and held.top is None)
            # Removing older rows moved every row up; the cursor stays on
            # the event it was on, not on the row number.
            self.move_cursor(
                row=self.get_row_index(kept), animate=False, scroll=to_cursor
            )
            # A person may have scrolled away from the cursor, which the
            # table scrolls back into view once it has moved, after the
            # next refresh; the view moves up with its rows instead.
            self.held_place = HeldPlace(None if to_cursor else max(0, top))
            self.call_after_refresh(self.land, self.held_place)

    def land(self, place: HeldPlace) -> None:
        """Scroll to ``place``, unless a later update chose another."""
        if place is not self.held_place:
            return
        self.held_place = None
        if place.top is not None:
            self.scroll_to(y=place.top, animate=False)

    def cursor_key(self) -> str | None:
        """The key of the row under the cursor, if any."""
        if not self.row_count:
            return None
        return self.coordinate_to_cell_key(self.cursor_coordinate).row_key.value

    def nearest_key(self, key: str) -> str | None:
        """The row ``key``, or the next one still shown once its event has gone."""
        if key in self.events:
            return key
        later = (other for other in self.events if int(other) > int(key))
        return next(later, None)

    def move_to_newest(self) -> None:
        if self.row_count:
            self.move_cursor(row=self.row_count - 1, animate=False)
            self.call_after_refresh(self.scroll_end, animate=False, x_axis=False)

    def set_following(self, following: bool) -> None:
        if following != self.following:
            self.following = following
            self.post_message(self.FollowChanged())

    def moved_by_hand(self) -> None:
        """Follow while a person's cursor is on the newest event, and not otherwise."""
        self.set_following(self.cursor_row == self.row_count - 1)

    # The table moves its own cursor as rows arrive, so only a person's
    # keys, clicks and scrolling stop it following; its highlights cannot.
    @override
    def action_cursor_up(self) -> None:
        super().action_cursor_up()
        self.moved_by_hand()

    @override
    def action_cursor_down(self) -> None:
        super().action_cursor_down()
        self.moved_by_hand()

    @override
    def action_page_up(self) -> None:
        super().action_page_up()
        self.moved_by_hand()

    @override
    def action_page_down(self) -> None:
        super().action_page_down()
        self.moved_by_hand()

    @override
    def action_scroll_top(self) -> None:
        super().action_scroll_top()
        self.moved_by_hand()

    @override
    def action_scroll_bottom(self) -> None:
        super().action_scroll_bottom()
        self.moved_by_hand()

    def on_click(self, _event: events.Click) -> None:
        # DataTable moves its cursor in its own handler, which runs after
        # this subclass's.
        self.call_later(self.moved_by_hand)

    def on_mouse_scroll_up(self, _event: events.MouseScrollUp) -> None:
        self.set_following(False)

    def on_scroll_up(self, _event: ScrollUp) -> None:
        # A click on the scrollbar above its thumb.
        self.set_following(False)

    def on_scroll_to(self, event: ScrollTo) -> None:
        # Dragging the scrollbar's thumb up from the bottom.
        if event.y is not None and event.y < self.max_scroll_y:
            self.set_following(False)

    def action_follow(self) -> None:
        """Move to the newest event and follow new events again."""
        self.move_to_newest()
        self.set_following(True)

    class FollowChanged(Message):
        """The table started or stopped following the newest event."""


class EventsSubject(Protocol):
    """What the Events tab reads from the dashboard, and the choices it keeps there."""

    @property
    def event_log(self) -> EventLog:
        """This run's Event Log, whose buffer holds the recent Runtime Events."""
        ...

    runtime_event_filter: EventFilter
    runtime_event_source: EventSource
    # The Event Log files the tab has read, by path.
    runtime_event_files: dict[Path, IndexedFile]
    # The run's ``--timeout``, for each Git command the tab needs.
    git_timeout: float

    def event_projects(self) -> tuple[EventProject, ...]:
        """Every observed Project, whose Event Log files the tab can read."""
        ...

    def selected_project_id(self) -> str | None:
        """The Project of the row selected on the Peer Screen last shown, if any."""
        ...

    async def off_loop[T](self, operation: Callable[[], T]) -> T:
        """Run one blocking operation on a thread and return its value."""
        ...

    def project_label(self, project_id: str) -> str:
        """The Project's label, or its identity when it is no longer observed."""
        ...


class EventsPane(Vertical):
    """The filter bar over the event table and the selected event's detail."""

    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding("runtime.clear-filters", "clear_filters", "Clear Filters"),
    ]

    def __init__(self, subject: EventsSubject, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.subject = subject
        # What the rows show: for the buffer the filter, the level it was
        # applied at and the spans of the refresh it was settled on; for the
        # files their scope and the filter.
        self.shown: object = None
        # The programs the Program filter offers; the chosen one stays
        # offered once its events have gone.
        chosen = subject.runtime_event_filter.program
        self.programs = frozenset(() if chosen is None else (chosen,))
        # The Projects the Project control offers, and the one read when a
        # person has chosen none.
        self.projects: tuple[EventProject, ...] = ()
        self.selected_project_id = subject.selected_project_id()
        self.files = EventFilesReader(
            self,
            subject.off_loop,
            subject.runtime_event_files,
            clock=subject.event_log.clock,
            changed=self.files_changed,
        )
        # The event the detail pane shows.
        self.detail_event: RuntimeEvent | None = None

    @override
    def compose(self) -> ComposeResult:
        chosen = self.subject.runtime_event_filter
        source = self.subject.runtime_event_source
        with Vertical(id="runtime-event-filters"):
            with Horizontal():
                with Horizontal(classes="runtime-filter-pair"):
                    yield Select(
                        SOURCE_OPTIONS,
                        value=source.name,
                        allow_blank=False,
                        compact=True,
                        id="runtime-source",
                    )
                    yield Select(
                        SHOW_OPTIONS,
                        value=chosen.show,
                        allow_blank=False,
                        compact=True,
                        id="runtime-show",
                    )
                yield MarkedCheckbox(
                    "Errors only", chosen.errors_only, compact=True, id="runtime-errors"
                )
            with Horizontal():
                with Horizontal(classes="runtime-filter-pair"):
                    yield Select(
                        KIND_OPTIONS,
                        value=chosen.kind,
                        allow_blank=False,
                        compact=True,
                        id="runtime-kind",
                    )
                    yield Select(
                        program_options(self.programs),
                        value=chosen.program,
                        allow_blank=False,
                        compact=True,
                        id="runtime-program",
                    )
                # Only the period of the source shown is on screen.
                yield Select(
                    PERIOD_OPTIONS,
                    value=chosen.period,
                    allow_blank=False,
                    compact=True,
                    id="runtime-period",
                )
                yield Select(
                    DAYS_OPTIONS,
                    value=source.days,
                    allow_blank=False,
                    compact=True,
                    id="runtime-days",
                )
            with Horizontal(id="runtime-files"):
                yield Select(
                    project_options(()),
                    allow_blank=False,
                    compact=True,
                    id="runtime-project",
                )
                yield Static("", id="runtime-files-status", markup=False)
        with Horizontal(id="runtime-event-panes"):
            yield EventTable(id="runtime-event-table")
            yield DetailFields(id="runtime-event-detail")

    def on_mount(self) -> None:
        self.query_one("#runtime-event-detail").border_title = "EVENT"
        self.show_following()
        self.show_source_controls()

    def on_unmount(self) -> None:
        self.files.close()

    @property
    def table(self) -> EventTable:
        return self.query_one(EventTable)

    @property
    def reads_files(self) -> bool:
        """Whether the tab shows the Event Log files rather than the buffer."""
        return self.subject.runtime_event_source.name == "files"

    def update_events(self) -> None:
        """Show the chosen source as it stands under the chosen filter."""
        if self.reads_files:
            self.update_from_files()
        else:
            self.update_from_buffer()

    def update_from_buffer(self) -> None:
        """Show the dashboard's own buffered events."""
        log = self.subject.event_log
        chosen = self.subject.runtime_event_filter
        level = log.level
        first, buffered = log.numbered_recent_events()
        self.offer_programs(command_program(event) for event in buffered)
        settled = settle_filter(
            chosen, buffered, level=level, since=buffer_since(log, buffered)
        )
        # Only the recorded filter depends on the level, so only it is
        # applied again when the level changes. A new last refresh, or a
        # span of it that arrived late, changes rows already passed over.
        shown = (chosen, settled.level, settled.span_ids)
        rebuild = shown != self.shown
        self.shown = shown
        self.table.sync(
            first,
            buffered,
            accept=settled.accepts,
            project_label=self.subject.project_label,
            rebuild=rebuild,
            recheck=settled.cutoff is not None,
        )
        self.show_count(
            len(buffered),
            "no events match these filters" if buffered else "no events yet",
        )

    def update_from_files(self) -> None:
        """Show the newest events last read from the Event Log files."""
        project = self.file_project()
        files = self.files
        message = "no Project is observed yet"
        if project is not None:
            days = self.subject.runtime_event_source.days
            settled = settle_file_filter(
                self.subject.runtime_event_filter, level=self.subject.event_log.level
            )
            scope = EventFilesScope(project.anchor, days, self.subject.git_timeout)
            files.show(scope, settled)
            message = (
                "no events match these filters"
                if files.newest is not None and files.newest.total
                else "the files hold no events"
                if files.newest is not None
                else "reading the Event Log files…"
                if files.error is None
                else "the files could not be read"
            )
        self.offer_projects(project)
        newest = files.newest
        if newest is not None:
            self.offer_programs(newest.programs)
        shown = (files.scope, files.newest_chosen)
        self.table.show_events(
            () if newest is None else newest.events,
            project_label=self.subject.project_label,
            rebuild=shown != self.shown,
        )
        self.shown = shown
        self.query_one("#runtime-files-status", Static).update(files.status_text())
        self.show_count(0 if newest is None else newest.total, message)

    def files_changed(self) -> None:
        """Show what a read or a filter of the files has found, while they are shown."""
        if self.is_mounted and self.reads_files:
            self.post_message(self.FilesChanged())

    def check_files(self) -> None:
        """Read the shown files that have changed, as the dashboard refreshes."""
        if self.reads_files:
            self.files.check()

    def reload_files(self) -> None:
        """Read every shown file again, changed or not."""
        self.files.read(afresh=True)
        self.update_events()

    def file_project(self) -> EventProject | None:
        """The Project whose files are read: the chosen one, the selected one, else the first."""
        projects = self.subject.event_projects()
        by_id = {project.project_id: project for project in projects}
        for wanted in (
            self.subject.runtime_event_source.project_id,
            self.selected_project_id,
        ):
            if wanted is not None and wanted in by_id:
                return by_id[wanted]
        return next(iter(projects), None)

    def source_text(self) -> str | None:
        """What the header says the files are, or ``None`` for the buffer."""
        if not self.reads_files:
            return None
        project = self.file_project()
        if project is None:
            return "Event Log files"
        newest = self.files.newest
        held = (
            ""
            if newest is None
            else f" · {counted(newest.total, 'event', thousands=True)}"
        )
        # The label is the longest and is in its own control too, so it is
        # what a narrow header cuts.
        return f"Event Log files, UTC days{held} · {project.label}"

    def show_count(self, total: int, empty: str) -> None:
        """Say how many of ``total`` events are shown, and show the one at the cursor."""
        table = self.table
        table.border_subtitle = f"{table.row_count:,} of {total:,}"
        if not table.row_count:
            self.detail_event = None
            self.show_detail(DetailItem(empty, kind="message"))
        else:
            # The event under a paused cursor can leave the table without
            # the cursor's row changing, so no highlight would report it.
            self.show_event(table.cursor_key())

    def show_detail(self, *items: DetailItem) -> None:
        self.query_one("#runtime-event-detail", DetailFields).update(*items)

    def choose(self, chosen: EventFilter) -> None:
        if chosen == self.subject.runtime_event_filter:
            return
        self.subject.runtime_event_filter = chosen
        self.update_events()
        # Clearing is offered only while something is filtered.
        self.refresh_bindings()

    def show_filter(self, chosen: EventFilter) -> None:
        """Show ``chosen`` in the filter bar, and the events it keeps in the table."""
        if chosen.program is not None:
            self.set_programs(self.programs | {chosen.program})
        # The bar takes the whole filter at once; a message from each control
        # would apply it one part at a time.
        with self.prevent(Select.Changed, Checkbox.Changed):
            self.query_one("#runtime-show", Select).value = chosen.show
            self.query_one("#runtime-kind", Select).value = chosen.kind
            self.query_one("#runtime-program", Select).value = chosen.program
            self.query_one("#runtime-period", Select).value = chosen.period
            self.query_one("#runtime-errors", Checkbox).value = chosen.errors_only
        self.choose(chosen)

    def show_source(self, source: EventSource) -> None:
        """Read ``source`` from now on, from its newest event."""
        if source == self.subject.runtime_event_source:
            return
        self.subject.runtime_event_source = source
        self.show_source_controls()
        self.table.set_following(True)
        self.update_events()
        # Files held from before may have changed while the buffer was shown.
        self.check_files()
        self.refresh_bindings()
        self.post_message(self.SourceChanged())

    def show_source_controls(self) -> None:
        """Show the controls of the chosen source alone, and its name."""
        files = self.reads_files
        with self.prevent(Select.Changed):
            self.query_one(
                "#runtime-source", Select
            ).value = self.subject.runtime_event_source.name
        self.query_one("#runtime-period").display = not files
        self.query_one("#runtime-days").display = files
        self.query_one("#runtime-files").display = files

    def offer_projects(self, shown: EventProject | None) -> None:
        """Offer every observed Project, and show the one whose files are read."""
        select = self.query_one("#runtime-project", Select)
        # The choices never shift while a person has the list open.
        if select.expanded:
            return
        projects = self.subject.event_projects()
        with self.prevent(Select.Changed):
            if projects != self.projects:
                self.projects = projects
                select.set_options(project_options(projects))
            select.value = None if shown is None else shown.project_id

    def offer_programs(self, held: Iterable[str | None]) -> None:
        """Offer every program the source holds a command of, and the chosen one."""
        # The choices never shift while a person has the list open.
        if self.query_one("#runtime-program", Select).expanded:
            return
        programs = {*held, self.subject.runtime_event_filter.program}
        self.set_programs(
            frozenset(program for program in programs if program is not None)
        )

    def set_programs(self, programs: frozenset[str]) -> None:
        """Offer ``programs``, keeping the choice the control shows."""
        if programs == self.programs:
            return
        self.programs = programs
        select = self.query_one("#runtime-program", Select)
        # Setting the options drops the choice, which was not a person's doing.
        with self.prevent(Select.Changed):
            select.set_options(program_options(programs))
            select.value = self.subject.runtime_event_filter.program

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Offer to clear the filters only while one is set."""
        if action == "clear_filters":
            chosen = self.subject.runtime_event_filter
            if self.reads_files:
                # The files take no period, so one left set there filters nothing.
                chosen = replace(chosen, period="all")
            return chosen != EventFilter()
        return True

    def action_clear_filters(self) -> None:
        """Show every event of the source again."""
        # A period set for the buffer filters no file, so it is not a filter
        # a person looking at the files is clearing.
        period = self.subject.runtime_event_filter.period if self.reads_files else "all"
        self.show_filter(EventFilter(period=period))

    @on(Select.Changed, "#runtime-source")
    def choose_source(self, event: Select.Changed) -> None:
        name = cast("EventSourceName", event.value)
        self.show_source(replace(self.subject.runtime_event_source, name=name))

    @on(Select.Changed, "#runtime-project")
    def choose_project(self, event: Select.Changed) -> None:
        project_id = cast("str | None", event.value)
        shown = self.file_project()
        # Only a person's choice outlasts this opening: the control also
        # reports the Project it was first given.
        if project_id is None or (shown is not None and project_id == shown.project_id):
            return
        self.show_source(
            replace(self.subject.runtime_event_source, project_id=project_id)
        )

    @on(Select.Changed, "#runtime-days")
    def choose_days(self, event: Select.Changed) -> None:
        days = cast("FileDays", event.value)
        self.show_source(replace(self.subject.runtime_event_source, days=days))

    @on(Select.Changed, "#runtime-show")
    def choose_show(self, event: Select.Changed) -> None:
        show = cast("EventShow", event.value)
        self.choose(replace(self.subject.runtime_event_filter, show=show))

    @on(Select.Changed, "#runtime-kind")
    def choose_kind(self, event: Select.Changed) -> None:
        self.choose(replace(self.subject.runtime_event_filter, kind=str(event.value)))

    @on(Select.Changed, "#runtime-program")
    def choose_program(self, event: Select.Changed) -> None:
        program = cast("str | None", event.value)
        self.choose(replace(self.subject.runtime_event_filter, program=program))

    @on(Select.Changed, "#runtime-period")
    def choose_period(self, event: Select.Changed) -> None:
        period = cast("EventPeriod", event.value)
        self.choose(replace(self.subject.runtime_event_filter, period=period))

    @on(Checkbox.Changed, "#runtime-errors")
    def choose_errors_only(self, event: Checkbox.Changed) -> None:
        self.choose(replace(self.subject.runtime_event_filter, errors_only=event.value))

    @on(DataTable.RowHighlighted, "#runtime-event-table")
    def highlight(self, event: DataTable.RowHighlighted) -> None:
        self.show_event(event.row_key.value)

    def show_event(self, key: str | None) -> None:
        """Show the detail of the event in row ``key``, unless it is shown already."""
        found = None if key is None else self.table.events.get(key)
        if found is not None and found != self.detail_event:
            self.detail_event = found
            self.show_detail(*event_detail(found))

    @on(EventTable.FollowChanged)
    def follow_changed(self) -> None:
        self.show_following()

    def show_following(self) -> None:
        self.table.border_title = Content(
            FOLLOWING
            if self.table.following
            else effective_keys_of(self.app).fill(PAUSED)
        )

    class SourceChanged(Message):
        """A person chose what the tab reads."""

    class FilesChanged(Message):
        """A read or a filter of the Event Log files has landed, or failed."""

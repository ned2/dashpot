"""The Runtime screen's Stats tab: what this dashboard spends and how it runs.

Laid out like the Legend, it shows sections computed when read from the
dashboard's in-memory buffer of recent Runtime Events — GitHub requests and
their points, refreshes and their keys, commands — beside the GitHub rate
limit reading the Query Sources share and what ``process.start`` recorded.
It keeps no figure of its own between updates and sends no request: the
Runtime screen redraws it from what the dashboard already holds, on a short
interval while the tab is shown.

Each section is a list of rows. A row that counts events the Events tab can
show ends with ``→``, and selecting it, by ``Enter`` or a click, asks the
Runtime screen to show them through the ``EventFilter`` it was counted by
(ADR 0215).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import ClassVar, Literal, Protocol, override

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import BindingType
from textual.containers import VerticalScroll
from textual.geometry import Region
from textual.message import Message
from textual.widgets import OptionList, Static
from textual.widgets.option_list import Option

from ..core.event_filter import (
    FAILED_REFRESHES,
    LAST_REFRESH_REQUESTS,
    WINDOW_COMMANDS,
    WINDOW_REQUESTS,
    EventFilter,
    program_commands,
    settle_filter,
)
from ..core.event_log import DASHBOARD_RECENT_WINDOW, EventLog
from ..core.runtime_events import (
    EVENT_LEVELS,
    EventLevel,
    ProcessStart,
    RuntimeEvent,
)
from ..core.runtime_stats import (
    CommandStats,
    KeyHealth,
    RefreshHealth,
    RefreshSpend,
    ResidentMemory,
    account_spend,
    command_stats,
    covered_since,
    events_since,
    github_spend,
    key_health,
    last_github_refresh,
    refresh_health,
    resident_memory,
    write_failures,
)
from ..core.text import counted
from ..core.timestamps import local_clock_text, observed_instant
from ..github.github import LatestRateLimit, RateLimit, RateLimitPause
from .attendance import Attendance, UnattendedPause
from .key_actions import (
    DEFAULT_KEYS,
    EffectiveKeys,
    action_binding,
    effective_keys_of,
)

ALLOWANCE_LABEL = "GITHUB ALLOWANCE"
SPEND_LABEL = "GITHUB REQUESTS"
REFRESHES_LABEL = "REFRESHES"
KEYS_LABEL = "REFRESH KEYS"
COMMANDS_LABEL = "COMMANDS"
PROCESS_LABEL = "THIS PROCESS"
# Each section's id and its heading before its window is known.
SECTIONS = (
    ("allowance", ALLOWANCE_LABEL),
    ("refresh-spend", SPEND_LABEL),
    ("window-spend", SPEND_LABEL),
    ("refreshes", REFRESHES_LABEL),
    ("keys", KEYS_LABEL),
    ("commands", COMMANDS_LABEL),
    ("process", PROCESS_LABEL),
)
# The width of a row's label column, so values line up down a section.
LABEL_WIDTH = 16
# Ends a row that opens the Events tab on the events it counts.
OPENS_EVENTS = "  →"


class RuntimeStatsSubject(Protocol):
    """What the screen reads from the dashboard that opened it, and its one action."""

    @property
    def event_log(self) -> EventLog:
        """This run's Event Log, whose buffer holds the recent Runtime Events."""
        ...

    @property
    def rate_limit(self) -> LatestRateLimit | None:
        """The rate limit reading the Query Sources share, if they read GitHub."""
        ...

    @property
    def attendance(self) -> Attendance | None:
        """Whether anyone attends the dashboard, if its GitHub refreshes can pause."""
        ...

    @property
    def event_log_bytes(self) -> int | None:
        """The Event Log directory's size when last measured, if it has been."""
        ...

    def set_event_level(self, level: EventLevel) -> None:
        """Change the level in force for the rest of the run."""
        ...

    def measure_event_log(self) -> None:
        """Measure the Event Log directory off the loop."""
        ...


def duration_text(seconds: float | None) -> str:
    """A measured duration in the unit that reads best, a dash when none was measured."""
    if seconds is None:
        return "—"
    if seconds < 1:
        return f"{seconds * 1000:.0f} ms"
    if seconds < 60:
        return f"{seconds:.1f} s"
    return long_duration_text(seconds)


def long_duration_text(seconds: float) -> str:
    """A long duration in days, hours, minutes and seconds, leading unit first."""
    whole = int(seconds)
    days, rest = divmod(whole, 86_400)
    hours, rest = divmod(rest, 3_600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days}d {hours}h {minutes:02d}m"
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def size_text(size: int) -> str:
    """A size in decimal units, as the ``event-log-large`` Diagnostic counts them."""
    for unit, scale in (("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if size >= scale:
            return f"{size / scale:.1f} {unit}"
    return f"{size} B"


def window_text(since: datetime, *, now: datetime, started: datetime) -> str:
    """Name the span of time the aggregated sections cover."""
    if since <= started:
        return "since start"
    if now - since >= DASHBOARD_RECENT_WINDOW:
        return "last hour"
    # A full buffer let go of older events by count before the hour was up.
    return f"last {long_duration_text((now - since).total_seconds())}, buffer full"


def buffer_since(
    log: EventLog, buffered: Sequence[RuntimeEvent], *, now: datetime | None = None
) -> datetime:
    """When the window Runtime Stats covers starts, over ``log``'s ``buffered`` events."""
    return covered_since(
        buffered,
        now=log.clock() if now is None else now,
        window=DASHBOARD_RECENT_WINDOW,
        limit=log.recent_limit,
    )


@dataclass(frozen=True, slots=True)
class StatsRow:
    """One row of a section: its text, and the filter that keeps the events it counts.

    ``key`` tells the row from the others of its section across updates.
    ``opens`` is ``None`` for a row with no events to open, and a
    ``header`` names a table's columns, so the cursor passes over it.
    """

    key: str
    text: Text
    opens: EventFilter | None = None
    header: bool = False


def labelled_rows(pairs: Iterable[tuple[str, str]]) -> tuple[StatsRow, ...]:
    """Label and value rows, the values aligned."""
    return tuple(
        StatsRow(label, Text.assemble((label.ljust(LABEL_WIDTH), "bold"), value))
        for label, value in pairs
    )


def note(message: str) -> tuple[StatsRow, ...]:
    return (StatsRow("note", Text(message, style="dim italic")),)


def points_text(points: int) -> str:
    return counted(points, "point", thousands=True)


def allowance_rows(
    reading: RateLimit | None,
    *,
    asks_github: bool,
    others: int | None,
    window: str,
    now: datetime,
    pause: RateLimitPause | None,
    attendance: Attendance | None,
) -> tuple[StatsRow, ...]:
    """The latest rate limit reading any Query Source received, and the rest's spend.

    ``others`` is what the rest of the account spent within ``window``,
    beside this dashboard's own requests; ``pause`` is the Rate Limit Pause
    in force, which leads while GitHub queries are held, as does an
    Unattended Pause while ``attendance`` holds one. The reading says when it
    was taken, since it stays shown until a newer one arrives, even past its
    reset. Where no Query Source ``asks_github`` there is no limit to report.
    """
    paused: list[tuple[str, str]] = []
    if pause is not None:
        paused.append(("paused", pause_text(pause, now)))
    if attendance is not None and attendance.pause is not None:
        paused.append(
            ("unattended", unattended_text(attendance, attendance.pause, now))
        )
    if reading is None:
        if paused:
            return labelled_rows(paused)
        if not asks_github:
            return note("this dashboard asks GitHub nothing")
        return note("no GitHub response has reported the rate limit yet")
    as_of = f"as of {local_clock_text(reading.read_at)}"
    return labelled_rows(
        (
            *paused,
            (
                "remaining",
                f"{reading.remaining:,} of {points_text(reading.limit)}, {as_of}",
            ),
            ("reset", reset_row_text(reading.reset_at, now, as_of=as_of)),
            ("last request", points_text(reading.cost)),
            (
                "rest of account",
                "not known until two readings share a window"
                if others is None
                else f"{points_text(others)} {window}",
            ),
        )
    )


def reset_row_text(reset: datetime, now: datetime, *, as_of: str) -> str:
    """When the reading's window resets, dated by the reading once that has passed."""
    at = local_clock_text(reset)
    if reset <= now:
        return f"was due at {at}, {as_of}"
    return f"due at {at}, in {long_duration_text((reset - now).total_seconds())}"


def pause_text(pause: RateLimitPause, now: datetime) -> str:
    """Until when GitHub queries are held, and which limit refused them."""
    left = max(0.0, (pause.until - now).total_seconds())
    return (
        f"until {local_clock_text(pause.until)}, in {long_duration_text(left)} "
        f"({pause.limit_text})"
    )


def unattended_text(
    attendance: Attendance, pause: UnattendedPause, now: datetime
) -> str:
    """Since when automatic GitHub refreshes are held, and what showed nobody attending."""
    held = max(0.0, (now - pause.since).total_seconds())
    return (
        f"since {local_clock_text(pause.since)}, {long_duration_text(held)} ago "
        f"({attendance.signal_text(pause)})"
    )


def table_rows(
    header: Sequence[str],
    body: Sequence[Sequence[str]],
    opens: Sequence[EventFilter | None] | None = None,
) -> tuple[StatsRow, ...]:
    """A table: its first column left-aligned, the figures after it right-aligned.

    Each row is keyed by its first cell; ``opens`` holds each body row's
    filter, where any row has one.
    """
    table = [tuple(header), *(tuple(row) for row in body)]
    widths = [max(len(row[column]) for row in table) for column in range(len(header))]
    rows: list[StatsRow] = []
    for index, row in enumerate(table):
        cells = [
            row[0].ljust(widths[0]),
            *(
                cell.rjust(width)
                for cell, width in zip(row[1:], widths[1:], strict=True)
            ),
        ]
        line = "  ".join(cells)
        if index == 0:
            rows.append(StatsRow("header:", Text(line, style="bold"), header=True))
            continue
        chosen = None if opens is None else opens[index - 1]
        rows.append(figure_row(f"row:{row[0]}", line, chosen))
    return tuple(rows)


def figure_row(key: str, line: str, opens: EventFilter | None) -> StatsRow:
    """A row of plain text, marked when it opens the events ``opens`` keeps."""
    return StatsRow(
        key, Text(line if opens is None else line + OPENS_EVENTS), opens=opens
    )


def spend_rows(
    requests: Sequence[RuntimeEvent], opens: EventFilter
) -> tuple[StatsRow, ...]:
    """Every operation's GitHub requests and the points they cost, then them all.

    ``opens`` is the filter that kept ``requests``, so the last row's count
    is the number of events it opens.
    """
    spend = github_spend(requests)
    body = [
        (each.operation, each.requests, each.points, each.failures) for each in spend
    ]
    body.append(
        (
            "all operations",
            len(requests),
            sum(each.points for each in spend),
            sum(each.failures for each in spend),
        )
    )
    return table_rows(
        ("operation", "requests", "points", "failed"),
        [(name, *(f"{count:,}" for count in counts)) for name, *counts in body],
        [*(None for _ in spend), opens],
    )


def last_refresh_heading(refresh: RefreshSpend | None) -> str:
    if refresh is None:
        return f"{SPEND_LABEL} · last refresh"
    at = local_clock_text(observed_instant(refresh.started))
    return f"{SPEND_LABEL} · last refresh, {refresh.trigger} at {at}"


def refreshes_rows(
    health: Sequence[RefreshHealth], *, failed: int
) -> tuple[StatsRow, ...]:
    """Every trigger's refreshes: how many, how long, and the keys they did not run.

    ``failed`` counts the refreshes of any trigger a key of which failed.
    """
    failures = figure_row("failed", f"failed refreshes  {failed:,}", FAILED_REFRESHES)
    if not health:
        return (*note("no refreshes recorded"), failures)
    table = table_rows(
        ("trigger", "count", "typical", "worst", "skipped", "dropped"),
        [
            (
                each.trigger,
                f"{each.count:,}",
                duration_text(each.typical_seconds),
                duration_text(each.worst_seconds),
                f"{each.skipped:,}",
                f"{each.dropped:,}",
            )
            for each in health
        ],
    )
    return (*table, failures)


def keys_rows(health: Sequence[KeyHealth]) -> tuple[StatsRow, ...]:
    """Every key's runs, how long they took, the times it was not run, and failures."""
    if not health:
        return note("no observations or queries recorded")
    return table_rows(
        ("key", "runs", "typical", "worst", "skipped", "dropped", "failed"),
        [
            (
                each.key,
                f"{each.runs:,}",
                duration_text(each.typical_seconds),
                duration_text(each.worst_seconds),
                f"{each.skipped:,}",
                f"{each.dropped:,}",
                f"{each.failures:,}",
            )
            for each in health
        ],
    )


def commands_rows(stats: Sequence[CommandStats]) -> tuple[StatsRow, ...]:
    """Every program's commands: how many, how long typically and at worst, and failures."""
    if not stats:
        return note("no commands recorded")
    return table_rows(
        ("program", "count", "typical", "worst", "failed"),
        [
            (
                stat.program,
                f"{stat.count:,}",
                duration_text(stat.typical_seconds),
                duration_text(stat.worst_seconds),
                f"{stat.failures:,}",
            )
            for stat in stats
        ],
        [program_commands(stat.program) for stat in stats],
    )


def source_text(facts: ProcessStart | None) -> tuple[tuple[str, str], ...]:
    """The version and commit ``process.start`` recorded."""
    if facts is None:
        return (("version", "not recorded"),)
    dirty = {True: "uncommitted changes", False: "clean", None: "not checked"}[
        facts.source_dirty
    ]
    commit = facts.revision if facts.revision == "unknown" else facts.revision[:12]
    return (
        ("version", f"{facts.version} ({facts.install_kind})"),
        ("commit", f"{commit} · {dirty}"),
    )


def memory_text(memory: ResidentMemory) -> str:
    kind = "peak resident" if memory.peak else "resident"
    return f"{size_text(memory.bytes)} {kind}"


def event_log_rows(log: EventLog, size: int | None) -> tuple[tuple[str, str], ...]:
    """Where the Event Log goes and how large its directory was when last measured."""
    destination = log.destination
    if destination is None:
        return (("Event Log", "none; events are kept in memory only"),)
    return (
        ("Event Log", str(destination.directory)),
        ("size", "not measured yet" if size is None else size_text(size)),
    )


def process_rows(
    log: EventLog,
    *,
    failures: int,
    window: str,
    size: int | None,
    memory: ResidentMemory,
    keys: EffectiveKeys = DEFAULT_KEYS,
) -> tuple[StatsRow, ...]:
    """What the process is, how long it has run, and where its Event Log goes.

    ``failures`` counts the writes dropped within ``window``; the first
    failure's error stays named however long ago it was.
    """
    change = keys.fill("{runtime.change-level}")
    first = "" if log.write_failure is None else f", first {log.write_failure}"
    return labelled_rows(
        (
            *source_text(log.facts),
            ("uptime", long_duration_text(log.uptime_seconds())),
            ("memory", memory_text(memory)),
            *event_log_rows(log, size),
            ("level", f"{log.level} · {change} changes it for this run"),
            ("write failures", f"{failures:,} {window}{first}"),
        )
    )


def covered_text(log: EventLog, since: datetime, now: datetime) -> str:
    """Name the span of time the buffer covers, from when ``log``'s process started."""
    started = now - timedelta(seconds=log.uptime_seconds())
    return window_text(since, now=now, started=started)


def next_level(level: EventLevel) -> EventLevel:
    """The level after ``level``, wrapping from ``full`` back to ``off``."""
    return EVENT_LEVELS[(EVENT_LEVELS.index(level) + 1) % len(EVENT_LEVELS)]


class StatsOption(Option):
    """A section's row, as its list holds it."""

    def __init__(self, row: StatsRow) -> None:
        super().__init__(row.text, id=row.key, disabled=row.header)
        self.row = row


class StatsSection(OptionList, inherit_bindings=False, inherit_css=False):
    """One Runtime Stats section: a list of rows whose cursor shows while focused.

    The pane's own keys move the cursor and scroll, across every section;
    ``Enter`` and a click both select the row.
    """

    # OptionList's own styles cap its height at the pane's, which would scroll
    # a long section inside it. Without them Textual looks no further up for
    # the component classes either.
    COMPONENT_CLASSES: ClassVar[set[str]] = OptionList.COMPONENT_CLASSES

    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding("runtime.show-events", "select", "Show Events"),
    ]

    def __init__(self, *, id: str) -> None:
        super().__init__(id=id)
        self.rows: tuple[StatsRow, ...] = ()

    @property
    def row(self) -> StatsRow | None:
        """The row under the cursor, if any."""
        option = self.highlighted_option
        return option.row if isinstance(option, StatsOption) else None

    def show(self, rows: tuple[StatsRow, ...]) -> None:
        """Replace the rows, keeping the cursor on the row it was on.

        A row that has gone leaves the cursor at its place in the list.
        """
        if rows == self.rows:
            return
        kept, place = self.row, self.highlighted
        self.rows = rows
        self.set_options(StatsOption(row) for row in rows)
        if kept is None or place is None:
            if self.has_focus:
                # Focused before it had a row to put the cursor on.
                self.action_first()
            return
        keys = [row.key for row in rows]
        self.highlighted = (
            keys.index(kept.key)
            if kept.key in keys
            else max(self.selectable[0], min(place, len(rows) - 1))
        )

    @property
    def selectable(self) -> list[int]:
        """The rows the cursor stops at: every section has one once it is drawn."""
        return [index for index, row in enumerate(self.rows) if not row.header]

    def row_region(self) -> Region | None:
        """Where the row under the cursor lies within the section's pane.

        ``None`` before the rows are laid out, when they lie nowhere yet.
        """
        if self.highlighted is None:
            return None
        # A row can wrap, and only the list's own index says where that
        # puts the rows; Textual publishes no reading of it.
        line = self._index_to_line.get(self.highlighted)
        height = self._heights.get(self.highlighted)
        if line is None or height is None:
            return None
        origin = self.virtual_region
        return Region(origin.x, origin.y + line, origin.width, height)

    def on_focus(self, _: events.Focus) -> None:
        if self.highlighted is None:
            self.action_first()

    @override
    def watch_highlighted(self, highlighted: int | None) -> None:
        super().watch_highlighted(highlighted)
        self.refresh_bindings()

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Offer to show events only on a row that counts some."""
        if action == "select":
            return self.row is not None and self.row.opens is not None
        return True


class RuntimeStatsPane(VerticalScroll, can_focus=False):
    """Every Runtime Stats section, redrawn when asked from what the dashboard holds."""

    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding(
            "runtime.previous-row", "move_row(-1)", "Previous Row", show=False
        ),
        action_binding("runtime.next-row", "move_row(1)", "Next Row", show=False),
    ]

    @dataclass
    class FigureSelected(Message):
        """A person asked for the events behind a figure, which ``opens`` keeps."""

        opens: EventFilter

    def __init__(self, subject: RuntimeStatsSubject, *, id: str | None = None) -> None:
        super().__init__(id=id)
        self.subject = subject

    @override
    def compose(self) -> ComposeResult:
        for name, label in SECTIONS:
            yield Static(label, classes="legend-heading", id=f"stats-{name}-heading")
            yield StatsSection(id=f"stats-{name}")

    def on_mount(self) -> None:
        # The section a person was last in, which the tab returns them to.
        self.section = self.sections[0]

    @property
    def sections(self) -> list[StatsSection]:
        """Every section, from the top."""
        return list(self.query(StatsSection))

    def on_descendant_focus(self, event: events.DescendantFocus) -> None:
        if isinstance(event.widget, StatsSection):
            self.section = event.widget

    def action_move_row(self, step: Literal[-1, 1]) -> None:
        """Move the cursor a row, on into the next section past a section's edge."""
        # The pane hears of a new focus after the screen has moved it, and a
        # key can come in between.
        focused = self.screen.focused
        section = focused if isinstance(focused, StatsSection) else self.section
        rows = section.selectable
        if not rows:
            # The tab takes keys before it is first drawn.
            return
        at = section.highlighted
        # Focus puts the cursor on a row, so none means it has yet to.
        place = 0 if at is None else rows.index(at) + step
        if 0 <= place < len(rows):
            section.highlighted = rows[place]
        else:
            sections = self.sections
            index = sections.index(section) + step
            if not 0 <= index < len(sections):
                return
            section = sections[index]
            section.highlighted = section.selectable[0 if step == 1 else -1]
            self.section = section
            self.screen.set_focus(section, scroll_visible=False)
        self.show_row(section)

    def show_row(self, section: StatsSection) -> None:
        """Scroll ``section``'s cursor into view, its heading too on its first row."""
        region = section.row_region()
        if region is None:
            return
        if section.highlighted == section.selectable[0]:
            heading = self.query_one(f"#{section.id}-heading", Static)
            region = region.union(heading.virtual_region)
            if section is self.sections[0]:
                # The first row there is comes with the space above it.
                region = region.union(Region(region.x, 0, region.width, 1))
        self.scroll_to_region(region, animate=False, force=True)

    @on(OptionList.OptionSelected)
    def row_selected(self, event: OptionList.OptionSelected) -> None:
        event.stop()
        option = event.option
        if isinstance(option, StatsOption) and option.row.opens is not None:
            self.post_message(self.FigureSelected(option.row.opens))

    def show(
        self, name: str, rows: tuple[StatsRow, ...], heading: str | None = None
    ) -> None:
        """Replace one section, and its heading when the heading names a window."""
        self.query_one(f"#stats-{name}", StatsSection).show(rows)
        if heading is not None:
            self.query_one(f"#stats-{name}-heading", Static).update(heading)

    def update_stats(self) -> None:
        """Recompute every section from what the dashboard holds now."""
        log = self.subject.event_log
        now = log.clock()
        buffered = log.recent_events()
        since = buffer_since(log, buffered, now=now)
        window = events_since(buffered, since)
        covered = covered_text(log, since, now)
        shared = self.subject.rate_limit

        def counted_by(chosen: EventFilter) -> tuple[RuntimeEvent, ...]:
            """The events ``chosen`` keeps, which the Events tab shows for it."""
            settled = settle_filter(chosen, buffered, level=log.level, since=since)
            return settled.matching(buffered)

        self.show(
            "allowance",
            allowance_rows(
                None if shared is None else shared.reading,
                asks_github=shared is not None,
                others=account_spend(window),
                window=covered,
                now=now,
                pause=None if shared is None else shared.pause,
                attendance=self.subject.attendance,
            ),
        )
        self.show(
            "refresh-spend",
            spend_rows(counted_by(LAST_REFRESH_REQUESTS), LAST_REFRESH_REQUESTS),
            last_refresh_heading(last_github_refresh(buffered)),
        )
        self.show(
            "window-spend",
            spend_rows(counted_by(WINDOW_REQUESTS), WINDOW_REQUESTS),
            f"{SPEND_LABEL} · {covered}",
        )
        self.show(
            "refreshes",
            refreshes_rows(
                refresh_health(window), failed=len(counted_by(FAILED_REFRESHES))
            ),
            f"{REFRESHES_LABEL} · {covered}",
        )
        self.show("keys", keys_rows(key_health(window)), f"{KEYS_LABEL} · {covered}")
        self.show(
            "commands",
            commands_rows(command_stats(counted_by(WINDOW_COMMANDS))),
            f"{COMMANDS_LABEL} · {covered}",
        )
        self.show(
            "process",
            process_rows(
                log,
                failures=write_failures(window),
                window=covered,
                size=self.subject.event_log_bytes,
                memory=resident_memory(),
                keys=effective_keys_of(self.app),
            ),
        )

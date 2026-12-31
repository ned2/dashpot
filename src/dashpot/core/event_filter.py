"""Which Runtime Events a filter keeps: the Events tab's rows and a Stats figure's count.

One definition serves both: a Runtime Stats figure that can be followed to
its events names them by an ``EventFilter``, and the Events tab shows a
filter's events, so the two count the same while the events are the same.
A filter is settled against the events it is read over, wherever they come
from, since a period such as the last GitHub refresh is found among them
(ADR 0215). Events read from the Event Log's files take the same filter
without its period (ADR 0216), and ``dashpot events`` picks a kind of event
or only failures through it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal

from .runtime_events import (
    CommandOutcome,
    EventBody,
    EventLevel,
    EventLogWriteFailed,
    HookOutcome,
    RecordedLevel,
    RuntimeEvent,
    SpanEnded,
    is_recorded,
    on_disk_name,
)
from .runtime_stats import command_program, last_github_refresh
from .timestamps import utc_stamp

# Which events to show by level: all of them, what the level in force writes
# to the Event Log, or only what ``standard`` writes.
EventShow = Literal["all", "recorded", "standard"]
# Which events to show by time: all of them, those within the window Runtime
# Stats covers, or the spans of the refresh its last-refresh section counts.
EventPeriod = Literal["all", "window", "refresh"]
ALL_KINDS = "all"
# The raw fields that say a line's kind and whether its work failed.
_NAME_FIELD = on_disk_name(EventBody, "name")
_SPAN_NAME_FIELD = on_disk_name(SpanEnded, "span_name")
_STATUS_FIELD = on_disk_name(SpanEnded, "status")
_RESULT_FIELD = on_disk_name(HookOutcome, "result")


@dataclass(frozen=True, slots=True)
class EventFilter:
    """Which Runtime Events to show; ``program`` keeps only that program's commands."""

    show: EventShow = "all"
    kind: str = ALL_KINDS
    program: str | None = None
    period: EventPeriod = "all"
    errors_only: bool = False


# The filters behind the Runtime Stats figures that open the Events tab.
FAILED_REFRESHES = EventFilter(kind="refresh", period="window", errors_only=True)
LAST_REFRESH_REQUESTS = EventFilter(kind="github.request", period="refresh")
WINDOW_REQUESTS = EventFilter(kind="github.request", period="window")
# Keeps every program's commands; each program's count is of its own part.
WINDOW_COMMANDS = EventFilter(kind="command", period="window")


def program_commands(program: str) -> EventFilter:
    """The filter behind one program's count of commands."""
    return replace(WINDOW_COMMANDS, program=program)


def event_kind(event: RuntimeEvent) -> str:
    """The event's name, or its span name for a span."""
    body = event.body
    return body.span_name if isinstance(body, SpanEnded) else body.name


@dataclass(frozen=True, slots=True)
class EventFacets:
    """What a filter's level, kind, program and failure choices ask of an event.

    Few events differ in all of them, so a holder of many events keeps the
    facets once and asks a filter about each only once.
    """

    level: RecordedLevel
    kind: str
    program: str | None
    failed: bool


def event_facets(event: RuntimeEvent) -> EventFacets:
    """The facets of ``event`` a filter reads."""
    return EventFacets(
        event.level, event_kind(event), command_program(event), is_failure(event)
    )


def is_failure(event: RuntimeEvent) -> bool:
    """Whether the event says work failed: a span, hook run or management command, or a dropped write.

    A management command that refused is not counted, whatever made it refuse
    (#985). ``_may_be_failure`` asks the same of a line's raw fields, and
    changes with it.
    """
    body = event.body
    if isinstance(body, SpanEnded):
        return body.status == "ERROR"
    if isinstance(body, HookOutcome | CommandOutcome):
        return body.result == "failed"
    return isinstance(body, EventLogWriteFailed)


def _may_be_failure(fields: Mapping[str, object]) -> bool:
    """Whether a line's raw fields may be an event :func:`is_failure` counts."""
    match fields.get(_NAME_FIELD):
        case "span":
            return fields.get(_STATUS_FIELD) == "ERROR"
        case "hook.outcome" | "command.outcome":
            return fields.get(_RESULT_FIELD) == "failed"
        case name:
            return name == "event_log.write_failed"


@dataclass(frozen=True, slots=True)
class SettledFilter:
    """A filter with its level and period settled against the events it is read over.

    ``level`` is the level whose events are kept, ``cutoff`` the stamp the
    window starts at and ``span_ids`` the spans of the last GitHub refresh,
    each ``None`` unless the filter asks for it. So two that keep the same
    events for the same reasons are equal, whatever the level in force.
    """

    chosen: EventFilter
    level: EventLevel | None = None
    cutoff: str | None = None
    span_ids: frozenset[str] | None = None

    def accepts(self, event: RuntimeEvent) -> bool:
        """Whether the filter keeps ``event``."""
        # Stamps are fixed-width UTC, so they order as text.
        if self.cutoff is not None and event.time < self.cutoff:
            return False
        if self.span_ids is not None and not (
            isinstance(event.body, SpanEnded) and event.body.span_id in self.span_ids
        ):
            return False
        return self.accepts_facets(event_facets(event))

    def accepts_facets(self, facets: EventFacets) -> bool:
        """Whether the filter keeps an event of these facets, its period aside."""
        chosen = self.chosen
        if self.level is not None and not is_recorded(facets.level, self.level):
            return False
        if chosen.show == "standard" and facets.level != "standard":
            return False
        if chosen.kind != ALL_KINDS and facets.kind != chosen.kind:
            return False
        if chosen.program is not None and facets.program != chosen.program:
            return False
        return not chosen.errors_only or facets.failed

    def may_accept(self, fields: Mapping[str, object]) -> bool:
        """Whether a line with these raw fields may hold an event the filter keeps.

        It says no only where :meth:`accepts` would refuse the event the
        line validates to. It asks only what leaves out most lines, their
        kind and whether they failed, so that few are validated for nothing.
        """
        chosen = self.chosen
        if chosen.kind != ALL_KINDS:
            name = fields.get(_NAME_FIELD)
            kind = fields.get(_SPAN_NAME_FIELD) if name == "span" else name
            if kind != chosen.kind:
                return False
        return not chosen.errors_only or _may_be_failure(fields)

    def matching(self, events: Iterable[RuntimeEvent]) -> tuple[RuntimeEvent, ...]:
        """The events the filter keeps, in the order given."""
        return tuple(event for event in events if self.accepts(event))


def settle_filter(
    chosen: EventFilter,
    events: Sequence[RuntimeEvent],
    *,
    level: EventLevel,
    since: datetime,
) -> SettledFilter:
    """Settle ``chosen`` against ``events``, whose window starts at ``since``."""
    span_ids: frozenset[str] | None = None
    if chosen.period == "refresh":
        last = last_github_refresh(events)
        span_ids = frozenset() if last is None else last.span_ids
    return SettledFilter(
        chosen,
        level if chosen.show == "recorded" else None,
        cutoff=utc_stamp(since) if chosen.period == "window" else None,
        span_ids=span_ids,
    )


def settle_file_filter(chosen: EventFilter, *, level: EventLevel) -> SettledFilter:
    """Settle ``chosen`` for events read from the Event Log's files.

    A period names a stretch of one dashboard's buffer: its window, or its
    last GitHub refresh. The files hold several dashboards' refreshes and the
    hooks' events, among which neither names anything, so the period is left
    out and the days read bound the events instead (ADR 0216).
    """
    return SettledFilter(
        replace(chosen, period="all"), level if chosen.show == "recorded" else None
    )

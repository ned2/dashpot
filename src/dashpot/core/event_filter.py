"""Which Runtime Events a filter keeps: the Events tab's rows and a Stats figure's count.

One definition serves both: a Runtime Stats figure that can be followed to
its events names them by an ``EventFilter``, and the Events tab shows a
filter's events, so the two count the same while the events are the same.
A filter is settled against the events it is read over, wherever they come
from, since a period such as the last GitHub refresh is found among them
(ADR 0215).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal

from .runtime_events import (
    EventLevel,
    EventLogWriteFailed,
    RuntimeEvent,
    SpanEnded,
    is_recorded,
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


def is_failure(event: RuntimeEvent) -> bool:
    """Whether the event says work failed: a failed span or a dropped write."""
    body = event.body
    if isinstance(body, SpanEnded):
        return body.status == "ERROR"
    return isinstance(body, EventLogWriteFailed)


@dataclass(frozen=True, slots=True)
class SettledFilter:
    """A filter with its level and period settled against the events it is read over.

    ``cutoff`` is the stamp the window starts at and ``span_ids`` the spans
    of the last GitHub refresh, each ``None`` unless the period needs it.
    """

    chosen: EventFilter
    level: EventLevel
    cutoff: str | None = None
    span_ids: frozenset[str] | None = None

    def accepts(self, event: RuntimeEvent) -> bool:
        """Whether the filter keeps ``event``."""
        chosen = self.chosen
        if chosen.show == "recorded" and not is_recorded(event.level, self.level):
            return False
        if chosen.show == "standard" and event.level != "standard":
            return False
        if chosen.kind != ALL_KINDS and event_kind(event) != chosen.kind:
            return False
        if chosen.program is not None and command_program(event) != chosen.program:
            return False
        # Stamps are fixed-width UTC, so they order as text.
        if self.cutoff is not None and event.time < self.cutoff:
            return False
        if self.span_ids is not None and not (
            isinstance(event.body, SpanEnded) and event.body.span_id in self.span_ids
        ):
            return False
        return not chosen.errors_only or is_failure(event)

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
        level,
        cutoff=utc_stamp(since) if chosen.period == "window" else None,
        span_ids=span_ids,
    )

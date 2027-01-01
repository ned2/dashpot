"""Read a Project's Event Log files for the Events tab, off the event loop.

The Events tab asks for the files of one Project's Repository, over some
days, through a filter. The reader holds each file it has read for as long as
the dashboard runs with it in use, so a refresh reads only the files that
changed and a filter reads none (ADR 0216). Its state changes on the event
loop alone. A newer read or selection cancels the one before it, whose
outcome then never arrives, so an answer to an earlier choice cannot replace
a later one's. The cancelled one's thread is told to stop, and does at its
next block of lines or next file.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path
from threading import Event
from time import monotonic
from typing import Literal, Protocol

from textual.widget import Widget

from ..core.errors import failure_text
from ..core.event_filter import SettledFilter
from ..core.event_log_files import repository_event_log_directories
from ..core.event_log_index import (
    EventLogReading,
    IndexedFile,
    NewestEvents,
    newest_events,
    read_event_log_index,
)
from ..core.text import counted

# Where the Events tab's rows come from: the running dashboard's buffer, or
# the Event Log files of one Project's Repository.
EventSourceName = Literal["dashboard", "files"]
# Which of the files are read, by the UTC day each is named for.
FileDays = Literal["recent", "week", "all"]
_DAYS_BACK: dict[FileDays, int | None] = {"recent": 1, "week": 6, "all": None}
# The most rows shown from the files. A table of ten thousand rows takes
# about a second to lay out, during which the dashboard answers no key.
FILE_EVENTS_SHOWN = 2_000
# After an automatic read, the next waits for this many times as long as it
# took, so a dashboard at ``full`` does not read its own growing file without
# pause.
READ_REST = 4
READ_GROUP = "event-files-read"
SELECT_GROUP = "event-files-select"


@dataclass(frozen=True, slots=True)
class EventSource:
    """What the Events tab reads; the last two matter to ``files`` alone.

    A ``project_id`` of ``None`` is the Project selected when the Runtime
    screen opened.
    """

    name: EventSourceName = "dashboard"
    project_id: str | None = None
    days: FileDays = "recent"


@dataclass(frozen=True, slots=True)
class EventFilesScope:
    """Which files to read: those of the Repository at ``anchor``, over ``days``.

    ``git_timeout`` bounds the question which Worktrees it has.
    """

    anchor: Path
    days: FileDays
    git_timeout: float


def first_file_day(days: FileDays, now: datetime) -> date | None:
    """The earliest UTC day ``days`` reaches back to, or ``None`` for every day."""
    back = _DAYS_BACK[days]
    return None if back is None else now.astimezone(UTC).date() - timedelta(days=back)


def read_scope(
    scope: EventFilesScope,
    *,
    now: datetime,
    held: dict[Path, IndexedFile],
    stopped: Callable[[], bool],
) -> EventLogReading:
    """Read the files of ``scope`` as ``dashpot events`` finds them."""
    return read_event_log_index(
        repository_event_log_directories(scope.anchor, timeout=scope.git_timeout),
        first_day=first_file_day(scope.days, now),
        held=held,
        stopped=stopped,
    )


class OffLoop(Protocol):
    """What runs one blocking operation on a thread and returns its value."""

    async def __call__[T](self, operation: Callable[[], T]) -> T: ...


class EventFilesReader:
    """The Events tab's view of the Event Log files, kept up to date off the loop.

    ``held`` is every file read so far, by path, which the dashboard keeps
    between openings of the Runtime screen. ``changed`` is called on the loop
    whenever something here has.
    """

    def __init__(
        self,
        pane: Widget,
        off_loop: OffLoop,
        held: dict[Path, IndexedFile],
        *,
        clock: Callable[[], datetime],
        changed: Callable[[], None],
    ) -> None:
        self.pane = pane
        self.off_loop = off_loop
        self.held = held
        self.clock = clock
        self.changed = changed
        self.scope: EventFilesScope | None = None
        self.chosen: SettledFilter | None = None
        # What the last read of this scope found, and the newest events the
        # filter keeps of it; ``None`` until each first lands. The newest
        # events stay those of the filter before until its own are found, so
        # ``newest_chosen`` names the filter that kept them.
        self.found: EventLogReading | None = None
        self.newest: NewestEvents | None = None
        self.newest_chosen: SettledFilter | None = None
        self.reading = False
        # Why the last read, and the last filter, failed. Each is cleared by
        # its own next success, not by the other's.
        self.read_error: str | None = None
        self.select_error: str | None = None
        self.rest_until = 0.0

    @property
    def error(self) -> str | None:
        """Why the events shown are not those last asked for, if something failed."""
        return self.read_error or self.select_error

    def show(self, scope: EventFilesScope, chosen: SettledFilter) -> None:
        """Keep the newest events ``chosen`` keeps of ``scope``, reading what is new."""
        filtered = chosen != self.chosen
        self.chosen = chosen
        if scope != self.scope:
            self.scope = scope
            self.found = self.newest = self.newest_chosen = None
            self.read_error = self.select_error = None
            # A filter of the last scope's files must not land on this one.
            self.pane.workers.cancel_group(self.pane, SELECT_GROUP)
            self.read()
        elif filtered:
            self.select()

    def check(self) -> None:
        """Read what has changed, unless a read is running or the last was too long."""
        if not self.reading and monotonic() >= self.rest_until:
            self.read()

    def read(self, *, afresh: bool = False) -> None:
        """Read the scope's changed files, or every one of them ``afresh``."""
        if self.scope is None:
            return
        self.reading = True
        self.pane.run_worker(
            partial(self._read, self.scope, {} if afresh else dict(self.held)),
            name="read Event Log files",
            group=READ_GROUP,
            exclusive=True,
            exit_on_error=False,
        )

    async def _read(
        self, scope: EventFilesScope, held: dict[Path, IndexedFile]
    ) -> None:
        stopped = Event()
        began = monotonic()
        try:
            found = await self.off_loop(
                partial(
                    read_scope,
                    scope,
                    now=self.clock(),
                    held=held,
                    stopped=stopped.is_set,
                )
            )
        except Exception as exc:  # UI boundary: a failed read must not exit.
            self.read_error = failure_text(exc)
        else:
            self.read_error = None
            self.held.update((file.path, file) for file in found.files)
            unchanged = self.found is not None and self.found.files == found.files
            self.found = found
            # A filter that failed is tried again, as a file that failed is.
            if not unchanged or self.select_error is not None:
                self.select()
        finally:
            # A cancelled read's thread goes on until it is told to stop.
            stopped.set()
        ended = monotonic()
        self.rest_until = ended + READ_REST * (ended - began)
        self.reading = False
        self.changed()

    def select(self) -> None:
        """Find the newest events the filter keeps of what was last read."""
        if self.found is None or self.chosen is None:
            return
        self.pane.run_worker(
            partial(self._select, self.found, self.chosen),
            name="filter Event Log files",
            group=SELECT_GROUP,
            exclusive=True,
            exit_on_error=False,
        )

    async def _select(self, found: EventLogReading, chosen: SettledFilter) -> None:
        stopped = Event()
        try:
            self.newest = await self.off_loop(
                partial(
                    newest_events,
                    found.files,
                    chosen,
                    limit=FILE_EVENTS_SHOWN,
                    stopped=stopped.is_set,
                )
            )
        except Exception as exc:  # UI boundary, as for a read.
            self.select_error = failure_text(exc)
        else:
            self.newest_chosen = chosen
            self.select_error = None
        finally:
            stopped.set()
        self.changed()

    def close(self) -> None:
        """Let go of every held file the last read did not use."""
        if self.found is None:
            return
        used = {file.path for file in self.found.files}
        for path in self.held.keys() - used:
            del self.held[path]

    def status_text(self) -> str:
        """What the tab says of the files beside their events, the most pressing first."""
        parts: list[str] = []
        if self.reading:
            parts.append("reading…")
        if self.read_error is not None:
            parts.append(f"cannot read the files: {self.read_error}")
        if self.select_error is not None:
            parts.append(f"cannot filter the files: {self.select_error}")
        if self.found is not None:
            parts.extend(unreadable_text(self.found))
        if self.newest is not None and self.newest.left_out:
            parts.append(
                f"newest {len(self.newest.events):,} of {self.newest.matched:,}, "
                f"{self.newest.left_out:,} older left out"
            )
        parts.append("Show only narrows what was recorded")
        return " · ".join(parts)


def unreadable_text(found: EventLogReading) -> list[str]:
    """How much of the files could not be read, as ``dashpot events`` reports it."""
    unreadable = [
        file.unreadable for file in found.files if file.unreadable is not None
    ]
    counts = (
        # A directory that cannot be listed is a whole Event Log.
        (len(found.unlisted), "unreadable Event Log"),
        (sum(each.error is not None for each in unreadable), "unreadable file"),
        (sum(len(each.lines) for each in unreadable), "unreadable line"),
    )
    return [counted(count, noun, thousands=True) for count, noun in counts if count]

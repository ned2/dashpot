"""Hold the Event Log's files compactly, so an unchanged file is read once.

A dashboard shows the events of a Project's Event Log files, filtered, while
they grow. A day at ``full`` is about 100 MB and 200,000 events, too many to
hold as events and too slow to read again for each filter. So a file is read
whole once, through the reader behind ``dashpot events``, and held as its
compressed lines beside what a filter and the merge ask of each event: its
time and its facets. A filter is answered from those, and only the events it
shows are read back from the lines. A file is read again only when its size,
modification time or identity has changed (ADR 0216).

Everything held is immutable, so a thread can read it while the event loop
shows it.
"""

from __future__ import annotations

import heapq
import os
import zlib
from array import array
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .errors import DashpotError
from .event_filter import EventFacets, SettledFilter, event_facets
from .event_log_files import (
    EventLogFile,
    EventSelection,
    UnreadableEventLog,
    event_instant,
    files_from_day,
    read_error_text,
    read_event_lines,
)
from .runtime_events import RuntimeEvent, read_runtime_event

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND = timedelta(microseconds=1)
_EVERY_EVENT = EventSelection()
# How many lines are compressed together: enough to compress well, few enough
# that reading one event back costs little.
BLOCK_LINES = 500
# Lines repeat their field names, so the fastest level already leaves about a
# sixteenth of them.
_COMPRESSION_LEVEL = 1


class ReadingStopped(DashpotError):
    """A read or a filter of the Event Log's files was stopped before it ended."""


def _raise_if(stopped: Callable[[], bool]) -> None:
    if stopped():
        raise ReadingStopped("the read was stopped")


@dataclass(frozen=True, slots=True)
class FileSignature:
    """What tells a file from itself after a change: which file it is, its size and time."""

    device: int
    inode: int
    size: int
    modified_ns: int

    @classmethod
    def of(cls, status: os.stat_result) -> FileSignature:
        return cls(status.st_dev, status.st_ino, status.st_size, status.st_mtime_ns)


@dataclass(frozen=True, slots=True, eq=False)
class IndexedFile:
    """One Event Log file as it was read: its events' times, facets and lines.

    ``times`` holds each event's instant in microseconds since the epoch and
    ``facet_ids`` its place in ``facets``, both in line order; ``blocks`` the
    events' lines, :data:`BLOCK_LINES` to a compressed block. ``signature``
    is ``None`` for a file that could not be read to its end, which is tried
    again each time.
    """

    file: EventLogFile
    signature: FileSignature | None
    times: array[int]
    facet_ids: array[int]
    facets: tuple[EventFacets, ...]
    blocks: tuple[bytes, ...]
    unreadable: UnreadableEventLog | None = None

    def __len__(self) -> int:
        return len(self.times)

    @property
    def path(self) -> Path:
        """Where the file is, which names it among those held."""
        return self.file.path

    def matching(self, chosen: SettledFilter) -> Sequence[int]:
        """The places of the events ``chosen`` keeps, in line order."""
        kept = {
            number
            for number, facets in enumerate(self.facets)
            if chosen.accepts_facets(facets)
        }
        if len(kept) == len(self.facets):
            return range(len(self))
        return [place for place, number in enumerate(self.facet_ids) if number in kept]

    def events(self, places: Iterable[int]) -> Iterator[RuntimeEvent]:
        """The events at ``places``, which rise, read back from their lines."""
        block, lines = -1, []
        for place in places:
            wanted, line = divmod(place, BLOCK_LINES)
            if wanted != block:
                block = wanted
                lines = zlib.decompress(self.blocks[block]).split(b"\n")
            event = read_runtime_event(lines[line])
            # Only a line that read as an event was kept.
            assert event is not None
            yield event


@dataclass(frozen=True, slots=True)
class EventLogReading:
    """What one read of some Event Log directories found.

    ``files`` are the day files read or still held, oldest day first and each
    day's in directory order; ``unlisted`` the directories that could not be
    listed.
    """

    files: tuple[IndexedFile, ...] = ()
    unlisted: tuple[UnreadableEventLog, ...] = ()


def read_event_log_index(
    directories: Iterable[Path],
    *,
    first_day: date | None,
    held: Mapping[Path, IndexedFile],
    stopped: Callable[[], bool],
) -> EventLogReading:
    """Read each directory's files from ``first_day`` on, but none ``held`` unchanged.

    ``stopped`` is asked as lines are read; once it says so the read raises
    :class:`ReadingStopped`.
    """
    unlisted: list[UnreadableEventLog] = []
    # A stable sort, so a day's files keep their directories' order.
    chosen = sorted(
        files_from_day(directories, first_day, unlisted.append),
        key=lambda file: file.day,
    )
    read = (_current(file, held.get(file.path), stopped) for file in chosen)
    return EventLogReading(
        files=tuple(file for file in read if file is not None),
        unlisted=tuple(unlisted),
    )


def _current(
    file: EventLogFile, held: IndexedFile | None, stopped: Callable[[], bool]
) -> IndexedFile | None:
    """``file`` as it stands: ``held`` while unchanged, else read; none once removed."""
    _raise_if(stopped)
    if held is not None and held.signature is not None:
        try:
            if FileSignature.of(file.path.stat()) == held.signature:
                return held
        except OSError:
            # Opening it says whether it has gone or cannot be read.
            pass
    try:
        stream = file.path.open("rb")
    except FileNotFoundError:
        # Removed between listing and reading: there is nothing left to read.
        return None
    except OSError as exc:
        return _index(file, iter(()), None, error=exc)
    with stream:
        # Taken before the first line, so a line appended meanwhile leaves the
        # file changed and it is read again.
        signature = FileSignature.of(os.fstat(stream.fileno()))
        return _index(file, stream, signature, stopped=stopped)


def _index(
    file: EventLogFile,
    lines: Iterator[bytes],
    signature: FileSignature | None,
    *,
    stopped: Callable[[], bool] = lambda: False,
    error: OSError | None = None,
) -> IndexedFile:
    """Index the events of ``lines``, as far as they can be read."""
    times = array("q")
    facet_ids = array("I")
    numbers: dict[EventFacets, int] = {}
    blocks: list[bytes] = []
    pending: list[bytes] = []
    bad: list[int] = []
    try:
        for number, line, event in read_event_lines(lines, _EVERY_EVENT):
            if number % BLOCK_LINES == 0:
                _raise_if(stopped)
            if event is None:
                bad.append(number)
                continue
            times.append((event_instant(event) - _EPOCH) // _MICROSECOND)
            facet_ids.append(numbers.setdefault(event_facets(event), len(numbers)))
            pending.append(line)
            if len(pending) == BLOCK_LINES:
                blocks.append(zlib.compress(b"".join(pending), _COMPRESSION_LEVEL))
                pending.clear()
    except OSError as exc:
        # What was read before it stands, as ``dashpot events`` prints it.
        signature, error = None, exc
    if pending:
        blocks.append(zlib.compress(b"".join(pending), _COMPRESSION_LEVEL))
    unreadable = UnreadableEventLog(
        path=str(file.path),
        lines=tuple(bad),
        error=None if error is None else read_error_text(error),
    )
    return IndexedFile(
        file,
        signature,
        times,
        facet_ids,
        tuple(numbers),
        tuple(blocks),
        unreadable if bad or error is not None else None,
    )


@dataclass(frozen=True, slots=True)
class NewestEvents:
    """The newest events a filter keeps of some files, oldest first.

    ``events`` names each by its file and its place there, which stay the
    same as the file grows. ``matched`` counts every event the filter keeps
    and ``total`` every event the files hold.
    """

    events: tuple[tuple[str, RuntimeEvent], ...] = ()
    matched: int = 0
    total: int = 0
    programs: frozenset[str] = frozenset()

    @property
    def left_out(self) -> int:
        """How many matching events are older than those here."""
        return self.matched - len(self.events)


def newest_events(
    files: Sequence[IndexedFile],
    chosen: SettledFilter,
    *,
    limit: int,
    stopped: Callable[[], bool],
) -> NewestEvents:
    """The ``limit`` newest events ``chosen`` keeps, merged as ``dashpot events`` does.

    Events of one instant keep the order of their files' days, then their
    directories, files and lines. ``stopped`` is asked before each file is
    filtered or read back, and raises as it does for a read.
    """
    matched = 0
    newest: list[tuple[int, int, int]] = []
    for number, file in enumerate(files):
        _raise_if(stopped)
        places = file.matching(chosen)
        matched += len(places)
        times = file.times
        newest = heapq.nlargest(
            limit,
            (
                *newest,
                *heapq.nlargest(
                    limit, ((times[place], number, place) for place in places)
                ),
            ),
        )
    newest.sort()
    wanted: dict[int, list[int]] = {}
    for _time, number, place in newest:
        wanted.setdefault(number, []).append(place)
    read: dict[tuple[int, int], RuntimeEvent] = {}
    for number, places in wanted.items():
        _raise_if(stopped)
        places.sort()
        for place, event in zip(places, files[number].events(places), strict=True):
            read[number, place] = event
    return NewestEvents(
        events=tuple(
            (f"{files[number].path}:{place}", read[number, place])
            for _time, number, place in newest
        ),
        matched=matched,
        total=sum(len(file) for file in files),
        programs=frozenset(
            facets.program
            for file in files
            for facets in file.facets
            if facets.program is not None
        ),
    )

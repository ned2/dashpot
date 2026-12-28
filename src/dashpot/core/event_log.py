"""Append a process's Runtime Events to its Event Log, and time its work as spans.

One :class:`EventLog` per process holds its destination, its level and its
identity; nothing is configured process-wide, so tests and several apps in
one process never share a writer. Each event is one JSON line appended with
a single ``os.write`` on an ``O_APPEND`` descriptor under a lock the
writer's threads share, which keeps concurrent writers' lines whole on a
local filesystem. A write that fails is dropped: recording the work must
never fail it (ADR 0059).

The span helper mirrors OpenTelemetry's API — :meth:`EventLog.start_span`
returns a span its owner ends, :meth:`EventLog.start_as_current_span` times
a block of synchronous work — so a later exporter would change one module.
The current span lives in a context variable. A span started in one message
and ended in another is held by its owner, which names it as the parent of
the work it schedules.
"""

from __future__ import annotations

import errno
import os
import re
import secrets
import threading
import time
from collections import deque
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

from pydantic import ConfigDict, TypeAdapter

from .errors import DashpotError
from .harness_names import Harness
from .runtime_events import (
    MAX_EVENT_BYTES,
    DiagnosticCode,
    ErrorType,
    EventBody,
    EventLevel,
    EventLogWriteFailed,
    LevelChanged,
    ProcessContinued,
    ProcessEnd,
    ProcessIdentity,
    ProcessStart,
    RecordedLevel,
    RuntimeEvent,
    SpanAttributes,
    SpanEnded,
    SpanName,
    fitting,
    is_recorded,
)
from .state_paths import ensure_state_directory
from .timestamps import utc_stamp

DASHBOARD_KIND = "dashboard"
# The directory holding an Event Log, beneath a checkout's state directory or
# the machine-local one.
EVENTS_DIRECTORY = "events"
# The file hooks and one-shot commands share each UTC day; a dashboard run
# writes ``dashboard-<run>-`` files of its own.
SHARED_FILE_PREFIX = "events"
# Every name an Event Log file takes, with its UTC day.
_EVENT_LOG_FILE = re.compile(
    rf"(?:{SHARED_FILE_PREFIX}|{DASHBOARD_KIND}-[0-9a-f]{{32}})"
    r"-(\d{4}-\d{2}-\d{2})\.jsonl"
)
# What a dashboard keeps in memory for Runtime Stats: the last hour's events,
# at full detail whatever the level in force, and never more than a busy
# hour's count, so a dashboard running for weeks does not grow.
DASHBOARD_RECENT_WINDOW = timedelta(hours=1)
DASHBOARD_RECENT_EVENTS = 10_000
# The error type of an event too long to append whole.
EVENT_TOO_LARGE = "EventTooLarge"
_ERROR_TYPE: TypeAdapter[str] = TypeAdapter(
    ErrorType, config=ConfigDict(defer_build=True)
)
# A Dashpot error that carries a code carries a Diagnostic's.
_ERROR_CODE: TypeAdapter[str] = TypeAdapter(
    DiagnosticCode, config=ConfigDict(defer_build=True)
)


class EventLogError(DashpotError):
    """A refusal to remove Event Log files: nowhere to remove them from, or a directory that cannot be listed."""


@dataclass(frozen=True, slots=True)
class EventLogDestination:
    """Where one process's Event Log files go.

    ``checkout`` is the configured checkout whose ``.dashpot/state/`` holds
    ``directory``, or ``None`` for the machine-local fallback.
    """

    directory: Path
    checkout: Path | None = None

    def create(self) -> None:
        """Create the directory, and a checkout's self-ignoring state directory before it."""
        if self.checkout is not None:
            ensure_state_directory(self.checkout)
        self.directory.mkdir(parents=True, exist_ok=True)


def event_log_file_day(name: str) -> date | None:
    """The UTC day an Event Log file's name carries, or ``None`` for any other name."""
    matched = _EVENT_LOG_FILE.fullmatch(name)
    if matched is None:
        return None
    try:
        return date.fromisoformat(matched.group(1))
    except ValueError:
        return None


def new_run_id() -> str:
    """An opaque, random run ID for one process."""
    return secrets.token_hex(16)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def error_type(error: BaseException) -> str:
    """Name an error by its code, errno or class, never by its message.

    A Dashpot error that carries a Diagnostic code — a GitHub request's
    ``github-rate-limit``, an unavailable Issue Source's — is named by it,
    since the code says more than its class and is what the Diagnostics box
    shows for the same failure. A private class is named without its leading
    underscore, which an error type may not start with. A failed span and a
    failed outcome name their error alike.
    """
    # Only Dashpot's own errors carry a code that is an identifier; any other
    # ``code`` — ``SystemExit``'s, a library's — may be free text.
    code = getattr(error, "code", None) if isinstance(error, DashpotError) else None
    if isinstance(code, str):
        with suppress(ValueError):
            return _ERROR_CODE.validate_python(code)
    number = error.errno if isinstance(error, OSError) else None
    if number is not None and number in errno.errorcode:
        return errno.errorcode[number]
    return type(error).__name__.lstrip("_")


class _Current:
    """The parent a span takes when none is named: the current span."""


CURRENT: Final = _Current()

# The span the running code is inside, if any. A context variable, so an
# executor thread sets it in its own context and keeps the rest of that
# context — the command registry it adopted — as it is.
_current_span: ContextVar[Span | None] = ContextVar(
    "dashpot_current_span", default=None
)


# The Event Log of the process whose work the calling code does, when no
# span names it: a one-shot command's or a hook's, around its dispatch.
_current_log: ContextVar[EventLog | None] = ContextVar(
    "dashpot_current_event_log", default=None
)


def current_span() -> Span | None:
    """The span the calling code runs inside, if any."""
    return _current_span.get()


def current_event_log() -> EventLog | None:
    """The Event Log the calling code records to: its span's, else the one in use."""
    span = _current_span.get()
    return span.log if span is not None else _current_log.get()


@contextmanager
def use_event_log(log: EventLog | None) -> Generator[EventLog | None]:
    """Record the block's spans to ``log`` wherever no current span names one."""
    token = _current_log.set(log)
    try:
        yield log
    finally:
        _current_log.reset(token)


@contextmanager
def use_span(span: Span | None) -> Generator[Span | None]:
    """Make ``span`` current for the block, without ending it."""
    token = _current_span.set(span)
    try:
        yield span
    finally:
        _current_span.reset(token)


def carry_current_span[T](operation: Callable[[], T]) -> Callable[[], T]:
    """Run ``operation`` later, on any thread, inside the span current now.

    The span, and the Event Log in use, are set inside the running thread's
    own context rather than the operation being run in a copy of this one,
    which would replace the command registry an executor thread adopted with
    this thread's.
    """
    span = current_span()
    log = _current_log.get()

    def run() -> T:
        with use_event_log(log), use_span(span):
            return operation()

    return run


@contextmanager
def recorded_span(
    name: SpanName,
    *,
    attributes: SpanAttributes | None = None,
    level: RecordedLevel = "full",
) -> Generator[Span | None]:
    """Time a block as a span of the current Event Log, or record nothing without one.

    The span is a child of the current span. Code that runs with no Event
    Log in reach — a library caller, a test — times nothing and gets
    ``None``.
    """
    log = current_event_log()
    if log is None:
        yield None
        return
    with log.start_as_current_span(name, attributes=attributes, level=level) as span:
        yield span


class Span:
    """A timed unit of work its owner ends, recorded once when it does."""

    def __init__(
        self,
        log: EventLog,
        name: SpanName,
        *,
        parent: Span | None,
        attributes: SpanAttributes | None,
        level: RecordedLevel,
    ) -> None:
        self.log = log
        self.name: SpanName = name
        self.span_id = secrets.token_hex(8)
        self.parent_id = None if parent is None else parent.span_id
        self.attributes = attributes
        self.level: RecordedLevel = level
        self.error_type: str | None = None
        self._started_at = log.clock()
        self._started = log.monotonic()
        self._ended = False

    def set_attributes(self, attributes: SpanAttributes) -> None:
        """Replace the span's attributes, as its work learns them."""
        self.attributes = attributes

    def fail(self, error: str | BaseException) -> None:
        """Mark the span failed: its work could not be done.

        ``error`` is a code or an exception, recorded by its code, errno or class.
        A non-zero exit read as an answer is not a failure; it belongs in the
        attributes.
        """
        # A code is checked here, where a message passed by mistake is the
        # caller's bug, rather than when the span ends inside a ``finally``.
        self.error_type = (
            _ERROR_TYPE.validate_python(error)
            if isinstance(error, str)
            else error_type(error)
        )

    @property
    def failed(self) -> bool:
        """Whether the span's work could not be done."""
        return self.error_type is not None

    @property
    def ended(self) -> bool:
        """Whether the span has been ended, and so recorded."""
        return self._ended

    def end(self) -> None:
        """Record the span; a second end records nothing more."""
        if self._ended:
            return
        self._ended = True
        body = SpanEnded(
            span_name=self.name,
            span_id=self.span_id,
            parent_span_id=self.parent_id,
            duration_seconds=max(0.0, self.log.monotonic() - self._started),
            status="ERROR" if self.failed else "OK",
            error_type=self.error_type,
            attributes=self.attributes,
        )
        # Every failed span is written at ``standard``: a failure is always
        # worth an example, though never a count (ADR 0059).
        level: RecordedLevel = "standard" if self.failed else self.level
        self.log.record(body, level=level, at=self._started_at)


class EventLog:
    """One process's writer of Runtime Events.

    ``destination`` is ``None`` for a writer that keeps events in memory
    only. ``facts`` describes the process for ``process.start`` and every
    ``process.continued``, and is read at most once, when first needed,
    never under the writer's lock and with no Event Log in use, so the
    commands it may run record no spans here.
    ``keep_recent`` bounds the in-memory buffer of recent events a dashboard
    aggregates by count, and ``recent_window`` by age; zero keeps none.
    ``forward``, when set, receives every line the level in force records,
    as Textual's console does while attached.
    """

    def __init__(
        self,
        destination: EventLogDestination | None,
        *,
        identity: ProcessIdentity,
        level: EventLevel,
        facts: Callable[[], ProcessStart],
        keep_recent: int = 0,
        recent_window: timedelta | None = None,
        clock: Callable[[], datetime] = _utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        on_write_failure: Callable[[str], None] | None = None,
    ) -> None:
        self.destination = destination
        self.identity = identity
        self.clock = clock
        self.monotonic = monotonic
        self.on_write_failure = on_write_failure
        self.forward: Callable[[str], None] | None = None
        self._recent: deque[RuntimeEvent] = deque(maxlen=keep_recent)
        self._recent_window = recent_window
        # How many events the buffer has ever kept, which numbers each one.
        self._kept = 0
        self.write_failure: str | None = None
        self._level: EventLevel = level
        self._facts_source = facts
        self._facts: ProcessStart | None = None
        self._facts_lock = threading.Lock()
        self._lock = threading.Lock()
        # Pool threads record while the event loop reads the buffer.
        self._recent_lock = threading.Lock()
        self._fd: int | None = None
        self._path: Path | None = None
        self._started = monotonic()
        prefix = (
            f"{DASHBOARD_KIND}-{identity.run_id}"
            if identity.kind == DASHBOARD_KIND
            else SHARED_FILE_PREFIX
        )
        self._prefix = prefix

    @property
    def level(self) -> EventLevel:
        """The level in force."""
        return self._level

    @property
    def path(self) -> Path | None:
        """The file the next event of today goes to, when there is a destination."""
        if self.destination is None:
            return None
        return self._file_for(self.clock())

    @property
    def facts(self) -> ProcessStart | None:
        """What ``process.start`` recorded about this process, once it has."""
        return self._facts

    @property
    def recent_limit(self) -> int:
        """How many recent events the buffer keeps at most; zero keeps none."""
        return self._recent.maxlen or 0

    def uptime_seconds(self) -> float:
        """How long the process has run, by the monotonic clock."""
        return max(0.0, self.monotonic() - self._started)

    def recent_events(self) -> tuple[RuntimeEvent, ...]:
        """The buffer of recent events as it stands, oldest first."""
        with self._recent_lock:
            return tuple(self._recent)

    def numbered_recent_events(self) -> tuple[int, tuple[RuntimeEvent, ...]]:
        """The buffer as it stands, oldest first, and the number of its oldest event.

        Every event kept is numbered one after the event kept before it, so
        a reader holding a number knows which events it has not seen and
        which have left the buffer.
        """
        with self._recent_lock:
            return self._kept - len(self._recent), tuple(self._recent)

    def set_level(self, level: EventLevel) -> None:
        """Change the level in force for the rest of the run, marking the change.

        ``level.changed`` is written at the level that records more, so a
        log switched off says so and one switched on says from where.
        """
        previous = self._level
        if level == previous:
            return
        changed = LevelChanged(previous=previous, current=level)
        if previous == "off":
            self._level = level
            self.record(changed)
        else:
            self.record(changed)
            self._level = level

    def identify(
        self,
        *,
        harness: Harness | None = None,
        session_id: str | None = None,
        project_id: str | None = None,
        worktree: str | None = None,
        issue_id: str | None = None,
    ) -> None:
        """Name what later events work for, once the process knows it.

        A value that is not the identifier its field names is left out
        rather than failing the work that learned it.
        """
        self.identity = fitting(
            ProcessIdentity,
            self.identity.model_dump(exclude_none=True),
            {
                "harness": harness,
                "session_id": session_id,
                "project_id": project_id,
                "worktree": worktree,
                "issue_id": issue_id,
            },
        )

    def about(
        self,
        *,
        harness: Harness | None = None,
        session_id: str | None = None,
        project_id: str | None = None,
        worktree: str | None = None,
        issue_id: str | None = None,
    ) -> ProcessIdentity:
        """The envelope of one event about a subject rather than this process's work.

        A dashboard records events about many Agent Sessions, Projects and
        Worktrees; each such event names its subject where every event names
        what it is about, beside this process's run ID and kind, and none of
        the process's own. A value that does not fit its field is left out.
        """
        return fitting(
            ProcessIdentity,
            {"run_id": self.identity.run_id, "kind": self.identity.kind},
            {
                "harness": harness,
                "session_id": session_id,
                "project_id": project_id,
                "worktree": worktree,
                "issue_id": issue_id,
            },
        )

    def start(self) -> None:
        """Record ``process.start``, the process's first event."""
        if self._level == "off" and self.recent_limit == 0:
            return
        self.record(self._start_facts())

    def end(self, exit_code: int) -> None:
        """Record ``process.end`` with the exit status and how long the process ran."""
        self.record(
            ProcessEnd(exit_code=exit_code, duration_seconds=self.uptime_seconds())
        )

    def start_span(
        self,
        name: SpanName,
        *,
        attributes: SpanAttributes | None = None,
        parent: Span | _Current | None = CURRENT,
        level: RecordedLevel = "full",
    ) -> Span:
        """Start a span its owner ends; its parent is the current span unless named."""
        return Span(
            self,
            name,
            parent=current_span() if isinstance(parent, _Current) else parent,
            attributes=attributes,
            level=level,
        )

    @contextmanager
    def start_as_current_span(
        self,
        name: SpanName,
        *,
        attributes: SpanAttributes | None = None,
        parent: Span | _Current | None = CURRENT,
        level: RecordedLevel = "full",
    ) -> Generator[Span]:
        """Time a block of synchronous work as the current span.

        An exception leaving the block means its work could not be done, so
        the span fails with the exception's class and the exception goes on.
        """
        span = self.start_span(name, attributes=attributes, parent=parent, level=level)
        try:
            with use_span(span):
                yield span
        except Exception as exc:
            if not span.failed:
                span.fail(exc)
            raise
        finally:
            span.end()

    def record(
        self,
        body: EventBody,
        *,
        level: RecordedLevel | None = None,
        at: datetime | None = None,
        about: ProcessIdentity | None = None,
    ) -> None:
        """Record one event: kept in memory, and written when the level records it.

        ``about``, from :meth:`about`, names the subject of an event that is
        not this process's own work.
        """
        event = RuntimeEvent(
            time=utc_stamp(at if at is not None else self.clock()),
            level=body.LEVEL if level is None else level,
            process=self.identity if about is None else about,
            body=body,
        )
        self._keep(event)
        if not is_recorded(event.level, self._level):
            return
        line = event.line()
        forward = self.forward
        if forward is not None:
            forward(line.decode().rstrip("\n"))
        if self.destination is None:
            return
        if len(line) > MAX_EVENT_BYTES:
            # Nothing was written, so the open file stays the writer's own.
            self._failed(EVENT_TOO_LARGE, close=False)
            return
        try:
            # The facts a new file's ``process.continued`` repeats are known
            # before the lock is taken, so describing the process never
            # holds up another thread's line.
            facts = None if isinstance(body, ProcessStart) else self._start_facts()
            self._append(line, continued=facts)
        except OSError as exc:
            self._failed(error_type(exc))

    def _keep(self, event: RuntimeEvent) -> None:
        """Keep ``event`` in the buffer, letting go of any older than its window."""
        if self.recent_limit == 0:
            return
        with self._recent_lock:
            self._recent.append(event)
            self._kept += 1
            if self._recent_window is None:
                return
            # Stamps are fixed-width UTC, so they order as text. A span is
            # stamped with its start, so the buffer is only nearly in order;
            # a reader filters by time again rather than trust the trim.
            cutoff = utc_stamp(self.clock() - self._recent_window)
            while self._recent and self._recent[0].time < cutoff:
                self._recent.popleft()

    def close(self) -> None:
        """Close the open file; a later event opens one again."""
        with self._lock:
            self._close()

    def _append(self, line: bytes, *, continued: ProcessStart | None) -> None:
        """Append ``line``, after ``process.continued`` from ``continued`` in a new file.

        ``continued`` is ``None`` for ``process.start``, which describes the
        process itself.
        """
        with self._lock:
            path = self._file_for(self.clock())
            opened = self._open(path)
            if opened and continued is not None:
                described = RuntimeEvent(
                    time=utc_stamp(self.clock()),
                    level="standard",
                    process=self.identity,
                    body=ProcessContinued.model_validate(
                        continued.model_dump(exclude={"name"})
                    ),
                )
                self._write(described.line())
            self._write(line)

    def _file_for(self, moment: datetime) -> Path:
        assert self.destination is not None
        day = moment.astimezone(UTC).date().isoformat()
        return self.destination.directory / f"{self._prefix}-{day}.jsonl"

    def _open(self, path: Path) -> bool:
        """Have ``path`` open for appending; whether a file was opened for it."""
        if self._fd is not None and self._path == path and self._still_there(path):
            return False
        self._close()
        assert self.destination is not None
        self.destination.create()
        self._fd = os.open(
            path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC, 0o644
        )
        self._path = path
        return True

    def _still_there(self, path: Path) -> bool:
        # A file an outside tool moved or deleted is no longer the one at
        # ``path``; the next line starts a new one there.
        assert self._fd is not None
        try:
            named = os.stat(path)
        except FileNotFoundError:
            return False
        held = os.fstat(self._fd)
        return (named.st_dev, named.st_ino) == (held.st_dev, held.st_ino)

    def _write(self, line: bytes) -> None:
        assert self._fd is not None
        written = os.write(self._fd, line)
        if written != len(line):
            raise OSError(errno.ENOSPC, "short write to the Event Log")

    def _close(self) -> None:
        if self._fd is not None:
            fd, self._fd, self._path = self._fd, None, None
            os.close(fd)

    def _start_facts(self) -> ProcessStart:
        facts = self._facts
        if facts is not None:
            return facts
        with self._facts_lock:
            if self._facts is None:
                # A dashboard's facts run ``git status``, whose span would
                # otherwise be recorded to this log while it describes itself.
                with use_event_log(None), use_span(None):
                    self._facts = self._facts_source()
            return self._facts

    def _failed(self, error: str, *, close: bool = True) -> None:
        if close:
            with self._lock, suppress(OSError):
                self._close()
        failure = RuntimeEvent(
            time=utc_stamp(self.clock()),
            level="standard",
            process=self.identity,
            body=EventLogWriteFailed(error_type=error),
        )
        self._keep(failure)
        if self.write_failure is None:
            self.write_failure = error
        if self.on_write_failure is not None:
            self.on_write_failure(error)


def working_directory() -> Path | None:
    """This process's working directory, or ``None`` when it no longer exists."""
    try:
        return Path.cwd()
    except OSError:
        return None


def unrecorded_event_log(
    *, keep_recent: int = 0, recent_window: timedelta | None = None
) -> EventLog:
    """A dashboard's writer with nowhere to write, keeping only recent events in memory."""
    # Imported here: ``distribution`` runs its one ``git status`` through the
    # command runner, which records its spans here.
    from .distribution import process_start

    return EventLog(
        None,
        identity=ProcessIdentity(run_id=new_run_id(), kind=DASHBOARD_KIND),
        level="off",
        facts=lambda: process_start(working_directory()),
        keep_recent=keep_recent,
        recent_window=recent_window,
    )

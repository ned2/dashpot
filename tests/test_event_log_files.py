"""``dashpot events`` reads, and ``events remove`` removes, the files an Event Log keeps."""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from unittest import mock

import pytest
from pydantic import Field

from dashpot import cli, event_logs
from dashpot.cli import events as cli_events
from dashpot.core import runtime_events
from dashpot.core.event_filter import EventFilter, settle_file_filter
from dashpot.core.event_log import (
    DASHBOARD_KIND,
    EVENTS_DIRECTORY,
    EventLog,
    EventLogDestination,
    event_log_file_day,
)
from dashpot.core.event_log_files import (
    LARGE_EVENT_LOG_BYTES,
    SPAN_CARRY_OVER,
    EventSelection,
    UnreadableEventLog,
    describe_runtime_event,
    event_fields,
    event_log_large_diagnostic,
    event_log_size,
    published_event_fields,
    read_event_logs,
    recent_events,
    remove_event_logs,
)
from dashpot.core.harness_names import Harness
from dashpot.core.runtime_events import (
    EVENT_BODIES,
    AgentSessionChanged,
    CommandAttributes,
    CommandOutcome,
    DiagnosticChanged,
    EventBody,
    EventLevel,
    EventLogWriteFailed,
    HookOutcome,
    LevelChanged,
    ObservationAttributes,
    ProcessEnd,
    ProcessIdentity,
    ProcessStart,
    RateLimitPauseChanged,
    RuntimeEvent,
    SpanEnded,
    SubagentsAcknowledged,
    UnattendedPauseChanged,
)
from dashpot.core.state_paths import machine_state_directory, project_state_directory
from dashpot.event_logs import LEVEL_VARIABLE
from factories import (
    git,
    init_repository,
    remove_working_directory,
    write_project_config,
)
from helpers import written_events

RUN_A = "a" * 32
RUN_B = "b" * 32
RUN_C = "c" * 32
RUN_D = "d" * 32
MIDDAY = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)
SESSION = "01a05099-1563-79a3-8504-e30d50949ca6"
OTHER_SESSION = "01c7192b-2990-4f83-ad33-290ac22eb4d1"


class Clock:
    """A wall clock the test sets by hand."""

    def __init__(self, now: datetime = MIDDAY) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def facts() -> ProcessStart:
    return ProcessStart(
        version="0.1.0",
        install_kind="editable",
        revision="unknown",
        pid=42,
        python_version="3.14.0",
    )


def writer(
    directory: Path,
    clock: Clock,
    *,
    run: str = RUN_A,
    kind: str = "command:observe",
    level: EventLevel = "full",
    harness: Harness | None = None,
    session_id: str | None = None,
) -> EventLog:
    return EventLog(
        EventLogDestination(directory),
        identity=ProcessIdentity(
            run_id=run, kind=kind, harness=harness, session_id=session_id
        ),
        level=level,
        facts=facts,
        clock=clock,
    )


def events_directory(checkout: Path) -> Path:
    return project_state_directory(checkout) / EVENTS_DIRECTORY


def fallback_directory() -> Path:
    return machine_state_directory() / EVENTS_DIRECTORY


def repository_with_linked_worktree(tmp_path: Path) -> tuple[Path, Path]:
    main = init_repository(tmp_path / "repo")
    write_project_config(main)
    git(main, "commit", "-q", "--allow-empty", "-m", "seed")
    linked = tmp_path / "repo-linked"
    git(main, "worktree", "add", "-q", "-b", "linked", str(linked))
    write_project_config(linked)
    return main.resolve(), linked.resolve()


def read_json(
    capsys: pytest.CaptureFixture[str], *argv: str, own: Path | None = None
) -> list[dict[str, Any]]:
    """The events ``dashpot events --json`` prints, one JSON object per line."""
    destination = None if own is None else EventLogDestination(own)
    assert cli.main(["events", *argv, "--json"], event_log=destination) == 0
    events: list[dict[str, Any]] = []
    for line in capsys.readouterr().out.splitlines():
        event = json.loads(line)
        assert isinstance(event, dict)
        events.append(event)
    return events


def read_all(
    directories: tuple[Path, ...], selection: EventSelection | None = None
) -> tuple[list[RuntimeEvent], list[UnreadableEventLog]]:
    """Every event the reader streams, and what it reported unreadable."""
    unreadable: list[UnreadableEventLog] = []
    events = list(
        read_event_logs(
            directories, selection or EventSelection(), unreadable=unreadable.append
        )
    )
    return events, unreadable


def matching(kind: str = "all", *, errors_only: bool = False) -> EventSelection:
    """A selection by the Events tab's own filter."""
    chosen = EventFilter(kind=kind, errors_only=errors_only)
    return EventSelection(matching=settle_file_filter(chosen, level="full"))


def names_and_runs(events: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(event["event.name"], event["service.instance.id"]) for event in events]


# --- File names --------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "day"),
    [
        ("events-2026-09-27.jsonl", date(2026, 9, 27)),
        (f"dashboard-{RUN_A}-2026-01-02.jsonl", date(2026, 1, 2)),
        ("events-2026-09-27.jsonl.gz", None),
        ("events-2026-13-01.jsonl", None),
        ("dashboard-short-2026-09-27.jsonl", None),
        ("notes-2026-09-27.jsonl", None),
        ("events-2026-09-27.jsonl.1", None),
    ],
)
def test_only_an_event_log_files_name_carries_its_day(
    name: str, day: date | None
) -> None:
    assert event_log_file_day(name) == day


# --- Reading -----------------------------------------------------------------


def test_events_merge_every_worktree_and_the_fallback_in_time_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, linked = repository_with_linked_worktree(tmp_path)
    clock = Clock()
    in_main = writer(events_directory(main), clock, run=RUN_A)
    in_linked = writer(events_directory(linked), clock, run=RUN_B, kind=DASHBOARD_KIND)
    in_fallback = writer(fallback_directory(), clock, run=RUN_C)
    in_linked.start()
    clock.now += timedelta(seconds=1)
    in_fallback.start()
    clock.now += timedelta(seconds=1)
    in_main.start()
    clock.now += timedelta(days=1)
    in_linked.end(0)
    monkeypatch.chdir(main)

    events = read_json(capsys)

    assert names_and_runs(events) == [
        ("process.start", RUN_B),
        ("process.start", RUN_C),
        ("process.start", RUN_A),
        ("process.continued", RUN_B),
        ("process.end", RUN_B),
    ]


def test_events_outside_every_repository_read_the_fallback_alone(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    writer(fallback_directory(), Clock()).start()
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.chdir(outside)

    events = read_json(capsys)

    assert names_and_runs(events) == [("process.start", RUN_A)]


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root reads through file permissions",
)
def test_events_under_an_unreadable_git_file_read_the_fallback_alone(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    writer(fallback_directory(), Clock()).start()
    main, _linked = repository_with_linked_worktree(tmp_path)
    unreadable = main / "unreadable"
    unreadable.mkdir()
    gitfile = unreadable / ".git"
    gitfile.write_text("gitdir: /somewhere/else\n")
    gitfile.chmod(0)
    monkeypatch.chdir(unreadable)

    try:
        events = read_json(capsys)
    finally:
        gitfile.chmod(0o644)

    assert names_and_runs(events) == [("process.start", RUN_A)]


def test_events_leave_out_the_reading_process_itself(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, _linked = repository_with_linked_worktree(tmp_path)
    writer(events_directory(main), Clock(datetime.now(UTC))).start()
    monkeypatch.chdir(main)
    monkeypatch.setenv(LEVEL_VARIABLE, "standard")

    first = read_json(capsys, own=events_directory(main))
    second = read_json(capsys, own=events_directory(main))

    assert names_and_runs(first) == [("process.start", RUN_A)]
    # The first reading's own start and end are there for the second to read.
    assert [name for name, _run in names_and_runs(second)] == [
        "process.start",
        "process.start",
        "process.end",
    ]


def test_events_filter_by_session_issue_project_and_level(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, linked = repository_with_linked_worktree(tmp_path)
    clock = Clock()
    hook = writer(
        events_directory(main),
        clock,
        run=RUN_A,
        kind="hook:codex:Stop",
        harness="codex",
        session_id=SESSION,
    )
    command = writer(
        events_directory(linked), clock, run=RUN_B, kind="command:work-start"
    )
    command.identify(project_id="project:test", issue_id="I_issue7")
    other = writer(
        events_directory(linked),
        clock,
        run=RUN_C,
        kind="hook:codex:Stop",
        harness="codex",
        session_id=OTHER_SESSION,
    )
    hook.start()
    command.start()
    other.start()
    with command.start_as_current_span(
        "command", attributes=CommandAttributes(program="git")
    ):
        pass
    monkeypatch.chdir(linked)

    by_session = read_json(capsys, "--session", SESSION)
    by_issue = read_json(capsys, "--issue", "I_issue7")
    by_project = read_json(capsys, "--project", "project:test")
    standard = read_json(capsys, "--level", "standard")
    full = read_json(capsys, "--level", "full")
    nothing = read_json(capsys, "--session", SESSION, "--issue", "I_issue7")

    assert names_and_runs(by_session) == [("process.start", RUN_A)]
    assert names_and_runs(by_issue) == [("process.start", RUN_B), ("span", RUN_B)]
    assert names_and_runs(by_project) == names_and_runs(by_issue)
    assert [run for _name, run in names_and_runs(standard)] == [RUN_A, RUN_B, RUN_C]
    assert len(full) == 4
    assert nothing == []


def test_events_filter_by_harness_kind_and_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, linked = repository_with_linked_worktree(tmp_path)
    clock = Clock()
    codex = writer(
        events_directory(main),
        clock,
        run=RUN_A,
        kind="hook:codex:Stop",
        harness="codex",
        session_id=SESSION,
    )
    claude = writer(
        events_directory(linked),
        clock,
        run=RUN_B,
        kind="hook:claude-code:Stop",
        harness="claude-code",
    )
    command = writer(events_directory(main), clock, run=RUN_C, kind="command:observe")
    for log in (codex, claude, command):
        log.start()
    for log in (codex, claude):
        log.record(HookOutcome(result="succeeded"))
        clock.now += timedelta(hours=1)
        log.record(HookOutcome(result="failed", error_type="HookRecordError"))
    clock.now += timedelta(hours=1)
    with (
        pytest.raises(OSError),
        codex.start_as_current_span("command", level="standard"),
    ):
        raise OSError(2, "No such file")
    with command.start_as_current_span("command"):
        pass
    command.record(EventLogWriteFailed(error_type="ENOSPC"))
    monkeypatch.chdir(main)

    def read(*argv: str) -> list[tuple[str, str]]:
        return names_and_runs(read_json(capsys, *argv))

    outcome, span, dropped = "hook.outcome", "span", "event_log.write_failed"
    assert read("--harness", "codex") == [
        ("process.start", RUN_A),
        (outcome, RUN_A),
        (outcome, RUN_A),
        (span, RUN_A),
    ]
    assert read("--kind", outcome) == [
        (outcome, RUN_A),
        (outcome, RUN_A),
        (outcome, RUN_B),
        (outcome, RUN_B),
    ]
    # A span is its own kind by its span name.
    assert read("--kind", "command") == [(span, RUN_A), (span, RUN_C)]
    assert read("--errors-only") == [
        (outcome, RUN_A),
        (outcome, RUN_B),
        (span, RUN_A),
        (dropped, RUN_C),
    ]
    # They combine with each other and with the other filters.
    failed_hooks = ("--kind", outcome, "--errors-only")
    assert read(*failed_hooks, "--harness", "claude-code") == [(outcome, RUN_B)]
    assert read(*failed_hooks, "--session", SESSION) == [(outcome, RUN_A)]
    assert read(*failed_hooks, "--since", "2026-09-27T14:00:00Z") == [(outcome, RUN_B)]
    assert read("--kind", "command", "--level", "standard") == [(span, RUN_A)]
    assert read(*failed_hooks, "--harness", "opencode") == []
    # Text keeps the same events as --json.
    assert cli.main(["events", *failed_hooks, "--harness", "codex"]) == 0
    [line] = capsys.readouterr().out.splitlines()
    assert " hook:codex:Stop hook.outcome " in line
    assert line.endswith("dashpot.outcome.result=failed error.type=HookRecordError")


@pytest.mark.parametrize(
    ("argv", "known"),
    [
        (("--kind", "hook.outcomes"), ("command", "github.request", "hook.outcome")),
        # No event is of this kind: each span is named by its work.
        (("--kind", "span"), ("command", "github.request", "hook.outcome")),
        (("--harness", "emacs"), ("codex", "claude-code", "opencode")),
    ],
)
def test_an_unknown_kind_or_harness_is_refused_naming_the_known_ones(
    capsys: pytest.CaptureFixture[str], argv: tuple[str, str], known: tuple[str, ...]
) -> None:
    assert cli.main(["events", *argv]) == 2

    refusal = capsys.readouterr().err
    assert f'Invalid value "{argv[1]}" for {argv[0]}. Choose from: ' in refusal
    assert all(f'"{name}"' in refusal for name in known)


def test_events_of_the_repository_only_leave_the_fallback_out(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, linked = repository_with_linked_worktree(tmp_path)
    clock = Clock()
    writer(events_directory(main), clock, run=RUN_A).start()
    writer(events_directory(linked), clock, run=RUN_B).start()
    writer(fallback_directory(), clock, run=RUN_C).start()
    monkeypatch.chdir(main)

    own = read_json(capsys, "--repository-only")

    assert [run for _name, run in names_and_runs(own)] == [RUN_A, RUN_B]
    # Outside every Repository the fallback is all there is to read.
    monkeypatch.chdir(tmp_path)
    assert len(read_json(capsys)) == 1
    assert read_json(capsys, "--repository-only") == []


def test_events_since_a_day_or_an_instant(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, _linked = repository_with_linked_worktree(tmp_path)
    clock = Clock(MIDDAY - timedelta(hours=1))
    log = writer(events_directory(main), clock)
    log.start()
    clock.now = MIDDAY
    log.record(LevelChanged(previous="standard", current="full"))
    clock.now = MIDDAY + timedelta(hours=1)
    log.end(0)
    monkeypatch.chdir(main)

    def since(value: str) -> list[str]:
        return [event["event.name"] for event in read_json(capsys, "--since", value)]

    assert since("2026-09-27") == ["process.start", "level.changed", "process.end"]
    assert since("2026-09-27T12:00:00Z") == ["level.changed", "process.end"]
    assert since("2026-09-27T22:00:00+10:00") == ["level.changed", "process.end"]
    assert since("2026-09-28") == []


def test_an_unreadable_since_is_refused_as_usage(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["events", "--since", "last tuesday"]) == 2

    assert "is not a day" in " ".join(capsys.readouterr().err.split())


@pytest.mark.parametrize(
    "value",
    ["999999d", "17760000h", "9999999999d", "1" * 4301 + "m"],
    ids=["days", "hours", "beyond a C int", "beyond Python's digits"],
)
def test_an_age_older_than_any_date_is_refused_as_usage(
    capsys: pytest.CaptureFixture[str], value: str
) -> None:
    assert cli.main(["events", "--since", value]) == 2

    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.startswith("dashpot: ") and output.err.count("\n") == 1
    assert f"{value!r} reaches back before the earliest possible date" in output.err


@pytest.mark.parametrize(
    "value", ["0001-01-01T00:00:00+10:00", "9999-12-31T23:00:00-10:00"]
)
def test_an_instant_outside_the_utc_dates_is_refused_as_usage(
    capsys: pytest.CaptureFixture[str], value: str
) -> None:
    assert cli.main(["events", "--since", value]) == 2

    output = capsys.readouterr()
    assert output.err.startswith("dashpot: ") and output.err.count("\n") == 1
    assert f"{value!r} is outside the possible dates in UTC" in output.err


def test_the_oldest_ages_and_instants_still_read_every_event() -> None:
    assert cli_events.parse_since("99999d", MIDDAY) == MIDDAY - timedelta(days=99999)
    assert cli_events.parse_since("0001-01-01") == datetime(1, 1, 1, tzinfo=UTC)
    assert cli_events.parse_since("0001-01-01T00:00:00Z").year == 1


def test_a_since_instant_without_an_offset_is_utc() -> None:
    assert cli_events.parse_since("2026-09-27T14:00:00") == datetime(
        2026, 9, 27, 14, tzinfo=UTC
    )
    assert cli_events.parse_since("2026-09-27") == datetime(2026, 9, 27, tzinfo=UTC)
    assert cli_events.parse_since("90m", MIDDAY) == MIDDAY - timedelta(minutes=90)
    assert cli_events.parse_since("7d", MIDDAY) == MIDDAY - timedelta(days=7)


def test_events_report_unreadable_lines_and_read_the_rest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, _linked = repository_with_linked_worktree(tmp_path)
    log = writer(events_directory(main), Clock())
    log.start()
    log.end(0)
    assert log.path is not None
    lines = log.path.read_bytes().splitlines()
    newer = json.loads(lines[1])
    newer["dashpot.added_later"] = "kept out"
    log.path.write_bytes(
        b"\n".join(
            [
                lines[0],
                b"not json",
                json.dumps({**newer, "schema": 2}).encode(),
                json.dumps(newer).encode(),
            ]
        )
        + b"\n"
    )
    # A compressed file is not one the Event Log names, so it is not read.
    (events_directory(main) / "events-2026-09-01.jsonl.gz").write_bytes(b"\x1f\x8b")
    monkeypatch.chdir(main)

    assert cli.main(["events", "--json"]) == 0
    json_text = capsys.readouterr()
    assert cli.main(["events"]) == 0
    text = capsys.readouterr()

    events = [json.loads(line) for line in json_text.out.splitlines()]
    assert [event["event.name"] for event in events] == [
        "process.start",
        "process.end",
    ]
    assert "dashpot.added_later" not in events[1]
    # With --json too, what could not be read goes to stderr, never stdout.
    assert json_text.err == f"dashpot: skipped 2 unreadable lines in {log.path}\n"
    assert text.out.splitlines()[0].startswith(
        "2026-09-27T12:00:00.000000Z standard command:observe process.start"
    )
    assert "process.exit.code=0" in text.out.splitlines()[1]
    assert text.err == f"dashpot: skipped 2 unreadable lines in {log.path}\n"


def test_events_json_prints_each_event_on_one_line_with_every_field(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, _linked = repository_with_linked_worktree(tmp_path)
    log = writer(events_directory(main), Clock())
    log.start()
    with log.start_as_current_span(
        "command", attributes=CommandAttributes(program="git")
    ):
        pass
    monkeypatch.chdir(main)

    assert cli.main(["events", "--json"]) == 0
    out = capsys.readouterr().out

    read, _unreadable = read_all((events_directory(main),))
    assert out.endswith("\n")
    lines = out.splitlines()
    assert len(lines) == len(read) == 2
    # Each line is the event's published projection: its Event Log field
    # names, every field present, an unknown one as null (ADR 0064, 0099).
    assert [json.loads(line) for line in lines] == [
        published_event_fields(event) for event in read
    ]
    start, span = (json.loads(line) for line in lines)
    assert start["dashpot.agent_session.id"] is None
    assert span["parent_span_id"] is None
    assert span["attributes"]["process.exit.code"] is None
    # The same names as the on-disk projection, with the unknown ones added.
    assert set(event_fields(read[0])) < set(start)


def test_events_json_with_none_matching_prints_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    assert cli.main(["events", "--session", SESSION, "--json"]) == 0

    assert capsys.readouterr() == ("", "")


class _ClosedPipe:
    """A stdout whose reader has gone, as ``head`` leaves one.

    With ``buffered``, writes land in the buffer and the closed pipe is met
    only when it is flushed, as a short output meets it.
    """

    def __init__(self, fd: int, *, buffered: bool) -> None:
        self.fd = fd
        self.buffered = buffered

    def write(self, text: str) -> int:
        if self.buffered:
            return len(text)
        raise BrokenPipeError(32, "Broken pipe")

    def flush(self) -> None:
        if self.buffered:
            raise BrokenPipeError(32, "Broken pipe")

    def fileno(self) -> int:
        return self.fd


@pytest.mark.parametrize("buffered", [False, True], ids=["writing", "flushing"])
@pytest.mark.parametrize("json_output", [True, False], ids=["json", "text"])
def test_events_stop_quietly_when_the_reader_closes_the_pipe(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    json_output: bool,
    buffered: bool,
) -> None:
    main, _linked = repository_with_linked_worktree(tmp_path)
    writer(events_directory(main), Clock()).start()
    monkeypatch.chdir(main)
    target = tmp_path / "stdout"
    fd = os.open(target, os.O_WRONLY | os.O_CREAT)
    try:
        monkeypatch.setattr("sys.stdout", _ClosedPipe(fd, buffered=buffered))
        argv = ["events", "--json"] if json_output else ["events"]
        assert cli.main(argv) == 0
        # stdout now goes nowhere, so the interpreter's last flush cannot fail.
        os.write(fd, b"after")
    finally:
        os.close(fd)

    assert target.read_bytes() == b""
    assert capsys.readouterr().err == ""


def test_events_say_so_when_none_match(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    assert cli.main(["events", "--session", SESSION]) == 0

    assert capsys.readouterr().out == "no matching Runtime Events\n"


def test_a_directory_that_cannot_be_listed_is_reported_not_fatal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    readable = tmp_path / "readable"
    writer(readable, Clock()).start()

    with mock.patch(
        "dashpot.core.event_log_files.os.scandir",
        side_effect=[PermissionError(13, "Permission denied"), os.scandir(readable)],
    ):
        events, unreadable = read_all((tmp_path / "locked", readable))

    assert [event.body.name for event in events] == ["process.start"]
    assert [(item.path, item.error) for item in unreadable] == [
        (str(tmp_path / "locked"), "Permission denied")
    ]


def test_a_file_removed_while_reading_is_skipped(tmp_path: Path) -> None:
    log = writer(tmp_path, Clock())
    log.start()
    assert log.path is not None
    path = log.path
    original = Path.open

    def vanish(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == path:
            raise FileNotFoundError(2, "gone")
        return original(self, *args, **kwargs)

    with mock.patch.object(Path, "open", vanish):
        assert read_all((tmp_path,)) == ([], [])


def test_a_file_that_cannot_be_read_is_reported_and_the_rest_printed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, linked = repository_with_linked_worktree(tmp_path)
    locked = writer(events_directory(main), Clock())
    locked.start()
    writer(events_directory(linked), Clock(), run=RUN_B).start()
    assert locked.path is not None
    path = locked.path
    original = Path.open

    def refuse(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == path:
            raise PermissionError(13, "Permission denied")
        return original(self, *args, **kwargs)

    monkeypatch.chdir(main)
    with mock.patch.object(Path, "open", refuse):
        assert cli.main(["events"]) == 0

    text = capsys.readouterr()
    assert len(text.out.splitlines()) == 1
    assert " process.start " in text.out
    assert text.err == f"dashpot: cannot read {path}: Permission denied\n"


# --- Selecting before validating -------------------------------------------


def varied_events(directory: Path) -> None:
    """Write every event there is into ``directory``, failed ones among them."""
    clock = Clock(MIDDAY - timedelta(hours=2))
    hook = writer(
        directory,
        clock,
        run=RUN_A,
        kind="hook:codex:Stop",
        harness="codex",
        session_id=SESSION,
    )
    command = writer(directory, clock, run=RUN_B, kind="command:work-start")
    command.identify(project_id="project:test", issue_id="I_issue7")
    dashboard = writer(directory, clock, run=RUN_C, kind=DASHBOARD_KIND)
    hook.start()
    hook.record(HookOutcome(result="succeeded"))
    hook.record(HookOutcome(result="failed", error_type="HookRecordError"))
    clock.now += timedelta(hours=1)
    command.start()
    command.record(EventLogWriteFailed(error_type="ENOSPC"))
    with command.start_as_current_span(
        "command", attributes=CommandAttributes(program="git")
    ):
        pass
    with (
        pytest.raises(OSError),
        command.start_as_current_span("command", level="standard"),
    ):
        raise OSError(2, "No such file")
    dashboard.start()
    for project in ("alpha", "beta"):
        dashboard.start_span(
            "observation",
            attributes=ObservationAttributes(kind="branches", project_id=project),
        ).end()
    clock.now += timedelta(hours=1)
    for body in (
        AgentSessionChanged(change="appeared"),
        DiagnosticChanged(change="appeared", code="git-failed", severity="error"),
        RateLimitPauseChanged(
            change="started", limit="primary", until="2026-09-27T13:00:00Z"
        ),
        UnattendedPauseChanged(change="started", signal="idle"),
        SubagentsAcknowledged(agents=("a1",), outcome="unknown"),
        LevelChanged(previous="full", current="standard"),
    ):
        dashboard.record(body)
    command.record(
        CommandOutcome(
            command="work start",
            result="failed",
            error_type="GitError",
            duration_seconds=0.5,
        )
    )
    command.end(0)
    hook.end(1)
    # A process whose start is in no file here opens with ``process.continued``.
    writer(directory, clock, run=RUN_D).end(0)


@pytest.mark.parametrize(
    "selection",
    [
        EventSelection(session=SESSION),
        EventSelection(harness="codex"),
        EventSelection(issue="I_issue7"),
        EventSelection(project="project:test"),
        EventSelection(project="alpha"),
        EventSelection(level="standard"),
        EventSelection(exclude_run=RUN_B),
        EventSelection(since=MIDDAY - timedelta(hours=1)),
        EventSelection(since=MIDDAY),
        EventSelection(outcomes_only=True),
        EventSelection(session=SESSION, outcomes_only=True, level="standard"),
        EventSelection(project="alpha", since=MIDDAY - timedelta(hours=1)),
        matching("hook.outcome"),
        matching("command"),
        matching(errors_only=True),
        matching("command", errors_only=True),
    ],
    ids=repr,
)
def test_selecting_a_line_before_validating_it_keeps_what_the_event_selects(
    tmp_path: Path, selection: EventSelection
) -> None:
    varied_events(tmp_path)
    every, unreadable = read_all((tmp_path,))

    selected, _unreadable = read_all((tmp_path,), selection)

    assert unreadable == []
    # An event added later is told apart here too, by its raw fields as well.
    assert {event.body.name for event in every} == EVENT_BODIES.keys()
    assert selected == [event for event in every if selection.admits(event)]
    assert 0 < len(selected) < len(every)


def test_a_selection_answers_from_a_lines_raw_fields() -> None:
    def line(**fields: object) -> dict[str, object]:
        return {"event.name": "hook.outcome", "dashpot.level": "standard", **fields}

    span = {"event.name": "span", "dashpot.level": "full"}
    end = {"event.name": "process.end", "dashpot.level": "standard"}

    assert not EventSelection(level="standard").may_admit({**span})
    assert not EventSelection(exclude_run=RUN_A).may_admit(
        line(**{"service.instance.id": RUN_A})
    )
    assert not EventSelection(since=MIDDAY).may_admit(
        line(time="2026-09-27T11:59:59.000000Z")
    )
    assert EventSelection(since=MIDDAY).may_admit(line(time="2026-09-27T12:00:00Z"))
    outcomes = EventSelection(outcomes_only=True)
    assert not outcomes.may_admit({**end, "process.exit.code": 0})
    assert outcomes.may_admit({**end, "process.exit.code": 1})
    assert not outcomes.may_admit({**span, "otel.status_code": "OK"})
    assert outcomes.may_admit({**span, "otel.status_code": "ERROR"})
    assert not outcomes.may_admit({"event.name": "process.start"})
    assert not outcomes.may_admit(line(**{"dashpot.level": "full"}))
    commands = matching("command")
    assert commands.may_admit({**span, "dashpot.span.name": "command"})
    assert not commands.may_admit({**span, "dashpot.span.name": "refresh"})
    assert not commands.may_admit(line())
    assert matching("hook.outcome").may_admit(line())
    failures = matching(errors_only=True)
    assert failures.may_admit({**span, "otel.status_code": "ERROR"})
    assert not failures.may_admit({**span, "otel.status_code": "OK"})
    assert failures.may_admit(line(**{"dashpot.outcome.result": "failed"}))
    assert not failures.may_admit(line(**{"dashpot.outcome.result": "succeeded"}))
    assert failures.may_admit({"event.name": "event_log.write_failed"})
    command = {"event.name": "command.outcome"}
    assert failures.may_admit({**command, "dashpot.outcome.result": "failed"})
    # A management command that refused is not counted as a failure.
    assert not failures.may_admit({**command, "dashpot.outcome.result": "refused"})
    # An identity matches at the top or among a span's attributes.
    alpha = EventSelection(project="alpha")
    assert alpha.may_admit({**span, "attributes": {"dashpot.project.id": "alpha"}})
    assert alpha.may_admit({**span, "dashpot.project.id": "alpha"})
    assert not alpha.may_admit({**span, "attributes": {"dashpot.project.id": "beta"}})


def test_a_line_left_out_by_its_raw_fields_is_not_validated_or_reported(
    tmp_path: Path,
) -> None:
    log = writer(tmp_path, Clock(), session_id=SESSION, harness="codex")
    log.start()
    log.end(0)
    assert log.path is not None
    start, end = log.path.read_bytes().splitlines()
    other = json.loads(end)
    other["dashpot.agent_session.id"] = OTHER_SESSION
    # Of another session and not an event this Dashpot could validate.
    invalid = {**other, "process.exit.code": "zero"}
    log.path.write_bytes(
        b"\n".join(
            [
                start,
                json.dumps(invalid).encode(),
                b"not json",
                json.dumps({**other, "schema": 2}).encode(),
                json.dumps({**other, "event.name": "later.event"}).encode(),
                end,
            ]
        )
        + b"\n"
    )

    selected, unreadable = read_all((tmp_path,), EventSelection(session=SESSION))
    _every, unreadable_unselected = read_all((tmp_path,))

    assert [event.body.name for event in selected] == ["process.start", "process.end"]
    # A line that is not a JSON object naming a known event is reported
    # whatever the selection; the invalid event of another session is not.
    assert unreadable == [UnreadableEventLog(path=str(log.path), lines=(3, 4, 5))]
    assert unreadable_unselected == [
        UnreadableEventLog(path=str(log.path), lines=(2, 3, 4, 5))
    ]


# --- Streaming ---------------------------------------------------------------


def test_events_stream_before_a_later_days_file_is_read(tmp_path: Path) -> None:
    clock = Clock()
    log = writer(tmp_path, clock)
    log.start()
    clock.now = MIDDAY + SPAN_CARRY_OVER + timedelta(days=1)
    log.end(0)
    later = log.path
    opened: list[Path] = []
    original = Path.open

    def note(self: Path, *args: Any, **kwargs: Any) -> Any:
        opened.append(self)
        return original(self, *args, **kwargs)

    with mock.patch.object(Path, "open", note):
        unreadable: list[UnreadableEventLog] = []
        stream = read_event_logs(
            (tmp_path,), EventSelection(), unreadable=unreadable.append
        )
        first = next(stream)
        assert later not in opened
        rest = list(stream)

    assert first.body.name == "process.start"
    assert [event.body.name for event in rest] == ["process.continued", "process.end"]
    assert opened[-1] == later
    assert unreadable == []


def test_a_span_filed_days_after_it_started_comes_out_in_order(tmp_path: Path) -> None:
    clock = Clock(MIDDAY)
    log = writer(tmp_path, clock)
    log.start()
    clock.now = MIDDAY + timedelta(hours=1)
    span = log.start_span("command")
    clock.now = MIDDAY + timedelta(days=1)
    log.record(LevelChanged(previous="full", current="standard"))
    # Ended just inside the carry-over past its start's day.
    clock.now = (
        datetime.combine(MIDDAY.date(), datetime.min.time(), UTC)
        + SPAN_CARRY_OVER
        + timedelta(hours=1)
    )
    span.end()

    events, _unreadable = read_all((tmp_path,))

    assert [event.body.name for event in events] == [
        "process.start",
        "span",
        "process.continued",
        "level.changed",
        "process.continued",
    ]


def test_a_span_stamped_longer_than_the_carry_over_comes_out_late(
    tmp_path: Path,
) -> None:
    clock = Clock(MIDDAY)
    log = writer(tmp_path, clock)
    span = log.start_span("command")
    clock.now = MIDDAY + timedelta(hours=1)
    log.start()
    clock.now = MIDDAY + SPAN_CARRY_OVER + timedelta(days=1)
    span.end()

    events, _unreadable = read_all((tmp_path,))

    # Its day's events were yielded before its file was read.
    assert [event.body.name for event in events] == [
        "process.start",
        "span",
        "process.continued",
    ]
    assert isinstance(events[1].body, SpanEnded)
    assert events[1].time < events[0].time


def test_events_of_one_instant_keep_their_files_and_lines_order(
    tmp_path: Path,
) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    clock = Clock()
    in_second = writer(second, clock, run=RUN_B)
    in_first = writer(first, clock, run=RUN_A)
    in_second.start()
    in_first.start()
    in_first.record(ProcessEnd(exit_code=0, duration_seconds=0))

    events, _unreadable = read_all((first, second))

    assert [(event.process.run_id, event.body.name) for event in events] == [
        (RUN_A, "process.start"),
        (RUN_A, "process.end"),
        (RUN_B, "process.start"),
    ]


def test_a_described_event_flattens_its_attributes_onto_one_line(
    tmp_path: Path,
) -> None:
    log = EventLog(
        EventLogDestination(tmp_path),
        identity=ProcessIdentity(run_id=RUN_A, kind=DASHBOARD_KIND),
        level="full",
        facts=lambda: facts().model_copy(update={"source_dirty": True}),
        clock=Clock(),
    )
    log.start()
    with log.start_as_current_span(
        "command", attributes=CommandAttributes(program="git", exit_code=1)
    ):
        pass

    (start, span), _unreadable = read_all((tmp_path,))

    assert "dashpot.source.dirty=true" in describe_runtime_event(start).split()
    words = describe_runtime_event(span).split()
    assert words[1:4] == ["full", "dashboard", "span"]
    assert {"process.executable.name=git", "process.exit.code=1"} <= set(words)
    assert any(word.startswith("dashpot.duration_seconds=") for word in words)


# --- work show's recent events ---------------------------------------------


class LaterOutcome(EventBody):
    """An outcome a later Dashpot records, standing in for #314's events."""

    name: Literal["hook.outcome"] = Field(default="hook.outcome", alias="event.name")


def test_recent_events_keep_the_sessions_outcomes_newest_last(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(runtime_events.EVENT_BODIES, "hook.outcome", LaterOutcome)
    now = datetime.now(UTC)
    clock = Clock(now - timedelta(days=8))
    hook = writer(
        tmp_path,
        clock,
        run=RUN_A,
        kind="hook:codex:Stop",
        harness="codex",
        session_id=SESSION,
    )
    other = writer(
        tmp_path,
        clock,
        run=RUN_B,
        kind="hook:codex:Stop",
        harness="codex",
        session_id=OTHER_SESSION,
    )
    hook.end(1)  # Too old to list.
    clock.now = now - timedelta(hours=1)
    hook.start()
    hook.record(LaterOutcome())
    hook.record(LevelChanged(previous="standard", current="full"))
    with (
        pytest.raises(OSError),
        hook.start_as_current_span(
            "command", attributes=CommandAttributes(program="ps")
        ),
    ):
        raise OSError(2, "No such file")
    with hook.start_as_current_span("command"):
        pass
    other.end(1)
    hook.end(0)
    clock.now = now - timedelta(minutes=1)
    hook.end(1)

    found = recent_events(
        (tmp_path,),
        EventSelection(
            session=SESSION,
            harness="codex",
            since=now - timedelta(days=7),
            outcomes_only=True,
        ),
        limit=20,
    )

    assert [
        (event.body.name, getattr(event.body, "status", None)) for event in found
    ] == [
        ("hook.outcome", None),
        ("span", "ERROR"),
        ("process.end", None),
    ]
    assert found[-1].time == (now - timedelta(minutes=1)).isoformat(
        timespec="microseconds"
    ).replace("+00:00", "Z")


def test_recent_events_read_back_only_as_far_as_they_need(tmp_path: Path) -> None:
    today = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
    clock = Clock(today)
    log = writer(tmp_path, clock)
    for second in range(3):
        clock.now = today + timedelta(seconds=second)
        log.end(second)
    # A line no writer could put there: yesterday's file holding an event
    # later than every one of today's, which shows whether it was read.
    yesterday = writer(tmp_path / "yesterday", Clock(today - timedelta(days=1)))
    yesterday.end(9)
    assert yesterday.path is not None
    late = written_events(yesterday.path)[-1]
    late["time"] = (today + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    (tmp_path / yesterday.path.name).write_text(json.dumps(late) + "\n")
    selection = EventSelection(since=today - timedelta(days=7))

    enough = recent_events((tmp_path,), selection, limit=2)
    # Today's file holds four: the writer's process.continued and three ends.
    more = recent_events((tmp_path,), selection, limit=5)

    assert [getattr(event.body, "exit_code", None) for event in enough] == [1, 2]
    assert [getattr(event.body, "exit_code", None) for event in more][-1] == 9
    assert recent_events((tmp_path,), selection, limit=0) == []


# --- Removing ----------------------------------------------------------------


def seed_days(directory: Path, *days: date) -> list[Path]:
    paths = []
    for day in days:
        log = writer(directory, Clock(datetime.combine(day, datetime.min.time(), UTC)))
        log.start()
        assert log.path is not None
        paths.append(log.path)
    return paths


def test_events_remove_deletes_this_checkouts_files_before_a_day(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, linked = repository_with_linked_worktree(tmp_path)
    today = datetime.now(UTC).date()
    old, older, recent = seed_days(
        events_directory(main),
        today - timedelta(days=40),
        today - timedelta(days=31),
        today - timedelta(days=2),
    )
    (sibling,) = seed_days(events_directory(linked), today - timedelta(days=40))
    stranger = events_directory(main) / "events-2020-01-01.jsonl.gz"
    stranger.write_bytes(b"compressed")
    monkeypatch.chdir(main)
    before = (today - timedelta(days=30)).isoformat()

    assert cli.main(["events", "remove", "--before", before]) == 0

    out = capsys.readouterr().out.splitlines()
    assert [line.split(" (")[0] for line in out] == [
        f"removed {old}",
        f"removed {older}",
    ]
    assert not old.exists()
    assert not older.exists()
    assert recent.exists()
    assert sibling.exists()
    assert stranger.exists()


def test_events_remove_dry_run_lists_without_removing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, _linked = repository_with_linked_worktree(tmp_path)
    today = datetime.now(UTC).date()
    (old,) = seed_days(events_directory(main), today - timedelta(days=3))
    monkeypatch.chdir(main)

    assert (
        cli.main(["events", "remove", "--before", today.isoformat(), "--dry-run"]) == 0
    )
    text = capsys.readouterr().out
    assert (
        cli.main(
            ["events", "remove", "--before", today.isoformat(), "--dry-run", "--json"]
        )
        == 0
    )
    document = json.loads(capsys.readouterr().out)

    assert text == f"would remove {old} ({old.stat().st_size} bytes)\n"
    assert document == {
        "directory": str(events_directory(main)),
        "before": today.isoformat(),
        "today": today.isoformat(),
        "dryRun": True,
        "files": [
            {
                "path": str(old),
                "day": (today - timedelta(days=3)).isoformat(),
                "sizeBytes": old.stat().st_size,
                "outcome": "planned",
                "error": None,
            }
        ],
        "succeeded": True,
    }
    assert old.exists()


def test_events_remove_never_touches_today_or_later(tmp_path: Path) -> None:
    today = date(2026, 9, 27)
    yesterday, current, tomorrow = seed_days(
        tmp_path, today - timedelta(days=1), today, today + timedelta(days=1)
    )

    removal = remove_event_logs(
        EventLogDestination(tmp_path), date(2030, 1, 1), today=today
    )

    assert [(file.path, file.outcome) for file in removal.files] == [
        (str(yesterday), "removed")
    ]
    assert current.exists()
    assert tomorrow.exists()


def test_events_remove_outside_a_configured_checkout_acts_on_the_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    today = datetime.now(UTC).date()
    (old,) = seed_days(fallback_directory(), today - timedelta(days=10))
    unconfigured = init_repository(tmp_path / "plain")
    monkeypatch.chdir(unconfigured)

    assert cli.main(["events", "remove", "--before", today.isoformat(), "--json"]) == 0

    document = json.loads(capsys.readouterr().out)
    assert document["directory"] == str(fallback_directory())
    assert [file["outcome"] for file in document["files"]] == ["removed"]
    assert not old.exists()


def test_events_remove_with_nothing_to_remove_says_so(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, _linked = repository_with_linked_worktree(tmp_path)
    monkeypatch.chdir(main)

    assert cli.main(["events", "remove", "--before", "2020-01-01"]) == 0

    assert capsys.readouterr().out == (
        f"no Event Log files dated before 2020-01-01 in {events_directory(main)}\n"
    )


def test_events_remove_reports_a_file_it_could_not_remove_and_goes_on(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, _linked = repository_with_linked_worktree(tmp_path)
    today = datetime.now(UTC).date()
    stuck, gone, removed = seed_days(
        events_directory(main),
        today - timedelta(days=3),
        today - timedelta(days=2),
        today - timedelta(days=1),
    )
    original = Path.unlink

    def unlink(self: Path, missing_ok: bool = False) -> None:
        if self == stuck:
            raise PermissionError(13, "Permission denied")
        if self == gone:
            original(self)
        original(self, missing_ok)

    monkeypatch.chdir(main)
    with mock.patch.object(Path, "unlink", unlink):
        code = cli.main(["events", "remove", "--before", today.isoformat()])

    captured = capsys.readouterr()
    assert code == 2
    assert [line.split(" (")[0] for line in captured.out.splitlines()] == [
        f"could not remove {stuck}",
        f"already gone {gone}",
        f"removed {removed}",
    ]
    assert captured.out.startswith(f"could not remove {stuck} (")
    assert captured.out.splitlines()[0].endswith("): Permission denied")
    assert captured.err == ""
    assert stuck.exists()
    assert not removed.exists()


def test_events_remove_refuses_a_directory_it_cannot_list(tmp_path: Path) -> None:
    with (
        mock.patch(
            "dashpot.core.event_log_files.os.scandir",
            side_effect=PermissionError(13, "Permission denied"),
        ),
        pytest.raises(Exception, match="cannot list the Event Log"),
    ):
        remove_event_logs(EventLogDestination(tmp_path), date(2026, 9, 1))


def test_events_remove_refuses_without_anywhere_to_remove_from(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)

    with mock.patch.object(
        event_logs,
        "machine_state_directory",
        side_effect=RuntimeError("Could not determine home directory."),
    ):
        code = cli.main(["events", "remove", "--before", "2026-09-01"])

    assert code == 2
    assert capsys.readouterr().err.startswith(
        "dashpot: no Event Log for this directory"
    )


def test_events_remove_in_a_removed_directory_leaves_the_fallback_alone(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # A shell left in a removed Worktree is not outside every checkout: the
    # fallback is not the log it meant, so nothing is removed.
    today = datetime.now(UTC).date()
    (old,) = seed_days(fallback_directory(), today - timedelta(days=10))
    remove_working_directory(tmp_path, monkeypatch)

    assert cli.main(["events", "remove", "--before", today.isoformat()]) == 2

    assert capsys.readouterr().err.startswith(
        "dashpot: the working directory no longer exists"
    )
    assert old.exists()


def test_events_remove_refuses_when_its_checkout_cannot_be_told(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    today = datetime.now(UTC).date()
    (old,) = seed_days(fallback_directory(), today - timedelta(days=10))
    monkeypatch.chdir(tmp_path)

    with mock.patch.object(
        event_logs, "configured_checkout", side_effect=PermissionError("denied")
    ):
        code = cli.main(["events", "remove", "--before", today.isoformat()])

    assert code == 2
    assert capsys.readouterr().err == (
        f"dashpot: cannot tell which checkout's Event Log {tmp_path.resolve()} "
        "belongs to: denied\n"
    )
    assert old.exists()


def test_events_remove_requires_a_day(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["events", "remove"]) == 2
    assert cli.main(["events", "remove", "--before", "soon"]) == 2

    err = " ".join(capsys.readouterr().err.split())
    assert "--before" in err
    assert "is not a day such as 2026-09-27" in err


# --- Size --------------------------------------------------------------------


def test_the_size_counts_only_event_log_files(tmp_path: Path) -> None:
    (tmp_path / "events-2026-09-01.jsonl").write_bytes(b"x" * 10)
    (tmp_path / f"dashboard-{RUN_A}-2026-09-01.jsonl").write_bytes(b"x" * 5)
    (tmp_path / "events-2026-08-01.jsonl.gz").write_bytes(b"x" * 1000)

    assert event_log_size(tmp_path) == 15
    assert event_log_size(tmp_path / "missing") == 0


def test_event_log_large_warns_past_its_size_and_acts_on_nothing(
    tmp_path: Path,
) -> None:
    checkout = EventLogDestination(tmp_path / "events", checkout=tmp_path)
    fallback = EventLogDestination(tmp_path / "fallback")

    assert event_log_large_diagnostic(checkout, LARGE_EVENT_LOG_BYTES) is None
    large = event_log_large_diagnostic(checkout, 250_000_000)
    elsewhere = event_log_large_diagnostic(fallback, LARGE_EVENT_LOG_BYTES + 1)

    assert large is not None
    assert large.code == "event-log-large"
    assert large.severity == "warning"
    assert large.message == (
        f"The Event Log in {tmp_path / 'events'} holds 250 MB, past 200 MB; "
        f"remove old files with 'dashpot events remove --before DATE' run in "
        f"{tmp_path}"
    )
    assert elsewhere is not None
    assert elsewhere.message.endswith("run outside every configured checkout")


def test_recent_events_skip_a_directory_that_cannot_be_listed(tmp_path: Path) -> None:
    readable = tmp_path / "readable"
    now = datetime.now(UTC)
    writer(readable, Clock(now)).end(1)

    with mock.patch(
        "dashpot.core.event_log_files.os.scandir",
        side_effect=[PermissionError(13, "Permission denied"), os.scandir(readable)],
    ):
        found = recent_events(
            (tmp_path / "locked", readable),
            EventSelection(since=now - timedelta(days=1)),
            limit=5,
        )

    assert [event.body.name for event in found] == ["process.continued", "process.end"]

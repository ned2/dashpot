"""An event filter keeps the same events whatever sequence they are read from."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import get_args

import pytest

from dashpot.core.event_filter import (
    FAILED_REFRESHES,
    LAST_REFRESH_REQUESTS,
    WINDOW_REQUESTS,
    EventFilter,
    SettledFilter,
    is_failure,
    program_commands,
    settle_filter,
)
from dashpot.core.event_log import EventLog
from dashpot.core.runtime_events import (
    EVENT_BODIES,
    OutcomeResult,
    RuntimeEvent,
    read_runtime_event,
)
from dashpot.core.runtime_stats import command_program
from test_event_log_files import varied_events
from test_runtime_stats import (
    MIDDAY,
    Clock,
    end_after,
    refresh,
    request,
    run_command,
    stats_log,
)


def kept(chosen: EventFilter, log: EventLog, *, minutes: int = 0) -> list[RuntimeEvent]:
    """What ``chosen`` keeps of the log's events, a window starting ``minutes`` in."""
    events = log.recent_events()
    since = MIDDAY + timedelta(minutes=minutes)
    settled = settle_filter(chosen, events, level=log.level, since=since)
    return list(settled.matching(events))


def test_the_window_keeps_events_stamped_from_its_start() -> None:
    clock = Clock()
    log = stats_log(None, clock)
    # Started before the window and ended within it, so it is stamped before.
    run_command(log, clock, "git", 120)
    run_command(log, clock, "git", 1)
    clock.advance(60)
    run_command(log, clock, "gh", 1)

    assert len(kept(program_commands("git"), log)) == 2
    assert len(kept(program_commands("git"), log, minutes=2)) == 1
    assert kept(program_commands("git"), log, minutes=3) == []
    assert len(kept(program_commands("gh"), log, minutes=3)) == 1


def test_a_program_filter_keeps_only_that_programs_commands() -> None:
    clock = Clock()
    log = stats_log(None, clock)
    run_command(log, clock, "git", 1)
    run_command(log, clock, "gh", 1)
    started = refresh(log, "manual")
    request(log, clock, started, None)
    started.end()

    events = kept(EventFilter(program="gh"), log)

    assert [command_program(event) for event in events] == ["gh"]


def test_the_last_refresh_is_the_latest_ended_one_that_sent_a_request() -> None:
    clock = Clock()
    log = stats_log(None, clock)
    assert kept(LAST_REFRESH_REQUESTS, log) == []
    for operations in (["Old"], ["First", "Second"], []):
        started = refresh(log, "github")
        for operation in operations:
            request(log, clock, started, operation)
        end_after(started, clock, 1)
    running = refresh(log, "github")
    request(log, clock, running, "Running")

    # The window counts them all; the last refresh only its own two.
    assert len(kept(WINDOW_REQUESTS, log)) == 4
    assert len(kept(LAST_REFRESH_REQUESTS, log)) == 2
    # The period alone keeps the refresh's own span beside its requests.
    assert len(kept(EventFilter(period="refresh"), log)) == 3


@pytest.mark.parametrize("failed", [False, True])
def test_only_a_failed_refresh_is_kept_as_one(failed: bool) -> None:
    clock = Clock()
    log = stats_log(None, clock)
    started = refresh(log, "manual")
    request(log, clock, started, None, failed=True)
    if failed:
        started.fail("GitError")
    started.end()

    assert len(kept(FAILED_REFRESHES, log)) == failed


def test_no_line_is_ruled_out_whose_event_is_a_failure(tmp_path: Path) -> None:
    result = "dashpot.outcome.result"
    # Every event there is, spans that failed and that did not among them, and
    # each that records a result with every result it can record.
    varied_events(tmp_path)
    lines = [
        line if ending is None else {**line, result: ending}
        for path in tmp_path.glob("*.jsonl")
        for line in map(json.loads, path.read_text().splitlines())
        for ending in (get_args(OutcomeResult) if result in line else (None,))
    ]
    may_accept = SettledFilter(EventFilter(errors_only=True)).may_accept
    failed: set[tuple[str, object]] = set()
    for fields in lines:
        read = read_runtime_event(json.dumps(fields))
        assert read is not None
        # It rules out no failure, and every event that is none.
        assert may_accept(fields) == is_failure(read), fields
        if is_failure(read):
            failed.add((read.body.name, fields.get(result)))

    # An event added later joins through ``varied_events``.
    assert {fields["event.name"] for fields in lines} == EVENT_BODIES.keys()
    assert failed == {
        ("span", None),
        ("event_log.write_failed", None),
        ("hook.outcome", "failed"),
        ("command.outcome", "failed"),
    }

"""The compact index of Event Log files the Events tab filters."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import override
from unittest import mock

import pytest

from dashpot.core import event_log_index
from dashpot.core.event_filter import EventFilter, command_program, settle_file_filter
from dashpot.core.event_log_files import EventSelection, read_event_logs
from dashpot.core.event_log_index import (
    BLOCK_LINES,
    EventLogReading,
    IndexedFile,
    ReadingStopped,
    newest_events,
    read_event_log_index,
)
from test_event_files import write_command

NOW = datetime(2026, 9, 27, 12, 0, tzinfo=UTC)
EVERYTHING = settle_file_filter(EventFilter(), level="full")


def never(*_asked: object) -> bool:
    return False


def read(
    *directories: Path, held: dict[Path, IndexedFile] | None = None
) -> EventLogReading:
    return read_event_log_index(
        directories, first_day=None, held=held or {}, stopped=lambda: False
    )


def test_the_index_merges_events_as_dashpot_events_does(tmp_path: Path) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    # Two files of one directory and one of another, with instants shared
    # across them, a day apart.
    for minute in range(12):
        at = NOW + timedelta(minutes=minute // 3) - timedelta(days=minute % 2)
        write_command(
            (first, second)[minute % 5 == 0], at, f"p{minute}", run="abc"[minute % 3]
        )
    expected = list(
        read_event_logs(
            (first, second), EventSelection(), unreadable=lambda _found: None
        )
    )
    found = read(first, second)

    everything = newest_events(found.files, EVERYTHING, limit=100, stopped=never)
    assert [event for _key, event in everything.events] == expected
    assert (everything.matched, everything.total, everything.left_out) == (12, 12, 0)
    newest = newest_events(found.files, EVERYTHING, limit=5, stopped=never)
    assert [event for _key, event in newest.events] == expected[-5:]
    assert newest.left_out == 7


def test_events_are_read_back_across_compressed_blocks(tmp_path: Path) -> None:
    path = write_command(tmp_path, NOW, "git")
    line = path.read_bytes()
    count = 2 * BLOCK_LINES + 3
    # Unreadable lines are not held, so they shift no later event's place.
    path.write_bytes(
        b"".join(
            line.replace(b'"git"', f'"p{number}"'.encode())
            + (b"not json\n" if number % 100 == 0 else b"")
            for number in range(count)
        )
    )
    (file,) = read(tmp_path).files
    assert len(file) == count
    assert file.unreadable is not None
    assert len(file.unreadable.lines) == count // 100 + 1
    assert sum(len(block) for block in file.blocks) < path.stat().st_size / 10

    places = [0, BLOCK_LINES - 1, BLOCK_LINES, 2 * BLOCK_LINES, count - 1]
    programs = [command_program(event) for event in file.events(places)]
    assert programs == [f"p{place}" for place in places]


def test_a_stopped_read_ends_before_the_next_file_and_within_one(
    tmp_path: Path,
) -> None:
    path = write_command(tmp_path, NOW, "git")
    path.write_bytes(path.read_bytes() * (3 * BLOCK_LINES))
    with pytest.raises(ReadingStopped):
        read_event_log_index((tmp_path,), first_day=None, held={}, stopped=lambda: True)
    answers = iter([False, False, True])
    with pytest.raises(ReadingStopped):
        read_event_log_index(
            (tmp_path,), first_day=None, held={}, stopped=lambda: next(answers)
        )
    assert next(answers, None) is None


def test_a_stopped_filter_ends_before_the_next_file_and_before_reading_back(
    tmp_path: Path,
) -> None:
    write_command(tmp_path, NOW, "git")
    write_command(tmp_path, NOW, "gh", run="b")
    files = read(tmp_path).files
    assert len(files) == 2
    for asked in (1, 2, 3, 4):
        answers = iter([False] * (asked - 1) + [True])
        with pytest.raises(ReadingStopped):
            newest_events(files, EVERYTHING, limit=9, stopped=lambda a=answers: next(a))


def test_a_file_that_goes_between_listing_and_reading_is_left_out(
    tmp_path: Path,
) -> None:
    path = write_command(tmp_path, NOW, "git")
    held = {file.path: file for file in read(tmp_path).files}
    listed = list(event_log_index.files_from_day((tmp_path,), None, [].append))
    path.unlink()
    with mock.patch.object(event_log_index, "files_from_day", return_value=listed):
        assert read(tmp_path, held=held).files == ()


def test_a_file_that_fails_partway_keeps_its_earlier_events_and_is_tried_again(
    tmp_path: Path,
) -> None:
    path = write_command(tmp_path, NOW, "git")
    line = path.read_bytes()

    class FailsPartway(io.BytesIO):
        @override
        def fileno(self) -> int:
            return descriptor.fileno()

        @override
        def __next__(self) -> bytes:
            if self.tell():
                raise OSError(5, "Input/output error")
            return super().__next__()

    with (
        path.open("rb") as descriptor,
        mock.patch.object(Path, "open", return_value=FailsPartway(line * 2)),
    ):
        (file,) = read(tmp_path).files
    assert len(file) == 1
    assert file.unreadable is not None and file.unreadable.error == "Input/output error"
    assert file.signature is None

    (again,) = read(tmp_path, held={path: file}).files
    assert again is not file and again.unreadable is None

"""A ``work`` command whose Work Store write fails refuses in one line (#596).

Each test drives a command against a real Repository and makes the store
fail at its own seam, so the tests hold for a user no file mode stops.
"""

from __future__ import annotations

import errno
import json
import re
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import NoReturn

import pytest

from dashpot import cli
from dashpot.cli import work as cli_work
from dashpot.core.event_log import EventLogDestination
from dashpot.core.state_paths import project_state_directory
from dashpot.event_logs import LEVEL_VARIABLE
from dashpot.sessions.session_identity import IssueWorkError
from dashpot.sessions.work import (
    relocate_issue_work,
    start_issue_work,
    stop_issue_work,
)
from dashpot.sessions.work_store import ActiveWork, WorkerAssignment, WorkStore
from dashpot.sessions.worker_assignments import assign_worker, unassign_worker
from factories import CODEX, EARLIER, LATER, hook_record
from helpers import absent, present
from test_deferred_session_end import DAEMON
from test_retained_subagents import SECOND_WORKER, WORKER
from test_work import CODEX_ENVIRON, CODEX_SESSION, issue_ids, two_worktrees
from test_worker_assignments import arc, assign, leading


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


# The store's seams a write passes: its lock, whose directory it creates
# first, and the record's own replacement.
LOCK, REPLACE = "locked", "replace"


def unwritable(patched: pytest.MonkeyPatch, seam: str = LOCK) -> None:
    """Make every Work Store write fail at ``seam``."""

    def refuse(*_args: object, **_options: object) -> NoReturn:
        raise OSError(errno.ENOSPC, "No space left on device")

    patched.setattr(WorkStore, seam, refuse)


def record_of(worktree: Path) -> tuple[ActiveWork, Path]:
    """The one Agent Run recorded at ``worktree``, and its record's path."""
    store = WorkStore(worktree)
    (run,) = store.active()[0]
    return run, store.record_path(run.session_key)


Command = Callable[[Path, Path], list[str]]

# Each command that changes the Lead's run, given the Lead's checkout and
# another Worktree of its Repository.
COMMANDS: dict[str, Command] = {
    "start": lambda main, _first: start_issue_work(
        main, "second", lookup=present(DAEMON), environ=CODEX_ENVIRON
    ),
    "relocate": lambda main, first: relocate_issue_work(
        main, first, lookup=present(DAEMON), environ=CODEX_ENVIRON
    ),
    "stop": lambda main, _first: stop_issue_work(
        main, lookup=present(DAEMON), environ=CODEX_ENVIRON
    ),
    "stop --session": lambda main, _first: stop_issue_work(
        main, session_key=record_of(main)[0].session_key, lookup=absent()
    ),
    "assign": lambda main, first: assign(main, "second", SECOND_WORKER, first),
    "unassign": lambda main, _first: unassign_worker(
        main, WORKER, lookup=present(DAEMON), environ=CODEX_ENVIRON
    ),
}
REPLACING = ("start", "relocate", "assign", "unassign")


@pytest.mark.parametrize(
    ("command", "seam"),
    [
        *((command, LOCK) for command in COMMANDS),
        *((command, REPLACE) for command in REPLACING),
    ],
)
def test_a_failed_write_is_refused_naming_the_record_and_changes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, seam: str
) -> None:
    main, first, _second = arc(tmp_path)
    leading(main, WORKER, SECOND_WORKER)
    assign(main, "first", WORKER, first)
    before, record = record_of(main)

    with monkeypatch.context() as patched:
        unwritable(patched, seam)
        with pytest.raises(IssueWorkError) as refused:
            COMMANDS[command](main, first)

    assert str(refused.value) == (
        f"cannot change Work Store record {record}: [Errno {errno.ENOSPC}] "
        "No space left on device; fix the cause, then run this command again"
    )
    assert record_of(main)[0] == before


@pytest.mark.parametrize("command", COMMANDS)
def test_a_record_that_became_unreadable_before_the_write_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    main, first, _second = arc(tmp_path)
    leading(main, WORKER, SECOND_WORKER)
    assign(main, "first", WORKER, first)
    _run, record = record_of(main)
    locked = WorkStore.locked

    def corrupted(store: WorkStore, key: str, *, create: bool = True) -> object:
        """Let another writer leave the record malformed just before this write."""
        record.write_text("{")
        return locked(store, key, create=create)

    monkeypatch.setattr(WorkStore, "locked", corrupted)

    with pytest.raises(IssueWorkError, match=re.escape(f"record {record}: ")):
        COMMANDS[command](main, first)

    assert record.read_text() == "{"


@pytest.mark.parametrize(
    ("command", "words"),
    [
        ("start", "changed before replacement"),
        ("relocate", "changed while relocation was being prepared"),
        ("stop", "changed before stopping"),
        ("assign", "changed while its Workers were being assigned"),
        ("unassign", "changed while its Workers were being assigned"),
    ],
)
def test_a_run_changed_underneath_a_command_is_refused_in_its_own_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str, words: str
) -> None:
    main, first, _second = arc(tmp_path)
    leading(main, WORKER, SECOND_WORKER)
    assign(main, "first", WORKER, first)
    change_first(monkeypatch, main)

    with pytest.raises(IssueWorkError, match=words):
        COMMANDS[command](main, first)

    assert record_of(main)[0].branch == "elsewhere"


def test_stop_by_session_key_ends_nothing_when_the_run_changed_meanwhile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main, first, _second = arc(tmp_path)
    leading(main)
    key = record_of(main)[0].session_key
    change_first(monkeypatch, main)

    assert COMMANDS["stop --session"](main, first) == [
        f"no active Issue work recorded for session {key}"
    ]

    assert record_of(main)[0].branch == "elsewhere"


def change_first(monkeypatch: pytest.MonkeyPatch, worktree: Path) -> None:
    """Let another writer change the run at ``worktree`` just before a command's write."""
    _run, record = record_of(worktree)
    locked = WorkStore.locked

    def changed(store: WorkStore, key: str, *, create: bool = True) -> object:
        document = json.loads(record.read_text())
        record.write_text(json.dumps({**document, "branch": "elsewhere"}))
        return locked(store, key, create=create)

    monkeypatch.setattr(WorkStore, "locked", changed)


def moved(tmp_path: Path) -> tuple[Path, Path]:
    """Two Worktrees whose session holds a run at the first and is at the second.

    The run at the first assigns a Worker.
    """
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", CODEX, at=EARLIER)
    start(a, "build-observer")
    run, _record = record_of(a)
    worker = WorkerAssignment(WORKER, "I_crash", "fix-crash", str(b), EARLIER)
    assert WorkStore(a).replace_current(run, replace(run, workers=(worker,)))
    hook_record(b, CODEX_SESSION, "codex", CODEX, at=LATER)
    return a, b


start = partial(start_issue_work, lookup=present(CODEX), environ=CODEX_ENVIRON)
stop = partial(stop_issue_work, lookup=present(CODEX), environ=CODEX_ENVIRON)


def no_unlink_at(patched: pytest.MonkeyPatch, worktree: Path) -> Path:
    """Refuse to remove ``worktree``'s Work Store record, whose path is returned."""
    _run, record = record_of(worktree)
    unlink = Path.unlink

    def refuse(path: Path, missing_ok: bool = False) -> None:
        if path == record:
            raise PermissionError(errno.EACCES, "Permission denied")
        unlink(path, missing_ok=missing_ok)

    patched.setattr(Path, "unlink", refuse)
    return record


def test_a_start_that_cannot_end_the_earlier_run_says_so_and_finishes_when_run_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = moved(tmp_path)

    with monkeypatch.context() as patched:
        record = no_unlink_at(patched, a)
        with pytest.raises(IssueWorkError) as refused:
            start(b, "fix-crash")

    assert str(refused.value) == (
        f"cannot change Work Store record {record}: [Errno {errno.EACCES}] "
        "Permission denied; this command already recorded the run on fix-crash "
        f"at {b}; fix the cause, then run this command again"
    )
    assert list(issue_ids(a).values()) == ["I_observer"]
    assert list(issue_ids(b).values()) == ["I_crash"]

    messages = start(b, "fix-crash")

    assert messages[:2] == [
        "already working on fix-crash; run restarted",
        f"ended this session's earlier run on build-observer at {a}",
    ]
    assert issue_ids(a) == {}


def test_a_stop_that_ends_only_one_of_two_runs_says_which_and_finishes_when_run_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = moved(tmp_path)
    # A start that could not end the earlier run leaves the session with both.
    with monkeypatch.context() as patched:
        no_unlink_at(patched, a)
        with pytest.raises(IssueWorkError):
            start(b, "fix-crash")

    with monkeypatch.context() as patched:
        record = no_unlink_at(patched, b)
        with pytest.raises(IssueWorkError) as refused:
            stop(b)

    assert str(refused.value) == (
        f"cannot change Work Store record {record}: [Errno {errno.EACCES}] "
        f"Permission denied; this command already ended the run on build-observer "
        f"at {a}, ended 1 Worker Assignment of the run on build-observer "
        f"({WORKER} on fix-crash); fix the cause, then run this command again"
    )
    assert issue_ids(a) == {}
    assert stop(b) == ["stopped work on fix-crash"]


def test_a_start_leaves_an_earlier_run_that_changed_meanwhile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = moved(tmp_path)
    change_first(monkeypatch, a)

    with pytest.raises(
        IssueWorkError, match=re.escape(f"earlier Agent Run at {a} changed; it was not")
    ):
        start(b, "fix-crash")

    assert record_of(a)[0].branch == "elsewhere"
    assert list(issue_ids(b).values()) == ["I_crash"]


@pytest.mark.parametrize(
    ("name", "function", "tokens"),
    [
        ("start_issue_work", start_issue_work, ["start", "second"]),
        ("stop_issue_work", stop_issue_work, ["stop"]),
        (
            "assign_worker",
            assign_worker,
            ["assign", "first", "--worker", WORKER, "--worktree", "."],
        ),
    ],
)
def test_the_command_line_states_a_failed_write_in_one_line_and_ends_its_process(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name: str,
    function: Callable[..., list[str]],
    tokens: list[str],
) -> None:
    main, _first, _second = arc(tmp_path)
    leading(main, WORKER)
    _run, record = record_of(main)
    monkeypatch.setenv(LEVEL_VARIABLE, "standard")
    monkeypatch.chdir(main)
    monkeypatch.setattr(
        cli_work,
        name,
        partial(function, lookup=present(DAEMON), environ=CODEX_ENVIRON),
    )
    unwritable(monkeypatch)
    events = tmp_path / "events"

    code = cli.main(["work", *tokens], event_log=EventLogDestination(events))

    printed = capsys.readouterr()
    assert (code, printed.out) == (2, "")
    (line,) = printed.err.splitlines()
    assert line.startswith(f"dashpot: cannot change Work Store record {record}: ")
    assert ended_with(events) == [2]


def test_a_first_start_refuses_when_the_store_directory_cannot_be_created(
    tmp_path: Path,
) -> None:
    main, _first, _second = arc(tmp_path)
    hook_record(main, CODEX_SESSION, "codex", DAEMON)
    # A file where the store's directory belongs stops even a root user.
    blocked = project_state_directory(main) / "work"
    blocked.write_text("")

    with pytest.raises(IssueWorkError, match=re.escape(f"record {blocked}/")):
        COMMANDS["start"](main, main)

    assert blocked.read_text() == ""


def ended_with(events: Path) -> list[int]:
    """The exit status of each ``process.end`` recorded in ``events``."""
    return [
        record["process.exit.code"]
        for path in events.glob("*.jsonl")
        for line in path.read_text().splitlines()
        if (record := json.loads(line))["event.name"] == "process.end"
    ]

"""``integrate --status`` reports a harness's hook runs that failed in this Repository.

The failed runs are real ones where they can be: a hook is given a payload it
cannot publish, as a harness release that drops a field would send, and the
publisher records the outcome in the Event Log it chooses.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from dashpot import cli, hook
from dashpot.core import event_log_files
from dashpot.core.event_log import EventLogDestination
from dashpot.core.harness_names import Harness
from dashpot.core.runtime_events import CommandOutcome, HookOutcome
from dashpot.event_logs import LEVEL_VARIABLE
from dashpot.sessions.integrate import integration_status
from helpers import written_events
from test_event_log_files import (
    Clock,
    events_directory,
    fallback_directory,
    repository_with_linked_worktree,
    writer,
)

FAILED_RUNS = "failed in this Repository in the last 7 days"
LISTED_BY = "; to list them, run: "
HOOKS: dict[Harness, Callable[[], int]] = {
    "codex": hook.main,
    "claude-code": hook.claude_code_main,
    "opencode": hook.opencode_main,
}
type RunHook = Callable[[Harness, Path, object], int]


@pytest.fixture
def worktrees(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """A configured Repository's two Worktrees, recording at the standard level.

    The command runs in the main one.
    """
    monkeypatch.setenv(LEVEL_VARIABLE, "standard")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))
    for name in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "OPENCODE_CONFIG_DIR"):
        monkeypatch.delenv(name, raising=False)
    main, linked = repository_with_linked_worktree(tmp_path)
    monkeypatch.chdir(main)
    return main, linked


@pytest.fixture
def run_hook(monkeypatch: pytest.MonkeyPatch) -> RunHook:
    """Run a harness's hook in a directory with one payload, giving its exit status."""

    def run(harness: Harness, directory: Path, payload: object) -> int:
        with monkeypatch.context() as patch:
            patch.chdir(directory)
            patch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
            return HOOKS[harness]()

    return run


def without_session(directory: Path, event: str) -> dict[str, Any]:
    """A payload whose harness no longer says which session it is about."""
    return {"hook_event_name": event, "cwd": str(directory)}


def failed_lines(capsys: pytest.CaptureFixture[str], *harnesses: Harness) -> list[str]:
    """What ``integrate --status`` says of failed hook runs, which never fails it."""
    capsys.readouterr()
    assert cli.main(["integrate", *harnesses, "--status"]) == 0
    printed = capsys.readouterr()
    assert printed.err == ""
    return [line.strip() for line in printed.out.splitlines() if FAILED_RUNS in line]


def pasted(command: str) -> list[str]:
    """The lines a shell prints for ``command``, run as a person would paste it."""
    dashpot = Path(sys.executable).parent / "dashpot"
    assert dashpot.exists()
    shell = shutil.which("sh")
    assert shell is not None
    return subprocess.run(
        [shell, "-c", command],
        env={**os.environ, "PATH": f"{dashpot.parent}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()


def record_failure(
    directory: Path, at: datetime, *, harness: Harness = "codex", event: str = "Stop"
) -> None:
    """Write one failed hook run's outcome to ``directory``, stamped ``at``."""
    log = writer(directory, Clock(at), kind=f"hook:{harness}:{event}", harness=harness)
    log.record(
        HookOutcome(hook_event=event, result="failed", error_type="HookRecordError")
    )
    log.close()


@pytest.mark.parametrize("harness", ["codex", "claude-code"])
def test_failed_runs_are_counted_and_the_named_command_lists_exactly_them(
    worktrees: tuple[Path, Path],
    run_hook: RunHook,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    harness: Harness,
) -> None:
    main, linked = worktrees
    other: Harness = "claude-code" if harness == "codex" else "codex"
    assert run_hook(harness, main, without_session(main, "SessionStart")) == 1
    # A run in another Worktree of the Repository is one of its runs too.
    assert run_hook(harness, linked, without_session(linked, "Stop")) == 1
    # Neither another harness's run, nor one outside every configured
    # checkout, which names no Worktree, nor a run or a command that did not
    # fail is this harness's failure here.
    assert run_hook(other, main, without_session(main, "Stop")) == 1
    assert run_hook(harness, tmp_path, without_session(tmp_path, "Stop")) == 1
    assert written_events(fallback_directory(), "hook.outcome") != []
    log = writer(
        events_directory(main),
        Clock(datetime.now(UTC)),
        kind=f"hook:{harness}:Stop",
        harness=harness,
    )
    log.record(HookOutcome(hook_event="Stop", result="succeeded", hook_reason="failed"))
    with pytest.raises(OSError), log.start_as_current_span("command", level="standard"):
        raise OSError(2, "No such file")
    log.record(
        CommandOutcome(
            command="integrate",
            result="failed",
            error_type="OSError",
            duration_seconds=0.1,
        )
    )
    log.close()

    [line] = failed_lines(capsys, harness)

    display = {"codex": "Codex", "claude-code": "Claude Code"}[harness]
    said, _, command = line.partition(LISTED_BY)
    [latest] = written_events(events_directory(linked), "hook.outcome")
    assert said == (
        f"2 {display} hook runs {FAILED_RUNS}, the latest at {latest['time']} "
        f"(Stop, {latest['error.type']})"
    )
    assert command == (
        f"dashpot events --harness {harness} --kind hook.outcome --errors-only "
        "--repository-only --since 7d"
    )
    listed = pasted(command)
    assert len(listed) == 2
    assert all(f" hook:{harness}:" in event for event in listed)
    assert [f"dashpot.worktree.path={main} " in event for event in listed] == [
        True,
        False,
    ]
    assert listed[-1].startswith(latest["time"])


def test_a_run_whose_payload_names_no_event_is_still_counted(
    worktrees: tuple[Path, Path],
    run_hook: RunHook,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # It is placed by the directory the hook ran in.
    assert run_hook("opencode", worktrees[0], ["not", "a", "request"]) == 1

    [line] = failed_lines(capsys, "opencode")

    assert line.startswith(f"1 OpenCode hook run {FAILED_RUNS}, the latest at ")
    assert " (unknown event, " in line
    assert len(pasted(line.partition(LISTED_BY)[2])) == 1


def test_nothing_is_said_when_no_run_failed(
    worktrees: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    main, _linked = worktrees
    log = writer(
        events_directory(main),
        Clock(datetime.now(UTC)),
        kind="hook:codex:Stop",
        harness="codex",
    )
    log.record(HookOutcome(hook_event="Stop", result="succeeded"))
    # A reason word is the harness's own, whatever the run came to.
    log.record(HookOutcome(hook_event="Stop", result="succeeded", hook_reason="failed"))
    log.close()

    assert failed_lines(capsys, "codex") == []


def test_a_report_across_harnesses_gives_each_its_own_failures(
    worktrees: tuple[Path, Path],
    run_hook: RunHook,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, _linked = worktrees
    for harness in ("codex", "claude-code", "claude-code"):
        assert run_hook(harness, main, without_session(main, "Stop")) == 1
    opened, reads = Path.open, []

    def open_file(path: Path, *args: Any, **options: Any) -> Any:
        if path.parent == events_directory(main):
            reads.append(path)
        return opened(path, *args, **options)

    with mock.patch.object(Path, "open", open_file):
        lines = failed_lines(capsys, "codex", "claude-code", "opencode")

    # A large Event Log is read once, not once for each harness.
    assert len(reads) == 1
    assert [line.partition(" failed ")[0] for line in lines] == [
        "2 Claude Code hook runs",
        "1 Codex hook run",
    ]


@pytest.mark.parametrize(
    ("harness", "variable", "directory"),
    [
        pytest.param("codex", "CODEX_HOME", "{home}", id="malformed-hooks-file"),
        pytest.param("opencode", "OPENCODE_CONFIG_DIR", "relative", id="refused"),
    ],
)
def test_failures_are_reported_where_the_installation_cannot_be_read(
    worktrees: tuple[Path, Path],
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    harness: Harness,
    variable: str,
    directory: str,
) -> None:
    record_failure(events_directory(worktrees[0]), datetime.now(UTC), harness=harness)
    (tmp_path / "hooks.json").write_text("{")
    monkeypatch.setenv(variable, directory.format(home=tmp_path))

    assert cli.main(["integrate", harness, "--status"]) == 0

    out = capsys.readouterr().out
    assert out.count(FAILED_RUNS) == 1
    # The report ended early: it never came to the identity claimed here.
    assert "Agent Session identity" not in out


def test_only_the_last_seven_days_are_counted_and_the_latest_is_by_time(
    worktrees: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    main, linked = worktrees
    now = datetime.now(UTC)
    # The main Worktree's log is read first, so its run is not the last read.
    record_failure(events_directory(main), now - timedelta(hours=1), event="Interrupt")
    record_failure(events_directory(linked), now - timedelta(days=6, hours=23))
    record_failure(events_directory(linked), now - timedelta(days=7, hours=1))

    [line] = failed_lines(capsys, "codex")

    assert line.startswith("2 Codex hook runs ")
    assert "(Interrupt, HookRecordError)" in line


def test_nothing_is_said_while_event_recording_is_off(
    worktrees: tuple[Path, Path],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    record_failure(events_directory(worktrees[0]), datetime.now(UTC))
    assert len(failed_lines(capsys, "codex")) == 1

    monkeypatch.setenv(LEVEL_VARIABLE, "off")
    assert failed_lines(capsys, "codex") == []

    # Nor does a caller that opened no Event Log learn whether recording is on.
    monkeypatch.setenv(LEVEL_VARIABLE, "standard")
    messages = integration_status("codex", current=worktrees[0])
    assert not any(FAILED_RUNS in message for message in messages)


@pytest.mark.parametrize("unreadable", ["file", "directory"])
def test_an_event_log_that_cannot_be_read_is_passed_over_in_silence(
    worktrees: tuple[Path, Path], capsys: pytest.CaptureFixture[str], unreadable: str
) -> None:
    main, linked = worktrees
    now = datetime.now(UTC)
    record_failure(events_directory(main), now)
    denied = PermissionError(13, "Permission denied")
    scan, opened = os.scandir, Path.open

    def scandir(path: Path) -> Any:
        if unreadable == "directory" and path == events_directory(main):
            raise denied
        return scan(path)

    def open_file(path: Path, *args: Any, **options: Any) -> Any:
        if unreadable == "file" and path.parent == events_directory(main):
            raise denied
        return opened(path, *args, **options)

    with (
        mock.patch.object(event_log_files.os, "scandir", scandir),
        mock.patch.object(Path, "open", open_file),
    ):
        assert failed_lines(capsys, "codex") == []
        # What the other Worktree's log says still stands.
        record_failure(events_directory(linked), now)
        assert len(failed_lines(capsys, "codex")) == 1


def test_lines_that_are_no_event_are_passed_over_in_silence(
    worktrees: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    directory = events_directory(worktrees[0])
    record_failure(directory, datetime.now(UTC))
    [file] = directory.glob("*.jsonl")
    whole = file.read_bytes()
    file.write_bytes(
        # Another harness than Dashpot knows, bytes that are no text, and
        # the first half of a line whose writer stopped there.
        whole.replace(b'"codex"', b'"hal"')
        + b'\xff"hook.outcome" "failed"\n'
        + whole
        + whole.rstrip(b"}\n")
    )

    [line] = failed_lines(capsys, "codex")

    assert line.startswith("1 Codex hook run ")


def test_outside_a_repository_nothing_is_said(
    worktrees: tuple[Path, Path],
    run_hook: RunHook,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    assert run_hook("codex", tmp_path, without_session(tmp_path, "Stop")) == 1

    assert failed_lines(capsys, "codex") == []


def test_the_commands_own_event_log_does_not_choose_what_is_read(
    worktrees: tuple[Path, Path], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    record_failure(events_directory(worktrees[0]), datetime.now(UTC))
    own = EventLogDestination(tmp_path / "own")

    assert cli.main(["integrate", "codex", "--status"], event_log=own) == 0

    assert FAILED_RUNS in capsys.readouterr().out

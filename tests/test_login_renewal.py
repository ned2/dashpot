"""Commands that may be renewing a GitHub login: released, never killed (ADR 0224)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from threading import Event, Thread
from typing import Any
from unittest import mock

import pytest

from app_harness import SequenceCollector, dashboard_app, issue, workspace_snapshot
from dashpot.core import commands
from dashpot.core import git as git_module
from dashpot.core.commands import (
    AwaitedCommand,
    CommandError,
    CommandResult,
    LeftRunning,
    RunningCommands,
    run_command,
)
from dashpot.core.git import git_runner
from dashpot.core.model import WorkspaceSnapshot
from dashpot.github.github import GitHubGateway, GitHubRequestError
from factories import completed
from helpers import gone, wait_until

PROMPT = 10.0
REAL_POPEN = subprocess.Popen

# A ``gh`` in the middle of a renewal: ready once the login is spent, and
# storing the new one when told that GitHub answered. ``dies`` is a ``gh``
# older than 2.108.0, which a termination request ends; ``ignores`` a later
# one, which counts the requests it drops.
GH = """
import os, pathlib, signal, sys, time
here, manner = pathlib.Path(sys.argv[1]), sys.argv[2]
def dropped(*_):
    with open(here / "asked", "a") as log:
        log.write("x")
if manner == "ignores":
    signal.signal(signal.SIGTERM, dropped)
(here / "staged").write_text(f"{os.getpid()} {os.getsid(0)}")
(here / "staged").rename(here / "spent")
while not (here / "answer").exists():
    time.sleep(0.01)
(here / "stored").touch()
"""

# A Git command that waits for the ``gh`` it asked for a login.
GIT = """
import subprocess, sys
subprocess.run([sys.executable, *sys.argv[1:]])
"""


def wait_for(path: Path) -> None:
    """Block until ``path`` exists, failing rather than hanging."""
    deadline = time.monotonic() + PROMPT
    while not path.exists():
        assert time.monotonic() < deadline, f"{path.name} did not appear"
        time.sleep(0.01)


def drained(left: LeftRunning) -> None:
    """Block until every command left running has been reaped."""
    deadline = time.monotonic() + PROMPT
    while len(left):
        assert time.monotonic() < deadline, "a command left running was not reaped"
        time.sleep(0.01)


def program(directory: Path, name: str, script: str) -> str:
    """An executable called ``name`` that runs ``script``."""
    path = directory / name
    path.write_text(f"#!{sys.executable}\n{script}")
    path.chmod(0o755)
    return str(path)


@pytest.fixture
def left(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[LeftRunning]:
    """This test's own commands left running, let go of when it ends."""
    left = LeftRunning()
    monkeypatch.setattr(commands, "left_running", left)
    monkeypatch.setattr(commands, "_LEFT_CHECK", 0.01)
    yield left
    (tmp_path / "answer").touch()
    drained(left)


@pytest.fixture
def spent_first(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Start no command's clock before the renewal it is to interrupt has begun."""

    def start(*args: Any, **kwargs: Any) -> Any:
        process = REAL_POPEN(*args, **kwargs)
        wait_for(tmp_path / "spent")
        return process

    monkeypatch.setattr(subprocess, "Popen", start)


class Clock:
    """The time ``commands`` reads, which passes only when a test moves it."""

    def __init__(self) -> None:
        self.now = 0.0
        # Later than any wait of a test that is going to pass or fail by itself.
        self._gives_up = time.monotonic() + 6 * PROMPT

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        """Pause for real, failing a wait that only this clock could end."""
        assert time.monotonic() < self._gives_up, "a wait on the still clock hung"
        time.sleep(seconds)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(commands, "time", clock)
    return clock


def renewing(tmp_path: Path, manner: str = "dies") -> list[str]:
    return [program(tmp_path, "gh", GH), str(tmp_path), manner]


def git_asking_gh(tmp_path: Path, manner: str = "dies") -> list[str]:
    return [program(tmp_path, "git", GIT), *renewing(tmp_path, manner)]


def time_out(args: Sequence[str], timeout: float = 0.1) -> CommandError:
    with pytest.raises(CommandError, match="command timed out after") as caught:
        run_command(args, Path.cwd(), timeout, may_renew_login=True)
    assert caught.value.code == "command-timed-out"
    return caught.value


@pytest.mark.usefixtures("spent_first")
def test_a_timed_out_gh_is_not_signalled_and_stores_the_login(
    tmp_path: Path, left: LeftRunning
) -> None:
    error = time_out(renewing(tmp_path))

    # The caller has its failure while the renewal is still unanswered.
    assert str(error).endswith("gh; it is still running and may yet finish")
    assert not (tmp_path / "stored").exists()
    assert len(left) == 1
    (tmp_path / "answer").touch()
    wait_for(tmp_path / "stored")
    drained(left)


@pytest.mark.usefixtures("spent_first")
def test_a_command_that_may_renew_a_login_has_its_own_session(
    tmp_path: Path, left: LeftRunning
) -> None:
    # So neither the terminal's interrupt nor its closing reaches it.
    time_out(renewing(tmp_path))

    pid, session = (tmp_path / "spent").read_text().split()
    assert pid == session


def test_the_dashboards_exit_releases_the_thread_and_signals_no_gh(
    tmp_path: Path, left: LeftRunning
) -> None:
    running = RunningCommands()
    outcomes: list[CommandError] = []

    def request() -> None:
        running.adopt()
        try:
            run_command(renewing(tmp_path), Path.cwd(), 60, may_renew_login=True)
        except CommandError as exc:
            outcomes.append(exc)

    thread = Thread(target=request)
    thread.start()
    wait_for(tmp_path / "spent")

    assert running.interrupt() == 0
    thread.join(PROMPT)

    assert not thread.is_alive()
    (outcome,) = outcomes
    assert outcome.code == "command-interrupted"
    assert not (tmp_path / "stored").exists()
    (tmp_path / "answer").touch()
    wait_for(tmp_path / "stored")


def test_a_slow_answer_reaches_the_dashboard_whole(
    left: LeftRunning, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The thread looks for an exit many times while the answer comes in.
    monkeypatch.setattr(commands, "_EXIT_CHECK", 0.01)
    running = RunningCommands()
    results: list[CommandResult] = []
    script = (
        "import sys, time\n"
        "for part in ('one', 'two', 'three'):\n"
        "    print(part, flush=True); print(part, file=sys.stderr, flush=True)\n"
        "    time.sleep(0.1)\n"
    )

    def request() -> None:
        running.adopt()
        results.append(
            run_command(
                [sys.executable, "-c", script], Path.cwd(), 60, may_renew_login=True
            )
        )

    thread = Thread(target=request)
    thread.start()
    thread.join(PROMPT)

    (result,) = results
    assert (result.returncode, result.stdout) == (0, "one\ntwo\nthree\n")
    assert result.stderr == result.stdout
    assert len(left) == 0


@pytest.mark.usefixtures("spent_first")
def test_an_interrupt_of_the_runner_leaves_the_gh_too(
    tmp_path: Path, left: LeftRunning
) -> None:
    with (
        mock.patch.object(REAL_POPEN, "communicate", side_effect=KeyboardInterrupt),
        pytest.raises(KeyboardInterrupt),
    ):
        run_command(renewing(tmp_path), Path.cwd(), 60, may_renew_login=True)

    assert len(left) == 1
    (tmp_path / "answer").touch()
    wait_for(tmp_path / "stored")


@pytest.mark.usefixtures("spent_first")
def test_an_overdue_gh_is_asked_again_and_again_but_never_killed(
    tmp_path: Path, left: LeftRunning, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(commands, "LOGIN_RENEWAL_TIME", 0.3)
    monkeypatch.setattr(commands, "_LEFT_ASK_AGAIN", 0.05)
    time_out(renewing(tmp_path, "ignores"))

    wait_for(tmp_path / "asked")
    deadline = time.monotonic() + PROMPT
    while len((tmp_path / "asked").read_text()) < 3:
        assert time.monotonic() < deadline
        time.sleep(0.01)

    # Three requests later it still finishes what it began.
    (tmp_path / "answer").touch()
    wait_for(tmp_path / "stored")


@pytest.mark.usefixtures("spent_first")
def test_an_overdue_gh_that_honours_the_request_ends(
    tmp_path: Path, left: LeftRunning, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A hung one does not stay for good. One older than 2.108.0 ends even in
    # the middle of a renewal, which ADR 0224 accepts by then.
    monkeypatch.setattr(commands, "LOGIN_RENEWAL_TIME", 0.3)
    time_out(renewing(tmp_path))

    drained(left)

    assert not (tmp_path / "stored").exists()


@pytest.mark.usefixtures("spent_first")
def test_one_timing_out_after_the_renewal_time_is_asked_at_once(
    tmp_path: Path, left: LeftRunning, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(commands, "LOGIN_RENEWAL_TIME", 0.0)
    monkeypatch.setattr(commands, "STOP_GRACE", 0.1)

    time_out(renewing(tmp_path, "ignores"))

    # Once at its timeout; the next request waits its turn.
    wait_for(tmp_path / "asked")
    assert (tmp_path / "asked").read_text() == "x"
    assert len(left) == 1


def test_the_renewal_time_stops_nothing_before_its_own_timeout(
    left: LeftRunning, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(commands, "LOGIN_RENEWAL_TIME", 0.0)
    script = "import time; time.sleep(0.3); print('done')"

    result = run_command(
        [sys.executable, "-c", script], Path.cwd(), 30, may_renew_login=True
    )

    assert (result.returncode, result.stdout) == (0, "done\n")
    assert len(left) == 0


@pytest.mark.usefixtures("spent_first")
def test_a_timed_out_git_is_stopped_but_not_the_gh_it_asked(
    tmp_path: Path, left: LeftRunning
) -> None:
    error = time_out(git_asking_gh(tmp_path))

    # Git itself stopped when asked, so nothing is said to be running on.
    assert str(error).endswith("/git")
    # What it started is still looked after, until it ends.
    assert len(left) == 1
    (tmp_path / "answer").touch()
    wait_for(tmp_path / "stored")
    drained(left)


@pytest.mark.usefixtures("spent_first")
def test_a_helper_that_outlives_its_git_is_asked_to_stop_when_overdue(
    tmp_path: Path, left: LeftRunning, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A hook or a transport no one answers does not stay for good.
    monkeypatch.setattr(commands, "LOGIN_RENEWAL_TIME", 0.3)
    time_out(git_asking_gh(tmp_path))

    drained(left)

    assert not (tmp_path / "stored").exists()


def git_timing_out_at(
    clock: Clock, now: float, tmp_path: Path, manner: str = "dies"
) -> None:
    """Time out a Git command, with the ``gh`` it asked, when the clock reads ``now``."""

    def start(*args: Any, **kwargs: Any) -> Any:
        process = REAL_POPEN(*args, **kwargs)
        wait_for(tmp_path / "spent")
        clock.now = now
        return process

    with mock.patch.object(subprocess, "Popen", start):
        time_out(git_asking_gh(tmp_path, manner))


def test_a_helper_whose_time_passes_while_its_git_stops_is_asked_at_once(
    tmp_path: Path, left: LeftRunning, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    wait_for_git = commands.await_exit_unreaped

    def slowly(process: subprocess.Popen[bytes], grace: float) -> None:
        # Git alone was asked, just before the time; it has passed when Git ends.
        wait_for_git(process, grace)
        clock.now = commands.LOGIN_RENEWAL_TIME + 0.1

    monkeypatch.setattr(commands, "await_exit_unreaped", slowly)
    git_timing_out_at(clock, commands.LOGIN_RENEWAL_TIME - 0.1, tmp_path)

    # The clock stands still from here, so a request due any later never comes.
    drained(left)

    assert not (tmp_path / "stored").exists()


def test_a_helper_asked_with_its_git_has_a_pause_before_it_is_asked_again(
    tmp_path: Path, left: LeftRunning, clock: Clock
) -> None:
    asked_at = commands.LOGIN_RENEWAL_TIME + 0.1
    with mock.patch("os.killpg", wraps=os.killpg) as killpg:

        def requests() -> int:
            # This looks at what is left running, without waiting for the thread.
            left.refuse_beyond_limit(["gh"])
            return sum(call.args[1] == signal.SIGTERM for call in killpg.mock_calls)

        git_timing_out_at(clock, asked_at, tmp_path, "ignores")

        assert len(left) == 1
        assert requests() == 1
        clock.now = asked_at + commands._LEFT_ASK_AGAIN - 0.1
        assert requests() == 1
        clock.now = asked_at + commands._LEFT_ASK_AGAIN
        assert requests() == 2


def test_a_helper_is_asked_at_once_when_its_overdue_git_had_already_ended(
    tmp_path: Path, left: LeftRunning, clock: Clock
) -> None:
    def interrupted(process: subprocess.Popen[bytes], **_: object) -> None:
        # As the real one: a Git that ended is reaped before the interrupt goes on.
        wait_for(tmp_path / "spent")
        process.wait(PROMPT)
        clock.now = commands.LOGIN_RENEWAL_TIME + 0.1
        raise KeyboardInterrupt

    script = "import subprocess, sys; subprocess.Popen([sys.executable, *sys.argv[1:]])"
    args = [program(tmp_path, "git", script), *renewing(tmp_path)]
    with (
        mock.patch.object(REAL_POPEN, "communicate", interrupted),
        pytest.raises(KeyboardInterrupt),
    ):
        run_command(args, Path.cwd(), 60, may_renew_login=True)

    drained(left)

    assert not (tmp_path / "stored").exists()


def test_a_helper_that_ended_but_is_never_reaped_is_not_still_running(
    tmp_path: Path, left: LeftRunning
) -> None:
    # As in a container whose first process reaps no orphans: here the helper's
    # parent, in a group of its own, lives on and never waits for it.
    script = """
import os, pathlib, sys, time
here, group = pathlib.Path(sys.argv[1]), os.getpid()
if os.fork() == 0:
    os.setpgid(0, 0)
    if os.fork() == 0:
        # A second helper, which still runs until it is told to end.
        os.setpgid(0, group)
        (here / "live").touch()
        while not (here / "finish").exists():
            time.sleep(0.01)
        os._exit(0)
    while not (here / "live").exists():
        time.sleep(0.01)
    helper = os.fork()
    if helper == 0:
        os.setpgid(0, group)
        os._exit(0)
    os.waitid(os.P_PID, helper, os.WEXITED | os.WNOWAIT)
    (here / "ended").touch()
    while not (here / "answer").exists():
        time.sleep(0.01)
    os._exit(0)
while not (here / "ended").exists():
    time.sleep(0.01)
"""
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(tmp_path)], start_new_session=True
    )
    process.wait(PROMPT)

    left.add(process, started=time.monotonic(), group_asked=False)

    try:
        # One helper has ended and the other has not, so the group still runs.
        time.sleep(0.2)
        assert len(left) == 1
    finally:
        (tmp_path / "finish").touch()
    drained(left)
    assert not (tmp_path / "answer").exists()


@pytest.mark.usefixtures("spent_first")
def test_one_thread_looks_after_every_command_left_running(
    tmp_path: Path, left: LeftRunning
) -> None:
    with mock.patch.object(commands.threading, "Thread", wraps=Thread) as threads:
        time_out(renewing(tmp_path))
        time_out(renewing(tmp_path))

    assert len(left) == 2
    assert threads.call_count == 1
    (tmp_path / "answer").touch()
    drained(left)


@pytest.mark.usefixtures("spent_first")
def test_a_thread_is_tried_for_again_after_one_could_not_start(
    tmp_path: Path, left: LeftRunning
) -> None:
    with mock.patch.object(Thread, "start", side_effect=RuntimeError("no thread")):
        time_out(renewing(tmp_path))
    time_out(renewing(tmp_path))
    assert len(left) == 2

    # The second one's thread looks after both, with no further command.
    (tmp_path / "answer").touch()
    drained(left)


@pytest.mark.usefixtures("spent_first")
def test_refusals_end_even_when_no_thread_can_watch(
    tmp_path: Path, left: LeftRunning, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(commands, "MAX_LEFT_RUNNING", 1)
    with mock.patch.object(Thread, "start", side_effect=RuntimeError("no thread")):
        # The caller has its own failure, not the thread's.
        time_out(renewing(tmp_path))
    (tmp_path / "answer").touch()
    wait_for(tmp_path / "stored")
    quick = [sys.executable, "-c", "print('answered')"]

    deadline = time.monotonic() + PROMPT
    while True:
        try:
            result = run_command(quick, Path.cwd(), 10, may_renew_login=True)
        except CommandError as exc:
            assert exc.code == "command-not-started"
            assert time.monotonic() < deadline
            time.sleep(0.01)
        else:
            break

    assert result.stdout == "answered\n"
    assert len(left) == 0


@pytest.mark.usefixtures("spent_first")
def test_a_git_past_the_renewal_time_is_asked_to_stop_with_its_helpers(
    tmp_path: Path, left: LeftRunning, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As every timed-out mutation is, at five minutes or more.
    monkeypatch.setattr(commands, "LOGIN_RENEWAL_TIME", 0.0)

    time_out(git_asking_gh(tmp_path, "ignores"))

    wait_for(tmp_path / "asked")
    (tmp_path / "answer").touch()
    # Even after Git stopped, a ``gh`` that is renewing is not killed.
    wait_for(tmp_path / "stored")


@pytest.mark.usefixtures("spent_first")
def test_no_more_is_started_while_too_many_are_still_running(
    tmp_path: Path, left: LeftRunning, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(commands, "MAX_LEFT_RUNNING", 1)
    time_out(renewing(tmp_path))
    quick = [sys.executable, "-c", "print('answered')"]

    with pytest.raises(CommandError, match=r"command not started: .*; 1 earlier") as no:
        run_command(quick, Path.cwd(), 10, may_renew_login=True)
    assert no.value.code == "command-not-started"
    # A command that cannot renew a login is not held up.
    assert run_command(quick, Path.cwd(), 10).stdout == "answered\n"

    # The next one starts as soon as an earlier one ends.
    (tmp_path / "answer").touch()
    drained(left)
    answered = run_command(quick, Path.cwd(), 10, may_renew_login=True)
    assert answered.stdout == "answered\n"


def test_an_ordinary_command_that_will_not_stop_is_still_killed(
    tmp_path: Path, left: LeftRunning, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(commands, "STOP_GRACE", 0.1)
    args = renewing(tmp_path, "ignores")

    with pytest.raises(CommandError, match="command timed out"):
        run_command(args, Path.cwd(), 1, non_interactive=True)

    wait_for(tmp_path / "spent")
    assert gone(int((tmp_path / "spent").read_text().split()[0]))
    assert len(left) == 0


# --- Which commands it covers ------------------------------------------------


@pytest.mark.parametrize(
    ("args", "covered"),
    [
        (["git", "fetch", "--prune", "--", "origin"], True),
        (["git", "push", "origin", ":refs/heads/gone"], True),
        (["git", "ls-remote", "--heads", "origin"], True),
        (["git", "remote"], False),
        (["git", "status"], False),
        (["git"], False),
    ],
)
def test_only_the_git_commands_that_reach_a_remote_are_covered(
    args: list[str], covered: bool
) -> None:
    with mock.patch.object(
        git_module, "run_command", return_value=completed()
    ) as started:
        git_runner()(args, Path.cwd(), 5)

    assert started.call_args.kwargs["may_renew_login"] is covered


@pytest.mark.usefixtures("spent_first")
def test_a_github_request_is_covered_and_reads_as_timed_out(
    tmp_path: Path, left: LeftRunning, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = GH.replace("sys.argv[1]", repr(str(tmp_path))).replace(
        "sys.argv[2]", "'dies'"
    )
    program(tmp_path, "gh", script)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(commands, "MAX_LEFT_RUNNING", 1)
    gateway = GitHubGateway(tmp_path, timeout=0.1)

    with pytest.raises(GitHubRequestError, match="command timed out") as timed_out:
        gateway.rest("user")
    with pytest.raises(GitHubRequestError, match="command not started") as refused:
        gateway.rest("user")

    assert (timed_out.value.code, refused.value.code) == (
        "github-timeout",
        "github-timeout",
    )
    (tmp_path / "answer").touch()
    wait_for(tmp_path / "stored")


# --- The dashboard's exit ----------------------------------------------------


@pytest.mark.asyncio
async def test_quitting_the_dashboard_leaves_a_renewing_gh_to_finish(
    tmp_path: Path, left: LeftRunning
) -> None:
    snapshot = workspace_snapshot(issue("test/repo#1", "First"))
    collector = SequenceCollector(snapshot)
    app = dashboard_app(collector)
    released = Event()

    def collect() -> WorkspaceSnapshot:
        try:
            run_command(renewing(tmp_path), Path.cwd(), 60, may_renew_login=True)
        finally:
            released.set()
        return snapshot

    with mock.patch.object(collector, "refresh", side_effect=collect):
        async with app.run_test(size=(80, 24)):
            await wait_until((tmp_path / "spent").exists)

    assert released.wait(PROMPT)
    assert not (tmp_path / "stored").exists()
    (tmp_path / "answer").touch()
    wait_for(tmp_path / "stored")


@pytest.mark.parametrize("may_renew_login", [False, True])
def test_a_mutations_command_is_named_as_what_an_exit_waits_for(
    tmp_path: Path, may_renew_login: bool
) -> None:
    running = RunningCommands()
    outcomes: list[CommandResult] = []
    waiting = "import pathlib, sys, time\nwhile not pathlib.Path(sys.argv[2]).exists():\n    time.sleep(0.01)\n"
    args = [program(tmp_path, "git", waiting), "fetch", str(tmp_path / "answer")]

    def fetch() -> None:
        running.adopt()
        outcomes.append(
            run_command(
                args,
                Path.cwd(),
                60,
                interruptible=False,
                may_renew_login=may_renew_login,
            )
        )

    thread = Thread(target=fetch)
    thread.start()
    deadline = time.monotonic() + PROMPT
    while not running.awaited():
        assert time.monotonic() < deadline
        time.sleep(0.01)

    # An exit neither stops it nor counts it.
    assert running.interrupt() == 0
    assert running.awaited() == (AwaitedCommand("git fetch", 60),)
    (tmp_path / "answer").touch()
    thread.join(PROMPT)
    assert [outcome.returncode for outcome in outcomes] == [0]
    assert running.awaited() == ()


def test_a_left_command_is_reaped_before_it_could_be_signalled(
    left: LeftRunning, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(commands, "LOGIN_RENEWAL_TIME", 0.0)
    monkeypatch.setattr(commands, "_LEFT_ASK_AGAIN", 0.0)
    process = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    # Ended, but not yet reaped.
    os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT)

    with mock.patch("os.killpg", side_effect=ProcessLookupError) as killpg:
        left.add(process, started=time.monotonic(), group_asked=False)
        drained(left)

    assert mock.call(process.pid, signal.SIGTERM) not in killpg.mock_calls
    assert process.returncode == 0

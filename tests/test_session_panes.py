"""Showing the tmux pane an Agent Session's Host Process runs in."""

from __future__ import annotations

import os
import pty
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from dashpot.core.commands import CommandError, CommandResult
from dashpot.core.harness_names import Harness
from dashpot.core.model import (
    AgentRun,
    RecordedHostProcess,
)
from dashpot.core.tmux import TmuxError
from dashpot.sessions.processes import (
    ProcessAbsent,
    ProcessIdentity,
    ProcessObservation,
    ProcessPresent,
    ProcessTerminal,
    ProcessUnobservable,
    local_process_lookup,
    pid_namespace,
    process_terminal,
)
from dashpot.sessions.session_panes import (
    SessionPaneError,
    SessionPaneSwitcher,
    tmux_pane_switcher,
)
from factories import agent_run
from private_tmux import PrivateTmux

STARTED = "Mon Dec 28 03:59:56 2026"
LATER = "Mon Dec 28 04:10:00 2026"
CLIENT = "%0 100 $0 /dev/pts/1"
RECORDED = RecordedHostProcess(pid=42, started_at=STARTED)
TERMINAL = ProcessTerminal(STARTED, "/dev/pts/7", True)


def session_run(
    harness: Harness = "claude-code",
    process: RecordedHostProcess | None = RECORDED,
) -> AgentRun:
    return agent_run("work:one", harness=harness).model_copy(
        update={"host_process": process}
    )


def pane(
    pane_id: str = "%5",
    *,
    terminal: str = "/dev/pts/7",
    dead: int = 0,
    active: int = 1,
    window: str = "@3",
    session: str = "$0",
    current: int = 0,
    attached: int = 1,
    label: str = "2 0 my work",
) -> str:
    return f"{terminal} {dead} {active} {pane_id} {window} {session} {current} {attached} {label}"


class FakeTmux:
    """A tmux server's answers, and the switches asked of it."""

    def __init__(self, panes: Sequence[str], clients: Sequence[str] = (CLIENT,)):
        self.answers = {"list-panes": panes, "list-clients": clients}
        self.switches: list[tuple[str, ...]] = []

    def __call__(self, args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        assert args[0] == "tmux" and timeout == 3
        if args[1] == "switch-client":
            self.switches.append(tuple(args[2:]))
            return CommandResult(list(args), 0, "", "")
        return CommandResult(list(args), 0, "\n".join(self.answers[args[1]]), "")


def switcher(
    tmux: Callable[[Sequence[str], Path, float], CommandResult],
    *,
    observed: ProcessObservation | None = None,
    arguments: str = "claude",
    terminal: ProcessTerminal | ProcessUnobservable | None = TERMINAL,
    own_pane: str | None = "%0",
) -> SessionPaneSwitcher:
    present = observed or ProcessPresent(
        ProcessIdentity(42, 1, "harness", STARTED, arguments)
    )
    return SessionPaneSwitcher(
        own_pane, 3, tmux, lambda _pid: present, lambda _pid: terminal
    )


def refusal(show: SessionPaneSwitcher, run: AgentRun | None = None) -> str:
    with pytest.raises((SessionPaneError, TmuxError)) as refused:
        show(run or session_run())
    return str(refused.value)


def test_the_matching_pane_is_shown_in_the_dashboards_own_client() -> None:
    tmux = FakeTmux([pane("%4", terminal="/dev/pts/70"), pane()])
    switcher(tmux)(session_run())
    assert tmux.switches == [("-c", "/dev/pts/1", "-t", "$0:@3.%5")]


@pytest.mark.parametrize(
    ("places", "target"),
    [
        pytest.param(
            [pane(session="$1", current=1), pane(session="$0")],
            "$0:@3.%5",
            id="own-session-of-a-group-first",
        ),
        pytest.param(
            [pane(session="$1", attached=0), pane(session="$2", current=1)],
            "$2:@3.%5",
            id="then-one-already-showing-the-window",
        ),
        pytest.param(
            [pane(session="$1", attached=1), pane(session="$2", attached=0)],
            "$2:@3.%5",
            id="then-one-nobody-is-attached-to",
        ),
        pytest.param(
            [pane(session="$0", current=1, active=0), pane(session="$1", active=0)],
            "$0:@3.%5",
            id="another-pane-of-a-window-no-other-client-is-on",
        ),
    ],
)
def test_the_tmux_session_is_chosen_so_no_other_client_moves(
    places: list[str], target: str
) -> None:
    tmux = FakeTmux(places)
    switcher(tmux)(session_run())
    assert tmux.switches == [("-c", "/dev/pts/1", "-t", target)]


@pytest.mark.parametrize(
    "places",
    [
        pytest.param([pane(session="$1", attached=1)], id="its-window-would-change"),
        pytest.param(
            [pane(session="$1", current=1, active=0)], id="its-active-pane-would-change"
        ),
        pytest.param(
            [pane(session="$0", active=0), pane(session="$1", current=1, active=0)],
            id="its-active-pane-would-change-through-the-dashboards-own-session",
        ),
    ],
)
def test_a_switch_that_would_move_another_client_is_refused_and_says_where(
    places: list[str],
) -> None:
    tmux = FakeTmux(places)
    message = refusal(switcher(tmux))
    assert "tmux window my work:2" in message and "another attached client" in message
    assert not tmux.switches


def test_the_client_used_last_is_switched_when_several_show_the_dashboard() -> None:
    clients = [
        "%0 100 $0 /dev/pts/1",
        "%0 200 $1 /dev/pts/2",
        "%9 300 $2 /dev/pts/3",
    ]
    tmux = FakeTmux([pane(session="$1")], clients)
    switcher(tmux)(session_run())
    assert tmux.switches == [("-c", "/dev/pts/2", "-t", "$1:@3.%5")]


@pytest.mark.parametrize(
    ("clients", "reason"),
    [
        (["%9 300 $2 /dev/pts/3"], "No tmux client is showing this dashboard"),
        (
            ["%0 100 $0 /dev/pts/1", "%0 100 $1 /dev/pts/2"],
            "Several tmux clients show this dashboard",
        ),
    ],
)
def test_an_unidentified_client_is_never_switched(
    clients: list[str], reason: str
) -> None:
    tmux = FakeTmux([pane()], clients)
    assert reason in refusal(switcher(tmux))
    assert not tmux.switches


@pytest.mark.parametrize(
    ("panes", "reason"),
    [
        ([], "No pane on this tmux server"),
        ([pane(terminal="/dev/pts/77")], "No pane on this tmux server"),
        # A dead pane's terminal may already belong to something else.
        ([pane(dead=1)], "No pane on this tmux server"),
        ([pane("%5"), pane("%6")], "More than one tmux pane"),
    ],
)
def test_anything_but_one_matching_pane_stays_put(
    panes: list[str], reason: str
) -> None:
    tmux = FakeTmux(panes)
    assert reason in refusal(switcher(tmux))
    assert not tmux.switches


@pytest.mark.parametrize(
    ("observed", "terminal", "reason"),
    [
        (ProcessAbsent(42), None, "(pid 42) is gone"),
        (
            ProcessPresent(ProcessIdentity(42, 1, "vim", LATER, "vim")),
            ProcessTerminal(LATER, "/dev/pts/7", True),
            "(pid 42) is gone",
        ),
        (
            ProcessUnobservable(42, "isolated-namespace"),
            None,
            "cannot be observed: isolated-namespace",
        ),
        # The process ended, or its pid was reused, between the two probes.
        (None, None, "(pid 42) is gone"),
        (None, ProcessTerminal(LATER, "/dev/pts/7", True), "(pid 42) is gone"),
        (
            None,
            ProcessUnobservable(42, "ps-timeout"),
            "cannot be observed: ps-timeout",
        ),
        (None, ProcessTerminal(STARTED, None, False), "(pid 42) has no terminal"),
    ],
)
def test_a_host_process_that_is_not_proved_the_recorded_one_is_refused(
    observed: ProcessObservation | None,
    terminal: ProcessTerminal | ProcessUnobservable | None,
    reason: str,
) -> None:
    tmux = FakeTmux([pane()])
    show = switcher(tmux, observed=observed, terminal=terminal)
    assert reason in refusal(show)
    assert not tmux.switches


def test_a_process_recorded_in_another_pid_namespace_is_never_matched() -> None:
    process = RecordedHostProcess(pid=42, started_at=STARTED, pid_namespace="pid:[1]")
    if pid_namespace() is None:
        pytest.skip("this host names no PID namespaces")
    message = refusal(switcher(FakeTmux([pane()])), session_run(process=process))
    assert "isolated-namespace" in message


def test_a_session_without_a_recorded_host_process_is_refused() -> None:
    message = refusal(switcher(FakeTmux([pane()])), session_run(process=None))
    assert message == "This session has no recorded Host Process"


@pytest.mark.parametrize(
    ("harness", "arguments", "shared"),
    [
        ("codex", "codex app-server --listen unix:// --managed-daemon", True),
        ("codex", "codex app-server", True),
        ("codex", "codex resume 0199", False),
        ("claude-code", "claude --resume app-server", False),
    ],
)
def test_a_shared_servers_own_terminal_is_never_taken_for_the_sessions(
    harness: Harness, arguments: str, shared: bool
) -> None:
    # Even a server someone started by hand in a pane shows no session there.
    tmux = FakeTmux([pane()])
    observed = ProcessPresent(ProcessIdentity(42, 1, harness, STARTED, arguments))
    show = switcher(tmux, observed=observed)
    run = session_run(harness)
    if shared:
        assert f"shared {harness} server (pid 42)" in refusal(show, run)
        assert not tmux.switches
    else:
        show(run)
        assert len(tmux.switches) == 1


@pytest.mark.parametrize(
    "environ",
    [
        {},
        {"TMUX": "", "TMUX_PANE": "%1"},
        {"TMUX": "s"},
        {"TMUX": "s", "TMUX_PANE": "x"},
    ],
)
def test_outside_tmux_nothing_is_asked(environ: dict[str, str]) -> None:
    assert "not running inside tmux" in refusal(tmux_pane_switcher(environ, 3))


def test_a_failing_tmux_says_why() -> None:
    def failing(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        return CommandResult(list(args), 1, "", "no server\nrunning")

    def absent(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        raise CommandError("tmux timed out after 3s")

    assert "tmux list-clients exited 1: no server running" in refusal(switcher(failing))
    assert "could not run: tmux timed out" in refusal(switcher(absent))


def test_a_processs_terminal_is_read_beside_its_start_time() -> None:
    controller, terminal = pty.openpty()
    try:
        script = (
            "import fcntl, os, sys, termios, time\n"
            "terminal = os.open(sys.argv[1], os.O_RDWR)\n"
            "fcntl.ioctl(terminal, termios.TIOCSCTTY, 0)\n"
            "print('up', flush=True)\n"
            "time.sleep(60)\n"
        )
        path = os.ttyname(terminal)
        with subprocess.Popen(
            [sys.executable, "-c", script, path],
            stdout=subprocess.PIPE,
            start_new_session=True,
        ) as process:
            try:
                assert process.stdout is not None
                process.stdout.readline()
                identity = local_process_lookup(process.pid)
                assert isinstance(identity, ProcessPresent)
                assert process_terminal(process.pid) == ProcessTerminal(
                    identity.identity.started_at, path, True
                )
            finally:
                process.kill()
        assert process_terminal(process.pid) is None
    finally:
        os.close(controller)
        os.close(terminal)


@pytest.mark.parametrize(
    ("output", "observed"),
    [
        (f"{STARTED} pts/7 42 42\n", TERMINAL),
        # Stopped by job control, it is behind its shell.
        (f"{STARTED} pts/7 42 40\n", ProcessTerminal(STARTED, "/dev/pts/7", False)),
        (
            f"{STARTED} ttys003 42 42\n",
            ProcessTerminal(STARTED, "/dev/ttys003", True),
        ),
        # Linux and macOS each have their own sign for no terminal.
        (f"{STARTED} ? 42 -1\n", ProcessTerminal(STARTED, None, False)),
        (f"{STARTED} ?? 0 0\n", ProcessTerminal(STARTED, None, False)),
        ("garbage\n", ProcessUnobservable(42, "ps-unparseable")),
        (None, ProcessUnobservable(42, "ps-failed")),
    ],
)
def test_a_terminal_ps_cannot_report_is_never_guessed(
    output: str | None,
    observed: ProcessTerminal | ProcessUnobservable,
    tmp_path: Path,
) -> None:
    device = tmp_path.stat()
    completed = Mock(returncode=0 if output else 1, stdout=output or "")
    with (
        patch("dashpot.sessions.processes.os.kill"),
        patch("dashpot.sessions.processes.subprocess.run", return_value=completed),
        patch("dashpot.sessions.processes.os.stat", return_value=device),
    ):
        assert process_terminal(42) == observed


@pytest.mark.parametrize(
    ("platform", "observed"),
    [
        pytest.param(
            "linux", ProcessUnobservable(42, "isolated-terminal"), id="unreadable"
        ),
        pytest.param(
            "darwin",
            ProcessTerminal(STARTED, "/dev/ttys003", True),
            id="macos-has-one-set-of-terminals",
        ),
    ],
)
def test_a_terminal_whose_device_cannot_be_read_is_refused_on_linux(
    platform: str, observed: ProcessTerminal | ProcessUnobservable
) -> None:
    completed = subprocess.CompletedProcess([], 0, f"{STARTED} ttys003 42 42\n", "")
    with (
        patch("dashpot.sessions.processes.os.kill"),
        patch("dashpot.sessions.processes.subprocess.run", return_value=completed),
        patch("dashpot.sessions.processes.os.stat", side_effect=PermissionError),
        patch("dashpot.sessions.processes.sys.platform", platform),
    ):
        assert process_terminal(42) == observed


# Becomes a process whose controlling terminal is number ``sys.argv[2]`` of the
# new devpts mount at ``sys.argv[1]``, with it or ``/dev/null`` as its
# descriptors. The mount numbers from 0, so the lower numbers are taken first.
ON_OWN_TERMINAL = """
import fcntl, os, struct, sys, termios
for _ in range(int(sys.argv[2]) + 1):
    master = os.open(sys.argv[1] + "/ptmx", os.O_RDWR | os.O_NOCTTY)
os.set_inheritable(master, True)  # Closing it would hang up the terminal.
fcntl.ioctl(master, 0x40045431, struct.pack("i", 0))  # TIOCSPTLCK
terminal = fcntl.ioctl(master, 0x5441, os.O_RDWR | os.O_NOCTTY)  # TIOCGPTPEER
os.setsid()
fcntl.ioctl(terminal, termios.TIOCSCTTY, 0)
held = terminal if sys.argv[3] == "terminal" else os.open("/dev/null", os.O_RDWR)
print("up", flush=True)
for descriptor in range(3):
    os.dup2(held, descriptor)
os.execvp("sleep", ["sleep", "60"])
"""
# The host's terminal, with nothing under its name: as ``bwrap --dev /dev``.
ON_HOSTS_TERMINAL = """
import fcntl, os, sys, termios
terminal = os.open(sys.argv[1], os.O_RDWR | os.O_NOCTTY)
os.setsid()
fcntl.ioctl(terminal, termios.TIOCSCTTY, 0)
print("up", flush=True)
for descriptor in range(3):
    os.dup2(terminal, descriptor)
os.execvp("unshare", ["unshare", "-Urm", "sh", "-c",
    "mount -t tmpfs none /dev/pts && exec sleep 60"])
"""


def ready(process: subprocess.Popen[str]) -> None:
    """Wait until the process is ``sleep``, or skip where the host forbids that."""
    assert process.stdout is not None
    process.stdout.readline()
    for _ in range(500):
        command = Path(f"/proc/{process.pid}/comm")
        if process.poll() is not None or not command.exists():
            pytest.skip("this host allows no user namespace with such a mount")
        if command.read_text() == "sleep\n":
            return
        time.sleep(0.01)
    pytest.fail("the process never became sleep")


@pytest.mark.skipif(shutil.which("unshare") is None, reason="needs unshare")
@pytest.mark.parametrize(
    ("mounted", "descriptors"),
    [("host", "terminal"), ("elsewhere", "terminal"), ("host", "redirected")],
)
def test_a_terminal_numbered_in_a_container_is_not_taken_for_the_hosts(
    tmp_path: Path, mounted: str, descriptors: str
) -> None:
    # In this PID namespace, as a container started with the host's is.
    at = "/dev/pts" if mounted == "host" else str(tmp_path)
    mount = f"mount -t devpts -o newinstance,ptmxmode=0666 devpts {at}"
    command = f'{mount} && exec "$@"'
    # The host's terminal of that number is this test's own. One it only found
    # there could be closed under it, as by a case in another pytest worker.
    controller, terminal = os.openpty()
    number = Path(os.ttyname(terminal)).name
    program = [sys.executable, "-c", ON_OWN_TERMINAL, at, number, descriptors]
    with subprocess.Popen(
        ["unshare", "-Urm", "sh", "-c", command, "sh", *program],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    ) as process:
        try:
            ready(process)
            assert process_terminal(process.pid) == ProcessUnobservable(
                process.pid, "isolated-terminal"
            )
        finally:
            process.kill()
            os.close(controller)
            os.close(terminal)


@pytest.mark.skipif(shutil.which("unshare") is None, reason="needs unshare")
def test_a_sandbox_that_hides_the_hosts_terminals_keeps_its_own() -> None:
    controller, terminal = os.openpty()
    path = os.ttyname(terminal)
    try:
        with subprocess.Popen(
            [sys.executable, "-c", ON_HOSTS_TERMINAL, path],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        ) as process:
            try:
                ready(process)
                observed = process_terminal(process.pid)
                assert isinstance(observed, ProcessTerminal)
                assert (observed.path, observed.foreground) == (path, True)
            finally:
                process.kill()
    finally:
        os.close(controller)
        os.close(terminal)


def test_a_terminal_whose_process_cannot_be_probed_is_unobservable() -> None:
    with patch("dashpot.sessions.processes.os.kill", side_effect=OSError):
        assert process_terminal(42) == ProcessUnobservable(42, "kill-failed")


def test_a_private_server_moves_only_the_dashboards_client(
    private_tmux: PrivateTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmux = private_tmux
    new_pane = ("-d", "-P", "-F", "#{pane_id} #{pane_pid}")
    dashboard = tmux.run("display-message", "-p", "-t", "dash", "#{pane_id}")
    beside = tmux.run("new-window", *new_pane, "-t", "dash", "exec sleep 600")
    tmux.run("new-session", "-d", "-s", "away", "exec sleep 600")
    away = tmux.run("new-window", *new_pane, "-t", "away", "exec sleep 600")
    tmux.run("new-session", "-d", "-s", "watched", "exec sleep 600")
    watched = tmux.run("new-window", *new_pane, "-t", "watched", "exec sleep 600")
    # The dashboard's client is in a session grouped with the one the other
    # client of the dashboard's windows is attached to.
    tmux.run("new-session", "-d", "-t", "dash", "-s", "twin")
    twin = tmux.attach("dash")
    other = tmux.attach("watched")
    # ``client_activity`` counts whole seconds, and the last one used moves.
    time.sleep(1.1)
    mine = tmux.attach("twin")
    before = tmux.shown()
    assert before[mine] == before[twin] == dashboard

    server_pid = tmux.run("display-message", "-p", "#{pid}")
    monkeypatch.setenv("TMUX", f"{tmux.socket},{server_pid},0")
    monkeypatch.setenv("TMUX_PANE", dashboard)
    show = tmux_pane_switcher(os.environ, 10)

    def run_in(created: str) -> tuple[str, AgentRun]:
        pane_id, pid = created.split(" ")
        observed = local_process_lookup(int(pid))
        assert isinstance(observed, ProcessPresent)
        return pane_id, session_run(
            process=RecordedHostProcess(
                pid=int(pid),
                started_at=observed.identity.started_at,
                pid_namespace=pid_namespace(),
            )
        )

    # Another window of the dashboard's grouped session.
    pane_id, run = run_in(beside)
    show(run)
    assert tmux.shown() == before | {mine: pane_id}

    tmux.run("select-window", "-t", "twin:0")
    assert tmux.shown() == before

    # A tmux session whose other window another client is looking at.
    _, run = run_in(watched)
    assert "another attached client" in refusal(show, run)
    assert tmux.shown() == before

    # A pane beside the one another client is zoomed on, in the same window.
    split = tmux.run("split-window", *new_pane, "-t", "watched:0", "exec sleep 600")
    tmux.run("resize-pane", "-Z", "-t", "watched:0")
    _, run = run_in(split)
    assert "another attached client" in refusal(show, run)
    assert tmux.shown() == before

    # The very pane another client is zoomed on can be shown to both.
    _, run = run_in(
        tmux.run("display-message", "-p", "-t", "watched:0", "#{pane_id} #{pane_pid}")
    )
    show(run)
    assert tmux.shown() == before | {mine: before[other]}
    zoomed = "#{window_zoomed_flag}"
    assert tmux.run("display-message", "-p", "-t", "watched:0", zoomed) == "1"
    tmux.run("switch-client", "-c", mine, "-t", "twin:0")
    assert tmux.shown() == before

    # A tmux session nobody is attached to.
    pane_id, run = run_in(away)
    show(run)
    assert tmux.shown() == before | {mine: pane_id}
    assert before[other] != pane_id

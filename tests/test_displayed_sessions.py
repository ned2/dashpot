"""Finding an OpenCode session's pane by its clients' Displayed-Session Records."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from dashpot.core.model import AgentRun, RecordedHostProcess
from dashpot.sessions.displayed_sessions import (
    displayed_sessions_directory,
    fresh_displayed_sessions,
)
from dashpot.sessions.processes import (
    ProcessIdentity,
    ProcessPresent,
    ProcessTerminal,
    ProcessUnobservable,
    pid_namespace,
)
from dashpot.sessions.session_panes import SessionPaneSwitcher
from factories import agent_run
from test_session_panes import FakeTmux, pane, refusal

STARTED = "Mon Dec 28 03:59:56 2026"
LATER = "Mon Dec 28 04:10:00 2026"
NO_RECORD = (
    "No OpenCode terminal reports showing this session. If one does, run "
    "`dashpot integrate opencode`"
)
IN_FRONT = ProcessTerminal(STARTED, "/dev/pts/7", True)
Terminals = Mapping[int, ProcessTerminal | ProcessUnobservable | None]


@pytest.fixture
def records(tmp_path: Path) -> Path:
    directory = tmp_path / "displayed-sessions"
    directory.mkdir()
    return directory


def displays(
    directory: Path,
    session: str = "ses_one",
    *,
    pid: int = 70,
    age: float = 0.2,
    **fields: object,
) -> Path:
    """Write one client's record, last touched ``age`` seconds ago."""
    record = {
        "version": 1,
        "pid": pid,
        "startedAt": STARTED,
        "pidNamespace": pid_namespace(),
        "sessionId": session,
        "rootSessionId": session,
    }
    path = directory / f"1-{pid}.json"
    path.write_text(json.dumps(record | fields))
    touched = time.time() - age
    os.utime(path, (touched, touched))
    return path


def opencode_run(session_id: str | None = "ses_one") -> AgentRun:
    host = RecordedHostProcess(pid=42, started_at=STARTED)
    return agent_run("work:one", harness="opencode").model_copy(
        update={"host_process": host, "session_id": session_id}
    )


def switcher(
    tmux: FakeTmux, records: Path, terminals: Terminals | None = None
) -> SessionPaneSwitcher:
    """A switcher that sees these clients' terminals, by pid.

    The Host Process answers as a ``--standalone`` client's private server
    would if it had the pane's own terminal, which must never matter.
    """
    seen = {42: IN_FRONT} | dict({70: IN_FRONT} if terminals is None else terminals)
    server = ProcessIdentity(
        42, 70, "opencode", STARTED, "opencode serve --stdio --port 0"
    )
    return SessionPaneSwitcher(
        "%0", 3, tmux, lambda _pid: ProcessPresent(server), seen.__getitem__, records
    )


def test_the_client_that_shows_the_session_leads_to_its_pane(records: Path) -> None:
    displays(records, "ses_other", pid=71)
    displays(records)
    tmux = FakeTmux([pane("%4", terminal="/dev/pts/70"), pane()])
    switcher(tmux, records)(opencode_run())
    assert tmux.switches == [("-c", "/dev/pts/1", "-t", "$0:@3.%5")]


def test_a_sub_agent_on_screen_leads_to_its_roots_pane(records: Path) -> None:
    displays(records, "ses_child", rootSessionId="ses_one")
    tmux = FakeTmux([pane()])
    switcher(tmux, records)(opencode_run())
    assert len(tmux.switches) == 1


@pytest.mark.parametrize(
    "terminal",
    [
        pytest.param(None, id="killed"),
        pytest.param(ProcessTerminal(LATER, "/dev/pts/7", True), id="reused-pid"),
        pytest.param(ProcessTerminal(STARTED, "/dev/pts/7", False), id="suspended"),
        pytest.param(ProcessTerminal(STARTED, None, False), id="no-terminal"),
    ],
)
def test_a_client_that_is_not_the_recorded_one_in_front_is_refused(
    records: Path, terminal: ProcessTerminal | None
) -> None:
    displays(records)
    tmux = FakeTmux([pane()])
    assert refusal(switcher(tmux, records, {70: terminal}), opencode_run()) == NO_RECORD
    assert not tmux.switches


@pytest.mark.parametrize("age", [2.5, 3600, -5])
def test_a_record_that_is_stale_or_dated_in_the_future_is_refused(
    records: Path, age: float
) -> None:
    # Its client is live and in front: it may only have failed to record that
    # it left the session, and to remove the record.
    displays(records, age=age)
    tmux = FakeTmux([pane()])
    assert refusal(switcher(tmux, records), opencode_run()) == NO_RECORD
    assert not tmux.switches


@pytest.mark.parametrize("session_id", ["ses_left", None])
def test_no_server_mode_falls_back_on_the_host_process(
    records: Path, session_id: str | None
) -> None:
    # A ``--standalone`` client that switched away: its private server still
    # hosts the session it left, and is still the client's child.
    displays(records, "ses_one")
    tmux = FakeTmux([pane()])
    message = refusal(switcher(tmux, records), opencode_run(session_id))
    assert message == NO_RECORD
    assert not tmux.switches


def test_without_any_record_the_refusal_names_the_integration(tmp_path: Path) -> None:
    show = switcher(FakeTmux([pane()]), tmp_path / "missing")
    assert refusal(show, opencode_run()) == NO_RECORD


@pytest.mark.parametrize(
    ("namespace", "terminal"),
    [
        ("pid:[1]", IN_FRONT),
        (pid_namespace(), ProcessUnobservable(70, "isolated-namespace")),
    ],
)
def test_a_client_that_cannot_be_observed_is_refused_and_says_why(
    records: Path,
    namespace: str | None,
    terminal: ProcessTerminal | ProcessUnobservable,
) -> None:
    displays(records, pidNamespace=namespace)
    tmux = FakeTmux([pane()])
    assert refusal(switcher(tmux, records, {70: terminal}), opencode_run()) == (
        "The OpenCode terminal that reports showing this session (pid 70) cannot be "
        "observed: isolated-namespace"
    )


def test_a_client_outside_this_tmux_server_is_refused_and_says_where(
    records: Path,
) -> None:
    displays(records)
    tmux = FakeTmux([pane(terminal="/dev/pts/8")])
    assert refusal(switcher(tmux, records), opencode_run()) == (
        "No pane on this tmux server shows the session: its OpenCode terminal is "
        "/dev/pts/7"
    )


def test_two_panes_on_one_clients_terminal_are_refused(records: Path) -> None:
    displays(records)
    tmux = FakeTmux([pane("%5"), pane("%6")])
    message = refusal(switcher(tmux, records), opencode_run())
    assert "More than one tmux pane reports" in message


SECOND = {70: IN_FRONT, 71: ProcessTerminal(STARTED, "/dev/pts/8", True)}


def test_of_several_terminals_the_one_in_the_dashboards_tmux_session_is_shown(
    records: Path,
) -> None:
    displays(records)
    displays(records, pid=71)
    tmux = FakeTmux(
        [
            pane("%4", session="$1", window="@2"),
            pane("%5", terminal="/dev/pts/8", session="$1"),
            pane("%5", terminal="/dev/pts/8", session="$0"),
        ]
    )
    switcher(tmux, records, SECOND)(opencode_run())
    assert tmux.switches == [("-c", "/dev/pts/1", "-t", "$0:@3.%5")]


@pytest.mark.parametrize("session", ["$0", "$1"])
def test_several_terminals_with_no_single_one_beside_the_dashboard_are_all_named(
    records: Path, session: str
) -> None:
    displays(records)
    displays(records, pid=71)
    tmux = FakeTmux(
        [
            pane("%4", session=session, label="2 0 my work"),
            pane("%5", terminal="/dev/pts/8", session=session, label="2 1 my work"),
        ]
    )
    assert refusal(switcher(tmux, records, SECOND), opencode_run()) == (
        "2 terminals show this session, and Dashpot cannot tell which one you "
        "want: my work:2.0, my work:2.1"
    )
    assert not tmux.switches


def test_a_terminal_in_no_pane_counts_among_several(records: Path) -> None:
    displays(records)
    displays(records, pid=71)
    show = switcher(FakeTmux([pane(session="$1")]), records, SECOND)
    assert refusal(show, opencode_run()) == (
        "2 terminals show this session, and Dashpot cannot tell which one you "
        "want: my work:2.0, /dev/pts/8"
    )
    tmux = FakeTmux([pane()])
    switcher(tmux, records, SECOND)(opencode_run())
    assert tmux.switches == [("-c", "/dev/pts/1", "-t", "$0:@3.%5")]


def test_a_second_terminal_that_is_no_longer_in_front_leaves_one(
    records: Path,
) -> None:
    displays(records)
    displays(records, pid=71)
    tmux = FakeTmux([pane(), pane("%6", terminal="/dev/pts/8")])
    stopped = ProcessTerminal(STARTED, "/dev/pts/8", False)
    switcher(tmux, records, {70: IN_FRONT, 71: stopped})(opencode_run())
    assert tmux.switches == [("-c", "/dev/pts/1", "-t", "$0:@3.%5")]


def replace(content: str) -> Callable[[Path], object]:
    return lambda path: path.write_text(content)


def link(path: Path) -> None:
    elsewhere = path.rename(path.with_name("elsewhere"))
    path.symlink_to(elsewhere)


def pipe(path: Path) -> None:
    path.unlink()
    os.mkfifo(path)


@pytest.mark.parametrize(
    "spoil",
    [
        pytest.param(replace("{"), id="not-json"),
        pytest.param(replace("[]"), id="not-an-object"),
        pytest.param(
            lambda path: path.write_text(path.read_text() + " " * 20_000),
            id="too-long",
        ),
        pytest.param(link, id="link"),
        pytest.param(pipe, id="pipe"),
        pytest.param(lambda path: path.chmod(0), id="unreadable"),
        pytest.param(lambda path: (path.unlink(), path.mkdir()), id="directory"),
    ],
)
def test_a_file_that_is_no_record_is_skipped(
    records: Path, spoil: Callable[[Path], object]
) -> None:
    if os.geteuid() == 0:
        pytest.skip("root reads any file")
    displays(records, "ses_other", pid=71)
    spoil(displays(records))
    (record,) = fresh_displayed_sessions(records)
    assert record.session_id == "ses_other"


@pytest.mark.parametrize(
    "fields",
    [
        {"version": 2},
        {"pid": 0},
        {"pid": 2**31},
        {"pid": "70"},
        {"startedAt": ""},
        {"pidNamespace": 1},
        {"sessionId": None},
        {"rootSessionId": ""},
    ],
)
def test_a_malformed_record_is_skipped(
    records: Path, fields: Mapping[str, object]
) -> None:
    displays(records, pid=70)
    (records / "1-70.json").write_text(
        json.dumps(json.loads((records / "1-70.json").read_text()) | dict(fields))
    )
    assert fresh_displayed_sessions(records) == ()


def test_a_field_a_newer_plugin_adds_is_kept_from_no_one(records: Path) -> None:
    displays(records, title="later")
    (record,) = fresh_displayed_sessions(records)
    assert record.retained == {"title": "later"}


@pytest.mark.skipif(os.geteuid() == 0, reason="root lists any directory")
def test_a_directory_that_cannot_be_listed_is_named(records: Path) -> None:
    records.chmod(0)
    try:
        message = refusal(switcher(FakeTmux([pane()]), records), opencode_run())
    finally:
        records.chmod(0o700)
    assert message.startswith("Cannot read which session each OpenCode terminal shows")


def test_records_are_kept_in_dashpots_machine_local_state(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert displayed_sessions_directory() == tmp_path / "dashpot/displayed-sessions"

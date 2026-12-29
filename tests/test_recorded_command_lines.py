"""No file Dashpot writes holds the text of a Host Process's command line (#854).

A harness can be started with a secret among its arguments, as in ``claude
--settings '{"env":{"GH_TOKEN":"…"}}'``. A hook record keeps of a command line
only whether the process is the managed Codex daemon, as fixed words
(ADR 0239). Each test starts from a command line that holds a made-up secret,
publishes through the hook, and searches every file under the state
directories, or writes a record as an older Dashpot did and reads it back.
"""

from __future__ import annotations

import functools
import io
import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dashpot import hook
from dashpot.core.event_log import EventLogDestination
from dashpot.core.harness_names import Harness
from dashpot.event_logs import LEVEL_VARIABLE
from dashpot.sessions.agent_runs import observe_agent_runs
from dashpot.sessions.deferred_end import DeferredEnd, settler_command
from dashpot.sessions.harnesses import (
    CODEX_MANAGED_DAEMON_ARGUMENTS,
    is_codex_managed_daemon,
)
from dashpot.sessions.hook_publish import HookPublication, publish_hook_event
from dashpot.sessions.hook_records import (
    HookRecordStore,
    read_stored_record,
    session_directory,
    state_directory,
    subagents_hosted_by,
)
from dashpot.sessions.processes import (
    ProcessIdentity,
    ProcessLookup,
    SessionProcessRecord,
)
from dashpot.sessions.work import (
    forget_named_subagents,
    forget_session_subagents,
    start_issue_work,
    stop_issue_work,
)
from dashpot.sessions.work_store import WorkStore
from dashpot.sessions.worker_assignments import assign_worker
from factories import CLAUDE, CODEX, hook_record_document
from helpers import table_lookup, written_events
from test_opencode import CHILD, ROOT, SERVER, Server
from test_work import (
    CLAUDE_ENVIRON,
    CLAUDE_SESSION,
    CODEX_ENVIRON,
    CODEX_SESSION,
    repository,
    target,
)

SECRET = "made-up-secret-4f1c"
SETTINGS = f'{{"env":{{"GH_TOKEN":"{SECRET}"}}}}'
VERSIONED = "/home/example/.local/share/claude/versions/2.1.358"
WORKER = "a1b2c3d4e5f607182"
SECOND_WORKER = "a1b2c3d4e5f607183"
SHELL_PID = 10
ENVIRONS = {"claude-code": CLAUDE_ENVIRON, "codex": CODEX_ENVIRON}
SESSIONS = {"claude-code": CLAUDE_SESSION, "codex": CODEX_SESSION}

DAEMON = replace(
    CODEX,
    arguments="/home/example/.codex/bin/codex app-server --remote-control "
    f"-c shell_environment_policy.set.GH_TOKEN={SECRET} --listen unix:// "
    "--managed-daemon",
)
# Each shape measured for a harness's Host Process or a process beside it, with
# a secret among its arguments wherever its harness lets one be.
SHAPES = {
    "codex-managed-daemon": DAEMON,
    "codex-app-server": replace(
        CODEX,
        arguments=f"codex app-server --listen=ws://user:{SECRET}@127.0.0.1:1",
    ),
    "codex-terminal": replace(
        CODEX, arguments=f"codex -c shell_environment_policy.set.GH_TOKEN={SECRET}"
    ),
    "codex-prompt-of-known-words": replace(
        CODEX, arguments=f"codex exec why does app-server --managed-daemon {SECRET}"
    ),
    "codex-sandbox-wrapper": replace(
        CODEX, arguments=f"codex-linux-sandbox -- env GH_TOKEN={SECRET} codex"
    ),
    "claude-print": replace(CLAUDE, arguments=f"claude -p --settings {SETTINGS} hi"),
    "claude-spare": replace(
        CLAUDE,
        command="2.1.358",
        arguments=f"claude bg-spare --bg-spare /tmp/{SECRET}/1.claim.sock",
    ),
    "claude-spawned-worker": replace(
        CLAUDE,
        command="2.1.358",
        arguments=f"{VERSIONED} --session-id {CLAUDE_SESSION} --settings {SETTINGS}",
    ),
    "claude-respawned-worker": replace(
        CLAUDE,
        command="2.1.358",
        arguments=f"{VERSIONED} --resume /home/example/s.jsonl --settings={SETTINGS}",
    ),
    "claude-pty-host": replace(
        CLAUDE,
        command="2.1.358",
        arguments="claude bg-pty-host --bg-pty-host /tmp/1.sock 200 50 -- "
        f"{VERSIONED} --session-id {CLAUDE_SESSION} --settings {SETTINGS}",
    ),
    "opencode-shared-service": replace(
        SERVER, arguments=f"/home/{SECRET}/opencode serve --service"
    ),
    "opencode-standalone": replace(
        SERVER, arguments=f"/home/{SECRET}/opencode serve --stdio --port 0"
    ),
}
# The processes a harness's own hook can record as its Host Process.
HOSTS: list[tuple[Harness, str]] = [
    ("codex", "codex-managed-daemon"),
    ("codex", "codex-app-server"),
    ("codex", "codex-terminal"),
    ("codex", "codex-prompt-of-known-words"),
    ("claude-code", "claude-print"),
    ("claude-code", "claude-spare"),
    ("claude-code", "claude-spawned-worker"),
    ("claude-code", "claude-respawned-worker"),
]


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


@pytest.fixture(autouse=True)
def _below_a_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every publisher run below the shell ``SHELL_PID``."""
    monkeypatch.setattr("dashpot.sessions.processes.os.getppid", lambda: SHELL_PID)


def running(host: ProcessIdentity, *beside: ProcessIdentity) -> ProcessLookup:
    """A process table whose shell is ``host``'s child, with ``beside`` running too."""
    shell = ProcessIdentity(SHELL_PID, host.pid, "bash", host.started_at)
    return table_lookup({one.pid: one for one in (shell, host, *beside)})


def holding(text: str, *directories: Path) -> list[Path]:
    """Every file under ``directories`` that holds ``text``."""
    return [
        path
        for directory in directories
        for path in sorted(directory.rglob("*"))
        if path.is_file() and text.encode() in path.read_bytes()
    ]


def stored(at: Path, session: str) -> dict[str, Any]:
    """The session's hook record in ``at``'s store."""
    return json.loads((session_directory(at) / f"{session}.json").read_text())


def older_record(at: Path, session: str, **fields: Any) -> Path:
    """Write a hook record at ``at`` as a Dashpot before ADR 0239 did, and its path."""
    path = session_directory(at) / f"{session}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(hook_record_document(at, session) | fields))
    assert holding(SECRET, path.parent) == [path]
    return path


@pytest.mark.parametrize(("harness", "shape"), HOSTS, ids=[shape for _, shape in HOSTS])
def test_no_file_holds_a_secret_a_harness_was_started_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: Harness, shape: str
) -> None:
    monkeypatch.setenv(LEVEL_VARIABLE, "full")
    host = SHAPES[shape]
    # The same session goes on in a second process of the same shape, so the
    # first one's Sub-agent is tagged with the process that runs it (ADR 0107).
    second = replace(host, pid=host.pid + 1, started_at="Tue Aug 25 03:00:00 2026")
    root = repository(tmp_path / "repo").resolve()
    events = tmp_path / "events"
    ends: list[DeferredEnd] = []
    main: Callable[..., int] = {
        "codex": hook.main,
        "claude-code": hook.claude_code_main,
    }[harness]

    def publish(event: str, by: ProcessIdentity, **fields: str) -> None:
        lookup = running(by, host, second)
        monkeypatch.setattr(
            hook,
            "publish_hook_event",
            functools.partial(publish_hook_event, lookup=lookup, settle=ends.append),
        )
        payload = {
            "session_id": SESSIONS[harness],
            "cwd": str(root),
            "hook_event_name": event,
            **fields,
        }
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        assert main(event_log=EventLogDestination(events)) == 0
        assert holding(SECRET, tmp_path) == []

    publish("SessionStart", host, source="startup")
    start_issue_work(
        root, "build-observer", lookup=running(host), environ=ENVIRONS[harness]
    )
    publish("UserPromptSubmit", host)
    publish("SubagentStart", host, agent_id=WORKER)
    assign_worker(
        root,
        "build-observer",
        WORKER,
        root,
        lookup=running(host),
        environ=ENVIRONS[harness],
    )
    publish("Stop", host)
    publish("UserPromptSubmit", second)
    record = stored(root, SESSIONS[harness])
    assert record["sessionProcess"]["pid"] == second.pid
    assert record["subagentProcesses"][WORKER]["pid"] == host.pid
    publish("SessionEnd", second)

    # What is left of the run, the record and the log was searched, not absent.
    assert holding("build-observer", session_directory(root).parent)
    assert written_events(events, "hook.outcome")
    # The run is the first process's, so the second's end defers nothing.
    assert ends == []
    assert holding(SECRET, tmp_path) == []


@pytest.mark.parametrize(
    ("harness", "shape"),
    [
        ("codex", "codex-managed-daemon"),
        ("claude-code", "claude-spare"),
        ("claude-code", "claude-spawned-worker"),
        ("claude-code", "claude-respawned-worker"),
    ],
)
def test_a_deferred_end_carries_no_secret_its_host_process_was_started_with(
    tmp_path: Path, harness: Harness, shape: str
) -> None:
    host = SHAPES[shape]
    root = repository(tmp_path / "repo").resolve()
    ends: list[DeferredEnd] = []

    def publish(event: str) -> HookPublication:
        payload = {
            "session_id": SESSIONS[harness],
            "cwd": str(root),
            "hook_event_name": event,
        }
        return publish_hook_event(
            payload,
            process=host,
            harness=harness,
            lookup=running(host),
            settle=ends.append,
        )

    publish("SessionStart")
    start_issue_work(
        root, "build-observer", lookup=running(host), environ=ENVIRONS[harness]
    )
    assert publish("SessionEnd").work == "deferred"

    # The settler's command line is what carries the deferred end.
    (deferred,) = ends
    assert SECRET not in " ".join(settler_command(deferred))
    assert holding(SECRET, tmp_path) == []


@pytest.mark.parametrize("state", ["claimed", "unclaimed"])
def test_an_observation_removes_a_gone_older_record_once_no_run_needs_it(
    tmp_path: Path, state: str
) -> None:
    root = repository(tmp_path / "repo").resolve()
    host = SHAPES["codex-terminal"]
    publish_hook_event(
        {"session_id": CODEX_SESSION, "cwd": str(root), "hook_event_name": "Stop"},
        process=host,
        lookup=running(host),
    )
    start_issue_work(
        root, "build-observer", lookup=running(host), environ=CODEX_ENVIRON
    )
    path = older_record(root, CODEX_SESSION, sessionProcess=host.as_record())
    gone = table_lookup({})
    if state == "unclaimed":
        (work,) = WorkStore(root).active()[0]
        stop_issue_work(root, session_key=work.session_key, lookup=gone)

    observe_agent_runs({"project:test": [target(root)]}, state_directory(), lookup=gone)

    # An Orphaned Agent Run keeps the record, as the installation guide says.
    assert path.exists() == (state == "claimed")


@pytest.mark.parametrize("shape", ["opencode-shared-service", "opencode-standalone"])
def test_no_file_holds_a_secret_an_opencode_server_was_started_with(
    tmp_path: Path, shape: str
) -> None:
    root = repository(tmp_path / "repo").resolve()
    host = SHAPES[shape]
    server = Server(running(host), host=host)

    server.register(root)
    assert server.turn(root) == "accepted"
    assert server.turn(root, CHILD, root=ROOT) == "accepted"
    assert server.unobserved(root) == "accepted"

    record = stored(root, ROOT)
    assert record["sessionProcess"]["pid"] == host.pid
    assert record["liveSubagents"] == [CHILD]
    assert holding(SECRET, tmp_path) == []


@pytest.mark.parametrize("shape", SHAPES)
def test_a_record_read_back_answers_as_the_observed_process_does(
    tmp_path: Path, shape: str
) -> None:
    process = SHAPES[shape]
    root = repository(tmp_path / "repo").resolve()
    publish_hook_event(
        {"session_id": CODEX_SESSION, "cwd": str(root), "hook_event_name": "Stop"},
        process=process,
        lookup=running(process),
    )

    record = stored(root, CODEX_SESSION)
    read = read_stored_record(record).session_process
    assert read is not None
    assert read.identity.key == process.key
    assert is_codex_managed_daemon(read.identity) == is_codex_managed_daemon(process)
    # Everything but the command line is kept, in the shape older ones read.
    kept = {k: v for k, v in process.as_record().items() if k != "arguments"}
    if is_codex_managed_daemon(process):
        kept["arguments"] = CODEX_MANAGED_DAEMON_ARGUMENTS
    assert record["sessionProcess"] == kept
    # Writing what was read back changes nothing more.
    HookRecordStore(session_directory(root)).replace(CODEX_SESSION, record)
    assert stored(root, CODEX_SESSION) == record


def test_the_kept_words_are_those_the_managed_daemon_is_known_by() -> None:
    assert is_codex_managed_daemon(
        replace(CODEX, arguments=CODEX_MANAGED_DAEMON_ARGUMENTS)
    )


@pytest.mark.parametrize("shape", ["codex-managed-daemon", "codex-terminal"])
def test_an_older_record_loses_its_command_lines_at_the_sessions_next_event(
    tmp_path: Path, shape: str
) -> None:
    root = repository(tmp_path / "repo").resolve()
    host = SHAPES[shape]
    other = replace(DAEMON, pid=4343)
    older_record(
        root,
        CODEX_SESSION,
        sessionProcess=host.as_record(),
        liveSubagents=[WORKER, SECOND_WORKER],
        subagentProcesses={SECOND_WORKER: other.as_record()},
    )

    publish_hook_event(
        {"session_id": CODEX_SESSION, "cwd": str(root), "hook_event_name": "Stop"},
        process=host,
        lookup=running(host, other),
    )

    record = read_stored_record(stored(root, CODEX_SESSION))
    assert holding(SECRET, tmp_path) == []
    # The process is still the same one, so each Sub-agent is still its own's.
    assert subagents_hosted_by(record, SessionProcessRecord.of(host)) == [WORKER]
    assert subagents_hosted_by(record, SessionProcessRecord.of(other)) == [
        SECOND_WORKER
    ]
    tagged = record.subagent_processes[SECOND_WORKER]
    assert tagged is not None
    assert is_codex_managed_daemon(tagged.identity)


@pytest.mark.parametrize("state", ["running", "ended"])
def test_forgetting_a_sub_agent_takes_the_command_lines_of_an_older_record(
    tmp_path: Path, state: str
) -> None:
    root = repository(tmp_path / "repo").resolve()
    unreadable = {**DAEMON.as_record(), "pid": 0}
    older_record(
        root,
        CODEX_SESSION,
        state=state,
        sessionProcess=DAEMON.as_record(),
        liveSubagents=[WORKER, SECOND_WORKER],
        subagentProcesses={SECOND_WORKER: unreadable},
        fieldOfANewerDashpot="kept",
    )

    forget_named_subagents(root, CODEX_SESSION, [WORKER], harness="codex")

    record = stored(root, CODEX_SESSION)
    assert holding(SECRET, tmp_path) == []
    assert record["liveSubagents"] == [SECOND_WORKER]
    assert record["fieldOfANewerDashpot"] == "kept"
    # The entry nothing can read is still recorded unreadably (ADR 0225).
    assert record["subagentProcesses"][SECOND_WORKER]["pid"] == 0
    assert read_stored_record(record).unreadable_subagent_hosts == [SECOND_WORKER]


def test_an_emptied_older_record_of_an_unreadable_process_loses_its_command_line(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    path = older_record(
        root,
        CODEX_SESSION,
        state="ended",
        sessionProcess={**DAEMON.as_record(), "pid": 0},
        liveSubagents=[WORKER],
    )

    forget_session_subagents(root, CODEX_SESSION, harness="codex")

    # It stays for observation to prune, as it names no process (ADR 0230).
    assert json.loads(path.read_text())["liveSubagents"] == []
    assert holding(SECRET, tmp_path) == []


def test_an_opencode_server_that_stops_observing_takes_an_older_records_command_line(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    host = SHAPES["opencode-shared-service"]
    server = Server(running(host), host=host)
    server.register(root)
    assert server.turn(root) == "accepted"
    older = stored(root, ROOT) | {"sessionProcess": host.as_record()}
    (session_directory(root) / f"{ROOT}.json").write_text(json.dumps(older))

    assert server.unobserved(root) == "accepted"

    record = stored(root, ROOT)
    assert record["sessionProcessUnobservable"] == "opencode-no-live-instance"
    assert holding(SECRET, tmp_path) == []


def test_arguments_no_dashpot_wrote_leave_a_host_process_unreadable(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    listed = {**CODEX.as_record(), "arguments": ["codex"]}
    older_record(
        root,
        CODEX_SESSION,
        sessionProcess=DAEMON.as_record(),
        liveSubagents=[WORKER, SECOND_WORKER],
        subagentProcesses={SECOND_WORKER: listed},
    )

    forget_named_subagents(root, CODEX_SESSION, [WORKER], harness="codex")

    record = read_stored_record(stored(root, CODEX_SESSION))
    assert record.unreadable_subagent_hosts == [SECOND_WORKER]


def test_a_diagnostic_about_a_malformed_process_does_not_quote_its_command_line(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    malformed = {**DAEMON.as_record(), "startedAt": None}
    older_record(root, CODEX_SESSION, sessionProcess=malformed)

    runs, diagnostics = observe_agent_runs(
        {"project:test": [target(root)]}, state_directory(), lookup=running(DAEMON)
    )

    assert len(runs) == 1
    assert "sessionProcess" in " ".join(one.message for one in diagnostics)
    assert SECRET not in f"{runs}{diagnostics}"

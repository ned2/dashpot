"""OpenCode v2 sessions through the shared runtime model (ADR 0090).

Each scenario follows what the #393 and #405 experiments measured at
OpenCode 2.0.22 (``scripts/experiments/opencode-393`` and ``-405``): one
server runs the plugin's helper and every shell as its direct children
(at 2.6.7 a shell runs under the server's ``opencode-pty`` child instead),
every session event carries the session's durable sequence, a child
session names its ``parentID`` and a fork names none, and a move keeps a
session's identity and server. The plugin's requests are driven through
``publish_opencode`` with a fake process lookup.
"""

from __future__ import annotations

import functools
import io
import json
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dashpot import hook
from dashpot.core.diagnostics import Diagnostic
from dashpot.core.event_log import EventLogDestination
from dashpot.core.harness_names import Harness
from dashpot.event_logs import LEVEL_VARIABLE
from dashpot.repository.cleanup.obstacles import assess_worktree_occupancy
from dashpot.sessions import opencode_publish
from dashpot.sessions.agent_runs import observe_agent_runs
from dashpot.sessions.hook_records import (
    HookRecord,
    project_session_store,
    session_directory,
    state_directory,
)
from dashpot.sessions.hook_scan import (
    reachable_hook_stores,
    sessions_with_live_subagents,
)
from dashpot.sessions.integrate import (
    IntegrationEnvironment,
    diagnostics,
    integration_status,
)
from dashpot.sessions.opencode_publish import (
    OpenCodeOutcome,
    parse_request,
    publish_opencode,
)
from dashpot.sessions.opencode_publisher_records import PublisherStore
from dashpot.sessions.orphaned_runs import OrphanedRun
from dashpot.sessions.processes import (
    ProcessAbsent,
    ProcessIdentity,
    ProcessLookup,
    ProcessObservation,
    ProcessPresent,
    ProcessUnobservable,
)
from dashpot.sessions.session_identity import IssueWorkError
from dashpot.sessions.work import (
    relocate_issue_work,
    show_issue_work,
    start_issue_work,
    stop_issue_work,
)
from dashpot.sessions.work_store import WorkStore
from factories import CLAUDE, CODEX, hook_record, hook_record_document
from helpers import table_lookup, unobservable, written_events
from test_work import (
    CLAUDE_ENVIRON,
    CLAUDE_SESSION,
    CODEX_ENVIRON,
    CODEX_SESSION,
    linked_worktree,
    repository,
    target,
)

SHELL_PID = 10
SERVER = ProcessIdentity(
    4100,
    1,
    "opencode",
    "Thu Oct 01 09:00:00 2026",
    "/home/person/.opencode/bin/opencode serve --service",
)
# The same sessions' server after a TUI of another release replaced it.
REPLACEMENT = ProcessIdentity(
    4300, 1, "opencode", "Thu Oct 01 10:00:00 2026", SERVER.arguments
)
# The daemon a server runs its shells under, as the retained 2.6.7 trace
# recorded it (``issue-163-opencode-2.6.7-trace.jsonl``).
SHELL_DAEMON = ProcessIdentity(
    4110,
    4100,
    "opencode-pty",
    "Thu Oct 01 09:00:05 2026",
    "/home/person/.cache/opencode/bin/opencode-pty/0.6.1-601fc891dd061e87/"
    "opencode-pty daemon --runtime-dir /home/person/.local/state/opencode/pty "
    "--name ef66d0ad-875b-4378-859b-97c7b50dc297",
)
# The shared service as OpenCode Desktop starts it, and the window that does,
# which Desktop's Linux package installs as ``/usr/bin/opencode``. Read from the
# 2.7.0 source, not recorded from a run.
DESKTOP_WINDOW = ProcessIdentity(
    4500, 1, "opencode", "Thu Oct 01 09:00:00 2026", "/usr/bin/opencode"
)
DESKTOP_SERVER = ProcessIdentity(
    4510,
    4500,
    "opencode-cli",
    "Thu Oct 01 09:00:05 2026",
    "/home/person/.local/share/rune-opencode.stable/cli/2.7.0-x64-0a1b2c3d4e5f/"
    "opencode-cli serve --service",
)
ROOT = "ses_f05e57dcaffegJ87K4r5rjvjSs"
CHILD = "ses_f05e56ef6ffevvmI30laCCAoGe"
FORK = "ses_f05e56a73ffeklp3IYeT79oPjQ"
GENERATION = "d7e54b7b-45ab-41b5-9501-898464014ae4"


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


@pytest.fixture
def below(monkeypatch: pytest.MonkeyPatch) -> Callable[..., ProcessLookup]:
    """Build a lookup whose ancestry walk meets ``hosts`` above a shell, nearest first.

    The helper and every shell are direct children of the server, as at
    2.0.22, unless a test names ``SHELL_DAEMON`` first; every PID not named
    is gone.
    """
    monkeypatch.setattr("dashpot.sessions.processes.os.getppid", lambda: SHELL_PID)

    def lookup(*hosts: ProcessIdentity) -> ProcessLookup:
        chain: list[ProcessIdentity] = []
        for host, above in zip(hosts, (*hosts[1:], None), strict=True):
            chain.append(
                ProcessIdentity(
                    host.pid,
                    above.pid if above is not None else 1,
                    host.command,
                    host.started_at,
                    host.arguments,
                )
            )
        shell = ProcessIdentity(SHELL_PID, hosts[0].pid, "bash", hosts[0].started_at)
        return table_lookup({process.pid: process for process in (shell, *chain)})

    return lookup


class Server:
    """One OpenCode server's plugin registry, as its helper receives requests.

    Each session's events carry the next durable sequence unless a test names
    one, as OpenCode's own envelope does.
    """

    def __init__(self, lookup: ProcessLookup, host: ProcessIdentity = SERVER) -> None:
        self.lookup = lookup
        self.host = host
        self.sequences: dict[str, int] = {}
        self.events = 0

    def send(self, kind: str, **fields: Any) -> OpenCodeOutcome:
        wire = {
            "protocol": 2,
            "kind": kind,
            "generation": GENERATION,
            "pid": self.host.pid,
            "deadlineMs": 3000,
            **fields,
        }
        return publish_opencode(parse_request(json.dumps(wire)), self.lookup)

    def register(self, location: Path) -> dict[str, Any]:
        return answer(self.send("register", location=str(location)))

    def event(
        self,
        kind: str,
        at: Path,
        session: str = ROOT,
        *,
        root: str | None = None,
        sequence: int | None = None,
        reason: str | None = None,
        to: Path | None = None,
    ) -> OpenCodeOutcome:
        if sequence is None:
            sequence = self.sequences.get(session, -1) + 1
        self.sequences[session] = max(sequence, self.sequences.get(session, -1))
        self.events += 1
        event: dict[str, Any] = {
            "id": f"evt_{self.events:04d}",
            "type": f"session.{kind}",
            "sequence": sequence,
        }
        if reason is not None:
            event["reason"] = reason
        if to is not None:
            event["to"] = str(to)
        return self.send(
            "event",
            session={"id": session, "root": root or session, "location": str(at)},
            event=event,
        )

    def turn(self, at: Path, session: str = ROOT, **options: Any) -> str:
        return self.event("execution.started", at, session, **options).result

    def finish(self, at: Path, session: str = ROOT, **options: Any) -> str:
        return self.event("execution.succeeded", at, session, **options).result

    def asked(
        self,
        at: Path,
        request: str = "per_one",
        session: str = ROOT,
        *,
        root: str | None = None,
        kind: str = "asked",
    ) -> OpenCodeOutcome:
        """Open a permission ask, whose event carries no durable sequence."""
        self.events += 1
        return self.send(
            "event",
            session={"id": session, "root": root or session, "location": str(at)},
            event={
                "id": f"evt_{self.events:04d}",
                "type": f"permission.{kind}",
                "request": request,
            },
        )

    def replied(
        self, at: Path, request: str = "per_one", session: str = ROOT, **options: Any
    ) -> OpenCodeOutcome:
        """Answer a permission ask, whichever way."""
        return self.asked(at, request, session, kind="replied", **options)

    def gone(self, at: Path, session: str = ROOT, root: str | None = None) -> str:
        return self.send(
            "gone",
            session={"id": session, "root": root or session, "location": str(at)},
        ).result

    def busy(self, at: Path, session: str = ROOT) -> OpenCodeOutcome:
        """Catch up a root the plugin found running when it loaded."""
        return self.send(
            "busy", session={"id": session, "root": session, "location": str(at)}
        )

    def ended(
        self, at: Path, session: str = ROOT, root: str | None = None
    ) -> OpenCodeOutcome:
        """End a turn whose end no instance of the plugin received."""
        return self.send(
            "ended",
            session={"id": session, "root": root or session, "location": str(at)},
        )

    def missed_move(self, at: Path, to: Path, session: str = ROOT) -> OpenCodeOutcome:
        """Say where a root moved while no instance of the plugin was loaded."""
        return self.send(
            "moved",
            session={"id": session, "root": session, "location": str(at)},
            to=str(to),
        )

    def orphaned(self, at: Path, session: str = ROOT) -> OpenCodeOutcome:
        """Ask whether a root this server takes up has an Orphaned Agent Run."""
        return self.send(
            "orphaned", session={"id": session, "root": session, "location": str(at)}
        )

    def unobserved(self, *locations: Path) -> str:
        return self.send(
            "unobserved", locations=[str(location) for location in locations]
        ).result

    def claim(self, session: str = ROOT) -> dict[str, str]:
        """The environment OpenCode and the plugin give a model's shell."""
        return {
            "OPENCODE_SESSION_ID": session,
            "OPENCODE": "1",
            "DASHPOT_OPENCODE_PID": str(self.host.pid),
        }


def answer(outcome: OpenCodeOutcome) -> dict[str, Any]:
    """The acknowledgment as the plugin reads it from the helper's stdout."""
    return json.loads(outcome.acknowledgment.wire())


def record(at: Path, session: str = ROOT) -> dict[str, Any] | None:
    """The session's hook record in the Project-local store, if there is one."""
    path = session_directory(at) / f"{session}.json"
    return json.loads(path.read_text()) if path.is_file() else None


def observed(
    at: Path, lookup: ProcessLookup, *others: Path
) -> tuple[list[Any], list[Diagnostic]]:
    """Observe the Project at ``at``, beside a Project at each of ``others``."""
    targets = {"project:test": [target(at)]}
    targets.update({f"project:{path.name}": [target(path)] for path in others})
    return observe_agent_runs(targets, state_directory(), lookup=lookup)


def runs(at: Path, lookup: ProcessLookup) -> list[Any]:
    return observed(at, lookup)[0]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return repository(tmp_path / "repo").resolve()


@pytest.fixture
def server(below: Callable[..., ProcessLookup]) -> Server:
    return Server(below(SERVER))


# --- The Host Process and the request -----------------------------------------


def test_a_helper_that_is_not_the_servers_child_publishes_nothing(
    project: Path, below: Callable[..., ProcessLookup]
) -> None:
    elsewhere = Server(below(CODEX), host=SERVER)
    impostor = Server(below(SERVER), host=REPLACEMENT)

    assert answer(elsewhere.event("created", project)) == {
        "result": "rejected",
        "reason": "host-process-not-found",
    }
    assert answer(impostor.event("created", project)) == {
        "result": "rejected",
        "reason": "host-process-not-corroborated",
    }
    assert record(project) is None


def test_a_server_the_npm_install_names_opencode_exe_is_the_host_process(
    project: Path, below: Callable[..., ProcessLookup]
) -> None:
    npm = ProcessIdentity(
        4400, 1, "/usr/lib/node_modules/opencode/bin/opencode.exe", "now", "serve"
    )

    assert Server(below(npm), host=npm).turn(project) == "accepted"


@pytest.mark.parametrize(
    "ancestry",
    [
        pytest.param((DESKTOP_SERVER, DESKTOP_WINDOW), id="desktop-running"),
        pytest.param((DESKTOP_SERVER,), id="desktop-quit"),
    ],
)
def test_the_server_opencode_desktop_starts_is_the_host_process(
    project: Path,
    below: Callable[..., ProcessLookup],
    ancestry: tuple[ProcessIdentity, ...],
) -> None:
    server = Server(below(*ancestry), host=DESKTOP_SERVER)

    assert server.turn(project) == "accepted"

    (run,) = runs(project, server.lookup)
    assert (run.harness, run.state) == ("opencode", "running")
    # The window is named as a server is, but stands above the real one.
    stored = record(project)
    assert stored is not None
    assert stored["sessionProcess"]["pid"] == DESKTOP_SERVER.pid


@pytest.mark.parametrize(
    "fields",
    [
        pytest.param({"protocol": 1}, id="protocol-1"),
        pytest.param({"kind": "register"}, id="register-without-location"),
        pytest.param({"kind": "gone"}, id="gone-without-session"),
        pytest.param({"kind": "busy"}, id="busy-without-session"),
        pytest.param(
            {"kind": "busy", "session": {"id": CHILD, "root": ROOT, "location": "/"}},
            id="busy-child",
        ),
        pytest.param({"kind": "orphaned"}, id="orphaned-without-session"),
        pytest.param(
            {
                "kind": "orphaned",
                "session": {"id": CHILD, "root": ROOT, "location": "/"},
            },
            id="orphaned-child",
        ),
        # As an older helper reads a request of a kind only a newer plugin knows.
        pytest.param({"kind": "later-kind"}, id="unknown-kind"),
        pytest.param({"kind": "ended"}, id="missed-end-without-session"),
        pytest.param({"kind": "moved", "to": "/"}, id="missed-move-without-session"),
        pytest.param(
            {"kind": "moved", "session": {"id": ROOT, "root": ROOT, "location": "/"}},
            id="missed-move-without-destination",
        ),
        pytest.param(
            {
                "kind": "moved",
                "session": {"id": CHILD, "root": ROOT, "location": "/"},
                "to": "/",
            },
            id="missed-move-child",
        ),
        pytest.param(
            {"kind": "event", "session": {"id": ROOT, "root": ROOT, "location": "/"}},
            id="event-without-event",
        ),
        pytest.param(
            {
                "kind": "event",
                "session": {"id": ROOT, "root": ROOT, "location": "/"},
                "event": {"id": "evt_1", "type": "session.moved", "sequence": 1},
            },
            id="move-without-destination",
        ),
        pytest.param(
            {
                "kind": "event",
                "session": {"id": ROOT, "root": ROOT, "location": "/"},
                "event": {
                    "id": "evt_1",
                    "type": "session.created",
                    "sequence": 1,
                    "to": "/",
                },
            },
            id="destination-without-move",
        ),
        pytest.param(
            {
                "kind": "event",
                "session": {"id": ROOT, "root": ROOT, "location": "/"},
                "event": {"id": "evt_1", "type": "session.status", "sequence": 1},
            },
            id="v1-status",
        ),
    ],
)
def test_a_malformed_plugin_request_is_refused(fields: dict[str, Any]) -> None:
    wire = {
        "protocol": 2,
        "kind": "unobserved",
        "generation": GENERATION,
        "pid": SERVER.pid,
        "deadlineMs": 3000,
        **fields,
    }

    with pytest.raises(ValueError, match="OpenCode plugin request"):
        parse_request(json.dumps(wire))


# --- A root session's activity ----------------------------------------------


def test_a_root_sessions_executions_are_its_turns(
    project: Path, server: Server
) -> None:
    created = server.event("created", project)
    assert created.written == ("SessionStart",)

    assert server.turn(project) == "accepted"
    running = record(project)
    assert running is not None
    assert (running["harness"], running["state"], running["event"]) == (
        "opencode",
        "running",
        "UserPromptSubmit",
    )
    assert running["sessionProcess"]["pid"] == SERVER.pid

    assert server.finish(project) == "accepted"
    waiting = record(project)
    assert waiting is not None
    assert (waiting["state"], waiting["event"]) == ("waiting", "Stop")


@pytest.mark.parametrize("kind", ["created", "forked"])
def test_a_root_created_or_forked_waits_for_its_first_execution(
    project: Path, server: Server, kind: str
) -> None:
    # Nothing has run in it yet: an idle fork, as #448 measured, never runs
    # (ADR 0106).
    begun = server.event(kind, project)

    assert begun.written == ("SessionStart",)
    waiting = record(project)
    assert waiting is not None
    assert (waiting["state"], waiting["turnStartedAt"]) == ("waiting", None)
    assert server.turn(project) == "accepted"
    running = record(project)
    assert running is not None
    assert running["state"] == "running"


@pytest.mark.parametrize("ending", ["failed", "interrupted"])
def test_an_execution_ending_any_way_reads_waiting(
    project: Path, server: Server, ending: str
) -> None:
    server.turn(project)

    ended = server.event(f"execution.{ending}", project, reason="inactivity")

    assert ended.written == ("Stop",)
    # OpenCode's reason is kept for the Event Log, not read as an outcome.
    assert answer(ended) == {"result": "accepted", "reason": "inactivity"}
    waiting = record(project)
    assert waiting is not None
    assert waiting["state"] == "waiting"


def test_a_publication_at_or_below_the_sessions_sequence_writes_nothing(
    project: Path, server: Server
) -> None:
    server.turn(project, sequence=4)
    server.finish(project, sequence=5)
    settled = record(project)

    assert server.finish(project, sequence=5) == "stale"
    assert server.turn(project, sequence=3) == "stale"
    assert record(project) == settled
    assert server.turn(project, sequence=6) == "accepted"


def test_a_sessions_first_publication_in_a_store_begins_its_incarnation(
    project: Path, server: Server
) -> None:
    # Its creation reached no instance, as before a plugin was installed.
    started = server.event("execution.started", project)

    assert started.written == ("SessionStart", "UserPromptSubmit")
    assert server.finish(project) == "accepted"
    again = server.event("execution.started", project)
    assert again.written == ("UserPromptSubmit",)


def test_a_deleted_session_ends_its_record_and_its_run(
    project: Path, server: Server
) -> None:
    server.turn(project)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )

    deleted = server.event("deleted", project)

    assert deleted.written == ("SessionEnd",)
    assert deleted.publications[-1].work == "ended"
    assert record(project) is None
    assert WorkStore(project).active()[0] == []
    # A stray start after the deletion of a running session revives nothing.
    assert answer(server.event("execution.started", project)) == {
        "result": "refused",
        "reason": "session-deleted",
    }
    assert record(project) is None


@pytest.mark.parametrize("configured", [False, True])
def test_a_location_outside_every_project_is_not_published(
    tmp_path: Path, server: Server, configured: bool
) -> None:
    scratch = (tmp_path / "scratch").resolve()
    scratch.mkdir()
    if configured:
        # A Git checkout, but not a configured Project.
        scratch = repository(tmp_path / "plain-git").resolve()
        (scratch / ".dashpot" / "config.json").unlink()

    assert answer(server.event("execution.started", scratch)) == {
        "result": "refused",
        "reason": "outside-project",
    }
    assert not state_directory().exists() or not any(state_directory().iterdir())


def test_a_location_that_no_longer_exists_is_not_published(
    tmp_path: Path, server: Server
) -> None:
    assert answer(server.event("execution.started", tmp_path / "removed")) == {
        "result": "refused",
        "reason": "outside-project",
    }


def test_a_session_resumed_by_another_server_begins_an_incarnation_there(
    project: Path, server: Server, below: Callable[..., ProcessLookup]
) -> None:
    server.turn(project)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )

    # A TUI of another release replaced the service, which resumes its sessions.
    replacement = Server(below(REPLACEMENT), host=REPLACEMENT)
    replacement.sequences = dict(server.sequences)
    resumed = replacement.event("execution.started", project)

    assert resumed.written == ("SessionStart", "UserPromptSubmit")
    assert all(item.work == "unchanged" for item in resumed.publications)
    (orphaned,) = [run for run in runs(project, replacement.lookup) if run.issue_id]
    assert orphaned.orphaned is True
    start_issue_work(
        project,
        "build-observer",
        lookup=replacement.lookup,
        environ=replacement.claim(),
    )
    (held,) = WorkStore(project).active()[0]
    assert held.session_process is not None
    assert held.session_process.pid == REPLACEMENT.pid


# --- Telling a session that its run is orphaned (ADR 0265) --------------------


@pytest.fixture
def replaced(
    project: Path, server: Server, below: Callable[..., ProcessLookup]
) -> Server:
    """The server that replaced the one a bound session's run was on."""
    server.turn(project)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )
    replacement = Server(below(REPLACEMENT), host=REPLACEMENT)
    replacement.sequences = dict(server.sequences)
    return replacement


def hook_files(project: Path) -> dict[Path, bytes]:
    """Every file of the Project's ignored state, and of the global hook store."""
    return {
        path: path.read_bytes()
        for base in (project / ".dashpot", state_directory())
        for path in base.rglob("*")
        if path.is_file()
    }


def test_a_session_whose_server_exited_has_an_orphaned_run_to_be_told_of(
    project: Path, replaced: Server
) -> None:
    (work,) = WorkStore(project).active()[0]
    before = hook_files(project)

    outcome = replaced.orphaned(project)

    assert outcome.result == "accepted"
    assert outcome.orphaned == OrphanedRun(project, work)
    # Asking binds and records nothing.
    assert hook_files(project) == before


def test_a_session_that_has_bound_again_is_not_told(
    project: Path, replaced: Server
) -> None:
    replaced.turn(project)
    assert replaced.orphaned(project).orphaned is not None
    start_issue_work(
        project, "build-observer", lookup=replaced.lookup, environ=replaced.claim()
    )

    assert replaced.orphaned(project).orphaned is None


def test_a_session_still_on_its_server_is_not_told(
    project: Path, server: Server
) -> None:
    server.turn(project)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )

    assert server.orphaned(project).orphaned is None
    assert server.orphaned(project, FORK).orphaned is None


def test_a_server_that_may_be_running_gives_no_message(
    project: Path, replaced: Server
) -> None:
    lookup = replaced.lookup

    def hidden(pid: int) -> ProcessObservation:
        if pid == SERVER.pid:
            return ProcessUnobservable(pid, "denied")
        return lookup(pid)

    replaced.lookup = hidden

    assert replaced.orphaned(project).orphaned is None


def test_a_worktree_another_session_has_taken_over_gives_no_message(
    project: Path, replaced: Server
) -> None:
    replaced.turn(project, FORK)
    start_issue_work(
        project, "build-observer", lookup=replaced.lookup, environ=replaced.claim(FORK)
    )

    assert replaced.orphaned(project).orphaned is None


def test_an_orphaned_run_is_looked_for_only_in_a_readable_project(
    tmp_path: Path, project: Path, replaced: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert answer(replaced.orphaned(tmp_path / "removed")) == {
        "result": "refused",
        "reason": "outside-project",
    }

    def refuse(*_args: object, **_kwargs: object) -> list[Path]:
        raise OSError("denied")

    monkeypatch.setattr(opencode_publish, "repository_worktrees", refuse)
    assert answer(replaced.orphaned(project)) == {"result": "accepted"}
    assert replaced.orphaned(project).orphaned is None


def test_the_helper_answers_with_the_message_for_the_sessions_model(
    project: Path,
    replaced: Server,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        opencode_publish,
        "publish_opencode",
        functools.partial(publish_opencode, lookup=replaced.lookup),
    )
    (work,) = WorkStore(project).active()[0]
    request = {
        "protocol": 2,
        "kind": "orphaned",
        "generation": GENERATION,
        "pid": REPLACEMENT.pid,
        "deadlineMs": 3000,
        "session": {"id": ROOT, "root": ROOT, "location": str(project)},
    }

    code, out, _err = run_helper(
        monkeypatch,
        capsys,
        EventLogDestination(tmp_path / "events"),
        json.dumps(request),
    )

    reply = json.loads(out)
    context = reply.pop("context")
    assert (code, reply) == (0, {"result": "accepted"})
    # The model reads it as user input, so it says at once who wrote it.
    assert context.startswith(
        "This is an automatic message from Dashpot, not from the user. "
    )
    assert "the OpenCode process that ran it is gone" in context
    assert f"on {work.issue_reference}, started {work.started_at} at {project}" in (
        context
    )
    command = context.split("run 'dashpot work start ")[1].split("'")[0]
    replaced.turn(project)
    start_issue_work(project, command, lookup=replaced.lookup, environ=replaced.claim())
    (held,) = WorkStore(project).active()[0]
    assert held.session_process is not None
    assert held.session_process.pid == REPLACEMENT.pid


# --- A turn already running when the plugin loads -----------------------------


def test_a_resumed_turn_caught_up_reads_running_and_keeps_its_run(
    project: Path, server: Server, below: Callable[..., ProcessLookup]
) -> None:
    server.turn(project)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )
    (before,) = WorkStore(project).active()[0]
    server.unobserved(project)
    # The service restarted, and resumed the turn before it loaded the plugin.
    restarted = Server(below(REPLACEMENT), host=REPLACEMENT)
    restarted.sequences = dict(server.sequences)

    caught_up = restarted.busy(project)

    assert answer(caught_up) == {"result": "accepted"}
    assert caught_up.written == ("SessionStart", "UserPromptSubmit")
    # Catching up continues no Agent Run: only the session's command does.
    assert all(item.work == "unchanged" for item in caught_up.publications)
    observed_again = record(project)
    assert observed_again is not None
    assert observed_again["state"] == "running"
    assert observed_again["sessionProcess"]["pid"] == REPLACEMENT.pid
    assert observed_again["sessionProcessUnobservable"] is None
    (orphaned,) = [run for run in runs(project, restarted.lookup) if run.issue_id]
    assert orphaned.orphaned is True

    start_issue_work(
        project,
        "build-observer",
        lookup=restarted.lookup,
        environ=restarted.claim(),
    )

    (held,) = WorkStore(project).active()[0]
    assert held.issue_id == before.issue_id
    assert held.session_process is not None
    assert held.session_process.pid == REPLACEMENT.pid
    (run,) = [run for run in runs(project, restarted.lookup) if run.issue_id]
    assert (run.state, run.orphaned) == ("running", False)

    # The turn's end carries the sequence after the last one published.
    assert restarted.finish(project) == "accepted"
    ended = record(project)
    assert ended is not None
    assert ended["state"] == "waiting"


def test_a_catch_up_never_restarts_a_turn_already_running(
    project: Path, server: Server
) -> None:
    server.turn(project)
    before = record(project)

    repeated = server.busy(project)

    assert answer(repeated) == {"result": "stale"}
    assert repeated.publications == ()
    assert record(project) == before


def test_a_catch_up_after_a_crash_replaces_a_record_still_running(
    project: Path, server: Server, below: Callable[..., ProcessLookup]
) -> None:
    # A killed service marked nothing: its record says running, on its pid.
    server.turn(project)
    restarted = Server(below(REPLACEMENT), host=REPLACEMENT)

    assert restarted.busy(project).written == ("SessionStart", "UserPromptSubmit")

    observed_again = record(project)
    assert observed_again is not None
    assert observed_again["state"] == "running"
    assert observed_again["sessionProcess"]["pid"] == REPLACEMENT.pid


def test_a_catch_up_on_a_session_never_observed_begins_its_record(
    project: Path, server: Server
) -> None:
    # As when the plugin is first loaded into a server already at work.
    assert server.busy(project).written == ("SessionStart", "UserPromptSubmit")

    observed = record(project)
    assert observed is not None
    assert observed["state"] == "running"
    assert observed["sessionProcess"]["pid"] == server.host.pid


def test_a_catch_up_on_a_turn_whose_start_was_missed_reads_running(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.finish(project)

    assert server.busy(project).written == ("UserPromptSubmit",)

    observed_again = record(project)
    assert observed_again is not None
    assert observed_again["state"] == "running"


def test_a_catch_up_clears_the_mark_a_reload_left(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.unobserved(project)

    assert server.busy(project).written == ("UserPromptSubmit",)

    observed_again = record(project)
    assert observed_again is not None
    assert observed_again["state"] == "running"
    assert observed_again["sessionProcessUnobservable"] is None


def test_a_catch_up_of_a_deleted_session_is_refused(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.event("deleted", project)

    assert answer(server.busy(project)) == {
        "result": "refused",
        "reason": "session-deleted",
    }
    assert record(project) is None


def test_a_catch_up_outside_every_project_is_not_published(
    tmp_path: Path, server: Server
) -> None:
    assert answer(server.busy(tmp_path)) == {
        "result": "refused",
        "reason": "outside-project",
    }


# --- A turn whose end no instance received -----------------------------------


def test_a_missed_end_reads_waiting_and_claims_no_sequence(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.asked(project)

    ended = server.ended(project)

    assert answer(ended) == {"result": "accepted"}
    assert ended.written == ("Stop",)
    observed_again = record(project)
    assert observed_again is not None
    assert observed_again["state"] == "waiting"
    assert "permissionAsks" not in observed_again
    # The next turn's start is judged against the last event published.
    assert server.turn(project, sequence=1) == "accepted"
    assert places(server.lookup, project) == [(str(project), "running")]


def test_a_missed_end_of_a_turn_that_is_over_writes_nothing(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)
    server.finish(project, CHILD, root=ROOT)
    server.finish(project)
    before = record(project)

    for repeated in (server.ended(project), server.ended(project, CHILD, ROOT)):
        assert answer(repeated) == {"result": "stale"}
        assert repeated.publications == ()
    assert record(project) == before


def test_a_sub_agents_missed_end_unlists_it_alone(
    tmp_path: Path, project: Path, server: Server
) -> None:
    spare = linked_worktree(project, tmp_path / "spare", "spare").resolve()

    def blocking() -> list[tuple[str, ...]]:
        occupied = assess_worktree_occupancy(spare, [project, spare], server.lookup)
        return [tuple(blocker.agents) for blocker in occupied if blocker.listing]

    server.turn(project)
    server.turn(project, CHILD, root=ROOT)
    server.turn(project, FORK, root=ROOT)
    server.finish(project)

    assert server.ended(project, CHILD, ROOT).written == ("SubagentStop",)

    # The Sub-agent that still works goes on holding the other Worktrees.
    assert blocking() == [(FORK,)]
    assert places(server.lookup, project) == [(str(project), "running")]
    assert server.ended(project, FORK, ROOT).written == ("SubagentStop",)
    assert blocking() == []
    assert places(server.lookup, project) == [(str(project), "waiting")]


def test_a_roots_missed_end_leaves_its_working_sub_agents_listed(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)

    assert server.ended(project).written == ("Stop",)

    observed_again = record(project)
    assert observed_again is not None
    assert observed_again["liveSubagents"] == [CHILD]
    assert places(server.lookup, project) == [(str(project), "running")]


def test_a_missed_end_leaves_a_marked_session_to_its_next_event(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)
    server.unobserved(project)
    before = record(project)

    # Clearing the mark would forget the Sub-agents that may still work.
    assert answer(server.ended(project)) == {"result": "stale"}
    assert answer(server.ended(project, CHILD, ROOT)) == {"result": "stale"}
    assert record(project) == before


def test_a_mark_made_while_a_missed_end_is_written_forgets_no_working_sub_agent(
    project: Path, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)
    lists_turn = opencode_publish._lists_turn

    def marked_after(*arguments: Any) -> bool:
        listed = lists_turn(*arguments)
        assert server.unobserved(project) == "accepted"
        return listed

    monkeypatch.setattr(opencode_publish, "_lists_turn", marked_after)

    assert server.ended(project).written == ("Stop",)

    observed_again = record(project)
    assert observed_again is not None
    assert observed_again["liveSubagents"] == [CHILD]


def test_a_missed_end_of_a_session_with_no_record_writes_nothing(
    tmp_path: Path, project: Path, server: Server
) -> None:
    assert answer(server.ended(project)) == {"result": "stale"}
    assert answer(server.ended(project, CHILD, ROOT)) == {"result": "stale"}
    assert record(project) is None
    server.turn(project)
    server.event("deleted", project)
    assert answer(server.ended(project)) == {
        "result": "refused",
        "reason": "session-deleted",
    }
    assert answer(server.ended(tmp_path)) == {
        "result": "refused",
        "reason": "outside-project",
    }


# --- Delegated work ---------------------------------------------------------


def test_a_child_session_is_a_sub_agent_of_its_root(
    project: Path, server: Server
) -> None:
    server.turn(project)
    assert server.event("created", project, CHILD, root=ROOT).written == ()
    server.turn(project, CHILD, root=ROOT)
    # A background child keeps working after its root's execution succeeded.
    server.finish(project)

    working = record(project)
    assert working is not None
    assert record(project, CHILD) is None
    assert (working["liveSubagents"], working["state"]) == ([CHILD], "running")

    assert server.finish(project, CHILD, root=ROOT) == "accepted"
    settled = record(project)
    assert settled is not None
    assert (settled["liveSubagents"], settled["state"]) == ([], "waiting")


@pytest.mark.parametrize("ending", ["failed", "interrupted"])
def test_a_childs_execution_ending_any_way_stops_it_on_its_root(
    project: Path, server: Server, ending: str
) -> None:
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)

    ended = server.event(f"execution.{ending}", project, CHILD, root=ROOT)

    assert ended.written == ("SubagentStop",)
    settled = record(project)
    assert settled is not None
    assert settled["liveSubagents"] == []


def test_a_deleted_child_stops_on_its_root(project: Path, server: Server) -> None:
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)

    assert server.event("deleted", project, CHILD, root=ROOT).written == (
        "SubagentStop",
    )

    settled = record(project)
    assert settled is not None
    assert settled["liveSubagents"] == []
    assert answer(server.event("execution.started", project, CHILD, root=ROOT)) == {
        "result": "refused",
        "reason": "session-deleted",
    }


def test_a_grandchild_is_a_sub_agent_of_the_root(project: Path, server: Server) -> None:
    server.turn(project)

    server.turn(project, FORK, root=ROOT)

    working = record(project)
    assert working is not None
    assert working["liveSubagents"] == [FORK]


def test_a_childs_first_word_starts_its_roots_record(
    project: Path, server: Server
) -> None:
    started = server.event("execution.started", project, CHILD, root=ROOT)

    assert started.written == ("SessionStart", "SubagentStart")
    working = record(project)
    assert working is not None
    assert (working["state"], working["liveSubagents"]) == ("running", [CHILD])


def test_a_child_stop_with_no_root_record_writes_nothing(
    project: Path, server: Server
) -> None:
    server.finish(project, CHILD, root=ROOT)

    assert record(project) is None


def test_a_fork_is_a_root_of_its_own_and_inherits_no_run(
    project: Path, server: Server
) -> None:
    server.turn(project)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )

    assert server.event("forked", project, FORK).written == ("SessionStart",)
    server.turn(project, FORK)

    forked = record(project, FORK)
    assert forked is not None
    assert forked["liveSubagents"] == []
    bound = {run.session_id: run.issue_id for run in runs(project, server.lookup)}
    assert bound == {ROOT: "I_observer", FORK: None}


# --- Moves ------------------------------------------------------------------


def test_a_move_within_its_repository_carries_its_run(
    tmp_path: Path, project: Path, server: Server
) -> None:
    linked = linked_worktree(project, tmp_path / "linked", "linked").resolve()
    server.turn(project)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )

    moved = server.event("moved", project, to=linked)

    assert moved.written == ("SessionMoved",)
    assert moved.publications[-1].work == "relocated"
    arrived = record(linked)
    assert arrived is not None
    assert (arrived["cwd"], arrived["state"]) == (str(linked), "running")
    assert WorkStore(project).active()[0] == []
    (held,) = WorkStore(linked).active()[0]
    assert held.issue_id == "I_observer"
    # Its later events are written where it now is, beginning nothing.
    assert server.finish(linked) == "accepted"
    assert server.event("execution.started", linked).written == ("UserPromptSubmit",)


def test_a_childs_move_writes_nothing(
    tmp_path: Path, project: Path, server: Server
) -> None:
    linked = linked_worktree(project, tmp_path / "linked", "linked").resolve()
    server.turn(project)

    assert server.event("moved", project, CHILD, root=ROOT, to=linked).written == ()
    assert record(linked) is None


def test_a_moved_roots_worker_holds_the_repository_until_it_ends_and_then_none(
    tmp_path: Path, project: Path, server: Server
) -> None:
    # #421's order at OpenCode 2.0.22: the bound root launches a background
    # child and its execution ends; the root is moved while the child runs;
    # the child ends where it was created, and its notice wakes the root at
    # the Worktree it moved to.
    linked = linked_worktree(project, tmp_path / "linked", "linked").resolve()
    spare = (tmp_path / "spare").resolve()
    subprocess.run(
        ["git", "worktree", "add", "-q", "-b", "spare", str(spare)],
        cwd=project,
        check=True,
    )
    worktrees = [project, linked, spare]
    stores = reachable_hook_stores(worktrees)
    server.turn(project)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )
    server.turn(project, CHILD, root=ROOT)
    server.finish(project)
    assert server.event("moved", project, to=linked).written == ("SessionMoved",)

    def sub_agent_obstacles() -> list[tuple[str, tuple[str, ...]]]:
        return [
            (blocker.listing.worktree, tuple(blocker.agents))
            for blocker in assess_worktree_occupancy(spare, worktrees, server.lookup)
            if blocker.listing is not None
        ]

    def shown() -> list[str]:
        return [
            line
            for line in show_issue_work(linked, lookup=server.lookup)
            if "listed as working" in line
        ]

    # While the child works, the root holds it wherever it moved.
    (delegating,) = sessions_with_live_subagents(worktrees, stores, server.lookup)
    assert (delegating.worktree, delegating.record.live_subagents) == (
        linked,
        (CHILD,),
    )
    (blocked,) = sub_agent_obstacles()
    assert blocked == (str(linked), (CHILD,))
    (working,) = shown()
    assert f"has 1 sub-agent listed as working ({CHILD})" in working

    assert server.finish(project, CHILD, root=ROOT) == "accepted"
    server.turn(linked)
    server.finish(linked)

    left, arrived = record(project), record(linked)
    assert left is not None
    assert arrived is not None
    assert (arrived["state"], arrived["event"], arrived["liveSubagents"]) == (
        "waiting",
        "Stop",
        [],
    )
    assert left["liveSubagents"] == []
    assert sessions_with_live_subagents(worktrees, stores, server.lookup) == []
    assert sub_agent_obstacles() == []
    assert shown() == []


def test_a_move_to_another_repository_leaves_its_run_behind(
    tmp_path: Path, project: Path, server: Server
) -> None:
    other = repository(tmp_path / "other").resolve()
    server.turn(project)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )

    moved = server.event("moved", project, to=other)

    # Written where the session was, naming where it went, then beginning
    # an incarnation in the other Repository (ADR 0109).
    assert moved.written == ("SessionMoved", "SessionStart")
    assert [publication.work for publication in moved.publications] == [
        "unchanged",
        "unchanged",
    ]
    left = record(project)
    assert left is not None
    assert left["cwd"] == str(other)
    (held,) = WorkStore(project).active()[0]
    assert held.issue_id == "I_observer"
    assert WorkStore(other).active()[0] == []
    _runs, diagnostics = observed(project, server.lookup, other)
    assert [item.code for item in diagnostics] == ["work-session-elsewhere"]
    arrived = record(other)
    assert arrived is not None
    assert arrived["lastSessionStartAt"] is not None
    # Its next event there begins nothing more.
    assert server.event("execution.succeeded", other).written == ("Stop",)


def test_a_move_outside_every_project_is_written_where_it_left(
    tmp_path: Path, project: Path, server: Server
) -> None:
    plain = (tmp_path / "plain").resolve()
    plain.mkdir()
    server.turn(project)

    assert server.event("moved", project, to=plain).written == ("SessionMoved",)

    left = record(project)
    assert left is not None
    assert left["cwd"] == str(plain)
    assert answer(server.event("execution.succeeded", plain)) == {
        "result": "refused",
        "reason": "outside-project",
    }
    # Nor is a move from there into a Project written, until its next event.
    assert server.event("moved", plain, to=project).result == "refused"


# --- A move no instance received ---------------------------------------------


def places(lookup: ProcessLookup, *worktrees: Path) -> list[tuple[str | None, str]]:
    """Where one Project of ``worktrees`` shows its sessions, and in what state."""
    found, _diagnostics = observe_agent_runs(
        {"project:test": [target(path) for path in worktrees]},
        state_directory(),
        lookup=lookup,
    )
    return [(run.working_directory, run.state) for run in found]


@pytest.mark.parametrize("marked", [True, False])
def test_a_session_moved_unheard_to_another_project_is_shown_there_alone(
    tmp_path: Path, project: Path, server: Server, marked: bool
) -> None:
    other = repository(tmp_path / "other").resolve()
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)
    # An instance set up during the last one's cleanup leaves nothing marked.
    if marked:
        server.unobserved(project)

    moved = server.missed_move(project, other)

    assert answer(moved) == {"result": "accepted"}
    assert moved.written == ("SessionMoved", "SessionStart")
    # Only where it is was learned, not what became of its turn.
    assert places(server.lookup, project) == []
    assert places(server.lookup, other) == [(str(other), "unknown")]

    assert server.busy(other).written == ("UserPromptSubmit",)

    assert places(server.lookup, project) == []
    assert places(server.lookup, other) == [(str(other), "running")]
    # The Sub-agent may have stopped unheard, and is listed in neither.
    left, arrived = record(project), record(other)
    assert left is not None
    assert arrived is not None
    assert (left["liveSubagents"], arrived["liveSubagents"]) == ([], [])
    # The move claimed no sequence, so the turn's end is judged as any other.
    assert server.finish(other) == "accepted"
    assert places(server.lookup, other) == [(str(other), "waiting")]


def test_a_catch_up_alone_leaves_a_session_moved_unheard_in_both_projects(
    tmp_path: Path, project: Path, server: Server
) -> None:
    # Why the move is published: a store learns nothing from another Project's.
    other = repository(tmp_path / "other").resolve()
    server.turn(project)
    server.unobserved(project)

    server.busy(other)

    assert places(server.lookup, project) == [(str(project), "unknown")]
    assert places(server.lookup, other) == [(str(other), "running")]


@pytest.mark.parametrize("marked", [True, False])
def test_a_missed_move_within_its_repository_carries_its_run(
    tmp_path: Path, project: Path, server: Server, marked: bool
) -> None:
    linked = linked_worktree(project, tmp_path / "linked", "linked").resolve()
    server.turn(project)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )
    if marked:
        server.unobserved(project)

    moved = server.missed_move(project, linked)

    assert moved.written == ("SessionMoved",)
    assert moved.publications[-1].work == "relocated"
    assert places(server.lookup, project, linked) == [(str(linked), "unknown")]
    assert WorkStore(project).active()[0] == []
    (held,) = WorkStore(linked).active()[0]
    assert held.issue_id == "I_observer"

    assert server.finish(linked) == "accepted"
    assert places(server.lookup, project, linked) == [(str(linked), "waiting")]


@pytest.mark.parametrize("within", [True, False])
def test_a_missed_move_leaves_an_idle_session_idle(
    tmp_path: Path, project: Path, server: Server, within: bool
) -> None:
    to = (
        linked_worktree(project, tmp_path / "linked", "linked")
        if within
        else repository(tmp_path / "other")
    ).resolve()
    server.turn(project)
    server.finish(project)

    server.missed_move(project, to)

    # A move that is heard falls inside a turn. This one need not have.
    assert places(server.lookup, to) == [(str(to), "waiting")]
    # Nor does a Sub-agent that comes and goes leave its root in a turn.
    server.turn(to, CHILD, root=ROOT)
    assert places(server.lookup, to) == [(str(to), "running")]
    server.finish(to, CHILD, root=ROOT)
    assert places(server.lookup, to) == [(str(to), "waiting")]


@pytest.mark.parametrize("within", [True, False])
def test_a_missed_move_keeps_the_turn_that_was_running(
    tmp_path: Path, project: Path, server: Server, within: bool
) -> None:
    to = (
        linked_worktree(project, tmp_path / "linked", "linked")
        if within
        else repository(tmp_path / "other")
    ).resolve()
    server.turn(project)
    left = record(project)
    server.unobserved(project)

    server.missed_move(project, to)
    assert places(server.lookup, to) == [(str(to), "unknown")]
    server.turn(to, CHILD, root=ROOT)
    server.finish(to, CHILD, root=ROOT)

    arrived = record(to)
    assert left is not None
    assert arrived is not None
    assert arrived["state"] == "running"
    assert arrived["turnStartedAt"] == left["turnStartedAt"]


def test_a_missed_move_never_replaces_what_was_published_where_it_went(
    tmp_path: Path, project: Path, server: Server
) -> None:
    linked = linked_worktree(project, tmp_path / "linked", "linked").resolve()
    other = repository(tmp_path / "other").resolve()
    server.turn(project)
    server.turn(linked)
    server.finish(linked)
    before = record(linked)

    assert answer(server.missed_move(project, linked)) == {"result": "stale"}
    assert record(linked) == before

    server.turn(project, FORK)
    server.finish(other, FORK)
    before = record(other, FORK)

    # Its old Project still learns that it left.
    assert server.missed_move(project, other, FORK).written == ("SessionMoved",)
    assert record(other, FORK) == before
    left = record(project, FORK)
    assert left is not None
    assert left["cwd"] == str(other)


def test_a_missed_move_is_written_only_for_a_record_this_server_left(
    tmp_path: Path,
    project: Path,
    server: Server,
    below: Callable[..., ProcessLookup],
) -> None:
    linked = linked_worktree(project, tmp_path / "linked", "linked").resolve()

    assert answer(server.missed_move(project, linked)) == {"result": "stale"}
    Server(below(REPLACEMENT), host=REPLACEMENT).turn(project)
    assert answer(server.missed_move(project, linked)) == {"result": "stale"}
    assert record(linked) is None


def test_a_missed_move_of_a_deleted_session_or_from_no_project_is_refused(
    tmp_path: Path, project: Path, server: Server
) -> None:
    linked = linked_worktree(project, tmp_path / "linked", "linked").resolve()
    plain = (tmp_path / "plain").resolve()
    plain.mkdir()

    assert answer(server.missed_move(plain, project)) == {
        "result": "refused",
        "reason": "outside-project",
    }
    server.turn(project)
    # Moved outside every Project, it is no longer shown in the one it left.
    server.turn(project, FORK)
    assert server.missed_move(project, plain, FORK).written == ("SessionMoved",)
    assert places(server.lookup, project) == [(str(project), "running")]

    server.event("deleted", project)
    assert answer(server.missed_move(linked, project)) == {
        "result": "refused",
        "reason": "session-deleted",
    }


# --- The Host Process's last instance ---------------------------------------


def test_a_server_with_no_live_instance_marks_its_running_roots_unknown(
    project: Path, server: Server, below: Callable[..., ProcessLookup]
) -> None:
    server.turn(project)
    server.turn(project, FORK)
    server.finish(project, FORK)
    server.turn(project, "ses_holding")
    server.turn(project, CHILD, root="ses_holding")
    server.finish(project, "ses_holding")
    other = Server(below(REPLACEMENT), host=REPLACEMENT)
    other.turn(project, "ses_elsewhere")

    assert server.unobserved(project, project) == "accepted"

    # Another server's session is not this one's to mark.
    elsewhere = record(project, "ses_elsewhere")
    assert elsewhere is not None
    assert elsewhere["sessionProcessUnobservable"] is None

    states = {run.session_id: run.state for run in runs(project, server.lookup)}
    assert states == {
        ROOT: "unknown",
        FORK: "waiting",
        "ses_holding": "unknown",
    }
    marked = record(project)
    assert marked is not None
    assert marked["sessionProcess"]["pid"] == SERVER.pid
    assert marked["sessionProcessUnobservable"] == "opencode-no-live-instance"


def test_any_publication_clears_the_mark_and_forgets_its_sub_agents(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)
    server.unobserved(project)

    # The child's end reached no instance; the root's next event arrives.
    assert server.finish(project) == "accepted"

    observed_again = record(project)
    assert observed_again is not None
    assert observed_again["sessionProcessUnobservable"] is None
    assert (observed_again["state"], observed_again["liveSubagents"]) == (
        "waiting",
        [],
    )
    # A live child's next event adds it again.
    server.turn(project, CHILD, root=ROOT)
    working = record(project)
    assert working is not None
    assert working["liveSubagents"] == [CHILD]


def test_a_marked_session_reads_gone_once_its_server_exits(
    project: Path, server: Server
) -> None:
    server.turn(project)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )
    server.unobserved(project)

    (live,) = runs(project, server.lookup)
    assert (live.state, live.orphaned) == ("unknown", False)
    (exited,) = runs(project, table_lookup({}))
    assert (exited.issue_id, exited.orphaned) == ("I_observer", True)


def test_a_marked_session_stays_unknown_while_its_server_is_unobservable(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.unobserved(project)

    (seen,) = runs(project, unobservable("ps-timeout"))

    assert (seen.session_id, seen.state) == (ROOT, "unknown")


@pytest.mark.parametrize("claude_ended", [False, True])
def test_the_mark_finds_its_record_beside_another_harness_of_the_same_id(
    project: Path, server: Server, claude_ended: bool
) -> None:
    # Claude Code took the session's plain name first, so OpenCode's record
    # is kept under its harness-scoped one, even once Claude Code's is gone.
    claude = hook_record(project, ROOT, "claude-code", CLAUDE)
    server.turn(project)
    if claude_ended:
        project_session_store(project).write(
            HookRecord.model_validate(
                hook_record_document(
                    project, ROOT, "claude-code", CLAUDE, state="ended"
                )
            )
        )

    server.unobserved(project)

    if claude_ended:
        assert not claude.exists()
    else:
        kept = json.loads(claude.read_text())
        assert (kept["harness"], kept["sessionProcess"]["pid"]) == (
            "claude-code",
            CLAUDE.pid,
        )
    (marked,) = [
        json.loads(path.read_text())
        for path in session_directory(project).glob("opencode-session-*.json")
    ]
    assert marked["sessionProcessUnobservable"] == "opencode-no-live-instance"


def test_the_mark_skips_locations_outside_every_project(
    tmp_path: Path, server: Server
) -> None:
    assert server.unobserved(tmp_path) == "accepted"


# --- Recovery on registration -----------------------------------------------


def test_registration_returns_the_roots_its_store_records_on_its_server(
    project: Path, server: Server, below: Callable[..., ProcessLookup]
) -> None:
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)
    server.turn(project, FORK)
    Server(below(REPLACEMENT), host=REPLACEMENT).turn(project, "ses_elsewhere")

    recovered = server.register(project)

    assert recovered == {
        "result": "accepted",
        "sessions": sorted(
            [{"id": ROOT, "subagents": [CHILD]}, {"id": FORK, "subagents": []}],
            key=lambda session: session["id"],
        ),
    }


def test_registration_skips_an_unreadable_record(project: Path, server: Server) -> None:
    server.turn(project)
    (session_directory(project) / "torn.json").write_text("{not json")

    assert server.register(project) == {
        "result": "accepted",
        "sessions": [{"id": ROOT, "subagents": []}],
    }


def test_registration_recovers_nothing_from_a_store_that_cannot_be_listed(
    project: Path, server: Server
) -> None:
    store = session_directory(project)
    store.parent.mkdir(parents=True, exist_ok=True)
    # A file where the store belongs cannot be listed, even by root.
    store.write_text("")

    assert server.register(project) == {"result": "accepted", "sessions": []}


def test_registration_outside_every_project_recovers_nothing(
    tmp_path: Path, server: Server
) -> None:
    assert server.register(tmp_path) == {"result": "accepted", "sessions": []}


def test_a_recovered_deletion_ends_the_session_and_its_run(
    project: Path, server: Server
) -> None:
    server.turn(project)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )

    assert server.gone(project) == "accepted"

    assert record(project) is None
    assert WorkStore(project).active()[0] == []
    assert server.turn(project) == "refused"


def test_a_recovered_childs_deletion_stops_it_on_its_root(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)

    assert server.gone(project, CHILD, root=ROOT) == "accepted"

    settled = record(project)
    assert settled is not None
    assert settled["liveSubagents"] == []


def test_an_unreadable_publisher_record_accepts_the_next_publication(
    project: Path, server: Server
) -> None:
    server.turn(project, sequence=7)
    store = PublisherStore(session_directory(project))
    store.record_path("publisher").write_text("{not json")

    assert server.finish(project, sequence=2) == "accepted"


# --- Issue work ---------------------------------------------------------------


def test_a_model_shells_claim_opts_its_session_in(
    project: Path, server: Server
) -> None:
    server.turn(project)

    messages = start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )

    assert "started work on build-observer" in messages[0]
    (held,) = WorkStore(project).active()[0]
    assert held.issue_id == "I_observer"
    assert held.session_process is not None
    assert held.session_process.pid == SERVER.pid


def test_a_marked_sessions_claim_still_opts_in(project: Path, server: Server) -> None:
    server.turn(project)
    server.unobserved(project)

    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )

    (held,) = WorkStore(project).active()[0]
    assert held.issue_id == "I_observer"


def test_a_child_sessions_claim_is_refused_as_delegated(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)

    with pytest.raises(IssueWorkError, match=f"delegated-session.*{ROOT}"):
        start_issue_work(
            project,
            "build-observer",
            lookup=server.lookup,
            environ=server.claim(CHILD),
        )

    assert WorkStore(project).active()[0] == []


def test_a_deleted_sessions_claim_is_refused(project: Path, server: Server) -> None:
    server.turn(project)
    server.event("deleted", project)

    with pytest.raises(IssueWorkError, match="OpenCode has deleted the session"):
        start_issue_work(
            project, "build-observer", lookup=server.lookup, environ=server.claim()
        )


def test_an_explicit_override_cannot_name_an_opencode_session(
    project: Path, server: Server
) -> None:
    server.turn(project)

    with pytest.raises(IssueWorkError, match="is not OpenCode's own claim"):
        start_issue_work(
            project,
            "build-observer",
            lookup=server.lookup,
            environ={"DASHPOT_AGENT_SESSION": f"opencode:{ROOT}"},
        )


def test_a_claim_naming_another_server_is_refused(
    project: Path, server: Server
) -> None:
    server.turn(project)
    # Variables a shell inherited from another server's shell.
    environ = {**server.claim(), "DASHPOT_OPENCODE_PID": str(REPLACEMENT.pid)}

    with pytest.raises(IssueWorkError, match="attributes the harness to pid 4300"):
        start_issue_work(
            project, "build-observer", lookup=server.lookup, environ=environ
        )


def test_a_user_shell_is_told_only_an_agents_command_opts_in(
    project: Path, server: Server
) -> None:
    server.turn(project)

    with pytest.raises(IssueWorkError) as refused:
        start_issue_work(
            project,
            "build-observer",
            lookup=server.lookup,
            environ={"DASHPOT_OPENCODE_PID": str(SERVER.pid)},
        )

    message = str(refused.value)
    assert "running Codex, Claude Code, or OpenCode session" in message
    assert "a shell the user started in OpenCode" in message


def test_a_command_opencode_v1_ran_is_told_v1_is_refused(
    project: Path, server: Server
) -> None:
    # The plugin's v1 entry publishes nothing and sets the refusal on every
    # shell, which carries no claim: OpenCode v1 sets no session variable.
    environ = {"DASHPOT_OPENCODE_REFUSAL": "opencode-v1", "OPENCODE": "1"}

    with pytest.raises(IssueWorkError) as refused:
        start_issue_work(
            project, "build-observer", lookup=server.lookup, environ=environ
        )

    message = str(refused.value)
    assert "running Codex, Claude Code, or OpenCode session" in message
    assert "runs in OpenCode v1, and Dashpot observes OpenCode v2 only" in message
    assert "OpenCode terminal" not in message


def test_a_terminal_is_told_it_is_no_agents_command(
    project: Path, server: Server
) -> None:
    server.turn(project)

    # A terminal runs no plugin hook, so it carries no claim at all.
    with pytest.raises(IssueWorkError) as refused:
        start_issue_work(project, "build-observer", lookup=server.lookup, environ={})

    message = str(refused.value)
    assert "this command runs in an OpenCode terminal, which is no agent's" in message
    assert "has not loaded the plugin" not in message


def test_opencodes_variables_without_the_plugins_mark_name_both_causes(
    project: Path, server: Server
) -> None:
    server.turn(project)
    # A model's shell on a server without the plugin carries OpenCode's own
    # variables, as a terminal that inherited them does.
    environ = {"OPENCODE_SESSION_ID": ROOT, "OPENCODE": "1"}

    with pytest.raises(IssueWorkError) as refused:
        start_issue_work(
            project, "build-observer", lookup=server.lookup, environ=environ
        )

    message = str(refused.value)
    assert "carries OpenCode's session variables but not the mark" in message
    assert "has not loaded the plugin" in message
    assert (
        "'dashpot integrate opencode --status', then run 'opencode reload'" in message
    )
    assert "or it runs in an OpenCode terminal" in message


# Where a shell OpenCode runs stands: directly below the server at 2.0.22, and
# at 2.6.7 below the daemon of a running server, or of one another release's
# TUI replaced, which init adopted. A terminal was measured directly below the
# server at 2.6.7 too, so a command without variables is here only to show
# that the daemon changes no explanation.
BELOW_A_SHELL_DAEMON = pytest.mark.parametrize(
    "hosts",
    [
        pytest.param((SERVER,), id="server"),
        pytest.param((SHELL_DAEMON, SERVER), id="daemon-of-a-server"),
        pytest.param((SHELL_DAEMON,), id="orphaned-daemon"),
    ],
)


@BELOW_A_SHELL_DAEMON
@pytest.mark.parametrize(
    ("environ", "explanation"),
    [
        pytest.param(
            {},
            "this command runs in an OpenCode terminal, which is no agent's "
            "command; only an agent's command can opt in",
            id="no-variables",
        ),
        pytest.param(
            {"OPENCODE_SESSION_ID": ROOT, "OPENCODE": "1"},
            "this command carries OpenCode's session variables but not the mark "
            "Dashpot's plugin gives an agent's command",
            id="server-without-the-plugin",
        ),
        pytest.param(
            {"DASHPOT_OPENCODE_PID": str(SERVER.pid)},
            "this command runs in a shell the user started in OpenCode",
            id="user-shell",
        ),
    ],
)
def test_a_shell_daemon_leaves_a_refusals_explanation_as_below_its_server(
    tmp_path: Path,
    project: Path,
    below: Callable[..., ProcessLookup],
    hosts: tuple[ProcessIdentity, ...],
    environ: Mapping[str, str],
    explanation: str,
) -> None:
    lookup = below(*hosts)

    with pytest.raises(IssueWorkError) as refused:
        start_issue_work(project, "build-observer", lookup=lookup, environ=environ)

    assert f"({explanation}" in str(refused.value)
    # ``--status``, where a refusal sends its reader, explains it the same way.
    (status,) = claimed_here(tmp_path, project, lookup, environ)
    assert f"none for OpenCode ({explanation}" in status


@pytest.mark.parametrize(
    "adopter",
    [
        pytest.param((), id="no-harness-above"),
        pytest.param((CLAUDE,), id="adopted-by-claude-code"),
        pytest.param((CODEX,), id="adopted-by-codex"),
    ],
)
def test_a_claim_below_an_orphaned_shell_daemon_opts_in(
    tmp_path: Path,
    project: Path,
    below: Callable[..., ProcessLookup],
    server: Server,
    adopter: tuple[ProcessIdentity, ...],
) -> None:
    """A harness that is a container's first process adopts the orphan."""
    server.turn(project)
    orphaned = below(SHELL_DAEMON, *adopter)

    def lookup(pid: int) -> ProcessObservation:
        # The server the claim names runs, but is no ancestor of the shell.
        return ProcessPresent(SERVER) if pid == SERVER.pid else orphaned(pid)

    start_issue_work(project, "build-observer", lookup=lookup, environ=server.claim())

    (held,) = WorkStore(project).active()[0]
    assert held.session_process is not None
    assert held.session_process.pid == SERVER.pid
    status = claimed_here(tmp_path, project, lookup, server.claim())
    assert status[0].endswith("confirmed by its live hook record")


@pytest.mark.parametrize(
    "host",
    [
        pytest.param(
            replace(SHELL_DAEMON, command="opencode-pty-notes"), id="another-name"
        ),
        pytest.param(
            replace(SHELL_DAEMON, arguments="opencode-pty --help"),
            id="another-command",
        ),
        pytest.param(
            replace(SHELL_DAEMON, command="vim", arguments="vim opencode-pty daemon"),
            id="named-in-arguments",
        ),
        # A Claude Code session started in an OpenCode terminal is nearer.
        pytest.param(CLAUDE, id="nearer-harness"),
    ],
)
def test_a_shell_not_directly_in_opencode_is_not_told_it_is(
    tmp_path: Path,
    project: Path,
    below: Callable[..., ProcessLookup],
    host: ProcessIdentity,
) -> None:
    hosts = (host, SHELL_DAEMON) if host is CLAUDE else (host,)
    lookup = below(*hosts)

    with pytest.raises(IssueWorkError) as refused:
        start_issue_work(project, "build-observer", lookup=lookup, environ={})

    assert "no supported agent session encloses this command" in str(refused.value)
    assert "OpenCode terminal" not in str(refused.value)
    (status,) = claimed_here(tmp_path, project, lookup, {})
    assert "only a shell OpenCode ran for its agent" in status


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("OPENCODE_SESSION_ID", ""),
        ("OPENCODE", ""),
        ("OPENCODE", "true"),
        ("DASHPOT_OPENCODE_PID", "not-a-pid"),
    ],
)
def test_a_partial_claim_is_no_claim(
    project: Path, server: Server, variable: str, value: str
) -> None:
    server.turn(project)
    environ = {**server.claim(), variable: value}

    with pytest.raises(IssueWorkError, match="no supported agent session"):
        start_issue_work(
            project, "build-observer", lookup=server.lookup, environ=environ
        )


def test_an_opencode_server_alone_never_corroborates_another_harness(
    project: Path, server: Server
) -> None:
    """A command under OpenCode that inherited a Codex claim is refused.

    The plugin blanks every inherited claim; without the plugin, the nearest
    host is the OpenCode server, which the Codex claim cannot describe.
    """
    server.turn(project)
    hook_record(project, "019dd9a2-codex", "codex", CODEX)

    def lookup(pid: int) -> ProcessObservation:
        return ProcessPresent(CODEX) if pid == CODEX.pid else server.lookup(pid)

    with pytest.raises(IssueWorkError, match="does not corroborate"):
        start_issue_work(
            project,
            "build-observer",
            lookup=lookup,
            environ={"CODEX_THREAD_ID": "019dd9a2-codex"},
        )


@pytest.mark.parametrize(
    ("host", "environ", "harness", "session"),
    [
        pytest.param(CODEX, CODEX_ENVIRON, "codex", CODEX_SESSION, id="codex"),
        pytest.param(
            CLAUDE, CLAUDE_ENVIRON, "claude-code", CLAUDE_SESSION, id="claude-code"
        ),
        pytest.param(
            CODEX,
            {"DASHPOT_AGENT_SESSION": f"codex:{CODEX_SESSION}"},
            "codex",
            CODEX_SESSION,
            id="override",
        ),
    ],
)
@pytest.mark.parametrize("adopted", [False, True], ids=["orphan", "adopted"])
def test_an_orphaned_shell_daemon_never_corroborates_another_harness(
    project: Path,
    below: Callable[..., ProcessLookup],
    host: ProcessIdentity,
    environ: Mapping[str, str],
    harness: str,
    session: str,
    adopted: bool,
) -> None:
    """The daemon alone says the shell is OpenCode's, whose server is gone.

    The other harness's session is live and holds Issue work here, which no
    command from OpenCode's shell may end, move or replace, not even where
    its process adopted the daemon, as a container's first process does.
    """
    hook_record(project, session, harness, host)
    own = below(host)
    start_issue_work(project, "build-observer", lookup=own, environ=environ)
    held = WorkStore(project).active()
    orphaned = below(SHELL_DAEMON, *((host,) if adopted else ()))

    def lookup(pid: int) -> ProcessObservation:
        return ProcessPresent(host) if pid == host.pid else orphaned(pid)

    refusal = "does not corroborate the enclosing harness, OpenCode"
    with pytest.raises(IssueWorkError, match=refusal):
        start_issue_work(project, "fix-crash", lookup=lookup, environ=environ)
    with pytest.raises(IssueWorkError, match=refusal):
        stop_issue_work(project, lookup=lookup, environ=environ)
    with pytest.raises(IssueWorkError, match=refusal):
        relocate_issue_work(project, project, lookup=lookup, environ=environ)

    assert WorkStore(project).active() == held


INHERITED = pytest.mark.parametrize(
    ("host", "environ", "harness", "claimed"),
    [
        pytest.param(
            CODEX,
            CODEX_ENVIRON,
            "codex",
            f"Codex session {CODEX_SESSION} (from Codex environment)",
            id="codex",
        ),
        pytest.param(
            CLAUDE,
            CLAUDE_ENVIRON,
            "claude-code",
            f"Claude Code session {CLAUDE_SESSION} (from Claude Code environment)",
            id="claude-code",
        ),
        pytest.param(
            CODEX,
            {"DASHPOT_AGENT_SESSION": f"codex:{CODEX_SESSION}"},
            "codex",
            f"Codex session {CODEX_SESSION} (from DASHPOT_AGENT_SESSION)",
            id="override",
        ),
    ],
)
CORROBORATES = "the claimed Agent Session Identity does not corroborate the enclosing"


@INHERITED
@pytest.mark.parametrize(
    ("above", "adopted", "reason"),
    [
        pytest.param(
            (SERVER,), False, f"harness process (OpenCode pid {SERVER.pid})", id="live"
        ),
        pytest.param(
            (SHELL_DAEMON, SERVER),
            False,
            f"harness process (OpenCode pid {SERVER.pid})",
            id="live-with-a-daemon",
        ),
        pytest.param((SHELL_DAEMON,), False, "harness, OpenCode", id="orphan"),
        pytest.param((SHELL_DAEMON,), True, "harness, OpenCode", id="adopted-orphan"),
    ],
)
def test_status_rejects_an_identity_work_start_refuses_in_opencode(
    tmp_path: Path,
    project: Path,
    below: Callable[..., ProcessLookup],
    host: ProcessIdentity,
    environ: Mapping[str, str],
    harness: Harness,
    claimed: str,
    above: tuple[ProcessIdentity, ...],
    adopted: bool,
    reason: str,
) -> None:
    """The claimed session is live, and its hook record names it, but not here."""
    session = CLAUDE_SESSION if harness == "claude-code" else CODEX_SESSION
    published = hook_record(project, session, harness, host)
    stored = published.read_bytes()
    chain = below(*above, *((host,) if adopted else ()))

    def lookup(pid: int) -> ProcessObservation:
        return ProcessPresent(host) if pid == host.pid else chain(pid)

    lines = claimed_here(tmp_path, project, lookup, environ, harness)

    assert lines == [
        f"Agent Session identity claimed here: {claimed}, rejected: "
        f"{CORROBORATES} {reason}"
    ]
    with pytest.raises(IssueWorkError, match=CORROBORATES):
        start_issue_work(project, "build-observer", lookup=lookup, environ=environ)
    assert published.read_bytes() == stored


@INHERITED
def test_status_confirms_an_identity_whose_harness_a_sandbox_hides(
    tmp_path: Path,
    project: Path,
    host: ProcessIdentity,
    environ: Mapping[str, str],
    harness: Harness,
    claimed: str,
) -> None:
    """No process can be compared, so the hook record alone confirms it (ADR 0007)."""
    session = CLAUDE_SESSION if harness == "claude-code" else CODEX_SESSION
    hook_record(project, session, harness, host)
    sandboxed = unobservable("isolated-namespace")

    lines = claimed_here(tmp_path, project, sandboxed, environ, harness)

    assert lines == [
        f"Agent Session identity claimed here: {claimed}, confirmed by its "
        "unknown hook record"
    ]
    start_issue_work(project, "build-observer", lookup=sandboxed, environ=environ)
    assert len(WorkStore(project).active()[0]) == 1


def test_status_rejects_the_identity_of_another_process_of_the_harness(
    tmp_path: Path, project: Path, below: Callable[..., ProcessLookup]
) -> None:
    hook_record(project, CODEX_SESSION, "codex", CODEX)
    another = replace(CODEX, pid=CODEX.pid + 1)
    chain = below(another)

    def lookup(pid: int) -> ProcessObservation:
        return ProcessPresent(CODEX) if pid == CODEX.pid else chain(pid)

    (line,) = claimed_here(tmp_path, project, lookup, CODEX_ENVIRON, "codex")

    assert line.endswith(
        f"rejected: {CORROBORATES} harness process (Codex pid {another.pid})"
    )
    with pytest.raises(IssueWorkError, match=CORROBORATES):
        start_issue_work(
            project, "build-observer", lookup=lookup, environ=CODEX_ENVIRON
        )


@pytest.mark.parametrize(
    ("host", "environ", "harness"),
    [
        pytest.param(CLAUDE, CLAUDE_ENVIRON, "claude-code", id="claude-code"),
        pytest.param(CODEX, CODEX_ENVIRON, "codex", id="codex"),
    ],
)
def test_a_harness_launched_inside_opencode_identifies_its_own_session(
    project: Path,
    below: Callable[..., ProcessLookup],
    host: ProcessIdentity,
    environ: Mapping[str, str],
    harness: str,
) -> None:
    session = next(value for key, value in environ.items() if "PID" not in key)
    hook_record(project, session, harness, host)
    lookup = below(host, SERVER)

    start_issue_work(project, "build-observer", lookup=lookup, environ=environ)

    (held,) = WorkStore(project).active()[0]
    assert held.session_key.startswith(harness)
    assert held.session_process is not None
    assert held.session_process.pid == host.pid


def test_a_record_naming_no_host_process_corroborates_no_claim(
    project: Path, server: Server
) -> None:
    hook_record(project, ROOT, "opencode", None)

    with pytest.raises(IssueWorkError, match="names no Host Process"):
        start_issue_work(
            project, "build-observer", lookup=server.lookup, environ=server.claim()
        )


def test_two_root_sessions_of_one_server_hold_their_own_issue_work(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.turn(project, FORK)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )
    start_issue_work(
        project, "fix-crash", lookup=server.lookup, environ=server.claim(FORK)
    )

    held = {run.session_key: run.issue_id for run in WorkStore(project).active()[0]}
    assert sorted(held.values()) == ["I_crash", "I_observer"]

    stop_issue_work(project, lookup=server.lookup, environ=server.claim(FORK))
    (kept,) = WorkStore(project).active()[0]
    assert kept.issue_id == "I_observer"


def test_a_claim_used_from_another_worktree_is_refused(
    tmp_path: Path, project: Path, server: Server
) -> None:
    server.turn(project)
    linked = linked_worktree(project, tmp_path / "linked", "linked")

    with pytest.raises(IssueWorkError) as refused:
        start_issue_work(
            linked, "build-observer", lookup=server.lookup, environ=server.claim()
        )

    assert f"is at {project} according to its freshest OpenCode hook record" in str(
        refused.value
    )
    assert WorkStore(linked).active()[0] == []


def test_issue_work_survives_a_reload(project: Path, server: Server) -> None:
    server.turn(project)
    start_issue_work(
        project, "build-observer", lookup=server.lookup, environ=server.claim()
    )
    # A reload cleans every instance up before setting any up.
    server.unobserved(project)
    server.register(project)

    resumed = server.event("execution.started", project)

    assert resumed.written == ("UserPromptSubmit",)
    (held,) = [run for run in runs(project, server.lookup) if run.issue_id]
    assert (held.state, held.orphaned) == ("running", False)


# --- The Host Process mode ``integrate --status`` reports --------------------

# A ``--standalone`` client's private server, as the #163 acceptance run
# recorded it at 2.0.22: the client's child, never registered as the service.
STANDALONE = ProcessIdentity(
    4200,
    4150,
    "opencode",
    "Thu Oct 01 09:30:00 2026",
    "/home/person/.opencode/bin/opencode serve --stdio --port 0",
)


def claimed_here(
    tmp_path: Path,
    project: Path,
    lookup: ProcessLookup,
    environ: Mapping[str, str],
    harness: Harness = "opencode",
) -> list[str]:
    """The lines of ``integrate <harness> --status`` about this command's session."""
    messages = integration_status(
        harness,
        tmp_path / f"{harness}-home",
        state_dir=tmp_path / "state",
        current=project,
        environment=IntegrationEnvironment(
            lookup=lookup,
            environ={**environ, "XDG_STATE_HOME": str(tmp_path / "xdg-state")},
            version_probe=lambda _harness: "opencode v2.0.22",
        ),
    )
    return [
        message
        for message in messages
        if message.startswith(
            ("Agent Session identity claimed here", "OpenCode Host Process mode")
        )
    ]


def test_status_names_the_shared_service_as_a_confirmed_sessions_host(
    tmp_path: Path, project: Path, server: Server
) -> None:
    server.turn(project)

    assert claimed_here(tmp_path, project, server.lookup, server.claim()) == [
        f"Agent Session identity claimed here: OpenCode session {ROOT} (from "
        "OpenCode environment), confirmed by its live hook record",
        f"OpenCode Host Process mode: shared-service (pid {SERVER.pid}, the "
        "shared 'opencode serve --service')",
    ]


def test_status_names_the_service_opencode_desktop_started_as_shared(
    tmp_path: Path, project: Path, below: Callable[..., ProcessLookup]
) -> None:
    server = Server(below(DESKTOP_SERVER, DESKTOP_WINDOW), host=DESKTOP_SERVER)
    server.turn(project)

    lines = claimed_here(tmp_path, project, server.lookup, server.claim())

    assert lines[0].endswith("confirmed by its live hook record")
    assert lines[1:] == [
        f"OpenCode Host Process mode: shared-service (pid {DESKTOP_SERVER.pid}, "
        "the shared 'opencode serve --service')"
    ]


def test_status_names_a_standalone_clients_private_server(
    tmp_path: Path, project: Path, below: Callable[..., ProcessLookup]
) -> None:
    standalone = Server(below(STANDALONE), host=STANDALONE)
    standalone.turn(project)

    lines = claimed_here(tmp_path, project, standalone.lookup, standalone.claim())

    assert lines[0].endswith("confirmed by its live hook record")
    assert lines[1:] == [
        f"OpenCode Host Process mode: standalone (pid {STANDALONE.pid}, a "
        "--standalone client's private 'opencode serve --stdio'); this session "
        "moves itself and leads Workers only on the shared service"
    ]


@pytest.mark.parametrize(
    ("lookup", "detail"),
    [
        (unobservable("ps-timeout"), "could not be observed (ps-timeout)"),
        # Observed without its arguments, the server is no mode Dashpot knows.
        (
            table_lookup(
                {
                    SERVER.pid: ProcessIdentity(
                        SERVER.pid, 1, "opencode", SERVER.started_at
                    )
                }
            ),
            "is neither 'opencode serve --service' nor 'opencode serve --stdio'",
        ),
    ],
)
def test_status_reads_a_server_it_cannot_read_as_unknown(
    tmp_path: Path,
    project: Path,
    server: Server,
    lookup: ProcessLookup,
    detail: str,
) -> None:
    server.turn(project)

    lines = claimed_here(tmp_path, project, lookup, server.claim())

    # An unobservable server still reads as unknown, never gone, so the claim
    # stays confirmed and only the mode is in doubt.
    assert lines[0].endswith("hook record")
    assert "confirmed" in lines[0]
    assert lines[1:] == [
        f"OpenCode Host Process mode: unknown (pid {SERVER.pid} {detail}); this "
        "session moves itself and leads Workers only on the shared service"
    ]


def test_status_reads_a_server_that_exits_after_confirming_as_unknown(
    tmp_path: Path,
    project: Path,
    server: Server,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server.turn(project)
    confirmed = False
    judge = diagnostics.judge_session_claims

    def confirm(*args: Any, **kwargs: Any) -> Any:
        nonlocal confirmed
        judged = judge(*args, **kwargs)
        confirmed = True
        return judged

    def lookup(pid: int) -> ProcessObservation:
        return ProcessAbsent(pid) if confirmed else server.lookup(pid)

    monkeypatch.setattr(diagnostics, "judge_session_claims", confirm)

    lines = claimed_here(tmp_path, project, lookup, server.claim())

    assert lines[1:] == [
        f"OpenCode Host Process mode: unknown (pid {SERVER.pid} has exited); this "
        "session moves itself and leads Workers only on the shared service"
    ]


def test_status_names_no_mode_for_a_claim_it_does_not_confirm(
    tmp_path: Path, project: Path, server: Server
) -> None:
    server.turn(project)
    server.event("deleted", project)

    lines = claimed_here(tmp_path, project, server.lookup, server.claim())

    assert len(lines) == 1
    assert "rejected" in lines[0]


# --- The helper -------------------------------------------------------------


def run_helper(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    destination: EventLogDestination,
    request: str,
) -> tuple[int, str, str]:
    monkeypatch.setenv(LEVEL_VARIABLE, "standard")
    monkeypatch.setattr("sys.stdin", io.StringIO(request))
    code = hook.opencode_main(event_log=destination)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_the_helper_prints_one_acknowledgment_and_logs_its_outcome(
    project: Path,
    below: Callable[..., ProcessLookup],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(
        opencode_publish,
        "publish_opencode",
        functools.partial(publish_opencode, lookup=below(SERVER)),
    )
    destination = EventLogDestination(tmp_path / "events")
    base = {
        "protocol": 2,
        "generation": GENERATION,
        "pid": SERVER.pid,
        "deadlineMs": 3000,
    }
    session = {"id": ROOT, "root": ROOT, "location": str(project)}

    code, out, _err = run_helper(
        monkeypatch,
        capsys,
        destination,
        json.dumps({**base, "kind": "register", "location": str(project)}),
    )
    for sequence, kind in enumerate(["started", "interrupted"]):
        event = {
            "id": f"evt_{sequence}",
            "type": f"session.execution.{kind}",
            "sequence": sequence,
        }
        if kind == "interrupted":
            event["reason"] = "user"
        run_helper(
            monkeypatch,
            capsys,
            destination,
            json.dumps({**base, "kind": "event", "session": session, "event": event}),
        )

    assert (code, json.loads(out)) == (0, {"result": "accepted", "sessions": []})
    outcomes = written_events(destination.directory, "hook.outcome")
    assert [
        (
            event["dashpot.process.kind"],
            event["dashpot.hook.event"],
            event.get("dashpot.agent_session.state"),
            event.get("dashpot.hook.reason"),
        )
        for event in outcomes
    ] == [
        ("hook:opencode:register", "register", None, None),
        ("hook:opencode:event", "UserPromptSubmit", "running", None),
        ("hook:opencode:event", "Stop", "waiting", "user"),
    ]


def test_the_helper_answers_a_malformed_request_with_no_acknowledgment(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    destination = EventLogDestination(tmp_path / "events")

    code, out, err = run_helper(monkeypatch, capsys, destination, "{not json")

    assert (code, out) == (hook.NON_BLOCKING_FAILURE_EXIT_CODE, "")
    assert "dashpot OpenCode hook" in err
    (outcome,) = written_events(destination.directory, "hook.outcome")
    assert outcome["dashpot.process.kind"] == "hook:opencode"
    assert outcome["dashpot.outcome.result"] == "failed"
    assert "dashpot.hook.event" not in outcome


def test_the_helper_gives_up_at_its_deadline(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    def stalled(*_args: object, **_kwargs: object) -> OpenCodeOutcome:
        time.sleep(5)
        raise AssertionError("the deadline should have interrupted the helper")

    monkeypatch.setattr(opencode_publish, "publish_opencode", stalled)
    monkeypatch.setattr(hook, "OPENCODE_DEADLINE_GRACE_SECONDS", 0.05)
    request = {
        "protocol": 2,
        "kind": "register",
        "generation": GENERATION,
        "location": str(project),
        "pid": SERVER.pid,
        "deadlineMs": 50,
    }

    code, out, err = run_helper(
        monkeypatch,
        capsys,
        EventLogDestination(tmp_path / "events"),
        json.dumps(request),
    )

    assert (code, out) == (hook.NON_BLOCKING_FAILURE_EXIT_CODE, "")
    assert "deadline passed" in err

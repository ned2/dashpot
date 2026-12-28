"""A background Claude Code session's ``SessionEnd`` ends its run only if it does not return (#530).

Claude Code's supervisor starts a ``--bg`` session again, in a new process,
when its worker is killed, and the worker's ``SessionEnd`` is the one a
stopped worker publishes. The publisher hands such an end to a settler that
watches for the session; each test replays the hooks in the order Claude Code
2.1.358 produces them (ADR 0187).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest

from dashpot import hook
from dashpot.core.event_log import EventLogDestination
from dashpot.core.model import AgentRun
from dashpot.event_logs import LEVEL_VARIABLE
from dashpot.sessions.agent_runs import observe_agent_runs
from dashpot.sessions.deferred_end import (
    POLL_SECONDS,
    RETURN_SECONDS,
    DeferredEnd,
    Settlement,
    settle_session_end,
)
from dashpot.sessions.hook_publish import HookPublication, publish_hook_event
from dashpot.sessions.hook_records import session_directory
from dashpot.sessions.integrate.registry import CLAUDE_CODE_HOOK_TIMEOUT
from dashpot.sessions.processes import (
    ProcessAbsent,
    ProcessIdentity,
    ProcessLookup,
    ProcessObservation,
    ProcessUnobservable,
)
from dashpot.sessions.work import start_issue_work, stop_issue_work
from dashpot.sessions.work_store import ActiveWork, WorkStore
from factories import CLAUDE
from helpers import table_lookup, unobservable
from test_work import CLAUDE_ENVIRON, CLAUDE_SESSION, repository, target, two_worktrees

VERSIONED = "/home/u/.local/share/claude/versions/2.1.358"
SPARE_ARGUMENTS = "claude bg-spare --bg-spare /tmp/cc-daemon-1000/ab/spare/1.claim.sock"
RESUMED_ARGUMENTS = f"{VERSIONED} --resume /home/u/.claude/projects/p/s.jsonl --name w"
PTY_HOST = ProcessIdentity(
    7700,
    1,
    "2.1.358",
    "Tue Aug 25 01:59:58 2026",
    "claude bg-pty-host --bg-pty-host /tmp/cc-daemon-1000/ab/spare/1.pty.sock"
    f" 200 50 -- {VERSIONED} --bg-spare",
)
# The claimed spare that first ran the session; its pid is the one the shared
# Claude Code environment claims.
WORKER = ProcessIdentity(
    CLAUDE.pid, PTY_HOST.pid, "2.1.358", CLAUDE.started_at, SPARE_ARGUMENTS
)
# The process the supervisor starts in its place.
RESPAWNED = ProcessIdentity(
    8888, PTY_HOST.pid, "2.1.358", "Tue Aug 25 02:10:11 2026", RESUMED_ARGUMENTS
)
SHELL = ProcessIdentity(7600, 1, "bash", "Tue Aug 25 01:00:00 2026", "/bin/bash")

RUNNING = table_lookup({PTY_HOST.pid: PTY_HOST, WORKER.pid: WORKER})
RETURNED = table_lookup({PTY_HOST.pid: PTY_HOST, RESPAWNED.pid: RESPAWNED})
STOPPED = table_lookup({})


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


@dataclass
class Clock:
    """A monotonic clock that advances only when the settler sleeps.

    ``events`` run once their time has come, as another process's hook does
    while the settler waits.
    """

    events: list[tuple[float, Callable[[], object]]] = field(default_factory=list)
    now: float = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        due = [event for event in self.events if event[0] <= self.now]
        self.events = [event for event in self.events if event[0] > self.now]
        for _at, act in due:
            act()


def publish(
    root: Path,
    event: str,
    process: ProcessIdentity,
    lookup: ProcessLookup,
    settlers: list[DeferredEnd] | None = None,
    **fields: str,
) -> HookPublication:
    """Publish one hook of the session from ``process`` at ``root``."""
    ends: list[DeferredEnd] = [] if settlers is None else settlers
    return publish_hook_event(
        {
            "session_id": CLAUDE_SESSION,
            "cwd": str(root),
            "hook_event_name": event,
            **fields,
        },
        process=process,
        harness="claude-code",
        lookup=lookup,
        settle=ends.append,
    )


def bind(root: Path, worker: ProcessIdentity = WORKER) -> ActiveWork:
    """Start the session in ``worker`` at ``root`` and opt it into Issue work."""
    lookup = table_lookup({PTY_HOST.pid: PTY_HOST, worker.pid: worker})
    publish(root, "SessionStart", worker, lookup, source="startup")
    start_issue_work(root, "build-observer", lookup=lookup, environ=CLAUDE_ENVIRON)
    (work,) = WorkStore(root).active()[0]
    return work


def end(root: Path, worker: ProcessIdentity = WORKER) -> DeferredEnd:
    """End the session as a killed or stopped worker does, for a settler to settle."""
    settlers: list[DeferredEnd] = []
    lookup = table_lookup({PTY_HOST.pid: PTY_HOST, worker.pid: worker})
    publication = publish(root, "SessionEnd", worker, lookup, settlers, reason="other")
    assert publication.work == "deferred"
    (deferred,) = settlers
    return deferred


def respawn(root: Path) -> HookPublication:
    """Publish the ``SessionStart`` of the process the supervisor started."""
    return publish(root, "SessionStart", RESPAWNED, RETURNED, source="resume")


def settle(deferred: DeferredEnd, clock: Clock | None = None) -> Settlement:
    """Run the settler to its decision without waiting in real time."""
    clock = clock or Clock()
    return settle_session_end(deferred, STOPPED, clock=clock, sleep=clock.sleep)


def runs(root: Path, lookup: ProcessLookup, *others: Path) -> list[AgentRun]:
    """The bound Agent Runs observation shows at ``root`` and any other Worktrees."""
    observed, _diagnostics = observe_agent_runs(
        {"project:example": [target(worktree) for worktree in (root, *others)]},
        Path("/nonexistent-global-store"),
        lookup=lookup,
    )
    return [run for run in observed if run.issue_id is not None]


# --- Only a worker of the supervisor defers its end --------------------------


@pytest.mark.parametrize("arguments", [SPARE_ARGUMENTS, RESUMED_ARGUMENTS])
def test_a_background_sessions_end_is_left_to_a_settler(
    tmp_path: Path, arguments: str
) -> None:
    root = repository(tmp_path / "repo").resolve()
    worker = replace(WORKER, arguments=arguments)
    work = bind(root, worker)

    deferred = end(root, worker)

    assert deferred.settles_by == "session-return"
    assert WorkStore(root).active()[0] == [work]
    assert not session_directory(root).joinpath(f"{CLAUDE_SESSION}.json").exists()


@pytest.mark.parametrize(
    "client",
    [
        pytest.param(replace(CLAUDE, arguments="claude"), id="terminal"),
        pytest.param(replace(CLAUDE, arguments="claude -p hello"), id="headless"),
        pytest.param(
            replace(WORKER, parent_pid=SHELL.pid, arguments=RESUMED_ARGUMENTS),
            id="versioned-resume",
        ),
        pytest.param(
            replace(
                WORKER,
                parent_pid=SHELL.pid,
                arguments=f"{VERSIONED} --session-id 01a05099 -p hello",
            ),
            id="versioned-session-id",
        ),
    ],
)
def test_a_session_no_supervisor_runs_ends_its_run_at_once(
    tmp_path: Path, client: ProcessIdentity
) -> None:
    root = repository(tmp_path / "repo").resolve()
    lookup = table_lookup({SHELL.pid: SHELL, client.pid: client})
    publish(root, "SessionStart", client, lookup, source="startup")
    start_issue_work(root, "build-observer", lookup=lookup, environ=CLAUDE_ENVIRON)
    settlers: list[DeferredEnd] = []

    publication = publish(root, "SessionEnd", client, lookup, settlers, reason="other")

    assert publication.work == "ended"
    assert settlers == []
    assert WorkStore(root).active() == ([], [])


def test_a_terminals_end_never_asks_about_its_parent(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    asked: list[int] = []

    def lookup(pid: int) -> ProcessObservation:
        asked.append(pid)
        return ProcessUnobservable(pid, "ps-timeout")

    publish(root, "SessionEnd", replace(CLAUDE, parent_pid=SHELL.pid), lookup)

    assert SHELL.pid not in asked


@pytest.mark.parametrize(
    "parent",
    [
        pytest.param(
            ProcessUnobservable(PTY_HOST.pid, "ps-timeout"), id="unobservable"
        ),
        pytest.param(ProcessAbsent(PTY_HOST.pid), id="gone"),
    ],
)
def test_a_replacement_whose_parent_is_unknown_is_left_to_a_settler(
    tmp_path: Path, parent: ProcessObservation
) -> None:
    root = repository(tmp_path / "repo").resolve()
    worker = replace(WORKER, arguments=RESUMED_ARGUMENTS)
    bind(root, worker)

    publication = publish(root, "SessionEnd", worker, lambda _pid: parent)

    assert publication.work == "deferred"


def test_a_spare_whose_pty_host_was_killed_is_left_to_a_settler(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    bind(root)
    init = ProcessIdentity(1, 0, "systemd", "Tue Aug 25 00:00:00 2026", "/sbin/init")
    orphan = replace(WORKER, parent_pid=init.pid)

    publication = publish(
        root, "SessionEnd", orphan, table_lookup({init.pid: init, orphan.pid: orphan})
    )

    assert publication.work == "deferred"


def test_a_replacement_whose_pty_host_was_killed_ends_its_run_at_once(
    tmp_path: Path,
) -> None:
    # The known gap: its arguments are ones a person can run, and its parent,
    # the process that adopted it, is no PTY host.
    root = repository(tmp_path / "repo").resolve()
    bind(root)
    init = ProcessIdentity(1, 0, "systemd", "Tue Aug 25 00:00:00 2026", "/sbin/init")
    orphan = replace(WORKER, parent_pid=init.pid, arguments=RESUMED_ARGUMENTS)

    publication = publish(
        root, "SessionEnd", orphan, table_lookup({init.pid: init, orphan.pid: orphan})
    )

    assert publication.work == "ended"


def test_a_cleared_background_conversation_leaves_the_next_ones_work_alone(
    tmp_path: Path,
) -> None:
    # ``/clear`` ends the conversation and starts another in the same process.
    root = repository(tmp_path / "repo").resolve()
    work = bind(root)
    deferred = end(root)
    following = "0c1ea4ed-0000-4000-8000-000000000001"
    publish(root, "SessionStart", WORKER, RUNNING, session_id=following, source="clear")
    start_issue_work(
        root,
        "fix-crash",
        lookup=RUNNING,
        environ={**CLAUDE_ENVIRON, "CLAUDE_CODE_SESSION_ID": following},
    )
    (started,) = [run for run in WorkStore(root).active()[0] if run != work]

    assert settle(deferred) == Settlement("ended", ((root, work),))
    assert WorkStore(root).active()[0] == [started]


def test_an_unbound_background_session_needs_no_settler(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    publish(root, "SessionStart", WORKER, RUNNING, source="startup")
    settlers: list[DeferredEnd] = []

    publication = publish(root, "SessionEnd", WORKER, RUNNING, settlers)

    assert publication.work == "unchanged"
    assert settlers == []


# --- The settler watches for the session ------------------------------------


@pytest.mark.parametrize(
    "returns_after",
    [
        # The longest delay measured from the end to the new SessionStart.
        14.5,
        # The same, with a SessionStart hook that uses its whole timeout.
        14.5 + CLAUDE_CODE_HOOK_TIMEOUT,
    ],
)
def test_a_respawned_session_keeps_its_run(
    tmp_path: Path, returns_after: float
) -> None:
    root = repository(tmp_path / "repo").resolve()
    work = bind(root)
    deferred = end(root)
    assert [run.orphaned for run in runs(root, STOPPED)] == [True]
    published: list[HookPublication] = []
    clock = Clock([(returns_after, lambda: published.append(respawn(root)))])

    settled = settle(deferred, clock)

    assert settled == Settlement()
    assert clock.now < RETURN_SECONDS
    assert [item.work for item in published] == ["continued"]
    (kept,) = WorkStore(root).active()[0]
    assert (kept.run_id, kept.started_at, kept.issue_id) == (
        work.run_id,
        work.started_at,
        work.issue_id,
    )
    (shown,) = runs(root, RETURNED)
    assert (shown.orphaned, shown.issue_id) == (False, work.issue_id)


def test_a_session_that_does_not_return_ends_its_run_at_the_deadline(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    work = bind(root)
    deferred = end(root)
    present_at: list[tuple[float, bool]] = []
    clock = Clock()

    def sleep(seconds: float) -> None:
        clock.sleep(seconds)
        present_at.append((clock.now, WorkStore(root).active()[0] == [work]))

    settled = settle_session_end(deferred, STOPPED, clock=clock, sleep=sleep)

    assert settled == Settlement("ended", ((root, work),))
    assert WorkStore(root).active() == ([], [])
    # It ends nothing before the deadline, and does not run past it.
    assert all(held for _at, held in present_at)
    assert RETURN_SECONDS <= present_at[-1][0] < RETURN_SECONDS + POLL_SECONDS


def test_a_settler_that_cannot_read_the_sessions_record_ends_nothing(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    work = bind(root)
    deferred = end(root)
    session_directory(root).joinpath(f"{CLAUDE_SESSION}.json").write_text("{")

    assert settle(deferred) == Settlement()
    assert WorkStore(root).active()[0] == [work]


def test_a_record_unreadable_at_first_does_not_keep_the_run(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    work = bind(root)
    deferred = end(root)
    record = session_directory(root) / f"{CLAUDE_SESSION}.json"
    record.write_text("{")

    settled = settle(deferred, Clock([(5.0, record.unlink)]))

    assert settled == Settlement("ended", ((root, work),))


def test_an_end_that_carries_no_time_ends_nothing(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    work = bind(root)
    deferred = end(root).model_copy(update={"ended_at": None})

    assert settle(deferred) == Settlement()
    assert WorkStore(root).active()[0] == [work]


def test_a_late_hook_of_the_ended_process_is_no_return(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    work = bind(root)
    deferred = end(root)
    publish(root, "Stop", WORKER, RUNNING)

    assert settle(deferred) == Settlement("ended", ((root, work),))


def test_a_session_respawned_where_it_was_dispatched_keeps_its_run_elsewhere(
    tmp_path: Path,
) -> None:
    # The respawned process reports the directory the session was dispatched
    # from, although the session had entered another Worktree with its run.
    dispatched, entered = two_worktrees(tmp_path)
    work = bind(entered)
    deferred = end(entered)

    settled = settle(deferred, Clock([(11.0, lambda: respawn(dispatched))]))

    assert settled == Settlement()
    assert WorkStore(entered).active()[0] == [work]
    (waiting,) = runs(entered, RETURNED, dispatched)
    assert waiting.orphaned is True

    turn = publish(entered, "UserPromptSubmit", RESPAWNED, RETURNED)

    assert turn.work == "continued"
    (shown,) = runs(entered, RETURNED, dispatched)
    assert (shown.orphaned, shown.issue_id) == (False, work.issue_id)


def test_a_respawned_session_killed_again_is_settled_on_its_own(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    work = bind(root)
    first = end(root)
    respawn(root)

    second = end(root, RESPAWNED)

    # The first settler never saw the return, and leaves the run to the second.
    assert settle(first) == Settlement()
    settled = settle(second)
    assert settled.change == "ended"
    assert [run.run_id for _worktree, run in settled.runs] == [work.run_id]


def test_a_return_that_has_ended_again_is_no_return(tmp_path: Path) -> None:
    # A sub-agent still listed keeps the ended session's record (ADR 0095).
    root = repository(tmp_path / "repo").resolve()
    work = bind(root)
    first = end(root)
    publish(
        root, "SessionStart", RESPAWNED, unobservable("ps-timeout"), source="resume"
    )
    publish(root, "SubagentStart", RESPAWNED, RETURNED, agent_id="a1", agent_type="x")
    publish(root, "SessionEnd", RESPAWNED, unobservable("ps-timeout"), reason="other")
    record = session_directory(root) / f"{CLAUDE_SESSION}.json"
    assert json.loads(record.read_text())["state"] == "ended"

    assert settle(first) == Settlement("ended", ((root, work),))


def test_a_run_started_after_the_end_is_left(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    bind(root)
    deferred = end(root)
    # A late hook of the ending process lets one of its commands start again.
    publish(root, "Stop", WORKER, RUNNING)
    stop_issue_work(root, lookup=RUNNING, environ=CLAUDE_ENVIRON)
    start_issue_work(root, "fix-crash", lookup=RUNNING, environ=CLAUDE_ENVIRON)
    (restarted,) = WorkStore(root).active()[0]

    assert settle(deferred) == Settlement()
    assert WorkStore(root).active()[0] == [restarted]


def test_a_respawn_stopped_before_its_first_turn_ends_the_run_it_left_elsewhere(
    tmp_path: Path,
) -> None:
    dispatched, entered = two_worktrees(tmp_path)
    work = bind(entered)
    first = end(entered)
    settle(first, Clock([(11.0, lambda: respawn(dispatched))]))

    # ADR 0075: the end reaches the run's Worktree, continues it and ends it.
    settled = settle(end(entered, RESPAWNED))

    assert [run.run_id for _worktree, run in settled.runs] == [work.run_id]
    assert WorkStore(entered).active() == ([], [])


def test_a_work_stop_inside_the_window_wins(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    work = bind(root)
    deferred = end(root)

    stop_issue_work(root, session_key=work.session_key, lookup=STOPPED)

    assert settle(deferred) == Settlement()
    assert WorkStore(root).active() == ([], [])


@pytest.mark.parametrize(
    ("returned", "change"),
    [
        pytest.param(True, "unchanged", id="respawned"),
        pytest.param(False, "ended", id="stopped"),
    ],
)
def test_the_settler_records_its_own_event_log_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, returned: bool, change: str
) -> None:
    monkeypatch.setenv(LEVEL_VARIABLE, "standard")
    root = repository(tmp_path / "repo").resolve()
    work = bind(root)
    deferred = end(root)
    if returned:
        respawn(root)
    events = tmp_path / "events"
    clock = Clock()

    code = hook.settle_main(
        [deferred.wire()],
        event_log=EventLogDestination(events),
        lookup=STOPPED,
        clock=clock,
        sleep=clock.sleep,
    )

    assert code == 0
    start, outcome, finish = [
        json.loads(line)
        for path in sorted(events.glob("*.jsonl"))
        for line in path.read_bytes().splitlines()
    ]
    assert start["dashpot.process.kind"] == "hook:claude-code:SessionEnd"
    assert start["dashpot.agent_session.id"] == CLAUDE_SESSION
    assert outcome["dashpot.outcome.result"] == "succeeded"
    assert outcome["dashpot.work_store.change"] == change
    assert outcome.get("dashpot.issue.id") == (None if returned else work.issue_id)
    assert finish["process.exit.code"] == 0

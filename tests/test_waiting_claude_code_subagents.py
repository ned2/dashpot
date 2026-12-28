"""A Claude Code sub-agent waiting on its own background work is not listed (#472).

Measured on Claude Code 2.1.358
(``docs/spikes/measurements/issue-472-claude-trace.jsonl``): a sub-agent whose
turn ends with its own background command or sub-agent still running publishes
the ``SubagentStop`` a finished one does, and a second ``SubagentStart`` under
the same ``agent_id`` when that work ends. Each test replays one measured
order through the hook publisher and reads the hook record and Cleanup's
occupancy blockers. ADR 0188 says why the wait stays unlisted.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dashpot.repository.cleanup.obstacles import assess_worktree_occupancy
from dashpot.sessions.hook_publish import publish_hook_event
from dashpot.sessions.hook_records import read_stored_record
from factories import CLAUDE
from helpers import present
from test_codex_delegated_work import recorded
from test_work import CLAUDE_SESSION, two_worktrees

WORKER = "ab266d8dd4d57a42f"
REVIEWER = "a514b3840d0c0ccfa"
SIBLING = "a3044d194673a18f3"
# What the ``sub-agent`` blocker says before how a sub-agent leaves the list.
WAITING_UNLISTED = (
    "A Claude Code sub-agent waiting on background work of its own is not "
    "listed until it resumes."
)


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


def publish(
    at: Path, event: str, agent: str | None = None, *tasks: tuple[str, str]
) -> None:
    """Publish one hook event, a sub-agent's when ``agent`` is given.

    ``tasks`` are the running background tasks a stop reports, each a type and
    an id: the whole session's, with nothing that says who started one.
    """
    payload: dict[str, Any] = {
        "session_id": CLAUDE_SESSION,
        "cwd": str(at),
        "hook_event_name": event,
    }
    if agent is not None:
        payload |= {"agent_id": agent, "agent_type": "general-purpose"}
    if event in {"Stop", "SubagentStop"}:
        payload |= {
            "stop_hook_active": False,
            "background_tasks": [
                {"id": task, "type": kind, "status": "running", "description": "Work"}
                for kind, task in tasks
            ],
        }
    publish_hook_event(
        payload, process=CLAUDE, harness="claude-code", lookup=present(CLAUDE)
    )


def seen(a: Path, b: Path) -> tuple[str, list[str], list[tuple[str, ...]]]:
    """The session's state and listed sub-agents, and those blocking ``b``."""
    record = read_stored_record(recorded(a, CLAUDE_SESSION))
    blockers = assess_worktree_occupancy(b, [a, b], present(CLAUDE))
    assert {blocker.kind for blocker in blockers} <= {"sub-agent"}
    return (
        record.state,
        record.live_subagents,
        [tuple(blocker.agents) for blocker in blockers],
    )


def dispatched(at: Path) -> None:
    """Start the session and its worker, then end the dispatching turn."""
    for event in ("SessionStart", "UserPromptSubmit"):
        publish(at, event)
    publish(at, "SubagentStart", WORKER)
    publish(at, "Stop", None, ("subagent", WORKER))


def test_a_worker_waiting_on_its_own_command_is_unlisted_until_it_resumes(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    dispatched(a)
    assert seen(a, b) == ("running", [WORKER], [(WORKER,)])

    # Its turn ends with its command still running, and the lead takes in
    # the notice of that in a turn of its own.
    publish(a, "SubagentStop", WORKER, ("subagent", WORKER), ("shell", "b21552ywr"))
    assert seen(a, b) == ("waiting", [], [])
    publish(a, "UserPromptSubmit")
    publish(a, "Stop", None, ("shell", "b21552ywr"))
    assert seen(a, b) == ("waiting", [], [])

    # The command ends, which no hook reports; the worker resumes under the
    # same id, and its second stop is its last.
    publish(a, "SubagentStart", WORKER)
    assert seen(a, b) == ("running", [WORKER], [(WORKER,)])
    publish(a, "SubagentStop", WORKER, ("subagent", WORKER))
    assert seen(a, b) == ("waiting", [], [])


def test_a_worker_waiting_on_its_reviewer_leaves_the_reviewer_blocking(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    dispatched(a)
    publish(a, "SubagentStart", REVIEWER)
    publish(a, "SubagentStop", WORKER, ("subagent", WORKER), ("subagent", REVIEWER))

    # Only the reviewer is listed, and the blocker says a waiting one is not.
    assert seen(a, b) == ("running", [REVIEWER], [(REVIEWER,)])
    (blocker,) = assess_worktree_occupancy(b, [a, b], present(CLAUDE))
    assert WAITING_UNLISTED in blocker.detail

    publish(a, "SubagentStop", REVIEWER, ("subagent", REVIEWER))
    assert seen(a, b) == ("waiting", [], [])
    publish(a, "SubagentStart", WORKER)
    assert seen(a, b) == ("running", [WORKER], [(WORKER,)])
    publish(a, "SubagentStop", WORKER, ("subagent", WORKER))
    assert seen(a, b) == ("waiting", [], [])


def test_a_final_stop_that_reports_other_work_running_unlists_its_worker(
    tmp_path: Path,
) -> None:
    # The order that rules out reading a wait from the tasks a stop reports:
    # the finished sibling's stop lists the lead's command and the waiting
    # worker's. Kept listed for them, it would block Cleanup for as long as
    # work that is not its own runs.
    a, b = two_worktrees(tmp_path)
    dispatched(a)
    running = (("shell", "lead-command"), ("shell", "worker-command"))
    publish(a, "SubagentStop", WORKER, ("subagent", WORKER), *running)
    publish(a, "UserPromptSubmit")
    publish(a, "Stop", None, *running)
    publish(a, "UserPromptSubmit")
    publish(a, "SubagentStart", SIBLING)
    publish(a, "Stop", None, ("subagent", SIBLING), *running)
    assert seen(a, b) == ("running", [SIBLING], [(SIBLING,)])

    publish(a, "SubagentStop", SIBLING, ("subagent", SIBLING), *running)

    assert seen(a, b) == ("waiting", [], [])

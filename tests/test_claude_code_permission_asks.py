"""A Claude Code session's permission prompt: what opens its ask, and what ends it.

Claude Code's mod says that the session waits on a prompt, never whose, so the
record keeps one ask for the whole session (ADR 0223). Each test publishes the
hooks' events and the mod's as Claude Code 2.1.358 gives them.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dashpot.core.model import AgentRun
from dashpot.core.timestamps import utc_now
from dashpot.sessions.agent_runs import observe_agent_runs
from dashpot.sessions.hook_publish import HookPublication, publish_hook_event
from dashpot.sessions.hook_records import read_stored_record, state_directory
from dashpot.sessions.processes import ProcessIdentity
from dashpot.sessions.work import forget_named_subagents
from factories import CLAUDE
from helpers import present
from test_codex_delegated_work import recorded
from test_opencode import runs
from test_work import CLAUDE_SESSION, repository, target, two_worktrees

WORKER = "ab266d8dd4d57a42f"
OTHER = "a514b3840d0c0ccfa"
RESUMED = replace(CLAUDE, pid=9911, started_at="later")


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return repository(tmp_path / "repo").resolve()


def publish(
    at: Path, event: str, agent: str | None = None, *, process: ProcessIdentity = CLAUDE
) -> HookPublication:
    """Publish one event of the session, a sub-agent's when ``agent`` is given."""
    payload: dict[str, Any] = {
        "session_id": CLAUDE_SESSION,
        "cwd": str(at),
        "hook_event_name": event,
    }
    if agent is not None:
        payload |= {"agent_id": agent, "agent_type": "general-purpose"}
    if event.startswith("Permission"):
        payload["ask_id"] = "session"
    if event == "TurnContinued":
        payload["turn_id"] = "t2"
    return publish_hook_event(
        payload, process=process, harness="claude-code", lookup=present(process)
    )


def enter(target: Path) -> None:
    """Publish the ``PostToolUse`` of the session's own ``EnterWorktree``."""
    payload = {
        "session_id": CLAUDE_SESSION,
        "cwd": str(target),
        "hook_event_name": "PostToolUse",
        "tool_name": "EnterWorktree",
        "tool_input": {"path": str(target)},
        "tool_response": {"worktreePath": str(target)},
    }
    publish_hook_event(
        payload, process=CLAUDE, harness="claude-code", lookup=present(CLAUDE)
    )


def publish_all(at: Path, *events: str | tuple[str, str]) -> None:
    for event in events:
        if isinstance(event, str):
            publish(at, event)
        else:
            publish(at, *event)


def seen(at: Path, process: ProcessIdentity = CLAUDE) -> AgentRun:
    (run,) = runs(at, present(process))
    assert isinstance(run, AgentRun)
    assert (run.asked_at is not None) == (run.state == "asking")
    return run


def turn_clock(at: Path) -> str | None:
    return read_stored_record(recorded(at, CLAUDE_SESSION)).turn_started_at


def test_a_prompt_reads_asking_until_it_is_answered(project: Path) -> None:
    publish_all(project, "SessionStart", "UserPromptSubmit")
    before = seen(project)

    publish(project, "PermissionAsked")

    asking = seen(project)
    assert asking.state == "asking"
    assert asking.turn_started_at == before.turn_started_at

    publish(project, "PermissionReplied")

    # Allowed: the turn goes on, though no hook of Claude Code's says so.
    after = seen(project)
    assert (after.state, after.turn_started_at) == ("running", before.turn_started_at)
    kept = recorded(project, CLAUDE_SESSION)
    assert "permissionAsks" not in kept


def test_a_denied_prompt_reads_waiting(project: Path) -> None:
    publish_all(project, "UserPromptSubmit", "PermissionAsked", "Interrupt")
    assert seen(project).state == "waiting"

    publish(project, "PermissionReplied")

    assert seen(project).state == "waiting"


def test_a_prompt_told_after_its_turn_was_cut_short_starts_no_turn(
    project: Path,
) -> None:
    # Esc about a second after the prompt opened: the mod's report starts
    # beside the hook that ends the turn, and may be stored after it.
    publish_all(project, "UserPromptSubmit", "Interrupt")

    publish(project, "PermissionAsked")
    assert turn_clock(project) is None
    publish(project, "PermissionReplied")

    assert seen(project).state == "waiting"
    assert turn_clock(project) is None


def test_a_prompt_told_after_the_end_lists_no_session(project: Path) -> None:
    publish_all(project, "UserPromptSubmit", "SessionEnd")

    publish(project, "PermissionAsked")

    assert runs(project, present(CLAUDE)) == []


@pytest.mark.parametrize("cut_short", [False, True])
def test_an_answer_that_overtakes_the_end_does_not_keep_the_session_listed(
    project: Path, cut_short: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # SIGTERM, or Esc and `/clear`, with a prompt open: the answer can be
    # stamped after the end and stored before it.
    publish_all(project, "UserPromptSubmit", "PermissionAsked")
    if cut_short:
        publish(project, "Interrupt")
    ended_at = utc_now()

    publish(project, "PermissionReplied")
    monkeypatch.setattr("dashpot.sessions.hook_records.utc_now", lambda: ended_at)
    publish(project, "SessionEnd")

    assert runs(project, present(CLAUDE)) == []


@pytest.mark.parametrize("boundary", ["Stop", "UserPromptSubmit", "StopFailure"])
def test_the_sessions_own_boundary_ends_a_prompt_only_it_can_have_opened(
    project: Path, boundary: str
) -> None:
    # As when the mod is turned off, or fails, while a prompt is open.
    publish_all(project, "UserPromptSubmit", "PermissionAsked", boundary)

    assert seen(project).state != "asking"


@pytest.mark.parametrize("boundary", ["Stop", "UserPromptSubmit", "Interrupt"])
def test_the_sessions_own_boundary_leaves_a_prompt_a_sub_agent_may_have_opened(
    project: Path, boundary: str
) -> None:
    publish_all(project, "UserPromptSubmit", ("SubagentStart", WORKER))
    publish_all(project, "PermissionAsked", boundary)
    assert seen(project).state == "asking"

    publish(project, "PermissionReplied")

    assert seen(project).state == "running"


def test_a_sub_agents_prompt_starts_no_turn_of_the_idle_session(project: Path) -> None:
    publish_all(project, "UserPromptSubmit", ("SubagentStart", WORKER), "Stop")
    assert turn_clock(project) is None

    publish(project, "PermissionAsked")

    assert seen(project).state == "asking"
    assert turn_clock(project) is None
    publish(project, "PermissionReplied")
    assert seen(project).state == "running"
    publish(project, "SubagentStop", WORKER)
    assert seen(project).state == "waiting"


def test_a_prompt_ends_with_the_last_that_could_have_opened_it(project: Path) -> None:
    publish_all(project, "UserPromptSubmit", ("SubagentStart", WORKER))
    publish_all(project, ("SubagentStart", OTHER), "Stop", "PermissionAsked")

    publish(project, "SubagentStop", WORKER)
    assert seen(project).state == "asking"
    publish(project, "SubagentStop", OTHER)

    assert seen(project).state == "waiting"


def test_a_sub_agents_stop_leaves_the_prompt_of_a_turn_still_running(
    project: Path,
) -> None:
    publish_all(project, "UserPromptSubmit", ("SubagentStart", WORKER))
    publish_all(project, "PermissionAsked", ("SubagentStop", WORKER))

    assert seen(project).state == "asking"


def test_a_sub_agents_stop_leaves_the_prompt_of_a_turn_only_the_mod_reported(
    project: Path,
) -> None:
    publish_all(project, "UserPromptSubmit", ("SubagentStart", WORKER), "Stop")
    # A prompt queued before that ``Stop`` starts a turn no hook announces.
    publish_all(project, "TurnContinued", "PermissionAsked", ("SubagentStop", WORKER))

    assert seen(project).state == "asking"


def test_forgetting_the_only_sub_agent_of_an_idle_session_ends_the_prompt(
    project: Path,
) -> None:
    publish_all(project, "UserPromptSubmit", ("SubagentStart", WORKER), "Stop")
    publish(project, "PermissionAsked")

    forget_named_subagents(project, CLAUDE_SESSION, [WORKER])

    assert seen(project).state == "waiting"


@pytest.mark.parametrize("listed", [False, True])
def test_an_answer_told_late_neither_misses_the_ask_nor_moves_the_session_back(
    tmp_path: Path, listed: bool
) -> None:
    # Entering an Issue Worktree raises a prompt, and the hook that says the
    # session moved runs beside the mod's helper, which may finish later.
    project, entered = two_worktrees(tmp_path)
    publish(project, "UserPromptSubmit")
    if listed:
        publish(project, "SubagentStart", WORKER)
    publish(project, "PermissionAsked")
    enter(entered)

    publish(project, "PermissionReplied")

    record = read_stored_record(recorded(entered, CLAUDE_SESSION))
    assert (record.state, record.permission_asks) == ("running", {})
    observed, _diagnostics = observe_agent_runs(
        {"project:test": [target(project), target(entered)]},
        state_directory(),
        lookup=present(CLAUDE),
    )
    (run,) = observed
    assert (run.state, run.observation_target) == ("running", str(entered))


def test_an_answer_told_after_the_end_does_not_revive_a_session_with_a_sub_agent(
    project: Path,
) -> None:
    publish_all(project, "UserPromptSubmit", ("SubagentStart", WORKER))
    publish_all(project, "PermissionAsked", "SessionEnd")

    publish(project, "PermissionReplied")

    assert read_stored_record(recorded(project, CLAUDE_SESSION)).ended


@pytest.mark.parametrize("listed", [False, True])
def test_a_session_resumed_after_a_kill_has_no_prompt_open(
    project: Path, listed: bool
) -> None:
    publish(project, "UserPromptSubmit")
    if listed:
        publish(project, "SubagentStart", WORKER)
    publish(project, "PermissionAsked")
    # A killed session's record is not one of a live session.
    assert runs(project, present(RESUMED)) == []

    publish(project, "SessionStart", process=RESUMED)

    assert seen(project, RESUMED).state == "waiting"


def test_an_answer_after_the_session_ended_brings_nothing_back(project: Path) -> None:
    publish_all(project, "UserPromptSubmit", "PermissionAsked", "SessionEnd")

    publish(project, "PermissionReplied")

    assert runs(project, present(CLAUDE)) == []

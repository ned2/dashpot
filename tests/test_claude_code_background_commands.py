"""A waiting Claude Code session says that it waits on its Background Command (#517).

A Claude Code ``Stop`` lists what the session's turn left running, and a
command's end wakes the session by itself. Each test publishes an order that
Claude Code 2.1.358 gave
(``docs/spikes/measurements/issue-517-claude-trace.jsonl``) and reads the count
through observation. ADR 0227 says what keeps the count and what drops it.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app_harness import (
    SequenceCollector,
    dashboard_app,
    first_load_landed,
    settle_screen,
)
from dashpot.core.harness_names import Harness
from dashpot.core.model import AgentRun
from dashpot.core.timestamps import utc_now
from dashpot.sessions.hook_publish import publish_hook_event
from dashpot.sessions.hook_records import project_session_store
from dashpot.sessions.processes import ProcessIdentity
from dashpot.sessions.work import forget_named_subagents
from factories import CLAUDE, CODEX, agent_run
from helpers import absent, present, wait_until
from test_claude_code_runtime import client_run
from test_codex_delegated_work import recorded
from test_opencode import runs
from test_related_rows import related_snapshot
from test_work import CLAUDE_SESSION, CODEX_SESSION, repository, two_worktrees

NEXT_SESSION = "0a8f5b52-3f0e-4a53-9d39-5f2f0f6f1c11"
WORKER = "ab266d8dd4d57a42f"
SECRET = "deploy --token hunter2"
SHELL = {
    "id": "b21552ywr",
    "type": "shell",
    "status": "running",
    "description": "Deploy",
    "command": SECRET,
}
AGENT = {
    "id": WORKER,
    "type": "subagent",
    "status": "running",
    "description": "Work",
    "agent_type": "general-purpose",
}
MONITOR = {**SHELL, "id": "b0e6xj0bg", "type": "monitor"}


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return repository(tmp_path / "repo").resolve()


def publish(
    at: Path,
    event: str,
    *,
    session: str = CLAUDE_SESSION,
    process: ProcessIdentity = CLAUDE,
    harness: Harness = "claude-code",
    **fields: Any,
) -> None:
    payload = {"session_id": session, "cwd": str(at), "hook_event_name": event}
    publish_hook_event(
        payload | fields, process=process, harness=harness, lookup=present(process)
    )


def stop(at: Path, *tasks: object, **fields: Any) -> None:
    publish(at, "Stop", background_tasks=list(tasks), **fields)


def left_running(at: Path) -> None:
    """Run one turn that ends with a command still running."""
    publish(at, "SessionStart", source="startup")
    publish(at, "UserPromptSubmit")
    stop(at, SHELL)
    assert seen(at) == ("waiting", 1)


def shown(at: Path, process: ProcessIdentity = CLAUDE) -> AgentRun:
    (run,) = runs(at, present(process))
    assert isinstance(run, AgentRun)
    return run


def seen(at: Path, process: ProcessIdentity = CLAUDE) -> tuple[str, int | None]:
    run = shown(at, process)
    return run.state, run.background_commands


def test_a_command_left_running_shows_until_a_stop_reports_none(project: Path) -> None:
    left_running(project)

    # Its end wakes the session with a prompt of Claude Code's own.
    publish(project, "UserPromptSubmit")
    assert seen(project) == ("running", None)
    stop(project)

    assert seen(project) == ("waiting", None)
    assert "backgroundCommands" not in recorded(project, CLAUDE_SESSION)


def test_each_stop_replaces_the_count_and_keeps_nothing_else(project: Path) -> None:
    stop(project, SHELL, {**SHELL, "id": "bgefizqxy"})
    assert seen(project) == ("waiting", 2)

    stop(project, SHELL)

    assert seen(project) == ("waiting", 1)
    kept = recorded(project, CLAUDE_SESSION)
    assert kept["backgroundCommands"] == 1
    # A command line may hold a secret, so nothing of the entry is stored.
    assert SECRET not in json.dumps(kept)
    assert SHELL["id"] not in json.dumps(kept)


@pytest.mark.parametrize(
    "tasks",
    [
        [AGENT, MONITOR],
        [{**SHELL, "status": "completed"}],
        ["shell", None, 7, [], {}, {"type": ["shell"], "status": "running"}],
        {"type": "shell", "status": "running"},
        "running",
        None,
    ],
)
def test_only_running_shells_count_and_a_malformed_list_costs_nothing(
    project: Path, tasks: object
) -> None:
    publish(project, "UserPromptSubmit")
    publish(project, "Stop", background_tasks=tasks)

    assert seen(project) == ("waiting", None)

    if isinstance(tasks, list):
        # A shell beside them is still counted.
        stop(project, *tasks, SHELL)
        assert seen(project) == ("waiting", 1)


@pytest.mark.parametrize("end", ["Interrupt", "StopFailure"])
def test_a_turn_cut_short_drops_the_count(project: Path, end: str) -> None:
    left_running(project)
    publish(project, end)
    assert seen(project) == ("waiting", None)


def test_a_turn_a_goal_continues_drops_the_count(project: Path) -> None:
    left_running(project)

    publish(project, "TurnContinued", turn_id="t1")
    assert seen(project) == ("running", None)
    # Cut short, it says nothing of the command, which the turn may have ended.
    publish(project, "TurnCutShort", turn_id="t1")

    assert seen(project) == ("waiting", None)


@pytest.mark.parametrize(
    ("source", "count"),
    [("compact", 1), ("startup", None), ("resume", None), ("clear", None)],
)
def test_only_a_compaction_goes_on_with_the_wait(
    project: Path, source: str, count: int | None
) -> None:
    left_running(project)
    publish(project, "SessionStart", source=source)
    assert seen(project) == ("waiting", count)


def test_a_compaction_in_another_host_process_drops_the_count(project: Path) -> None:
    left_running(project)
    resumed = replace(CLAUDE, pid=9911, started_at="later")
    publish(project, "SessionStart", source="compact", process=resumed)
    assert seen(project, resumed)[1] is None


def test_clear_starts_a_session_that_shows_none_until_its_first_stop(
    project: Path,
) -> None:
    left_running(project)

    publish(project, "SessionEnd", reason="clear")
    publish(project, "SessionStart", session=NEXT_SESSION, source="clear")
    assert seen(project) == ("waiting", None)

    publish(project, "UserPromptSubmit", session=NEXT_SESSION)
    stop(project, SHELL, session=NEXT_SESSION)
    assert seen(project) == ("waiting", 1)


def test_a_working_sub_agent_shows_running_and_leaves_the_count(project: Path) -> None:
    publish(project, "UserPromptSubmit")
    publish(project, "SubagentStart", agent_id=WORKER)
    stop(project, AGENT, SHELL)
    assert seen(project) == ("running", None)

    # Its stop lists the session's tasks too. One more may be its own command.
    publish(
        project,
        "SubagentStop",
        agent_id=WORKER,
        background_tasks=[AGENT, SHELL, {**SHELL, "id": "bgefizqxy"}],
    )

    assert seen(project) == ("waiting", 1)


@pytest.mark.parametrize(
    ("listed", "count"),
    [({"background_tasks": [AGENT]}, None), ({"background_tasks": "none"}, 1), ({}, 1)],
)
def test_a_sub_agents_stop_that_lists_no_command_ends_the_wait(
    project: Path, listed: dict[str, Any], count: int | None
) -> None:
    publish(project, "UserPromptSubmit")
    publish(project, "SubagentStart", agent_id=WORKER)
    stop(project, AGENT, SHELL)

    publish(project, "SubagentStop", agent_id=WORKER, **listed)

    assert seen(project) == ("waiting", count)


def test_a_compaction_after_the_person_stopped_the_command_ends_the_wait(
    project: Path,
) -> None:
    left_running(project)

    # Stopping it publishes nothing. The compaction's helper is a Sub-agent
    # that never started, and its stop lists what still runs.
    publish(project, "SubagentStop", agent_id=WORKER, background_tasks=[])
    publish(project, "SessionStart", source="compact")

    assert seen(project) == ("waiting", None)


def test_a_sub_agent_that_resumes_drops_the_count(project: Path) -> None:
    # The command may be the sub-agent's own, whose end resumed it. A working
    # sub-agent may start another, too: the two cannot be told apart.
    left_running(project)
    publish(project, "SubagentStart", agent_id=WORKER)
    assert seen(project) == ("running", None)
    publish(project, "SubagentStop", agent_id=WORKER, background_tasks=[])
    assert seen(project) == ("waiting", None)


def test_forgetting_the_last_sub_agent_leaves_the_count(project: Path) -> None:
    publish(project, "UserPromptSubmit")
    publish(project, "SubagentStart", agent_id=WORKER)
    stop(project, AGENT, SHELL)

    forget_named_subagents(project, CLAUDE_SESSION, [WORKER])

    assert seen(project) == ("waiting", 1)


def test_an_open_permission_ask_shows_instead(project: Path) -> None:
    publish(project, "UserPromptSubmit")
    publish(project, "SubagentStart", agent_id=WORKER)
    stop(project, AGENT, SHELL)

    publish(project, "PermissionAsked", ask_id="session")
    assert seen(project) == ("asking", None)
    publish(project, "PermissionReplied", ask_id="session")
    assert seen(project) == ("running", None)

    # An ask changes nothing of what the session waits on.
    publish(project, "SubagentStop", agent_id=WORKER, background_tasks=[SHELL])
    assert seen(project) == ("waiting", 1)


def test_an_agent_run_shows_the_count_until_its_process_is_gone(project: Path) -> None:
    client_run(project)
    left_running(project)
    assert shown(project).issue_id is not None

    (orphan,) = runs(project, absent())

    assert (orphan.orphaned, orphan.background_commands) == (True, None)


def test_an_ended_session_that_keeps_a_sub_agent_keeps_no_count(project: Path) -> None:
    publish(project, "UserPromptSubmit")
    publish(project, "SubagentStart", agent_id=WORKER)
    stop(project, AGENT, SHELL)

    publish(project, "SessionEnd", reason="prompt_input_exit")

    kept = recorded(project, CLAUDE_SESSION)
    assert (kept["state"], kept["liveSubagents"]) == ("ended", [WORKER])
    assert "backgroundCommands" not in kept


def test_a_move_to_another_worktree_drops_the_count_until_the_next_stop(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    left_running(a)
    publish(a, "UserPromptSubmit")
    publish(
        b, "PostToolUse", tool_name="EnterWorktree", tool_response={"worktreePath": "b"}
    )
    assert "backgroundCommands" not in recorded(b, CLAUDE_SESSION)
    stop(b, SHELL)
    assert recorded(b, CLAUDE_SESSION)["backgroundCommands"] == 1


def test_the_count_is_the_freshest_records_where_a_compaction_follows_a_move(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    left_running(a)
    publish(b, "SessionStart", source="compact")
    assert recorded(b, CLAUDE_SESSION)["backgroundCommands"] == 1


@pytest.mark.parametrize("stored", [-1, "two", None, {"command": SECRET}])
def test_a_malformed_count_reads_as_none(project: Path, stored: object) -> None:
    left_running(project)
    store = project_session_store(project)
    (path,) = store.directory.glob("*.json")
    path.write_text(
        json.dumps(json.loads(path.read_text()) | {"backgroundCommands": stored})
    )
    assert seen(project) == ("waiting", None)


@pytest.mark.parametrize(
    ("harness", "session", "process"),
    [
        ("codex", CODEX_SESSION, CODEX),
        (
            "opencode",
            "ses_0123456789abcdef",
            ProcessIdentity(77, 1, "opencode", "then"),
        ),
    ],
)
def test_other_harnesses_read_as_before(
    project: Path, harness: Harness, session: str, process: ProcessIdentity
) -> None:
    # Neither reports its commands; a field of that name would mean nothing.
    publish(
        project,
        "Stop",
        session=session,
        process=process,
        harness=harness,
        background_tasks=[SHELL],
    )
    assert seen(project, process) == ("waiting", None)


@pytest.mark.asyncio
async def test_the_sessions_pane_tells_the_two_kinds_of_waiting_apart() -> None:
    def waiting(name: str, commands: int | None) -> AgentRun:
        return agent_run(
            f"claude-code:{name}",
            harness="claude-code",
            state="waiting",
            last_activity_at=utc_now(),
        ).model_copy(update={"background_commands": commands})

    snapshot = related_snapshot()
    located = snapshot.agent_runs[0]
    place = {
        name: getattr(located, name)
        for name in ("observation_target", "observation_project_id", "branch")
    }
    several = [
        waiting(name, commands).model_copy(update=place)
        for name, commands in (("person", None), ("one", 1), ("two", 2))
    ]
    app = dashboard_app(
        SequenceCollector(snapshot.model_copy(update={"agent_runs": several}))
    )
    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await settle_screen(app, pilot, "the Sessions pane")
        table = app.dashboard.sessions_pane().table
        lines = [
            "".join(segment.text for segment in table.render_line(line)).rstrip()
            for line in range(1, 4)
        ]

    assert all("◐" in line for line in lines)
    # ACTIVITY follows the Glyph, HARNESS and ISSUE.
    rows = [[cell for cell in line.split("  ") if cell.strip()] for line in lines]
    assert sorted(row[3].strip() for row in rows) == [
        "idle <1m",
        "waiting on 2 commands <1m",
        "waiting on command <1m",
    ]

"""A turn no prompt announced reads running, from what its harness reports of it (#720).

A Codex goal turn publishes ``Stop`` alone among the hooks Dashpot had
registered, and a Claude Code turn that a goal continues publishes no prompt.
Nor does the turn of a prompt queued in Claude Code's terminal, which was
published as it was queued (#879). Codex's ``PostModelRequest`` hook, and the
events Claude Code's mod writes, report such a turn. Each test replays an order
the harnesses gave through the publisher and reads it through observation (ADR
0226, ADR 0231).
"""

from __future__ import annotations

import io
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from dashpot import entry, hook
from dashpot.core.json_records import HookRecordError
from dashpot.core.model import AgentRun
from dashpot.sessions.hook_publish import HookPublication, publish_hook_event
from dashpot.sessions.hook_records import read_stored_record, state_directory
from dashpot.sessions.processes import ProcessIdentity
from dashpot.sessions.turn_reports import needs_no_publisher
from dashpot.sessions.work_store import WorkStore
from factories import CLAUDE, CODEX
from helpers import present
from test_claude_code_runtime import client_run
from test_codex_delegated_work import CHILD, recorded
from test_opencode import runs
from test_work import CLAUDE_SESSION, CODEX_SESSION, repository, two_worktrees

PROMPTED, GOAL, NEXT = "turn-prompted", "turn-goal", "turn-next"
RESUMED = ProcessIdentity(4243, 1, "codex", "Tue Aug 25 04:00:00 2026")


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return repository(tmp_path / "repo").resolve()


def codex_event(at: Path, event: str, turn: str, **fields: Any) -> dict[str, Any]:
    """One Codex hook payload of the session's own thread."""
    payload: dict[str, Any] = {
        "session_id": CODEX_SESSION,
        "cwd": str(at),
        "hook_event_name": event,
        "turn_id": turn,
    }
    if event == "PostModelRequest":
        payload |= {
            "thread_id": CODEX_SESSION,
            "kind": "sampling",
            "status": "completed",
            "attempt_number": 1,
        }
    return payload | fields


def codex(
    at: Path, event: str, turn: str, *, host: ProcessIdentity = CODEX, **fields: Any
) -> HookPublication:
    return publish_hook_event(
        codex_event(at, event, turn, **fields),
        process=host,
        harness="codex",
        lookup=present(host),
    )


def claude(at: Path, event: str, **fields: Any) -> HookPublication:
    return publish_hook_event(
        {
            "session_id": CLAUDE_SESSION,
            "cwd": str(at),
            "hook_event_name": event,
            **fields,
        },
        process=CLAUDE,
        harness="claude-code",
        lookup=present(CLAUDE),
    )


def seen(at: Path, process: ProcessIdentity = CODEX) -> AgentRun:
    (run,) = runs(at, present(process))
    assert isinstance(run, AgentRun)
    return run


def goal_begins(at: Path) -> None:
    """A prompt's turn sets a goal and ends, and the goal's first request completes."""
    codex(at, "SessionStart", PROMPTED)
    codex(at, "UserPromptSubmit", PROMPTED)
    codex(at, "Stop", PROMPTED)
    assert seen(at).state == "waiting"
    codex(at, "PostModelRequest", GOAL)


# --- Codex --------------------------------------------------------------------


def test_a_codex_goal_turn_reads_running_until_its_stop(project: Path) -> None:
    goal_begins(project)

    running = seen(project)
    assert running.state == "running"
    assert running.turn_started_at is not None
    codex(project, "PostModelRequest", GOAL)
    assert seen(project).turn_started_at == running.turn_started_at

    codex(project, "Stop", GOAL)
    assert (seen(project).state, seen(project).turn_started_at) == ("waiting", None)
    assert "reportedTurnId" not in recorded(project)

    # Each goal turn has an id of its own.
    codex(project, "PostModelRequest", NEXT)
    assert seen(project).state == "running"
    codex(project, "Interrupt", NEXT)
    assert seen(project).state == "waiting"


def test_a_report_leaves_the_sessions_last_event_and_place_as_they_were(
    project: Path,
) -> None:
    goal_begins(project)

    record = recorded(project)

    assert (record["event"], record["turnId"]) == ("Stop", PROMPTED)
    assert record["reportedTurnId"] == GOAL
    assert "turnReport" not in record


def test_a_report_stored_after_its_turn_ended_begins_nothing(project: Path) -> None:
    goal_begins(project)
    for end in ("Stop", "Interrupt"):
        codex(project, end, GOAL)

        codex(project, "PostModelRequest", GOAL)

        assert seen(project).state == "waiting"
        # Another hook in between does not make it news.
        codex(project, "SessionStart", GOAL, source="compact")
        codex(project, "PostModelRequest", GOAL)
        assert seen(project).state == "waiting"


@pytest.mark.parametrize("status", ["failed", "cancelled"])
def test_a_goal_turn_whose_request_fails_does_not_stay_running(
    project: Path, status: str
) -> None:
    # Codex publishes no ``Stop`` for it, so nothing else would end it.
    goal_begins(project)

    codex(project, "PostModelRequest", GOAL, status=status)
    assert seen(project).state == "waiting"

    # Codex tried again, and the turn went on.
    codex(project, "PostModelRequest", GOAL, attempt_number=2)
    assert seen(project).state == "running"
    # Its own compaction ends it as well, and one in the background does not.
    codex(
        project, "PostModelRequest", GOAL, status=status, kind="background_compaction"
    )
    assert seen(project).state == "running"
    codex(
        project, "PostModelRequest", GOAL, status=status, kind="foreground_compaction"
    )
    assert seen(project).state == "waiting"


@pytest.mark.parametrize("tool_first", [True, False])
def test_a_follow_up_stored_beside_the_first_report_leaves_the_turn_the_goals(
    project: Path, tool_first: bool
) -> None:
    # Codex runs both hooks at once, so the store's lock decides their order.
    codex(project, "UserPromptSubmit", PROMPTED)
    codex(project, "Stop", PROMPTED)
    order = ["PostToolUse", "PostModelRequest"]
    for event in order if tool_first else reversed(order):
        codex(project, event, GOAL, tool_name="collaborationfollowup_task")
        assert seen(project).state == "running"

    codex(project, "PostModelRequest", GOAL, status="failed")

    assert seen(project).state == "waiting"


def test_a_prompts_own_turn_runs_through_a_request_that_failed(project: Path) -> None:
    codex(project, "UserPromptSubmit", PROMPTED)
    started = seen(project).turn_started_at

    codex(project, "PostModelRequest", PROMPTED, status="failed")

    assert (seen(project).state, seen(project).turn_started_at) == ("running", started)


def test_a_prompt_that_joins_a_goal_turn_leaves_it_the_goals(project: Path) -> None:
    goal_begins(project)
    codex(project, "UserPromptSubmit", GOAL)
    codex(project, "PostModelRequest", GOAL, status="failed")
    assert seen(project).state == "waiting"

    # One that begins a turn of its own is not ended by the goal turn's report.
    codex(project, "PostModelRequest", NEXT)
    codex(project, "UserPromptSubmit", PROMPTED)
    codex(project, "PostModelRequest", NEXT, status="failed")
    assert seen(project).state == "running"
    assert "reportedTurnId" not in recorded(project)


@pytest.mark.parametrize(
    "fields",
    [
        {"agent_id": CHILD},
        {"thread_id": CHILD},
        {"kind": "foreground_compaction"},
        {"kind": "background_compaction"},
        {"turn_id": None},
    ],
)
def test_a_request_that_is_not_the_sessions_turn_begins_nothing(
    project: Path, fields: dict[str, Any]
) -> None:
    codex(project, "UserPromptSubmit", PROMPTED)
    codex(project, "Stop", PROMPTED)
    before = recorded(project)

    codex(project, "PostModelRequest", GOAL, **fields)

    assert recorded(project) == before


def test_a_goal_turn_over_leaves_its_sub_agent_running(project: Path) -> None:
    goal_begins(project)
    codex(project, "SubagentStart", "turn-child", agent_id=CHILD)

    codex(project, "PostModelRequest", GOAL, status="failed")

    held = seen(project)
    assert (held.state, held.turn_started_at) == ("running", None)
    codex(project, "SubagentStop", "turn-child", agent_id=CHILD)
    assert seen(project).state == "waiting"


def test_a_report_says_nothing_of_a_session_it_finds_no_live_record_of(
    project: Path,
) -> None:
    codex(project, "PostModelRequest", GOAL)
    assert not list(project.rglob("*session-*.json"))

    # One left by another Host Process is not this one's either.
    codex(project, "UserPromptSubmit", PROMPTED)
    codex(project, "Stop", PROMPTED)
    codex(project, "PostModelRequest", GOAL, host=RESUMED)
    assert seen(project).state == "waiting"


def test_a_compaction_keeps_a_goal_turn_running(project: Path) -> None:
    goal_begins(project)

    codex(project, "SessionStart", GOAL, source="compact")
    assert seen(project).state == "running"
    codex(project, "PostModelRequest", GOAL, status="failed")

    assert seen(project).state == "waiting"


def test_a_turn_id_that_is_no_text_ends_nothing(project: Path) -> None:
    goal_begins(project)
    publish_hook_event(
        codex_event(project, "Stop", GOAL) | {"turn_id": 7},
        process=CODEX,
        lookup=present(CODEX),
    )

    assert "endedTurnId" in recorded(project)
    assert recorded(project)["endedTurnId"] == PROMPTED


# --- Claude Code --------------------------------------------------------------


def test_a_claude_code_turn_a_goal_continues_reads_running(project: Path) -> None:
    claude(project, "UserPromptSubmit", prompt_id="p1")
    claude(project, "Stop", prompt_id="p1", stop_hook_active=False)
    assert seen(project, CLAUDE).state == "waiting"

    claude(project, "TurnContinued", turn_id="t1")
    assert seen(project, CLAUDE).state == "running"
    claude(project, "Stop", prompt_id="p1", stop_hook_active=True)
    assert seen(project, CLAUDE).state == "waiting"

    # A second verdict continues the same turn.
    claude(project, "TurnContinued", turn_id="t1")
    assert seen(project, CLAUDE).state == "running"
    claude(project, "Stop", prompt_id="p1", stop_hook_active=True)
    assert seen(project, CLAUDE).state == "waiting"


@pytest.mark.parametrize("end", ["Interrupt", "StopFailure"])
def test_a_continuation_reported_after_it_was_cut_short_ends(
    project: Path, end: str
) -> None:
    claude(project, "UserPromptSubmit", prompt_id="p1")
    claude(project, "Stop", prompt_id="p1")
    claude(project, end, prompt_id="p1")
    claude(project, "TurnContinued", turn_id="t1")

    claude(project, "TurnCutShort", turn_id="t1")

    assert seen(project, CLAUDE).state == "waiting"


def test_a_continuation_cut_short_does_not_end_the_next_prompts_turn(
    project: Path,
) -> None:
    claude(project, "UserPromptSubmit", prompt_id="p1")
    claude(project, "Stop", prompt_id="p1")
    claude(project, "TurnContinued", turn_id="t1")
    claude(project, "UserPromptSubmit", prompt_id="p2")

    claude(project, "TurnCutShort", turn_id="t1")
    claude(project, "Interrupt", prompt_id="p1")

    assert seen(project, CLAUDE).state == "running"


def test_a_continuation_asks_and_its_ask_ends_with_it(project: Path) -> None:
    claude(project, "UserPromptSubmit", prompt_id="p1")
    claude(project, "Stop", prompt_id="p1")
    claude(project, "TurnContinued", turn_id="t1")
    claude(project, "PermissionAsked", ask_id="session")
    assert seen(project, CLAUDE).state == "asking"

    claude(project, "TurnCutShort", turn_id="t1")
    assert seen(project, CLAUDE).state == "waiting"

    # While a sub-agent works, the ask may be its own (ADR 0223).
    claude(project, "TurnContinued", turn_id="t1")
    claude(project, "SubagentStart", agent_id="a1")
    claude(project, "PermissionAsked", ask_id="session")
    claude(project, "TurnCutShort", turn_id="t1")
    assert seen(project, CLAUDE).state == "asking"


def test_a_report_from_the_worktree_a_session_left_does_not_take_it_back(
    tmp_path: Path,
) -> None:
    left, entered = two_worktrees(tmp_path)
    client_run(left)
    claude(left, "UserPromptSubmit", prompt_id="p1")
    claude(entered, "PostToolUse", tool_name="EnterWorktree", prompt_id="p1")
    claude(entered, "Stop", prompt_id="p1")
    carried = WorkStore(entered).active()
    assert len(carried[0]) == 1

    claude(left, "TurnContinued", turn_id="t1")

    record = read_stored_record(recorded(entered, CLAUDE_SESSION))
    assert (record.state, record.reported_turn_id) == ("running", "t1")
    assert record.cwd == str(entered)
    assert WorkStore(entered).active() == carried
    assert WorkStore(left).active() == ([], [])


def test_a_report_after_clear_changes_nothing(project: Path) -> None:
    claude(project, "UserPromptSubmit", prompt_id="p1")
    claude(project, "Stop", prompt_id="p1")
    claude(project, "SessionEnd", reason="clear")

    claude(project, "TurnContinued", turn_id="t1")

    assert runs(project, present(CLAUDE)) == []


# --- A prompt queued in Claude Code's terminal --------------------------------


def queued_behind_a_turn(at: Path, end: str = "Stop", *, prompts: int = 1) -> None:
    """Prompts queued while one's turn works, which then ends without them."""
    claude(at, "UserPromptSubmit", prompt_id="p1")
    for _ in range(prompts):
        # Published as it is queued, under the working turn's prompt.
        claude(at, "UserPromptSubmit", prompt_id="p1")
    assert seen(at, CLAUDE).state == "running"
    claude(at, end, prompt_id="p1")
    assert seen(at, CLAUDE).state == "waiting"


@pytest.mark.parametrize("prompts", [1, 2])
@pytest.mark.parametrize("before", ["Stop", "Interrupt", "StopFailure"])
def test_a_queued_prompts_own_turn_reads_running_until_its_stop(
    project: Path, before: str, prompts: int
) -> None:
    queued_behind_a_turn(project, before, prompts=prompts)

    claude(project, "TurnContinued", turn_id="t2")

    running = seen(project, CLAUDE)
    assert running.state == "running"
    assert running.turn_started_at is not None
    # The queued prompt runs under an id that nothing published before.
    claude(project, "Stop", prompt_id="p2")
    ended = seen(project, CLAUDE)
    assert (ended.state, ended.turn_started_at) == ("waiting", None)


def test_a_queued_prompt_the_working_turn_takes_in_changes_nothing(
    project: Path,
) -> None:
    claude(project, "UserPromptSubmit", prompt_id="p1")
    started = seen(project, CLAUDE).turn_started_at

    claude(project, "UserPromptSubmit", prompt_id="p1")

    taken_in = seen(project, CLAUDE)
    assert (taken_in.state, taken_in.turn_started_at) == ("running", started)
    # The mod reports nothing of it, and the turn's one ``Stop`` ends it.
    claude(project, "Stop", prompt_id="p1")
    assert seen(project, CLAUDE).state == "waiting"


@pytest.mark.parametrize("end", ["Interrupt", "StopFailure"])
@pytest.mark.parametrize("reported_first", [True, False])
def test_a_queued_prompts_turn_cut_short_reads_waiting(
    project: Path, end: str, reported_first: bool
) -> None:
    queued_behind_a_turn(project)
    # Claude Code does not wait for the end's hook, so the mod's two reports,
    # which keep their order, may be stored on either side of it.
    if not reported_first:
        claude(project, end, prompt_id="p2")
    claude(project, "TurnContinued", turn_id="t2")
    if reported_first:
        assert seen(project, CLAUDE).state == "running"
        claude(project, end, prompt_id="p2")

    claude(project, "TurnCutShort", turn_id="t2")

    assert seen(project, CLAUDE).state == "waiting"


def test_a_report_made_twice_changes_nothing_the_second_time(project: Path) -> None:
    queued_behind_a_turn(project)
    claude(project, "TurnContinued", turn_id="t2")
    before = recorded(project, CLAUDE_SESSION)

    claude(project, "TurnContinued", turn_id="t2")

    assert recorded(project, CLAUDE_SESSION) == before


def test_a_late_report_does_not_outlast_the_turn_a_prompt_announced(
    project: Path,
) -> None:
    queued_behind_a_turn(project)
    claude(project, "Interrupt", prompt_id="p2")
    claude(project, "UserPromptSubmit", prompt_id="p3")
    started = seen(project, CLAUDE).turn_started_at

    # Both reports of the interrupted turn arrive in the next prompt's.
    claude(project, "TurnContinued", turn_id="t2")
    claude(project, "TurnCutShort", turn_id="t2")

    third = seen(project, CLAUDE)
    assert (third.state, third.turn_started_at) == ("running", started)
    claude(project, "Interrupt", prompt_id="p3")
    assert seen(project, CLAUDE).state == "waiting"


def test_a_prompt_queued_behind_a_queued_prompts_turn_runs_after_it(
    project: Path,
) -> None:
    queued_behind_a_turn(project)
    claude(project, "TurnContinued", turn_id="t2")
    claude(project, "UserPromptSubmit", prompt_id="p2")
    claude(project, "Interrupt", prompt_id="p2")
    claude(project, "TurnCutShort", turn_id="t2")
    assert seen(project, CLAUDE).state == "waiting"

    claude(project, "TurnContinued", turn_id="t3")

    assert seen(project, CLAUDE).state == "running"
    claude(project, "Stop", prompt_id="p3")
    assert seen(project, CLAUDE).state == "waiting"


@pytest.mark.parametrize("end", ["Stop", "Interrupt"])
def test_a_queued_prompt_stored_after_the_stop_it_was_queued_before_still_ends(
    project: Path, end: str
) -> None:
    claude(project, "UserPromptSubmit", prompt_id="p1")
    claude(project, "Stop", prompt_id="p1")
    claude(project, "TurnContinued", turn_id="t2")
    claude(project, "UserPromptSubmit", prompt_id="p1")
    assert seen(project, CLAUDE).state == "running"

    claude(project, end, prompt_id="p2")

    assert seen(project, CLAUDE).state == "waiting"


def test_a_queued_prompt_runs_after_a_goals_turn(project: Path) -> None:
    claude(project, "UserPromptSubmit", prompt_id="p1")
    claude(project, "Stop", prompt_id="p1")
    claude(project, "TurnContinued", turn_id="t1")
    # Queued while the goal keeps the turn going, which does not take it in.
    claude(project, "UserPromptSubmit", prompt_id="p1")
    claude(project, "Stop", prompt_id="p1", stop_hook_active=True)
    assert seen(project, CLAUDE).state == "waiting"

    claude(project, "TurnContinued", turn_id="t2")

    assert seen(project, CLAUDE).state == "running"
    claude(project, "Stop", prompt_id="p2")
    assert seen(project, CLAUDE).state == "waiting"


# --- What costs no publisher --------------------------------------------------


def as_input(event: object) -> bytes:
    return json.dumps(event).encode()


def test_a_request_that_changes_nothing_needs_no_publisher(project: Path) -> None:
    def quiet(turn: str, **fields: Any) -> bool:
        return needs_no_publisher(
            as_input(codex_event(project, "PostModelRequest", turn, **fields))
        )

    # No record: Dashpot has seen nothing of the session here.
    assert quiet(GOAL)
    codex(project, "UserPromptSubmit", PROMPTED)
    assert quiet(PROMPTED)
    assert quiet(PROMPTED, status="failed")
    codex(project, "Stop", PROMPTED)
    assert quiet(PROMPTED)
    assert quiet(GOAL, agent_id=CHILD)

    assert not quiet(GOAL)
    codex(project, "PostModelRequest", GOAL)
    assert quiet(GOAL)
    assert not quiet(GOAL, status="failed")


def test_every_other_input_needs_the_publisher(project: Path) -> None:
    goal_begins(project)
    for given in (
        as_input(codex_event(project, "Stop", GOAL)),
        # The event's name in another event's text is not that event.
        as_input(codex_event(project, "Stop", GOAL, message="PostModelRequest")),
        as_input(["PostModelRequest"]),
        b'{"PostModelRequest"',
        b'"PostModelRequest\xff"',
        as_input(
            {
                "hook_event_name": "PostModelRequest",
                "kind": "sampling",
                "status": "completed",
                "turn_id": GOAL,
                "session_id": CODEX_SESSION,
                "thread_id": CODEX_SESSION,
            }
        ),
    ):
        assert not needs_no_publisher(given)


CHANGES: list[tuple[str, Callable[[dict[str, Any]], Any]]] = [
    ("as stored", lambda record: record),
    ("running", lambda record: record | {"turnStartedAt": "2026-12-29T00:00:00Z"}),
    ("blank clock", lambda record: record | {"turnStartedAt": " "}),
    ("empty clock", lambda record: record | {"turnStartedAt": ""}),
    ("clock not text", lambda record: record | {"turnStartedAt": 5}),
    ("ended turn", lambda record: record | {"endedTurnId": GOAL}),
    ("ended turn not text", lambda record: record | {"endedTurnId": [GOAL]}),
    (
        "reported",
        lambda record: (
            record | {"turnStartedAt": "2026-12-29T00:00:00Z", "reportedTurnId": GOAL}
        ),
    ),
    ("ended", lambda record: record | {"state": "ended"}),
    ("unknown state", lambda record: record | {"state": "resting"}),
    ("another version", lambda record: record | {"version": 3}),
    ("another session", lambda record: record | {"sessionId": "other"}),
    ("another harness", lambda record: record | {"harness": "claude-code"}),
    ("no harness", lambda record: {**record, "harness": None}),
    ("a list", lambda record: [record]),
]


@pytest.mark.parametrize("configured", [True, False])
@pytest.mark.parametrize("status", ["completed", "failed"])
@pytest.mark.parametrize(
    "change", [change for _, change in CHANGES], ids=[name for name, _ in CHANGES]
)
def test_the_early_reading_agrees_with_the_store(
    tmp_path: Path,
    change: Callable[[dict[str, Any]], Any],
    status: str,
    configured: bool,
) -> None:
    # What it passes over, the publisher would not have changed (ADR 0190).
    if configured:
        at = repository(tmp_path / "repo").resolve()
    else:
        at = tmp_path / "elsewhere"
        at.mkdir()
    codex(at, "UserPromptSubmit", PROMPTED)
    codex(at, "Stop", PROMPTED)
    store = at / ".dashpot/state/sessions" if configured else state_directory()
    (path,) = store.glob("*.json")
    path.write_text(json.dumps(change(json.loads(path.read_text()))))
    before = path.read_text()
    event = codex_event(at, "PostModelRequest", GOAL, status=status)

    quiet = needs_no_publisher(as_input(event))

    try:
        publish_hook_event(event, process=CODEX, lookup=present(CODEX))
    except (ValueError, HookRecordError):
        # The store refuses a record of another identity under this one's name.
        assert quiet
    assert quiet == (path.read_text() == before)


def test_a_state_path_that_cannot_be_resolved_is_the_publishers_to_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DASHPOT_STATE_DIR", "~nosuchuser_dashpot/state")
    event = codex_event(tmp_path, "PostModelRequest", GOAL)

    assert not needs_no_publisher(as_input(event))


def test_the_codex_command_leaves_before_the_publisher_loads(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(event: dict[str, Any]) -> list[str]:
        ran: list[str] = []
        monkeypatch.setattr(hook, "main", lambda stream: ran.append(stream.read()) or 0)
        monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(as_input(event))))
        assert entry.codex_hook() == 0
        return ran

    assert run(codex_event(project, "PostModelRequest", GOAL)) == []
    stop = codex_event(project, "Stop", GOAL)
    assert run(stop) == [json.dumps(stop)]


def test_the_early_reading_loads_no_model(project: Path) -> None:
    codex(project, "UserPromptSubmit", PROMPTED)
    program = (
        "import sys\nfrom dashpot.entry import codex_hook\nstatus = codex_hook()\n"
        "print(status, 'pydantic' in sys.modules, 'dashpot.hook' in sys.modules)"
    )

    completed = subprocess.run(
        [sys.executable, "-c", program],
        input=as_input(codex_event(project, "PostModelRequest", PROMPTED)),
        capture_output=True,
        check=True,
    )

    assert completed.stdout.decode().split() == ["0", "False", "False"]

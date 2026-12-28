"""A cut-short turn's late event changes nothing that belongs to a later one (#787).

Claude Code goes on without waiting for an ``Interrupt`` or ``StopFailure``
hook, so a slow one can store its event after those that followed it. Each
order here was produced on Claude Code 2.1.358 with that one hook delayed
(``docs/spikes/measurements/issue-787-claude-trace.jsonl``), save those a test
says were not. ADR 0192 holds the rules.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from dashpot.repository.cleanup.obstacles import assess_worktree_occupancy
from dashpot.sessions.hook_publish import HookPublication, publish_hook_event
from dashpot.sessions.hook_records import read_stored_record
from dashpot.sessions.processes import ProcessIdentity
from factories import CLAUDE
from helpers import present
from test_codex_delegated_work import recorded, stored
from test_work import CLAUDE_SESSION, two_worktrees

NEXT_SESSION = "0b1c2d3e-4f50-4617-8293-a4b5c6d7e8f9"
WORKER = "a54f85d7e4bf685f6"
OTHER = ProcessIdentity(8888, 1, "claude", "Tue Aug 25 03:00:00 2026")
CUT_SHORT = ["Interrupt", "StopFailure"]


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


def publish(
    at: Path,
    event: str,
    prompt: object = None,
    agent: str | None = None,
    session: str = CLAUDE_SESSION,
    process: ProcessIdentity = CLAUDE,
    **fields: object,
) -> HookPublication:
    """Publish one Claude Code hook event, a sub-agent's when ``agent`` is given."""
    payload: dict[str, Any] = {
        "session_id": session,
        "cwd": str(at),
        "hook_event_name": event,
        **fields,
    }
    if prompt is not None:
        payload["prompt_id"] = prompt
    if agent is not None:
        payload |= {"agent_id": agent, "agent_type": "general-purpose"}
    return publish_hook_event(
        payload, process=process, harness="claude-code", lookup=present(process)
    )


def listed(worktree: Path) -> set[str]:
    """Which of the two sessions the Worktree's store holds a record of."""
    return {
        session
        for session in (CLAUDE_SESSION, NEXT_SESSION)
        if stored(worktree, session) is not None
    }


def blocking(worktree: Path, *worktrees: Path) -> set[str]:
    """The kinds of session blocker a Cleanup of ``worktree`` meets."""
    return {
        blocker.kind
        for blocker in assess_worktree_occupancy(
            worktree, list(worktrees), present(CLAUDE)
        )
    }


def move(to: Path, prompt: str, process: ProcessIdentity = CLAUDE) -> None:
    """The session's turn moves it to another Worktree with ``EnterWorktree``."""
    publish(
        to,
        "PostToolUse",
        prompt,
        process=process,
        tool_name="EnterWorktree",
        tool_input={"path": str(to)},
        tool_response={"worktreePath": str(to)},
    )


@pytest.mark.parametrize("event", CUT_SHORT)
def test_a_late_event_leaves_the_third_turn_working(tmp_path: Path, event: str) -> None:
    a, _ = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "UserPromptSubmit", "second")
    publish(a, "Stop", "second")
    publish(a, "UserPromptSubmit", "third")
    before = recorded(a, CLAUDE_SESSION)
    assert before["state"] == "running"

    late = publish(a, event, "first")

    assert (late.state, late.work) == (None, "unchanged")
    assert recorded(a, CLAUDE_SESSION) == before
    # The third turn's own end still ends it.
    assert publish(a, event, "third").state == "waiting"


def test_two_overtaken_turns_events_both_leave_the_third_turn_working(
    tmp_path: Path,
) -> None:
    a, _ = two_worktrees(tmp_path)
    for prompt in ("first", "second", "third"):
        publish(a, "UserPromptSubmit", prompt)
    before = recorded(a, CLAUDE_SESSION)

    publish(a, "Interrupt", "second")
    publish(a, "Interrupt", "first")

    assert recorded(a, CLAUDE_SESSION) == before
    assert publish(a, "Interrupt", "third").state == "waiting"


def test_a_session_keeps_only_its_latest_overtaken_prompts(tmp_path: Path) -> None:
    # An interrupt before a turn's first request publishes nothing, so an
    # overtaken prompt can stay without its end; the list must not grow.
    a, _ = two_worktrees(tmp_path)
    for number in range(20):
        publish(a, "UserPromptSubmit", f"prompt-{number}")

    record = recorded(a, CLAUDE_SESSION)

    assert record["promptId"] == "prompt-19"
    assert record["overtakenPromptIds"] == [f"prompt-{n}" for n in range(11, 19)]


@pytest.mark.parametrize("event", CUT_SHORT)
def test_a_late_event_does_not_list_a_conversation_clear_ended(
    tmp_path: Path, event: str
) -> None:
    a, _ = two_worktrees(tmp_path)
    publish(a, "SessionStart", source="startup")
    publish(a, "UserPromptSubmit", "first")
    publish(a, "SessionEnd", "clear-command", reason="clear")
    publish(a, "SessionStart", session=NEXT_SESSION, source="clear")
    assert listed(a) == {NEXT_SESSION}

    late = publish(a, event, "first")

    assert late.state is None
    assert listed(a) == {NEXT_SESSION}


def test_a_late_event_does_not_revive_the_record_an_end_kept_for_its_sub_agent(
    tmp_path: Path,
) -> None:
    # The Interrupt can also come before the next conversation has started,
    # an order the run did not produce.
    a, b = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "SubagentStart", "first", WORKER)
    publish(a, "SessionEnd", "clear-command", reason="clear")
    kept = recorded(a, CLAUDE_SESSION)
    assert (kept["state"], kept["liveSubagents"]) == ("ended", [WORKER])

    publish(a, "Interrupt", "first")

    assert recorded(a, CLAUDE_SESSION) == kept
    assert blocking(b, a, b) == {"sub-agent"}
    publish(a, "SessionStart", session=NEXT_SESSION, source="clear")
    assert listed(a) == {NEXT_SESSION}
    assert recorded(a, NEXT_SESSION)["liveSubagents"] == [WORKER]


@pytest.mark.parametrize("event", CUT_SHORT)
def test_an_end_is_taken_after_a_cut_short_turns_event_stamped_later(
    tmp_path: Path, event: str
) -> None:
    # The two hooks run side by side, so the turn's event can be stamped after
    # the end and stored before it. Not an order the run produced.
    a, _ = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    path = publish(a, event, "first").path
    later = recorded(a, CLAUDE_SESSION) | {"lastActivityAt": "2999-01-01T00:00:00Z"}
    path.write_text(json.dumps(later))

    publish(a, "SessionEnd", "clear-command", reason="clear")

    assert listed(a) == set()


def test_an_end_older_than_its_sessions_next_start_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The session was resumed in the same process before its end was stored,
    # which no run produced. The end is not that of what goes on now.
    a, _ = two_worktrees(tmp_path)
    publish(a, "SessionStart", source="resume")
    publish(a, "UserPromptSubmit", "first")
    publish(a, "Interrupt", "first")
    before = recorded(a, CLAUDE_SESSION)
    monkeypatch.setattr(
        "dashpot.sessions.hook_records.utc_now", lambda: "2020-01-01T00:00:00Z"
    )

    publish(a, "SessionEnd", "clear-command", reason="clear")

    assert recorded(a, CLAUDE_SESSION) == before


def test_a_newer_interrupt_that_names_no_prompt_still_refuses_an_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only Claude Code, which names a prompt, is known to run the two hooks
    # side by side.
    a, _ = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit")
    publish(a, "Interrupt")
    monkeypatch.setattr(
        "dashpot.sessions.hook_records.utc_now", lambda: "2020-01-01T00:00:00Z"
    )

    publish(a, "SessionEnd", reason="clear")

    assert recorded(a, CLAUDE_SESSION)["state"] == "waiting"


def test_a_switched_sub_agent_with_no_known_prompt_records_none(
    tmp_path: Path,
) -> None:
    a, _ = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "SubagentStart", None, WORKER)
    publish(a, "SessionEnd", "clear-command", reason="clear")
    publish(a, "SessionStart", session=NEXT_SESSION, source="clear")

    record = recorded(a, NEXT_SESSION)

    assert record["liveSubagents"] == [WORKER]
    assert "subagentPrompts" not in record


def test_a_cut_short_turn_naming_no_prompt_still_lists_an_unseen_session(
    tmp_path: Path,
) -> None:
    # Codex's Interrupt names no prompt, and nothing says it can be late.
    a, _ = two_worktrees(tmp_path)

    assert publish(a, "Interrupt").state == "waiting"


def test_a_cut_short_turn_replaces_a_record_dashpot_cannot_read(
    tmp_path: Path,
) -> None:
    # An unreadable record is no evidence that the session ended.
    a, _ = two_worktrees(tmp_path)
    path = publish(a, "UserPromptSubmit", "first").path
    path.write_text(json.dumps(recorded(a, CLAUDE_SESSION) | {"state": "unheard-of"}))

    assert publish(a, "Interrupt", "first").state == "waiting"


def test_a_late_sub_agent_failure_leaves_its_resumed_turn_listed(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "Stop", "first")
    publish(a, "SubagentStart", "first", WORKER)
    # The failure wakes the session, whose next turn resumes the sub-agent.
    publish(a, "UserPromptSubmit", "second")
    publish(a, "SubagentStart", "second", WORKER)
    publish(a, "Stop", "second")
    before = recorded(a, CLAUDE_SESSION)
    assert (before["state"], before["liveSubagents"]) == ("running", [WORKER])

    late = publish(a, "StopFailure", "first", WORKER)

    assert late.state is None
    assert recorded(a, CLAUDE_SESSION) == before
    assert blocking(b, a, b) == {"sub-agent"}


@pytest.mark.parametrize(
    ("event", "prompt"),
    [
        ("SubagentStop", "second"),
        # Its resumed turn fails too.
        ("StopFailure", "second"),
        # A message its session sends in a later turn while it works gives its
        # events that turn's prompt, which no start of it named.
        ("StopFailure", "third"),
        ("StopFailure", None),
        # Only the events Claude Code is known not to wait for can be late.
        ("SubagentStop", "first"),
    ],
)
def test_a_resumed_sub_agents_own_end_unlists_it(
    tmp_path: Path, event: str, prompt: str | None
) -> None:
    a, b = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "SubagentStart", "first", WORKER)
    publish(a, "UserPromptSubmit", "second")
    publish(a, "SubagentStart", "second", WORKER)
    publish(a, "UserPromptSubmit", "third")
    publish(a, "Stop", "third")

    publish(a, event, prompt, WORKER)

    assert recorded(a, CLAUDE_SESSION)["liveSubagents"] == []
    assert blocking(b, a, b) == set()


def test_a_late_sub_agent_failure_is_told_after_a_resumed_turn_has_stopped(
    tmp_path: Path,
) -> None:
    # As a third turn of its session's: not an order the run produced.
    a, b = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "SubagentStart", "first", WORKER)
    publish(a, "UserPromptSubmit", "second")
    publish(a, "SubagentStart", "second", WORKER)
    publish(a, "SubagentStop", "second", WORKER)
    stopped = recorded(a, CLAUDE_SESSION)
    assert stopped["liveSubagents"] == []
    assert stopped["subagentPrompts"] == {WORKER: ["first"]}
    publish(a, "UserPromptSubmit", "third")
    publish(a, "SubagentStart", "third", WORKER)
    before = recorded(a, CLAUDE_SESSION)

    publish(a, "StopFailure", "first", WORKER)

    assert recorded(a, CLAUDE_SESSION) == before
    assert blocking(b, a, b) == {"sub-agent"}
    publish(a, "StopFailure", "third", WORKER)
    assert recorded(a, CLAUDE_SESSION)["liveSubagents"] == []


def test_a_session_keeps_the_prompts_of_few_unlisted_sub_agents(
    tmp_path: Path,
) -> None:
    # One stopped with TaskStop publishes no end, so its first start's prompt
    # outlasts the end of its resumed turn.
    a, _ = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    for number in range(12):
        publish(a, "SubagentStart", "first", f"agent-{number:02}")
        publish(a, "SubagentStart", "second", f"agent-{number:02}")
        publish(a, "SubagentStop", "second", f"agent-{number:02}")

    assert len(recorded(a, CLAUDE_SESSION)["subagentPrompts"]) == 8


def test_a_late_sub_agent_failure_is_told_after_a_conversation_switch(
    tmp_path: Path,
) -> None:
    # Not an order the run produced: which session a sub-agent's end names
    # after ``/clear`` was not measured.
    a, b = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "SubagentStart", "first", WORKER)
    publish(a, "SessionEnd", "clear-command", reason="clear")
    publish(a, "SessionStart", session=NEXT_SESSION, source="clear")
    publish(a, "UserPromptSubmit", "second", session=NEXT_SESSION)
    publish(a, "SubagentStart", "second", WORKER, session=NEXT_SESSION)

    publish(a, "StopFailure", "first", WORKER, session=NEXT_SESSION)

    assert recorded(a, NEXT_SESSION)["liveSubagents"] == [WORKER]
    assert blocking(b, a, b) == {"sub-agent"}
    publish(a, "SubagentStop", "second", WORKER, session=NEXT_SESSION)
    assert recorded(a, NEXT_SESSION)["liveSubagents"] == []


def test_a_message_to_a_working_sub_agent_does_not_strand_it(tmp_path: Path) -> None:
    # Measured with no hook delayed: started in one turn and sent a message in
    # the next while it works, it then fails naming the next turn's prompt.
    a, b = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "SubagentStart", "first", WORKER)
    publish(a, "Stop", "first")
    publish(a, "UserPromptSubmit", "second")

    publish(a, "StopFailure", "second", WORKER)

    assert recorded(a, CLAUDE_SESSION)["liveSubagents"] == []
    assert "subagentPrompts" not in recorded(a, CLAUDE_SESSION)
    assert blocking(b, a, b) == set()


def test_a_sub_agent_resumed_in_the_turn_it_failed_in_is_unlisted_by_its_late_end(
    tmp_path: Path,
) -> None:
    # Both ends would name the one prompt, so nothing tells the first from the
    # second. Dashpot takes the event at its word: kept listed, a sub-agent
    # whose first end was lost could have no later event to clear it.
    a, _ = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "SubagentStart", "first", WORKER)
    publish(a, "SubagentStart", "first", WORKER)

    publish(a, "StopFailure", "first", WORKER)

    assert recorded(a, CLAUDE_SESSION)["liveSubagents"] == []


def test_a_late_sub_agent_failure_is_told_after_its_session_moves(
    tmp_path: Path,
) -> None:
    # The record at the Worktree the session moved to learns the sub-agent's
    # starts from the record it left; not an order the run produced.
    a, b = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "SubagentStart", "first", WORKER)
    publish(a, "UserPromptSubmit", "second")
    move(b, "second")
    publish(b, "SubagentStart", "second", WORKER)

    publish(b, "StopFailure", "first", WORKER)

    assert recorded(b, CLAUDE_SESSION)["liveSubagents"] == [WORKER]

    publish(b, "StopFailure", "second", WORKER)

    assert recorded(a, CLAUDE_SESSION)["liveSubagents"] == []
    assert recorded(b, CLAUDE_SESSION)["liveSubagents"] == []


@pytest.mark.parametrize("event", CUT_SHORT)
@pytest.mark.parametrize("stopped", [False, True])
def test_a_late_event_leaves_the_session_where_the_next_turn_moved_it(
    tmp_path: Path, event: str, stopped: bool
) -> None:
    a, b = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "UserPromptSubmit", "second")
    move(b, "second")
    if stopped:
        publish(b, "Stop", "second")
    before = (recorded(a, CLAUDE_SESSION), recorded(b, CLAUDE_SESSION))
    assert blocking(b, a, b) == {"agent-session"}

    late = publish(a, event, "first")

    assert late.state is None
    assert (recorded(a, CLAUDE_SESSION), recorded(b, CLAUDE_SESSION)) == before
    assert blocking(b, a, b) == {"agent-session"}


@pytest.mark.parametrize("event", CUT_SHORT)
def test_a_late_event_is_told_when_the_next_turn_announced_no_prompt(
    tmp_path: Path, event: str
) -> None:
    # A prompt queued in a terminal names the running turn when it is queued,
    # then runs under a prompt no UserPromptSubmit named. Its move is the
    # first event to name it.
    a, b = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "UserPromptSubmit", "first")
    move(b, "queued")
    before = recorded(b, CLAUDE_SESSION)
    assert (before["state"], before["promptId"]) == ("running", "queued")

    publish(a, event, "first")

    assert recorded(b, CLAUDE_SESSION) == before
    assert blocking(b, a, b) == {"agent-session"}
    # The queued turn's own end is still taken.
    assert publish(b, event, "queued").state == "waiting"


@pytest.mark.parametrize("end", ["Stop", "Interrupt", "StopFailure"])
@pytest.mark.parametrize("moved", [False, True])
def test_a_late_event_is_told_after_a_turn_only_its_end_named(
    tmp_path: Path, end: str, moved: bool
) -> None:
    # A queued prompt that enters no Worktree is named first by its own end.
    # Each step was measured, though not in this order.
    a, b = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "UserPromptSubmit", "first")
    assert publish(a, end, "queued").state == "waiting"
    publish(a, "UserPromptSubmit", "third")
    if moved:
        move(b, "third")
    at = b if moved else a
    before = recorded(at, CLAUDE_SESSION)

    publish(a, "Interrupt", "first")

    assert recorded(at, CLAUDE_SESSION) == before
    assert before["state"] == "running"
    assert blocking(b, a, b) == ({"agent-session"} if moved else set())
    assert publish(at, "Interrupt", "third").state == "waiting"


def test_a_late_tool_event_does_not_make_an_overtaken_turn_the_running_one(
    tmp_path: Path,
) -> None:
    # No run showed a tool's hook outliving its turn's interrupt. If one does,
    # the running turn's own end must still be taken.
    a, _ = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "UserPromptSubmit", "second")
    move(a, "first")

    assert recorded(a, CLAUDE_SESSION)["promptId"] == "second"
    assert publish(a, "Interrupt", "second").state == "waiting"


def test_a_turn_that_works_on_after_an_unknown_end_can_still_end(
    tmp_path: Path,
) -> None:
    # The end of a turn whose own prompt was lost ends the turn it finds. That
    # turn's next tool event shows it running, so its end must be taken.
    a, _ = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "running")
    publish(a, "Interrupt", "lost")
    move(a, "running")
    assert recorded(a, CLAUDE_SESSION)["state"] == "running"

    assert publish(a, "Interrupt", "running").state == "waiting"


def test_another_processs_turn_does_not_overtake_this_ones(tmp_path: Path) -> None:
    # Two processes serve one session, as ``claude --resume`` of a live one
    # does. Neither goes on past the other's turn, so every end here is on time.
    a, _ = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    publish(a, "SessionStart", process=OTHER, source="resume")
    move(a, "first")
    publish(a, "UserPromptSubmit", "other", process=OTHER)
    publish(a, "Interrupt", "other", process=OTHER)
    publish(a, "SessionStart", source="compact")
    move(a, "first")
    assert recorded(a, CLAUDE_SESSION)["state"] == "running"

    assert publish(a, "Interrupt", "first").state == "waiting"


def test_another_processs_fresher_record_does_not_make_an_end_late(
    tmp_path: Path,
) -> None:
    # The other process compacts during this one's turn, so the record at the
    # Worktree this one leaves names the other, whose next prompt overtakes.
    a, b = two_worktrees(tmp_path)
    publish(a, "SessionStart", process=OTHER, source="resume")
    publish(a, "UserPromptSubmit", "first")
    publish(a, "SessionStart", process=OTHER, source="compact")
    move(b, "first")
    publish(a, "UserPromptSubmit", "other", process=OTHER)
    assert recorded(a, CLAUDE_SESSION)["overtakenPromptIds"] == ["first"]

    assert publish(b, "Interrupt", "first").state == "waiting"
    assert "agent-session" in blocking(b, a, b)


def test_a_prompt_that_comes_back_is_no_longer_overtaken(tmp_path: Path) -> None:
    # No turn has been seen to do this. If one does, its end must be taken.
    a, _ = two_worktrees(tmp_path)
    for prompt in ("first", "second", "first"):
        publish(a, "UserPromptSubmit", prompt)

    assert publish(a, "Interrupt", "first").state == "waiting"


def test_a_record_with_malformed_prompts_still_reads(tmp_path: Path) -> None:
    a, _ = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", "first")
    raw = recorded(a, CLAUDE_SESSION) | {
        "overtakenPromptIds": "first",
        "subagentPrompts": [WORKER],
    }

    record = read_stored_record(raw)

    assert (record.state, record.overtaken_prompt_ids) == ("running", [])
    assert record.subagent_prompts == {}

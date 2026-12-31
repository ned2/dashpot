"""A Sub-agent whose Host Process is recorded unreadably stays listed as unknown (#595, #891, #901).

A malformed ``subagentProcesses`` entry says another process than the
record's own runs the Sub-agent, and not which. Nothing but the Sub-agent's
own stop, or a person, then says it is over, so each test damages the entry
of a working one, publishes what follows, and reads the listing back through
the record, the scan and ``assess_worktree_occupancy`` (ADR 0225).

A malformed ``sessionProcess`` says as much of each Sub-agent the record lists
with no entry of its own (ADR 0234). A ``subagentProcesses`` that is no object
says it of every Sub-agent the record lists (ADR 0262).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from dashpot.sessions.hook_publish import publish_hook_event
from dashpot.sessions.hook_records import (
    HookRecord,
    HookRecordStore,
    build_hook_record,
    session_directory,
    subagent_hosts,
)
from dashpot.sessions.hook_scan import HookRecordClassification, classify_hook_record
from dashpot.sessions.liveness import LivenessProbe
from dashpot.sessions.processes import ProcessIdentity, ProcessLookup
from dashpot.sessions.work import forget_named_subagents
from helpers import unobservable
from test_second_host_process_subagents import (
    LEAD,
    RESUMED,
    SECOND,
    WORKER,
    alive,
    observed,
    publish,
    record,
    sub_agent_blockers,
)
from test_work import CLAUDE_SESSION, linked_worktree, repository

BOTH = alive(LEAD, RESUMED)
THIRD = "a1b2c3d4e5f607184"
MALFORMED = {**LEAD.as_record(), "pid": 2**40}
DEGRADED = f"subagentProcesses.{WORKER} names no readable Host Process"


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


@pytest.fixture
def worktrees(tmp_path: Path) -> list[Path]:
    """A Project's main checkout and the linked Worktree Cleanup is asked about."""
    main = repository(tmp_path / "repo").resolve()
    return [main, linked_worktree(main, tmp_path / "linked", "linked").resolve()]


def damage(at: Path, **fields: Any) -> None:
    """Record ``WORKER``'s Host Process unreadably in ``at``'s store, and set ``fields``.

    A ``subagentProcesses`` among them replaces the whole field instead.
    """
    path = session_directory(at) / f"{CLAUDE_SESSION}.json"
    stored = json.loads(path.read_text())
    hosts = {**stored.get("subagentProcesses", {}), WORKER: MALFORMED}
    path.write_text(json.dumps({**stored, "subagentProcesses": hosts, **fields}))


def delegating(at: Path, *agents: str) -> None:
    """The Lead's turn at ``at`` has ended, and its workers go on; ``WORKER``'s host is lost."""
    publish(at, "UserPromptSubmit", lookup=BOTH)
    for agent in (WORKER, *agents):
        publish(at, "SubagentStart", agent, lookup=BOTH)
    publish(at, "Stop", lookup=BOTH)
    damage(at)


def publish_unnamed(
    at: Path, event: str, agent: str | None = None, **fields: str
) -> None:
    """Publish an event whose hook could not name its Host Process."""
    publish_hook_event(
        {
            "session_id": CLAUDE_SESSION,
            "cwd": str(at),
            "hook_event_name": event,
            **({} if agent is None else {"agent_id": agent}),
            **fields,
        },
        harness="claude-code",
        lookup=unobservable("isolated-namespace"),
    )


def assert_unknown(
    at: Path, *others: str, host: ProcessIdentity | None = RESUMED
) -> None:
    """``at``'s record lists ``WORKER`` as unknown, with its ``host`` alive and gone."""
    stored = record(at, CLAUDE_SESSION)
    assert stored["liveSubagents"] == sorted([WORKER, *others])
    named = stored["sessionProcess"]
    assert (None if named is None else named["pid"]) == (host and host.pid)
    assert subagent_hosts(HookRecord.model_validate(stored))[WORKER] == "unreadable"
    for lookup in (BOTH, alive()):
        found = classify_hook_record(stored, LivenessProbe(lookup))
        assert WORKER in found.live_subagents
        assert DEGRADED in found.degraded


def classify(at: Path, lookup: ProcessLookup) -> HookRecordClassification:
    """What a scan makes of the session's record in ``at``'s store."""
    return classify_hook_record(record(at, CLAUDE_SESSION), LivenessProbe(lookup))


def blocked(worktrees: list[Path], lookup: ProcessLookup) -> bool:
    """Whether ``WORKER`` keeps Cleanup from the linked Worktree."""
    return any(
        WORKER in agents
        for agents, _liveness in sub_agent_blockers(worktrees[1], worktrees, lookup)
    )


def test_another_processs_events_keep_it_unknown_until_its_stop(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    delegating(main)

    publish(main, "Stop", host=RESUMED, lookup=BOTH)
    assert_unknown(main)
    # The store writes back no value it cannot read, only that there was one.
    assert record(main, CLAUDE_SESSION)["subagentProcesses"] == {WORKER: None}
    publish(main, "SessionStart", host=RESUMED, lookup=BOTH, source="resume")
    assert_unknown(main)

    # Every process named exits: nothing says the worker's own did.
    assert observed(alive(), *worktrees) == []
    assert_unknown(main)
    assert blocked(worktrees, alive())

    publish(main, "SubagentStop", WORKER, lookup=BOTH)

    settled = record(main, CLAUDE_SESSION)
    assert (settled["state"], settled["liveSubagents"]) == ("waiting", [])
    assert "subagentProcesses" not in settled
    assert not blocked(worktrees, BOTH)


@pytest.mark.parametrize("event", ["Stop", "SessionStart"])
def test_its_sessions_own_events_do_not_claim_it(
    worktrees: list[Path], event: str
) -> None:
    main, _linked = worktrees
    delegating(main, SECOND)

    publish(main, event, lookup=BOTH)

    assert_unknown(main, SECOND, host=LEAD)
    assert SECOND not in record(main, CLAUDE_SESSION)["subagentProcesses"]


@pytest.mark.parametrize("event", ["Stop", "SessionStart"])
def test_an_event_naming_no_process_keeps_it(worktrees: list[Path], event: str) -> None:
    main, _linked = worktrees
    delegating(main)

    publish_unnamed(main, event)
    assert_unknown(main, host=None)
    # Nor does the next named process take it.
    publish(main, "SessionStart", host=RESUMED, lookup=BOTH, source="resume")
    assert_unknown(main)


def test_its_own_start_names_its_process_only_where_the_hook_knew_it(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    delegating(main)

    publish_unnamed(main, "SubagentStart", WORKER)
    assert_unknown(main, host=LEAD)

    publish(main, "SubagentStart", WORKER, host=RESUMED, lookup=BOTH)

    started = record(main, CLAUDE_SESSION)
    assert started["subagentProcesses"][WORKER]["pid"] == RESUMED.pid


def test_an_ended_session_keeps_it_and_its_next_start_carries_it(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    delegating(main)
    publish(main, "Stop", host=RESUMED, lookup=BOTH)

    publish(main, "SessionEnd", host=RESUMED, lookup=BOTH, reason="exit")
    assert record(main, CLAUDE_SESSION)["state"] == "ended"
    assert_unknown(main)
    observed(alive(), *worktrees)
    assert blocked(worktrees, alive())

    publish(main, "SessionStart", lookup=BOTH, source="resume")
    assert record(main, CLAUDE_SESSION)["state"] == "running"
    assert_unknown(main, host=LEAD)


def test_an_end_naming_no_process_keeps_it_alone(worktrees: list[Path]) -> None:
    main, _linked = worktrees
    delegating(main, SECOND)
    # No record names a process either, so nothing could ever clear SECOND.
    damage(main, sessionProcess=None)

    publish_unnamed(main, "SessionEnd")

    assert record(main, CLAUDE_SESSION)["state"] == "ended"
    assert_unknown(main, host=None)


def test_an_end_naming_no_process_leaves_a_live_processs_record_current(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    delegating(main, SECOND)
    publish(linked, "UserPromptSubmit", lookup=BOTH)
    publish_unnamed(linked, "Stop")
    publish_unnamed(linked, "SessionEnd")
    # The end keeps the other worker as well: the Lead's process runs it.
    assert record(linked, CLAUDE_SESSION)["state"] == "ended"
    assert_unknown(linked, SECOND, host=None)

    # The end names no process, so it says nothing of the Lead's, and
    # observation keeps the record that names it.
    observed(BOTH, *worktrees)
    assert_unknown(main, SECOND, host=LEAD)
    # Its Sub-agents' events go on reaching that record too.
    publish(main, "SubagentStart", THIRD, lookup=BOTH)
    assert_unknown(main, SECOND, THIRD, host=LEAD)
    assert_unknown(linked, SECOND, host=None)
    publish(main, "SubagentStop", WORKER, lookup=BOTH)

    (blocker,) = sub_agent_blockers(linked, worktrees, BOTH)
    assert blocker == ((SECOND, THIRD), "live")


def test_an_unnamed_listing_does_not_replace_the_unknown_one(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    delegating(main)
    publish(linked, "UserPromptSubmit", lookup=BOTH)
    # The fresher record lists the worker with no process and no entry.
    path = session_directory(linked) / f"{CLAUDE_SESSION}.json"
    fresher = json.loads(path.read_text()) | {"sessionProcess": None}
    del fresher["subagentProcesses"]
    path.write_text(json.dumps(fresher))

    publish(linked, "SessionEnd", lookup=BOTH, reason="exit")

    assert_unknown(linked, host=LEAD)


@pytest.mark.parametrize("ended", [True, False], ids=["ended", "live"])
def test_a_follow_up_call_leaves_its_process_unknown(
    worktrees: list[Path], ended: bool
) -> None:
    main, _linked = worktrees
    delegating(main)
    if ended:
        publish(main, "SessionEnd", lookup=BOTH, reason="exit")
    call = build_hook_record(
        {
            "session_id": CLAUDE_SESSION,
            "cwd": str(main),
            "hook_event_name": "PostToolUse",
        },
        process=RESUMED,
        harness="claude-code",
    )

    HookRecordStore(session_directory(main)).write(
        call.model_copy(update={"follow_up": WORKER})
    )

    assert_unknown(main)


def test_a_follow_up_call_keeps_the_process_a_fresher_record_names(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    delegating(main)
    publish(linked, "UserPromptSubmit", lookup=BOTH)
    publish(linked, "SubagentStart", WORKER, lookup=BOTH)
    fresher = HookRecord.model_validate(record(linked, CLAUDE_SESSION))
    call = build_hook_record(
        {
            "session_id": CLAUDE_SESSION,
            "cwd": str(main),
            "hook_event_name": "PostToolUse",
        },
        process=LEAD,
        harness="claude-code",
    )

    HookRecordStore(session_directory(main)).write(
        call.model_copy(update={"follow_up": WORKER}), seed=fresher
    )

    back = HookRecord.model_validate(record(main, CLAUDE_SESSION))
    assert subagent_hosts(back)[WORKER] == back.session_process


def test_an_api_errors_end_clears_it(worktrees: list[Path]) -> None:
    main, _linked = worktrees
    delegating(main)

    publish(main, "StopFailure", WORKER, host=RESUMED, lookup=BOTH)

    assert record(main, CLAUDE_SESSION)["liveSubagents"] == []


@pytest.mark.parametrize("known", [True, False], ids=["named", "unnamed"])
def test_a_stop_from_any_process_clears_an_ended_record(
    worktrees: list[Path], known: bool
) -> None:
    main, _linked = worktrees
    delegating(main)
    publish(main, "SessionEnd", lookup=BOTH, reason="exit")
    assert_unknown(main, host=LEAD)

    if known:
        publish(main, "SubagentStop", WORKER, host=RESUMED, lookup=BOTH)
    else:
        publish_unnamed(main, "SubagentStop", WORKER)

    assert not (session_directory(main) / f"{CLAUDE_SESSION}.json").exists()


def test_a_start_from_another_process_leaves_the_session_ended(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    delegating(main)
    publish(main, "SessionEnd", lookup=BOTH, reason="exit")

    publish(main, "SubagentStart", WORKER, host=RESUMED, lookup=BOTH)

    ended = record(main, CLAUDE_SESSION)
    assert ended["state"] == "ended"
    assert ended["subagentProcesses"][WORKER]["pid"] == RESUMED.pid


@pytest.mark.parametrize("known", [True, False], ids=["named", "unnamed"])
def test_a_move_lists_it_in_both_records_until_its_stop(
    worktrees: list[Path], known: bool
) -> None:
    main, linked = worktrees
    delegating(main, SECOND)
    publish(linked, "UserPromptSubmit", lookup=BOTH)
    assert_unknown(main, SECOND, host=LEAD)
    assert_unknown(linked, SECOND, host=LEAD)

    # Another worker's stop takes only that worker from the record left behind.
    publish(linked, "SubagentStop", SECOND, lookup=BOTH)
    assert_unknown(main, host=LEAD)

    if known:
        publish(linked, "SubagentStop", WORKER, host=RESUMED, lookup=BOTH)
    else:
        publish_unnamed(linked, "SubagentStop", WORKER)

    assert record(main, CLAUDE_SESSION)["liveSubagents"] == []
    assert record(linked, CLAUDE_SESSION)["liveSubagents"] == []
    assert not blocked(worktrees, BOTH)


def test_an_end_elsewhere_keeps_it_from_the_record_left_behind(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    delegating(main)
    publish(linked, "UserPromptSubmit", lookup=BOTH)

    publish(linked, "SessionEnd", lookup=BOTH, reason="exit")

    assert not (session_directory(main) / f"{CLAUDE_SESSION}.json").exists()
    assert_unknown(linked, host=LEAD)


def test_a_fresher_record_that_never_listed_it_does_not_drop_it(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    delegating(main)
    # A second process begins at the linked Worktree, seeded by nothing of the
    # first one's, then moves to the record that alone lists the worker.
    publish(linked, "UserPromptSubmit", host=RESUMED, lookup=BOTH)
    assert record(linked, CLAUDE_SESSION)["liveSubagents"] == []

    publish(main, "UserPromptSubmit", host=RESUMED, lookup=BOTH)

    assert_unknown(main)


def test_a_conversation_switch_leaves_it_with_the_session_that_listed_it(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    delegating(main, SECOND)
    publish(main, "SessionEnd", lookup=BOTH, reason="clear")

    publish_hook_event(
        {
            "session_id": "11111111-2222-3333-4444-555555555555",
            "cwd": str(main),
            "hook_event_name": "SessionStart",
            "source": "clear",
        },
        process=LEAD,
        harness="claude-code",
        lookup=BOTH,
    )

    # The switch took the worker its process is known to run, and not this one.
    adopted = record(main, "11111111-2222-3333-4444-555555555555")
    assert adopted["liveSubagents"] == [SECOND]
    assert_unknown(main, host=LEAD)


def test_a_person_can_forget_it(worktrees: list[Path]) -> None:
    main, _linked = worktrees
    delegating(main)
    publish(main, "Stop", host=RESUMED, lookup=BOTH)

    forget_named_subagents(main, CLAUDE_SESSION, [WORKER])

    assert record(main, CLAUDE_SESSION)["liveSubagents"] == []
    assert not blocked(worktrees, BOTH)


# --- The record's own process, recorded unreadably (ADR 0234) -----------------------


# ``sessionProcess`` left out of a record altogether, rather than set to null.
ABSENT = object()


def delegating_from_a_lost_process(at: Path, *, process: object = MALFORMED) -> None:
    """The Lead's turn at ``at`` has ended and ``WORKER`` goes on; ``process`` is recorded."""
    publish(at, "UserPromptSubmit", lookup=BOTH)
    publish(at, "SubagentStart", WORKER, lookup=BOTH)
    publish(at, "Stop", lookup=BOTH)
    path = session_directory(at) / f"{CLAUDE_SESSION}.json"
    stored = json.loads(path.read_text())
    assert "subagentProcesses" not in stored
    del stored["sessionProcess"]
    named = {} if process is ABSENT else {"sessionProcess": process}
    path.write_text(json.dumps({**stored, **named}))


@pytest.mark.parametrize("process", [{}, "", 0, "claude"], ids=repr)
def test_any_other_value_than_null_is_an_unreadable_process(
    worktrees: list[Path], process: object
) -> None:
    main, _linked = worktrees
    delegating_from_a_lost_process(main, process=process)

    publish(main, "SessionStart", host=RESUMED, lookup=BOTH, source="resume")

    assert_unknown(main)


@pytest.mark.parametrize("host", [LEAD, RESUMED], ids=["its-own", "another"])
@pytest.mark.parametrize("event", ["SessionStart", "UserPromptSubmit"])
def test_no_process_takes_or_drops_the_worker_of_a_lost_session_process(
    worktrees: list[Path], event: str, host: ProcessIdentity
) -> None:
    main, _linked = worktrees
    delegating_from_a_lost_process(main)
    assert blocked(worktrees, BOTH)

    publish(main, event, host=host, lookup=BOTH)

    assert_unknown(main, host=host)
    assert record(main, CLAUDE_SESSION)["subagentProcesses"] == {WORKER: None}
    # The process that published exits, and the one that runs the worker may not have.
    observed(alive(), *worktrees)
    assert blocked(worktrees, alive())

    publish(main, "SubagentStop", WORKER, lookup=BOTH)

    assert record(main, CLAUDE_SESSION)["liveSubagents"] == []
    assert not blocked(worktrees, BOTH)


@pytest.mark.parametrize("taken", [True, False], ids=["next-event", "damaged"])
def test_a_person_can_forget_the_worker_of_a_lost_session_process(
    worktrees: list[Path], taken: bool
) -> None:
    main, _linked = worktrees
    delegating_from_a_lost_process(main)
    if taken:
        publish(main, "UserPromptSubmit", host=RESUMED, lookup=BOTH)

    forget_named_subagents(main, CLAUDE_SESSION, [WORKER])

    assert record(main, CLAUDE_SESSION)["liveSubagents"] == []
    assert not blocked(worktrees, BOTH)


def test_its_own_stop_clears_the_worker_from_a_damaged_record(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    delegating_from_a_lost_process(main)

    publish_unnamed(main, "SubagentStop", WORKER)

    assert record(main, CLAUDE_SESSION)["liveSubagents"] == []
    assert not blocked(worktrees, BOTH)


@pytest.mark.parametrize("process", [None, ABSENT], ids=["null", "absent"])
def test_a_record_that_names_no_process_still_gives_up_its_worker(
    worktrees: list[Path], process: object
) -> None:
    main, _linked = worktrees
    delegating_from_a_lost_process(main, process=process)
    assert classify(main, BOTH).degraded == ()

    # Nothing names another process, so the next one to publish takes it.
    publish(main, "UserPromptSubmit", host=RESUMED, lookup=BOTH)
    assert "subagentProcesses" not in record(main, CLAUDE_SESSION)
    assert blocked(worktrees, BOTH)
    assert not blocked(worktrees, alive(LEAD))

    delegating_from_a_lost_process(main, process=process)
    publish(main, "SessionStart", host=RESUMED, lookup=BOTH, source="resume")
    assert record(main, CLAUDE_SESSION)["liveSubagents"] == []


def test_a_damaged_record_says_which_field_is_unreadable(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    delegating_from_a_lost_process(main)

    found = classify(main, BOTH)

    # The record has no entry for the worker, so none is called malformed.
    (degraded,) = found.degraded
    assert degraded.startswith("sessionProcess.pid ")
    assert subagent_hosts(found.published) == {WORKER: "unreadable"}


def test_a_sibling_tagged_readably_keeps_its_process_beside_a_lost_one(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    delegating_from_a_lost_process(main)
    publish(main, "SubagentStart", SECOND, host=RESUMED, lookup=BOTH)
    # The Sub-agent's event named the record's process, which is lost again.
    path = session_directory(main) / f"{CLAUDE_SESSION}.json"
    stored = json.loads(path.read_text())
    hosts = {SECOND: stored["sessionProcess"]}
    path.write_text(
        json.dumps({**stored, "sessionProcess": MALFORMED, "subagentProcesses": hosts})
    )

    assert set(classify(main, BOTH).live_subagents) == {WORKER, SECOND}
    assert classify(main, alive(LEAD)).live_subagents == (WORKER,)


def test_a_turn_report_keeps_the_worker_of_a_lost_session_process_unknown(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    delegating_from_a_lost_process(main)

    # It changes only the turn, and yet writes the whole record back.
    publish(main, "TurnContinued", lookup=BOTH, turn_id="turn-2")

    assert record(main, CLAUDE_SESSION)["turnStartedAt"] is not None
    assert_unknown(main, host=None)


def test_an_ended_record_keeps_the_worker_of_a_lost_session_process(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    delegating_from_a_lost_process(main)
    path = session_directory(main) / f"{CLAUDE_SESSION}.json"
    ended = {**json.loads(path.read_text()), "state": "ended", "event": "SessionEnd"}
    path.write_text(json.dumps(ended))

    observed(alive(), *worktrees)
    assert blocked(worktrees, alive())

    publish(main, "SubagentStop", WORKER, lookup=BOTH)
    assert not blocked(worktrees, BOTH)
    observed(BOTH, *worktrees)
    assert not path.exists()


@pytest.mark.parametrize("known", [True, False], ids=["named", "unnamed"])
def test_an_end_keeps_the_worker_of_a_lost_session_process(
    worktrees: list[Path], known: bool
) -> None:
    main, _linked = worktrees
    delegating_from_a_lost_process(main)

    if known:
        publish(main, "SessionEnd", host=RESUMED, lookup=BOTH, reason="exit")
    else:
        publish_unnamed(main, "SessionEnd")

    assert record(main, CLAUDE_SESSION)["state"] == "ended"
    assert_unknown(main, host=RESUMED if known else None)


def test_a_superseded_record_lists_the_worker_of_a_lost_session_process(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    delegating_from_a_lost_process(main)
    publish(linked, "UserPromptSubmit", host=RESUMED, lookup=BOTH)

    # The second process exits: its record is over and the damaged one is older.
    observed(alive(LEAD), *worktrees)
    assert blocked(worktrees, alive(LEAD))

    publish(main, "SubagentStop", WORKER, lookup=BOTH)
    assert not blocked(worktrees, alive(LEAD))


# --- The whole ``subagentProcesses`` field, recorded unreadably (ADR 0262) ----------


def delegating_with_lost_tags(at: Path, value: object = None) -> None:
    """The Lead's turn at ``at`` has ended; ``WORKER`` and ``SECOND`` go on, tags lost."""
    publish(at, "UserPromptSubmit", lookup=BOTH)
    publish(at, "SubagentStart", WORKER, lookup=BOTH)
    publish(at, "SubagentStart", SECOND, host=RESUMED, lookup=BOTH)
    publish(at, "Stop", lookup=BOTH)
    assert set(record(at, CLAUDE_SESSION)["subagentProcesses"]) == {SECOND}
    damage(at, subagentProcesses=value)


def assert_all_unknown(at: Path, *agents: str) -> None:
    """``at``'s record, as rewritten, tags each of ``agents`` as unknown and lists no other."""
    stored = record(at, CLAUDE_SESSION)
    assert stored["liveSubagents"] == sorted(agents)
    assert stored["subagentProcesses"] == dict.fromkeys(sorted(agents))


@pytest.mark.parametrize(
    "value", [None, [], [WORKER], "", "claude", 0, False], ids=repr
)
def test_a_field_that_is_no_object_leaves_every_worker_unknown(
    worktrees: list[Path], value: object
) -> None:
    main, _linked = worktrees
    delegating_with_lost_tags(main, value)

    found = classify(main, alive())

    assert subagent_hosts(found.published) == {
        WORKER: "unreadable",
        SECOND: "unreadable",
    }
    assert set(found.live_subagents) == {WORKER, SECOND}
    # The field is what is malformed: the record has no entry to name.
    (degraded,) = found.degraded
    assert degraded.startswith("subagentProcesses ")
    # Every process that was named exits, and observation keeps the record.
    observed(alive(), *worktrees)
    assert blocked(worktrees, alive())


@pytest.mark.parametrize("process", [LEAD, RESUMED, None], ids=["own", "other", "none"])
@pytest.mark.parametrize(
    "event", ["SessionStart", "UserPromptSubmit", "PostToolUse", "Stop", "SessionEnd"]
)
def test_no_later_event_of_the_session_takes_or_drops_a_worker_with_a_lost_tag(
    worktrees: list[Path], event: str, process: ProcessIdentity | None
) -> None:
    main, _linked = worktrees
    delegating_with_lost_tags(main)

    if process is None:
        publish_unnamed(main, event)
    else:
        publish(main, event, host=process, lookup=BOTH)

    # An end of another process than the record names is refused, and leaves
    # the record as it was damaged.
    if (event, process) == ("SessionEnd", RESUMED):
        assert record(main, CLAUDE_SESSION)["subagentProcesses"] is None
    else:
        assert_all_unknown(main, WORKER, SECOND)
    # Nor does the next one, once the field can be read again.
    publish(main, "SessionStart", lookup=BOTH, source="resume")
    assert_all_unknown(main, WORKER, SECOND)
    observed(alive(), *worktrees)
    assert blocked(worktrees, alive())

    # Its own stop ends its listing, and leaves the other's.
    publish(main, "SubagentStop", WORKER, lookup=BOTH)
    assert_all_unknown(main, SECOND)
    assert not blocked(worktrees, BOTH)


def test_a_turn_report_keeps_a_worker_with_a_lost_tag_unknown(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    delegating_with_lost_tags(main)

    # It changes only the turn, and yet writes the whole record back.
    publish(main, "TurnContinued", lookup=BOTH, turn_id="turn-2")

    assert record(main, CLAUDE_SESSION)["turnStartedAt"] is not None
    assert_all_unknown(main, WORKER, SECOND)


def test_a_workers_own_boundary_settles_only_its_own_lost_tag(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    delegating_with_lost_tags(main)

    # A new worker is the event's process's, and names nothing of the others'.
    publish(main, "SubagentStart", THIRD, lookup=BOTH)
    stored = record(main, CLAUDE_SESSION)
    assert stored["liveSubagents"] == sorted([WORKER, SECOND, THIRD])
    assert stored["subagentProcesses"] == {WORKER: None, SECOND: None}

    # A worker's own start names its process again; its session's own is untagged.
    publish(main, "SubagentStart", WORKER, lookup=BOTH)
    stored = record(main, CLAUDE_SESSION)
    assert stored["subagentProcesses"] == {SECOND: None}
    assert not blocked(worktrees, alive())

    publish(main, "SubagentStop", SECOND, host=RESUMED, lookup=BOTH)
    stored = record(main, CLAUDE_SESSION)
    assert stored["liveSubagents"] == sorted([WORKER, THIRD])
    assert "subagentProcesses" not in stored


def test_a_move_carries_a_worker_with_a_lost_tag_until_its_stop(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    delegating_with_lost_tags(main)

    publish(linked, "UserPromptSubmit", lookup=BOTH)
    assert_all_unknown(linked, WORKER, SECOND)
    assert record(main, CLAUDE_SESSION)["subagentProcesses"] is None

    publish(linked, "SubagentStop", WORKER, lookup=BOTH)
    assert_all_unknown(linked, SECOND)
    assert_all_unknown(main, SECOND)
    assert not blocked(worktrees, BOTH)


@pytest.mark.parametrize("ended", [True, False], ids=["ended", "live"])
def test_a_person_can_forget_a_worker_with_a_lost_tag(
    worktrees: list[Path], ended: bool
) -> None:
    main, _linked = worktrees
    delegating_with_lost_tags(main)
    if ended:
        publish(main, "SessionEnd", lookup=BOTH, reason="exit")
        damage(main, subagentProcesses=None)

    forget_named_subagents(main, CLAUDE_SESSION, [WORKER])

    # The one not forgotten is as unknown as it was.
    found = classify(main, alive())
    assert found.live_subagents == (SECOND,)
    assert not blocked(worktrees, BOTH)


@pytest.mark.parametrize("process", [None, MALFORMED], ids=["null", "malformed"])
def test_a_lost_tag_is_unknown_whatever_the_records_own_process(
    worktrees: list[Path], process: object
) -> None:
    main, _linked = worktrees
    delegating_from_a_lost_process(main, process=process)
    damage(main, subagentProcesses=None)
    assert blocked(worktrees, alive())

    publish(main, "SessionStart", host=RESUMED, lookup=BOTH, source="resume")

    assert_unknown(main)


@pytest.mark.parametrize("tags", [{}, ABSENT], ids=["empty", "absent"])
def test_a_record_that_tags_no_worker_still_lists_it_as_its_own(
    worktrees: list[Path], tags: object
) -> None:
    main, _linked = worktrees
    publish(main, "UserPromptSubmit", lookup=BOTH)
    publish(main, "SubagentStart", WORKER, lookup=BOTH)
    if tags is not ABSENT:
        damage(main, subagentProcesses=tags)

    found = classify(main, BOTH)
    assert found.degraded == ()
    assert subagent_hosts(found.published) == {WORKER: found.published.session_process}
    assert blocked(worktrees, BOTH)
    assert not blocked(worktrees, alive(RESUMED))
    publish(main, "Stop", lookup=BOTH)
    assert "subagentProcesses" not in record(main, CLAUDE_SESSION)

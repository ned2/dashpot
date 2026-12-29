"""A Sub-agent another live Host Process runs outlasts what its session does (#866).

One session has two Host Processes, and the Sub-agent is the first one's. The
session then moves onto an older record, ends without naming a process, or
leaves a record that names none and that the second process's exit supersedes.
Each test publishes that order and reads the listing back through the hook
record, observation and ``assess_worktree_occupancy`` (ADR 0230).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dashpot.repository.cleanup.obstacles import assess_worktree_occupancy
from dashpot.sessions.harnesses import Harness
from dashpot.sessions.hook_publish import publish_hook_event
from dashpot.sessions.hook_records import (
    HookRecord,
    HookRecordStore,
    build_hook_record,
    session_directory,
)
from dashpot.sessions.processes import ProcessIdentity, ProcessLookup
from dashpot.sessions.work import forget_named_subagents, forget_session_subagents
from factories import git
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
from test_unreadable_subagent_hosts import damage, publish_unnamed
from test_work import CLAUDE_SESSION, linked_worktree, repository

BOTH = alive(LEAD, RESUMED)
THIRD = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
SWITCHED = "5e0a7c1d-3b64-4f0e-9a52-8c9d1e2f3a4b"


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


@pytest.fixture
def worktrees(tmp_path: Path) -> list[Path]:
    """A Project's main checkout and the linked Worktree Cleanup is asked about."""
    main = repository(tmp_path / "repo").resolve()
    return [main, linked_worktree(main, tmp_path / "linked", "linked").resolve()]


def on_disk(worktrees: list[Path]) -> dict[Path, bytes]:
    """Every hook record in the Worktrees' stores, as it is stored."""
    return {
        path: path.read_bytes()
        for worktree in worktrees
        for path in session_directory(worktree).glob("*.json")
    }


def tags(at: Path) -> dict[str, int | None]:
    """The PID each Sub-agent tagged in ``at``'s record is tagged with."""
    hosts: dict[str, Any] = record(at, CLAUDE_SESSION).get("subagentProcesses", {})
    return {agent: host and host["pid"] for agent, host in hosts.items()}


def delegating(at: Path, *agents: str) -> None:
    """The Lead's own process starts ``agents`` at ``at``, and its turn ends."""
    publish(at, "UserPromptSubmit", lookup=BOTH)
    for agent in agents:
        publish(at, "SubagentStart", agent, lookup=BOTH)
    publish(at, "Stop", lookup=BOTH)


def kinds(path: Path, worktrees: list[Path], lookup: ProcessLookup) -> list[str]:
    """The kind of each Cleanup blocker a session or its Sub-agents hold on ``path``."""
    return [one.kind for one in assess_worktree_occupancy(path, worktrees, lookup)]


def assert_nothing_left(worktrees: list[Path], lookup: ProcessLookup) -> None:
    """One pass prunes both records, and the session is not seen again."""
    for _pass in range(2):
        assert observed(lookup, *worktrees) == []
        assert on_disk(worktrees) == {}
        for path in worktrees:
            assert kinds(path, worktrees, lookup) == []


# Case 1: a move onto an older record.


@pytest.mark.parametrize("event", ["UserPromptSubmit", "SessionStart"])
def test_a_move_keeps_the_worker_of_the_record_it_replaces(
    worktrees: list[Path], event: str
) -> None:
    main, linked = worktrees
    delegating(main, WORKER)
    publish(linked, "UserPromptSubmit", host=RESUMED, lookup=BOTH)
    # The process that knows nothing of the worker has the fresher record.
    assert record(linked, CLAUDE_SESSION)["liveSubagents"] == []

    publish(main, event, host=RESUMED, lookup=BOTH)

    moved = record(main, CLAUDE_SESSION)
    assert moved["sessionProcess"]["pid"] == RESUMED.pid
    assert (moved["state"], moved["liveSubagents"]) == ("running", [WORKER])
    assert tags(main) == {WORKER: LEAD.pid}
    # The exit of the process that moved does not lift the block.
    for lookup in (BOTH, alive(LEAD)):
        (blocker,) = sub_agent_blockers(linked, worktrees, lookup)
        assert blocker[0] == (WORKER,)

    publish(main, "SubagentStop", WORKER, lookup=BOTH)

    assert record(main, CLAUDE_SESSION)["liveSubagents"] == []
    assert sub_agent_blockers(linked, worktrees, BOTH) == []


def test_a_move_drops_the_worker_of_a_process_that_is_gone(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    delegating(main, WORKER)
    publish(linked, "UserPromptSubmit", host=RESUMED, lookup=BOTH)

    publish(main, "UserPromptSubmit", host=RESUMED, lookup=alive(RESUMED))

    assert record(main, CLAUDE_SESSION)["liveSubagents"] == []


def test_a_move_takes_its_own_processs_workers_from_the_fresher_record(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    delegating(main, WORKER)
    publish(linked, "UserPromptSubmit", lookup=BOTH)
    publish(linked, "SubagentStop", WORKER, lookup=BOTH)
    # A record that missed the stop, which the process's fresher one has.
    left = record(main, CLAUDE_SESSION) | {"liveSubagents": [WORKER]}
    HookRecordStore(session_directory(main)).replace(CLAUDE_SESSION, left)

    publish(main, "UserPromptSubmit", lookup=BOTH)

    assert record(main, CLAUDE_SESSION)["liveSubagents"] == []


def test_a_follow_up_call_that_moves_leaves_the_worker_with_its_process(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    delegating(main, WORKER)
    publish(linked, "UserPromptSubmit", host=RESUMED, lookup=BOTH)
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
        call.model_copy(update={"follow_up": WORKER}),
        seed=HookRecord.model_validate(record(linked, CLAUDE_SESSION)),
    )

    # One already listed keeps its entry through the call (ADR 0161).
    assert tags(main) == {WORKER: LEAD.pid}


def test_after_a_move_the_worker_goes_with_its_process_or_at_a_persons_word(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    delegating(main, WORKER)
    publish(linked, "UserPromptSubmit", host=RESUMED, lookup=BOTH)
    publish(main, "UserPromptSubmit", host=RESUMED, lookup=BOTH)
    assert len(sub_agent_blockers(linked, worktrees, BOTH)) == 1

    assert sub_agent_blockers(linked, worktrees, alive(RESUMED)) == []

    forget_named_subagents(main, CLAUDE_SESSION, [WORKER])

    assert record(main, CLAUDE_SESSION)["liveSubagents"] == []
    assert sub_agent_blockers(linked, worktrees, BOTH) == []


def test_a_move_leaves_a_worker_no_record_names_a_process_for_to_the_seed(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    publish_unnamed(main, "UserPromptSubmit")
    publish_unnamed(main, "SubagentStart", WORKER)
    publish(linked, "UserPromptSubmit", lookup=BOTH)
    # The stop reaches the fresher record alone: nothing ties it to this one.
    publish(linked, "SubagentStop", WORKER, lookup=BOTH)
    assert record(main, CLAUDE_SESSION)["liveSubagents"] == [WORKER]

    publish(main, "UserPromptSubmit", lookup=BOTH)
    publish(main, "Stop", lookup=BOTH)

    moved = record(main, CLAUDE_SESSION)
    assert (moved["state"], moved["liveSubagents"]) == ("waiting", [])


# Case 2: an end that names no process.


def left_unnamed(at: Path) -> None:
    """The Lead's worker works on under a record whose last hook named no process."""
    delegating(at, WORKER)
    publish_unnamed(at, "Stop")
    unnamed = record(at, CLAUDE_SESSION)
    assert (unnamed["sessionProcess"], unnamed["liveSubagents"]) == (None, [WORKER])
    assert tags(at) == {WORKER: LEAD.pid}


def test_an_end_naming_no_process_keeps_the_worker_of_one_that_runs(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    left_unnamed(main)

    publish_unnamed(main, "SessionEnd")

    ended = record(main, CLAUDE_SESSION)
    assert (ended["state"], ended["sessionProcess"]) == ("ended", None)
    assert ended["liveSubagents"] == [WORKER]
    assert tags(main) == {WORKER: LEAD.pid}
    assert observed(alive(LEAD), *worktrees) == []
    (blocker,) = sub_agent_blockers(linked, worktrees, alive(LEAD))
    assert blocker == ((WORKER,), "ended")

    publish(main, "SubagentStop", WORKER, lookup=alive(LEAD))

    assert sub_agent_blockers(linked, worktrees, alive(LEAD)) == []
    assert_nothing_left(worktrees, alive(LEAD))


def test_that_ended_record_goes_with_the_workers_process(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    left_unnamed(main)
    publish_unnamed(main, "SessionEnd")
    assert len(sub_agent_blockers(linked, worktrees, alive(LEAD))) == 1

    assert sub_agent_blockers(linked, worktrees, alive()) == []
    assert observed(alive(), *worktrees) == []
    assert on_disk(worktrees) == {}


def test_a_person_can_forget_that_ended_records_worker(worktrees: list[Path]) -> None:
    main, linked = worktrees
    left_unnamed(main)
    publish_unnamed(main, "SessionEnd")
    assert len(sub_agent_blockers(linked, worktrees, alive(LEAD))) == 1

    forget_session_subagents(main, CLAUDE_SESSION)

    assert sub_agent_blockers(linked, worktrees, alive(LEAD)) == []
    assert_nothing_left(worktrees, alive(LEAD))


def test_an_end_naming_no_process_drops_a_worker_no_record_names_a_process_for(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    left_unnamed(main)
    # Its start named no process either, so nothing could ever clear it.
    publish_unnamed(main, "SubagentStart", SECOND)
    assert record(main, CLAUDE_SESSION)["liveSubagents"] == [WORKER, SECOND]

    publish_unnamed(main, "SessionEnd")

    assert record(main, CLAUDE_SESSION)["liveSubagents"] == [WORKER]


def test_an_end_naming_no_process_drops_the_worker_of_one_that_is_gone(
    tmp_path: Path,
) -> None:
    store = HookRecordStore(tmp_path)

    def write(event: str, process: ProcessIdentity | None, **fields: Any) -> None:
        payload = {
            "session_id": CLAUDE_SESSION,
            "cwd": str(tmp_path),
            "hook_event_name": event,
            **fields,
        }
        store.write(
            build_hook_record(payload, process=process, harness="claude-code"),
            gone_hosts=[LEAD.key] if event == "SessionEnd" else [],
        )

    write("UserPromptSubmit", LEAD)
    write("SubagentStart", LEAD, agent_id=WORKER)
    write("Stop", None)
    assert (tmp_path / f"{CLAUDE_SESSION}.json").exists()

    write("SessionEnd", None)

    assert not (tmp_path / f"{CLAUDE_SESSION}.json").exists()


def test_a_stop_after_a_clear_reaches_the_ended_record_that_names_no_process(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    left_unnamed(main)
    publish_unnamed(main, "SessionEnd", reason="clear")
    publish(main, "SessionStart", session_id=SWITCHED, lookup=BOTH, source="clear")
    assert len(sub_agent_blockers(linked, worktrees, BOTH)) == 1

    # The worker goes on, and stops, under the new session (ADR 0101).
    publish(main, "SubagentStop", WORKER, session_id=SWITCHED, lookup=BOTH)

    assert sub_agent_blockers(linked, worktrees, BOTH) == []
    observed(BOTH, *worktrees)
    assert [path.stem for path in on_disk(worktrees)] == [SWITCHED]


@pytest.mark.parametrize("named", [True, False], ids=["named", "unnamed"])
def test_a_start_after_the_last_stop_finds_no_ended_record(
    worktrees: list[Path], named: bool
) -> None:
    main, _linked = worktrees
    left_unnamed(main)
    publish_unnamed(main, "SessionEnd")
    publish(main, "SubagentStop", WORKER, lookup=BOTH)

    if named:
        publish(main, "SubagentStart", SECOND, lookup=BOTH)
    else:
        publish_unnamed(main, "SubagentStart", SECOND)

    # As where the last stop removed the record: the session is live again.
    begun = record(main, CLAUDE_SESSION)
    assert (begun["state"], begun["liveSubagents"]) == ("running", [SECOND])


# Case 3: a record that names no process, superseded by one that is over.


def superseded_by_an_exit(worktrees: list[Path]) -> ProcessLookup:
    """``RESUMED`` takes the session to the linked Worktree, and exits there."""
    main, linked = worktrees
    left_unnamed(main)
    publish(linked, "UserPromptSubmit", host=RESUMED, lookup=BOTH)
    assert record(linked, CLAUDE_SESSION)["liveSubagents"] == []
    return alive(LEAD)


def superseded_by_an_end(worktrees: list[Path]) -> ProcessLookup:
    """An end that names no process keeps a second worker at the linked Worktree.

    ``RESUMED`` runs that worker and exits, so the ended record lists nothing
    any more.
    """
    main, linked = worktrees
    left_unnamed(main)
    publish(linked, "UserPromptSubmit", host=RESUMED, lookup=BOTH)
    publish(linked, "SubagentStart", SECOND, host=RESUMED, lookup=BOTH)
    publish_unnamed(linked, "Stop")
    publish_unnamed(linked, "SessionEnd")
    ended = record(linked, CLAUDE_SESSION)
    assert (ended["state"], ended["liveSubagents"]) == ("ended", [SECOND])
    return alive(LEAD)


SUPERSEDED = pytest.mark.parametrize(
    "supersede", [superseded_by_an_exit, superseded_by_an_end], ids=["gone", "ended"]
)


@SUPERSEDED
@pytest.mark.parametrize("readable", [True, False], ids=["tagged", "unreadable"])
def test_a_superseded_record_keeps_the_worker_another_process_runs(
    worktrees: list[Path], supersede: Any, readable: bool
) -> None:
    main, linked = worktrees
    left = supersede(worktrees)
    if not readable:
        damage(main)
    kept = on_disk(worktrees)
    assert len(kept) == 2

    # Observation changes neither record however often it runs, shows no
    # session, and the one worker is all that blocks either Worktree.
    for _pass in range(3):
        assert observed(left, *worktrees) == []
        assert on_disk(worktrees) == kept
        for path in worktrees:
            assert kinds(path, worktrees, left) == ["sub-agent"]
        ((agents, _liveness),) = sub_agent_blockers(linked, worktrees, left)
        assert agents == (WORKER,)

    publish(main, "SubagentStop", WORKER, lookup=left)

    assert_nothing_left(worktrees, left)


@SUPERSEDED
def test_both_records_go_once_the_workers_process_does(
    worktrees: list[Path], supersede: Any
) -> None:
    observed(supersede(worktrees), *worktrees)
    assert len(on_disk(worktrees)) == 2

    assert_nothing_left(worktrees, alive())


@SUPERSEDED
@pytest.mark.parametrize("readable", [True, False], ids=["tagged", "unreadable"])
def test_both_records_go_once_a_person_forgets_the_worker(
    worktrees: list[Path], supersede: Any, readable: bool
) -> None:
    main, linked = worktrees
    left = supersede(worktrees)
    if not readable:
        damage(main)
    assert len(sub_agent_blockers(linked, worktrees, left)) == 1

    forget_named_subagents(main, CLAUDE_SESSION, [WORKER])

    assert_nothing_left(worktrees, left)


@SUPERSEDED
def test_a_stop_that_names_no_process_reaches_the_superseded_record(
    worktrees: list[Path], supersede: Any
) -> None:
    main, _linked = worktrees
    left = supersede(worktrees)

    publish_unnamed(main, "SubagentStop", WORKER)

    assert_nothing_left(worktrees, left)


def test_a_workers_stop_does_not_make_the_superseded_record_fresher(
    worktrees: list[Path],
) -> None:
    main, _linked = worktrees
    third = (main.parent / "third").resolve()
    git(main, "worktree", "add", "-q", "-b", "third", str(third))
    everywhere = [*worktrees, third]
    publish(third, "UserPromptSubmit", host=RESUMED, lookup=BOTH)
    superseded_by_an_end(worktrees)

    publish(main, "SubagentStop", WORKER, lookup=BOTH)

    # The session is still where the live process's own record places it.
    (run,) = observed(BOTH, *everywhere)
    assert run.observation_target == str(third)


@pytest.mark.parametrize("event", ["SubagentStop", "StopFailure", "PostToolUse"])
@pytest.mark.parametrize("named", [True, False], ids=["named", "unnamed"])
def test_a_stray_event_of_an_unlisted_worker_does_not_revive_the_session(
    worktrees: list[Path], event: str, named: bool
) -> None:
    main, linked = worktrees
    superseded_by_an_end(worktrees)
    named_stop(linked)
    kept = on_disk(worktrees)

    if named:
        publish(main, event, SECOND, lookup=BOTH)
    else:
        publish_unnamed(main, event, SECOND)

    assert on_disk(worktrees) == kept
    assert observed(BOTH, *worktrees) == []
    publish_unnamed(main, "SubagentStop", WORKER)
    assert_nothing_left(worktrees, BOTH)


@pytest.mark.parametrize(
    ("harness", "event"),
    [
        ("codex", {"hook_event_name": "SubagentStart", "agent_id": THIRD}),
        (
            "opencode",
            {"hook_event_name": "PermissionAsked", "agent_id": THIRD, "ask_id": "one"},
        ),
        (
            "codex",
            {
                "hook_event_name": "PostToolUse",
                "agent_id": WORKER,
                "tool_name": "collaborationfollowup_task",
                "tool_input": {"target": THIRD, "message": "Continue."},
                "tool_response": {"submission_id": "0198"},
            },
        ),
    ],
    ids=["start", "ask", "follow-up"],
)
def test_an_event_that_lists_a_worker_beside_an_emptied_ended_record_still_does(
    worktrees: list[Path], harness: Harness, event: dict[str, Any]
) -> None:
    main, linked = worktrees

    def tell(at: Path, process: ProcessIdentity | None, **fields: Any) -> None:
        publish_hook_event(
            {"session_id": CLAUDE_SESSION, "cwd": str(at), **fields},
            process=process,
            harness=harness,
            lookup=unobservable("isolated-namespace") if process is None else BOTH,
        )

    for at, host, agent in ((main, LEAD, WORKER), (linked, RESUMED, SECOND)):
        tell(at, host, hook_event_name="UserPromptSubmit")
        tell(at, host, hook_event_name="SubagentStart", agent_id=agent)
        tell(at, None, hook_event_name="Stop")
    tell(linked, None, hook_event_name="SessionEnd")
    tell(linked, RESUMED, hook_event_name="SubagentStop", agent_id=SECOND)

    tell(main, LEAD, **event)
    tell(main, LEAD, hook_event_name="SubagentStop", agent_id=WORKER)

    (blocker,) = sub_agent_blockers(linked, worktrees, BOTH)
    assert blocker[0] == (THIRD,)


def named_stop(main: Path) -> None:
    """The second worker reports its stop, from the process that runs it."""
    publish(main, "SubagentStop", SECOND, host=RESUMED, lookup=BOTH)


def by_name(main: Path) -> None:
    """A person forgets the second worker by name."""
    forget_named_subagents(main, CLAUDE_SESSION, [SECOND])


def with_the_ended_session(main: Path) -> None:
    """A person forgets all the ended session lists."""
    forget_session_subagents(main, CLAUDE_SESSION)


@pytest.mark.parametrize("clear", [named_stop, by_name, with_the_ended_session])
def test_an_ended_record_that_lists_no_more_still_supersedes(
    worktrees: list[Path], clear: Any
) -> None:
    main, linked = worktrees
    superseded_by_an_end(worktrees)

    # The ended record's own worker goes first.
    clear(linked)

    assert record(linked, CLAUDE_SESSION)["liveSubagents"] == []
    for _pass in range(2):
        assert observed(BOTH, *worktrees) == []
        for path in worktrees:
            assert kinds(path, worktrees, BOTH) == ["sub-agent"]

    publish(main, "SubagentStop", WORKER, lookup=BOTH)

    assert_nothing_left(worktrees, BOTH)


@pytest.mark.parametrize(
    ("supersede", "liveness"),
    [(superseded_by_an_exit, "gone"), (superseded_by_an_end, "ended")],
    ids=["gone", "ended"],
)
def test_a_blocker_says_the_superseded_records_session_is_over(
    worktrees: list[Path], supersede: Any, liveness: str
) -> None:
    _main, linked = worktrees
    left = supersede(worktrees)

    (blocker,) = assess_worktree_occupancy(linked, worktrees, left)

    # The record that lists the worker still reads unknown; the one that
    # superseded it says how the session went.
    assert blocker.listing is not None
    assert blocker.listing.liveness == liveness
    assert blocker.listing.hosts == ("other-process",)
    # Forgetting the ended session's sub-agents would not reach that record.
    assert blocker.listing.forget_by_name


def test_a_live_session_beside_a_superseded_record_is_the_one_described(
    worktrees: list[Path],
) -> None:
    main, linked = worktrees
    superseded_by_an_exit(worktrees)
    # The session goes on in the process that runs the worker, at a third place.
    third = main.parent / "third"
    git(main, "worktree", "add", "-q", "-b", "third", str(third))
    everywhere = [*worktrees, third]
    publish(third, "UserPromptSubmit", lookup=alive(LEAD))

    for _pass in range(2):
        (run,) = observed(alive(LEAD), *everywhere)
        assert run.observation_target == str(third)
        (blocker,) = sub_agent_blockers(linked, everywhere, alive(LEAD))
        assert blocker == ((WORKER,), "live")

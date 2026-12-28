"""An OpenCode session's permission asks: what opens one, what ends it, and what it protects.

The orders of events are the #527 trace's, at OpenCode 2.6.7 (ADR 0219).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from dashpot.core.model import AgentRun
from dashpot.repository.cleanup.obstacles import assess_worktree_occupancy
from dashpot.sessions.hook_records import HookRecord
from dashpot.sessions.opencode_publish import OpenCodeOutcome
from dashpot.sessions.processes import ProcessLookup
from dashpot.sessions.work import (
    forget_named_subagents,
    start_issue_work,
    stop_issue_work,
)
from dashpot.sessions.work_store import WorkStore
from helpers import table_lookup
from test_opencode import (
    CHILD,
    REPLACEMENT,
    ROOT,
    SERVER,
    Server,
    answer,
    below,
    project,
    record,
    runs,
    server,
)
from test_work import linked_worktree, repository

# The fixtures this module shares with ``test_opencode``.
__all__ = ["below", "project", "server"]

OTHER_CHILD = "ses_f05e56ef6ffevvmI30laCCAother"


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


def seen(at: Path, server: Server) -> AgentRun:
    """The one session observed at ``at``."""
    (run,) = runs(at, server.lookup)
    assert isinstance(run, AgentRun)
    return run


def state(at: Path, server: Server) -> str:
    run = seen(at, server)
    assert (run.asked_at is not None) == (run.state == "asking")
    return run.state


def states(outcome: OpenCodeOutcome) -> list[str | None]:
    return [publication.state for publication in outcome.publications]


# --- What ends an ask ---------------------------------------------------------


def test_an_ask_reads_asking_until_it_is_answered(
    project: Path, server: Server
) -> None:
    server.turn(project)
    before = seen(project, server)
    assert (before.state, before.asked_at) == ("running", None)

    asked = server.asked(project)

    assert (asked.written, states(asked)) == (("PermissionAsked",), ["asking"])
    asking = seen(project, server)
    assert (asking.state, asking.activity) == ("asking", "asking")
    # The ask's age is its own; the turn it interrupts keeps its start.
    kept = record(project)
    assert kept is not None
    assert asking.asked_at == kept["permissionAsks"]["per_one"]["askedAt"]
    assert asking.turn_started_at == before.turn_started_at

    replied = server.replied(project)

    assert (replied.written, states(replied)) == (("PermissionReplied",), ["running"])
    running = seen(project, server)
    assert (running.state, running.asked_at) == ("running", None)
    assert running.turn_started_at == before.turn_started_at
    kept = record(project)
    assert kept is not None
    # A record with no ask open keeps the shape it had before asks were kept.
    assert "permissionAsks" not in kept


@pytest.mark.parametrize(
    ("boundary", "after"),
    [
        ("execution.interrupted", "waiting"),
        ("execution.failed", "waiting"),
        ("execution.succeeded", "waiting"),
        ("execution.started", "running"),
    ],
)
def test_a_sessions_own_execution_boundary_ends_its_ask(
    project: Path, server: Server, boundary: str, after: str
) -> None:
    # An interruption publishes no answer to the ask it cancels.
    server.turn(project)
    server.asked(project)
    assert state(project, server) == "asking"

    assert server.event(boundary, project).result == "accepted"

    assert state(project, server) == after


def test_a_deletion_ends_the_session_with_its_ask(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.asked(project)

    assert states(server.event("deleted", project)) == ["ended"]

    assert record(project) is None
    assert answer(server.asked(project)) == {
        "result": "refused",
        "reason": "session-deleted",
    }


@pytest.mark.parametrize("marked", [False, True], ids=["killed", "stopped"])
def test_a_restarted_service_drops_the_ask_its_stop_cancelled(
    project: Path, server: Server, below: Callable[..., ProcessLookup], marked: bool
) -> None:
    server.turn(project)
    server.asked(project)
    assert state(project, server) == "asking"
    if marked:
        server.unobserved(project)
        assert state(project, server) == "unknown"
    restarted = Server(below(REPLACEMENT), host=REPLACEMENT)
    restarted.sequences = dict(server.sequences)

    # The service resumes the turn, and the plugin catches up on it (#526).
    assert restarted.busy(project).written == ("SessionStart", "UserPromptSubmit")

    assert state(project, restarted) == "running"
    # The resumed turn asks again.
    restarted.asked(project, "per_again")
    assert state(project, restarted) == "asking"


def test_a_restart_with_no_catch_up_leaves_no_ask_showing(
    project: Path, server: Server, below: Callable[..., ProcessLookup]
) -> None:
    server.turn(project)
    server.asked(project)
    restarted = Server(below(REPLACEMENT), host=REPLACEMENT)
    restarted.sequences = dict(server.sequences)

    # The gone server's record is not one of a live session.
    assert [run.state for run in runs(project, restarted.lookup)] == []
    # Nor does the new one's first ask bring the old one back with it.
    assert restarted.asked(project, "per_new").written == (
        "SessionStart",
        "PermissionAsked",
    )
    restarted.replied(project, "per_new")
    assert state(project, restarted) == "running"


# --- Several asks -------------------------------------------------------------


def test_overlapping_asks_read_as_one_until_all_are_answered(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.asked(project, "per_one")
    first = seen(project, server).asked_at
    server.asked(project, "per_two")
    assert seen(project, server).asked_at == first

    server.replied(project, "per_one")
    second = seen(project, server)
    assert second.state == "asking"
    # The oldest ask still open is the one it has been asking since.
    assert first is not None
    assert second.asked_at is not None
    assert datetime.fromisoformat(second.asked_at) >= datetime.fromisoformat(first)

    server.replied(project, "per_two")
    assert state(project, server) == "running"


def test_a_rejection_that_answers_one_of_two_ends_both_by_the_interruption(
    project: Path, server: Server
) -> None:
    # OpenCode answers the rejected ask only, and interrupts the execution.
    server.turn(project)
    server.asked(project, "per_one")
    server.asked(project, "per_two")

    server.replied(project, "per_one")
    assert state(project, server) == "asking"
    server.event("execution.interrupted", project, reason="user")

    assert state(project, server) == "waiting"


def test_an_ask_published_again_keeps_its_age(project: Path, server: Server) -> None:
    server.turn(project)
    server.asked(project)
    first = seen(project, server).asked_at

    server.asked(project)

    assert seen(project, server).asked_at == first


# --- A child's ask ------------------------------------------------------------


@pytest.mark.parametrize(
    "boundary", ["execution.succeeded", "execution.interrupted", "execution.started"]
)
def test_a_roots_boundary_never_hides_its_childs_ask(
    project: Path, server: Server, boundary: str
) -> None:
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)
    server.asked(project, "per_root")
    server.asked(project, "per_child", CHILD, root=ROOT)

    server.event(boundary, project)

    assert state(project, server) == "asking"
    kept = record(project)
    assert kept is not None
    assert list(kept["permissionAsks"]) == ["per_child"]

    server.replied(project, "per_child", CHILD, root=ROOT)
    # The child still works, so its root runs.
    assert state(project, server) == "running"


@pytest.mark.parametrize("end", ["execution.interrupted", "deleted"])
def test_a_childs_own_end_ends_its_ask_and_no_other(
    project: Path, server: Server, end: str
) -> None:
    server.turn(project)
    for child in (CHILD, OTHER_CHILD):
        server.turn(project, child, root=ROOT)
        server.asked(project, f"per_{child}", child, root=ROOT)
    server.asked(project, "per_root")

    server.event(end, project, CHILD, root=ROOT)

    kept = record(project)
    assert kept is not None
    assert set(kept["permissionAsks"]) == {f"per_{OTHER_CHILD}", "per_root"}
    # A new execution of the other ends the ask its last one left.
    server.turn(project, OTHER_CHILD, root=ROOT)
    server.replied(project, "per_root")
    assert state(project, server) == "running"


def test_an_asking_child_whose_start_was_missed_is_listed(
    project: Path, server: Server
) -> None:
    asked = server.asked(project, session=CHILD, root=ROOT)

    assert asked.written == ("SessionStart", "PermissionAsked")
    assert state(project, server) == "asking"
    kept = record(project)
    assert kept is not None
    assert kept["liveSubagents"] == [CHILD]
    # Only the root's own turn starts its turn clock.
    assert kept["turnStartedAt"] is None


def test_forgetting_a_child_forgets_its_ask(project: Path, server: Server) -> None:
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)
    server.asked(project, "per_child", CHILD, root=ROOT)
    server.asked(project, "per_root")

    forget_named_subagents(project, ROOT, [CHILD])

    kept = record(project)
    assert kept is not None
    assert list(kept["permissionAsks"]) == ["per_root"]
    assert state(project, server) == "asking"

    # With its last ask gone, the record has the shape of one that had none.
    server.replied(project, "per_root")
    server.asked(project, "per_other", OTHER_CHILD, root=ROOT)
    forget_named_subagents(project, ROOT, [OTHER_CHILD])
    kept = record(project)
    assert kept is not None
    assert "permissionAsks" not in kept
    assert state(project, server) == "running"


# --- Answers that say nothing -------------------------------------------------


def test_an_answer_to_an_ask_never_taken_changes_no_state(
    project: Path, server: Server
) -> None:
    assert answer(server.replied(project)) == {"result": "stale"}
    assert record(project) is None

    server.turn(project)
    server.finish(project)
    server.replied(project, "per_unknown")
    # An answer is no sign of a turn.
    assert state(project, server) == "waiting"


def test_an_answer_leaves_a_session_marked_unobserved_as_it_was(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.asked(project)
    server.unobserved(project)

    assert answer(server.replied(project)) == {"result": "stale"}
    assert state(project, server) == "unknown"
    marked = record(project)
    assert marked is not None
    assert "permissionAsks" not in marked

    # The next events that clear the mark do not bring the ask back.
    server.asked(project, "per_two")
    assert state(project, server) == "asking"
    server.replied(project, "per_two")
    assert state(project, server) == "running"


def test_a_childs_next_event_brings_back_no_ask_answered_unobserved(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)
    server.asked(project, "per_root")
    server.asked(project, "per_kept")
    server.unobserved(project)

    server.replied(project, "per_root")
    # Of two asks open, only the one answered goes.
    marked = record(project)
    assert marked is not None
    assert set(marked["permissionAsks"]) == {"per_kept"}
    server.replied(project, "per_kept")
    server.finish(project, CHILD, root=ROOT)

    assert state(project, server) == "running"


def test_an_answer_is_heard_from_the_server_that_runs_the_child(
    project: Path, server: Server, below: Callable[..., ProcessLookup]
) -> None:
    # A Sub-agent goes on in one server while another runs its root (ADR 0107).
    other = Server(below(REPLACEMENT, SERVER), host=REPLACEMENT)
    server.lookup = below(SERVER, REPLACEMENT)
    other.turn(project, CHILD, root=ROOT)
    other.asked(project, "per_child", CHILD, root=ROOT)
    server.turn(project)
    assert state(project, server) == "asking"

    # The server that runs neither has nothing to say of the ask.
    assert answer(other.replied(project, "per_child")) == {"result": "stale"}
    assert state(project, server) == "asking"
    replied = other.replied(project, "per_child", CHILD, root=ROOT)

    assert replied.written == ("PermissionReplied",)
    assert state(project, server) == "running"
    kept = record(project)
    assert kept is not None
    assert kept["sessionProcess"]["pid"] == SERVER.pid
    assert kept["liveSubagents"] == [CHILD]


@pytest.mark.parametrize(
    "event",
    [
        {"id": "evt_1", "type": "permission.asked"},
        {"id": "evt_1", "type": "permission.replied", "sequence": 1},
        {"id": "evt_1", "type": "permission.asked", "request": "per_1", "sequence": 1},
        {"id": "evt_1", "type": "permission.asked", "request": "per 1"},
        {
            "id": "evt_1",
            "type": "session.execution.started",
            "sequence": 1,
            "request": "per_1",
        },
        {"id": "evt_1", "type": "session.execution.started"},
    ],
)
def test_only_a_permission_event_names_an_ask_and_only_it_has_no_sequence(
    server: Server, event: dict[str, Any]
) -> None:
    with pytest.raises(ValueError, match="event"):
        server.send(
            "event", session={"id": ROOT, "root": ROOT, "location": "/"}, event=event
        )


# --- Catching up, and moves ---------------------------------------------------


def test_a_catch_up_never_overwrites_an_ask_still_open(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.asked(project)
    before = record(project)

    assert answer(server.busy(project)) == {"result": "stale"}

    assert record(project) == before
    assert state(project, server) == "asking"


def test_a_permission_event_leaves_the_sessions_sequence_as_it_was(
    project: Path, server: Server
) -> None:
    server.turn(project, sequence=7)
    server.asked(project)
    server.replied(project)

    assert server.finish(project, sequence=7) == "stale"
    assert server.finish(project, sequence=8) == "accepted"


def test_an_ask_open_across_a_move_goes_with_its_session(
    tmp_path: Path, project: Path, server: Server
) -> None:
    linked = linked_worktree(project, tmp_path / "linked", "linked").resolve()
    other = repository(tmp_path / "other").resolve()
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)
    server.asked(project, "per_root")
    server.asked(project, "per_child", CHILD, root=ROOT)

    server.event("moved", project, to=linked)
    moved = record(linked)
    assert moved is not None
    assert set(moved["permissionAsks"]) == {"per_root", "per_child"}

    server.event("moved", linked, to=other)
    arrived = record(other)
    assert arrived is not None
    assert arrived["permissionAsks"] == moved["permissionAsks"]
    assert state(other, server) == "asking"
    server.replied(other, "per_root")
    server.replied(other, "per_child", CHILD, root=ROOT)
    assert state(other, server) == "running"


def test_a_root_that_moves_to_another_project_while_asking_is_in_its_turn(
    tmp_path: Path, project: Path, server: Server
) -> None:
    other = repository(tmp_path / "other").resolve()
    server.turn(project)
    server.asked(project)
    server.event("moved", project, to=other)

    arrived = record(other)
    assert arrived is not None
    # What an older Dashpot reads, and what a catch-up leaves alone.
    assert arrived["state"] == "running"
    assert answer(server.busy(other)) == {"result": "stale"}
    assert state(other, server) == "asking"
    server.unobserved(other)
    assert state(other, server) == "unknown"
    server.replied(other)
    server.finish(other)
    assert state(other, server) == "waiting"


def test_forgetting_a_child_leaves_a_moved_roots_own_ask_in_its_turn(
    tmp_path: Path, project: Path, server: Server
) -> None:
    other = repository(tmp_path / "other").resolve()
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)
    server.asked(project)
    server.event("moved", project, to=other)

    forget_named_subagents(other, ROOT, [CHILD])

    kept = record(other)
    assert kept is not None
    assert (kept["state"], kept["liveSubagents"]) == ("running", [])
    server.unobserved(other)
    assert state(other, server) == "unknown"


# --- What an asking session protects ------------------------------------------


def test_an_asking_session_holds_its_worktree_and_its_issue_work(
    tmp_path: Path, project: Path, server: Server
) -> None:
    linked = linked_worktree(project, tmp_path / "linked", "linked").resolve()
    server.turn(linked)
    start_issue_work(
        linked, "build-observer", lookup=server.lookup, environ=server.claim()
    )

    def obstacles() -> list[tuple[str, str]]:
        return [
            (blocker.kind, re.sub(r"last activity [^)]+", "", blocker.detail))
            for blocker in assess_worktree_occupancy(
                linked, [project, linked], server.lookup
            )
        ]

    running = obstacles()
    assert "agent-session" in {kind for kind, _detail in running}

    server.asked(linked)

    # Cleanup refuses the Worktree for the same reasons, in the same words.
    assert obstacles() == running
    asking = seen(linked, server)
    assert (asking.state, asking.issue_id, asking.orphaned) == (
        "asking",
        "I_observer",
        False,
    )
    # Starting again is neither refused nor settles its work.
    (held,) = WorkStore(linked).active()[0]
    start_issue_work(
        linked, "build-observer", lookup=server.lookup, environ=server.claim()
    )
    (kept,) = WorkStore(linked).active()[0]
    assert (kept.session_key, kept.issue_id) == (held.session_key, held.issue_id)
    # Once its server is gone the run is orphaned, as a running one's is.
    (gone,) = runs(linked, table_lookup({}))
    assert (gone.state, gone.orphaned, gone.asked_at) == ("unknown", True, None)

    stop_issue_work(linked, lookup=server.lookup, environ=server.claim())
    assert WorkStore(linked).active()[0] == []
    assert state(linked, server) == "asking"


def test_an_asking_child_holds_every_worktree_of_its_repository(
    tmp_path: Path, project: Path, server: Server
) -> None:
    linked = linked_worktree(project, tmp_path / "linked", "linked").resolve()
    server.turn(project)
    server.turn(project, CHILD, root=ROOT)
    server.finish(project)
    server.asked(project, "per_child", CHILD, root=ROOT)

    (blocker,) = assess_worktree_occupancy(linked, [project, linked], server.lookup)

    assert (blocker.kind, blocker.agents) == ("sub-agent", (CHILD,))


def test_a_dashpot_that_knows_no_asks_reads_the_record_as_running(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.asked(project)

    kept = record(project)

    # The ask is an unknown field to it, which it keeps; the state it reads
    # is one it knows.
    assert kept is not None
    assert kept["state"] == "running"
    assert kept["permissionAsks"].keys() == {"per_one"}
    assert "askId" not in kept


def test_a_record_with_unreadable_asks_is_read_without_them(
    project: Path, server: Server
) -> None:
    server.turn(project)
    server.asked(project)
    kept = record(project)
    assert kept is not None
    (path,) = (project / ".dashpot").rglob(f"{ROOT}.json")
    path.write_text(json.dumps({**kept, "permissionAsks": ["per_one"]}))

    (run,) = runs(project, server.lookup)

    assert run.state == "running"
    assert HookRecord.model_validate(kept).lifecycle_state == "asking"

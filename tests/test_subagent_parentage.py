"""An assigned Worker's Issue stays active while the sub-agents it started work (#477).

Claude Code names a sub-agent's parent in no hook, only in the metadata file
it writes beside the sub-agent's transcript, after its first ``SubagentStart``
(measured at 2.1.358, #474). These tests write that file as it was measured
and drive the hook publisher, observation, the Issue list, Cleanup and the
``work`` commands over it (ADR 0209).
"""

from __future__ import annotations

import io
import json
import os
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

import pytest

from dashpot import hook
from dashpot.core.assigned_worker import AssignedWorker
from dashpot.core.event_log import EventLogDestination
from dashpot.event_logs import LEVEL_VARIABLE
from dashpot.repository.cleanup import (
    CleanupBlocker,
    CleanupPreview,
    WorktreeCleanupRequest,
    describe_cleanup_preview,
    explain_sub_agents,
    inspect_cleanup,
    override_offer,
)
from dashpot.serialization import cleanup_preview_document
from dashpot.sessions import hook_publish
from dashpot.sessions.claude_subagent_metadata import METADATA_LIMIT_BYTES
from dashpot.sessions.harnesses import adapter
from dashpot.sessions.hook_publish import publish_hook_event
from dashpot.sessions.hook_records import session_directory
from dashpot.sessions.processes import ProcessLookup
from dashpot.sessions.session_identity import IssueWorkError
from dashpot.sessions.subagent_parents import SubagentParent
from dashpot.sessions.work import (
    forget_named_subagents,
    show_issue_work,
    start_issue_work,
)
from dashpot.sessions.work_store import WorkStore
from dashpot.sessions.worker_assignments import assign_worker
from dashpot.ui.cleanup_view import agent_lines
from factories import CLAUDE, hook_record
from helpers import present, unobservable, written_events
from test_deferred_session_end import DAEMON
from test_work import CLAUDE_ENVIRON, CLAUDE_SESSION, CODEX_SESSION
from test_worker_assignments import activity, arc, assign, lead_run, leading

LEAD_WORKER = "a1b2c3d4e5f607182"
REVIEWER = "a2c4e6f8091a3b5d7"
HELPER = "a3d5f7092b4c6e8f0"
OWN = "a4e6081a3c5d7f901"
NEXT_SESSION = "9d1f7c52-6b7e-4f0a-8a51-3f6f0f1f9e02"
LIVE = present(CLAUDE)
TASK_TEXT = "Rewrite the payroll importer"
WAITS = (
    ". A Claude Code sub-agent waiting on background work of its own is not "
    "listed until it resumes"
)


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


@pytest.fixture
def transcripts(tmp_path: Path) -> Path:
    """The directory Claude Code keeps the session's transcript in."""
    directory = tmp_path / "claude" / "projects" / "-repo"
    directory.mkdir(parents=True)
    return directory


def metadata_path(transcripts: Path, agent: str, session: str = CLAUDE_SESSION) -> Path:
    path = transcripts / session / "subagents" / f"agent-{agent}.meta.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def describe(
    transcripts: Path, agent: str, parent: str | None = None, *, depth: int = 0
) -> None:
    """Write ``agent``'s metadata as Claude Code 2.1.358 does, started by ``parent``."""
    document: dict[str, object] = {
        "agentType": "general-purpose",
        "description": TASK_TEXT,
        "toolUseId": "toolu_01",
        "spawnDepth": depth or (1 if parent is None else 2),
    }
    if parent is not None:
        document["parentAgentId"] = parent
    metadata_path(transcripts, agent).write_text(json.dumps(document))


def event(
    at: Path,
    transcripts: Path,
    name: str,
    agent: str | None = None,
    *,
    session: str = CLAUDE_SESSION,
    **fields: object,
) -> dict[str, Any]:
    """One hook event of the session, a sub-agent's when ``agent`` is given."""
    payload: dict[str, Any] = {
        "session_id": session,
        "transcript_path": str(transcripts / f"{session}.jsonl"),
        "cwd": str(at),
        "hook_event_name": name,
        **fields,
    }
    if agent is not None:
        payload["agent_id"] = agent
    return payload


def publish(
    at: Path, transcripts: Path, name: str, agent: str | None = None, **fields: Any
) -> None:
    publish_hook_event(
        event(at, transcripts, name, agent, **fields),
        process=CLAUDE,
        harness="claude-code",
        lookup=LIVE,
    )


def lead(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A Claude Code Lead bound to its Arc at ``main``, with two Issue Worktrees."""
    main, first, second = arc(tmp_path)
    hook_record(main, CLAUDE_SESSION, "claude-code", CLAUDE)
    start_issue_work(main, "arc", lookup=LIVE, environ=CLAUDE_ENVIRON)
    return main, first, second


def assign_first(main: Path, first: Path, worker: str = LEAD_WORKER) -> list[str]:
    return assign_worker(
        main, "first", worker, first, lookup=LIVE, environ=CLAUDE_ENVIRON
    )


def reviewed(tmp_path: Path, transcripts: Path) -> tuple[Path, Path, Path]:
    """A Worker assigned to ``first`` whose reviewer has just started."""
    main, first, second = lead(tmp_path)
    publish(main, transcripts, "SubagentStart", LEAD_WORKER)
    describe(transcripts, LEAD_WORKER)
    assign_first(main, first)
    publish(main, transcripts, "SubagentStart", REVIEWER)
    return main, first, second


def stored(at: Path, session: str = CLAUDE_SESSION) -> dict[str, Any]:
    return json.loads((session_directory(at) / f"{session}.json").read_text())


def parents(at: Path, session: str = CLAUDE_SESSION) -> dict[str, str | None]:
    """The parents the session's record at ``at`` keeps, None for the session itself."""
    kept = stored(at, session).get("subagentParents", {})
    return {agent: entry["parentAgentId"] for agent, entry in kept.items()}


def first_worker(*worktrees: Path) -> AssignedWorker:
    (worker,) = lead_run(LIVE, *worktrees).workers
    return worker


def issue_activity(*worktrees: Path) -> tuple[str, ...]:
    """What the Issue list shows of the Issue the Worker is assigned to."""
    return activity(lead_run(LIVE, *worktrees))["I_first"]


def preview(root: Path, path: Path, lookup: ProcessLookup = LIVE) -> CleanupPreview:
    return inspect_cleanup(WorktreeCleanupRequest(root, path), lookup=lookup)


def blocker_of(root: Path, path: Path, lookup: ProcessLookup = LIVE) -> CleanupBlocker:
    (blocker,) = [
        one for one in preview(root, path, lookup).targets[0].blockers if one.listing
    ]
    return blocker


def groups_of(root: Path, path: Path) -> tuple[str, ...]:
    explanation = explain_sub_agents(blocker_of(root, path), path)
    assert explanation is not None
    return explanation.groups


# --- An assigned Worker's Issue -------------------------------------------------


def test_a_waiting_workers_issue_stays_active_until_its_reviewer_stops(
    tmp_path: Path, transcripts: Path
) -> None:
    main, first, _second = reviewed(tmp_path, transcripts)
    describe(transcripts, REVIEWER, LEAD_WORKER)

    # Claude Code reports a Worker that waits on its reviewer as stopped.
    publish(main, transcripts, "SubagentStop", LEAD_WORKER)

    worker = first_worker(main)
    assert (worker.state, worker.listed, worker.descendants) == ("running", False, 1)
    assert issue_activity(main) == ("running",)
    standing = f"  assigned Worker {LEAD_WORKER} to first (I_first) at {first}; "
    assert show_issue_work(main, lookup=LIVE)[-1] == (
        f"{standing}not itself listed as working, but 1 of its sub-agents is{WAITS}"
    )

    publish(main, transcripts, "SubagentStop", REVIEWER)

    worker = first_worker(main)
    assert (worker.state, worker.listed, worker.descendants) == (None, False, 0)
    assert issue_activity(main) == ()
    assert "subagentParents" not in stored(main)


def test_a_working_worker_reports_the_sub_agents_that_work_under_it(
    tmp_path: Path, transcripts: Path
) -> None:
    main, first, _second = reviewed(tmp_path, transcripts)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "SubagentStart", HELPER)
    describe(transcripts, HELPER, REVIEWER, depth=3)
    publish(main, transcripts, "SubagentStart", OWN)
    describe(transcripts, OWN)
    publish(main, transcripts, "Stop")

    worker = first_worker(main)

    assert (worker.state, worker.listed, worker.descendants) == ("running", True, 2)
    assert show_issue_work(main, lookup=LIVE)[-2:] == [
        f"  assigned Worker {LEAD_WORKER} to first (I_first) at {first}; listed as "
        "working, with 2 of its sub-agents",
        "  1 sub-agent assigned to no Issue",
    ]


def test_another_sessions_sub_agents_are_not_counted_beside_a_runs_workers(
    tmp_path: Path, transcripts: Path
) -> None:
    main, first, _second = reviewed(tmp_path, transcripts)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "Stop")
    publish_hook_event(
        event(main, transcripts, "SubagentStart", HELPER, session=CODEX_SESSION),
        process=CLAUDE,
        harness="codex",
        lookup=LIVE,
    )

    # Its unknown parentage is no matter of this run's.
    assert show_issue_work(main, lookup=LIVE)[-1] == (
        f"  assigned Worker {LEAD_WORKER} to first (I_first) at {first}; listed as "
        "working, with 1 of its sub-agents"
    )


def test_parentage_survives_every_parent_that_stops_before_its_child(
    tmp_path: Path, transcripts: Path
) -> None:
    main, _first, _second = reviewed(tmp_path, transcripts)
    publish(main, transcripts, "SubagentStart", HELPER)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    describe(transcripts, HELPER, REVIEWER, depth=3)

    publish(main, transcripts, "SubagentStop", REVIEWER)
    publish(main, transcripts, "SubagentStop", LEAD_WORKER)

    assert stored(main)["liveSubagents"] == [HELPER]
    assert parents(main) == {LEAD_WORKER: None, REVIEWER: LEAD_WORKER, HELPER: REVIEWER}
    assert issue_activity(main) == ("running",)


def test_an_unlisted_parents_own_parent_is_read_through_its_listed_child(
    tmp_path: Path, transcripts: Path
) -> None:
    # The reviewer's own metadata is found only once it is no longer listed:
    # its child's names it, so it is asked for as one above a listed one.
    main, _first, _second = reviewed(tmp_path, transcripts)
    publish(main, transcripts, "SubagentStart", HELPER)
    publish(main, transcripts, "SubagentStop", REVIEWER)
    publish(main, transcripts, "SubagentStop", LEAD_WORKER)
    assert issue_activity(main) == ()
    describe(transcripts, REVIEWER, LEAD_WORKER)
    describe(transcripts, HELPER, REVIEWER, depth=3)

    publish(main, transcripts, "Stop")

    assert issue_activity(main) == ("running",)


def test_the_first_start_hook_finds_no_file_and_the_next_event_does(
    tmp_path: Path, transcripts: Path
) -> None:
    main, _first, _second = reviewed(tmp_path, transcripts)
    assert parents(main) == {LEAD_WORKER: None}

    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "Stop")

    assert parents(main) == {LEAD_WORKER: None, REVIEWER: LEAD_WORKER}
    # A parent never changes, so what the record keeps is not read again.
    metadata_path(transcripts, REVIEWER).unlink()
    publish(main, transcripts, "SubagentStop", LEAD_WORKER)
    assert issue_activity(main) == ("running",)


def test_a_parent_a_record_keeps_is_never_asked_for_again(
    tmp_path: Path, transcripts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main, _first, _second = reviewed(tmp_path, transcripts)
    asked: list[str] = []
    claude = adapter("claude-code")

    def ask(payload: dict[str, Any], agent: str) -> SubagentParent | None:
        asked.append(agent)
        return claude.subagent_parent(payload, agent)

    monkeypatch.setattr(
        hook_publish, "adapter", lambda _harness: replace(claude, subagent_parent=ask)
    )

    publish(main, transcripts, "Stop")
    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "Stop")
    publish(main, transcripts, "Stop")

    # Once in vain and once with its file there; never the Worker, whose
    # parent the record already kept.
    assert asked == [REVIEWER, REVIEWER]


def test_an_event_that_knew_no_parent_leaves_those_the_record_has_learned(
    tmp_path: Path, transcripts: Path
) -> None:
    main, _first, _second = reviewed(tmp_path, transcripts)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "Stop")

    # As a concurrent hook does that read the records before that event.
    hook_record(main, CLAUDE_SESSION, "claude-code", CLAUDE)

    assert parents(main) == {LEAD_WORKER: None, REVIEWER: LEAD_WORKER}


def test_parents_an_older_record_alone_knows_still_explain_the_listing(
    tmp_path: Path, transcripts: Path
) -> None:
    main, first, second = reviewed(tmp_path, transcripts)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "Stop")
    publish(second, transcripts, "PostToolUse", tool_name="EnterWorktree")
    # As an older Dashpot rewrites the record it moved to.
    document = stored(second)
    del document["subagentParents"]
    (session_directory(second) / f"{CLAUDE_SESSION}.json").write_text(
        json.dumps(document)
    )

    assert groups_of(main, first) == (
        "a Worker assigned to first and 1 of its sub-agents, declared Worktree: "
        "this one",
    )


def test_a_run_without_workers_says_nothing_of_parentage(
    tmp_path: Path, transcripts: Path
) -> None:
    main, _first, _second = lead(tmp_path)
    publish(main, transcripts, "SubagentStart", OWN)
    publish(main, transcripts, "SubagentStart", REVIEWER)
    describe(transcripts, OWN)
    publish(main, transcripts, "Stop")

    shown = "\n".join(show_issue_work(main, lookup=LIVE))

    assert OWN in shown
    assert "assigned to no Issue" not in shown
    assert "unknown parentage" not in shown


def test_a_waiting_worker_of_an_unobservable_lead_is_unknown(
    tmp_path: Path, transcripts: Path
) -> None:
    main, first, _second = reviewed(tmp_path, transcripts)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "SubagentStop", LEAD_WORKER)
    unseen = unobservable("ps unavailable")

    (worker,) = lead_run(unseen, main).workers

    assert (worker.state, worker.descendants) == ("unknown", 1)
    assert show_issue_work(main, lookup=unseen)[-1] == (
        f"  assigned Worker {LEAD_WORKER} to first (I_first) at {first}; not itself "
        "listed as working, but 1 of its sub-agents is; its session's liveness is "
        f"unknown{WAITS}"
    )


def test_a_lead_assigns_a_waiting_worker_by_the_sub_agent_it_started(
    tmp_path: Path, transcripts: Path
) -> None:
    main, first, _second = lead(tmp_path)
    publish(main, transcripts, "SubagentStart", LEAD_WORKER)
    publish(main, transcripts, "SubagentStart", REVIEWER)
    publish(main, transcripts, "SubagentStop", LEAD_WORKER)
    with pytest.raises(IssueWorkError, match="lists no Sub-agent"):
        assign_first(main, first)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "Stop")

    assert assign_first(main, first) == [
        f"assigned Worker {LEAD_WORKER} to first (I_first) at {first}"
    ]
    assert issue_activity(main) == ("running",)


# --- An unknown parent ----------------------------------------------------------


def nested_json(path: Path) -> None:
    path.write_text("[" * 60_000)


def oversized(path: Path) -> None:
    path.write_text(
        json.dumps(
            {
                "parentAgentId": LEAD_WORKER,
                "spawnDepth": 2,
                "description": "x" * METADATA_LIMIT_BYTES,
            }
        )
    )


def linked(path: Path) -> None:
    elsewhere = path.with_name("elsewhere.json")
    elsewhere.write_text(json.dumps({"parentAgentId": LEAD_WORKER, "spawnDepth": 2}))
    path.symlink_to(elsewhere)


def holding(**fields: object) -> Callable[[Path], object]:
    return lambda path: path.write_text(json.dumps(fields))


UNREADABLE: dict[str, Callable[[Path], object]] = {
    "missing": lambda path: None,
    "a directory": lambda path: path.mkdir(),
    "a fifo": lambda path: os.mkfifo(path),
    "a link": linked,
    "oversized": oversized,
    "not text": lambda path: path.write_bytes(b"\xff\xfe\x00"),
    "not JSON": lambda path: path.write_text("{"),
    "nested too deeply": nested_json,
    "not an object": lambda path: path.write_text("[]"),
    "empty": holding(),
    "no depth": holding(parentAgentId=LEAD_WORKER),
    "a nested one without its parent": holding(spawnDepth=2),
    "a parent at depth 1": holding(parentAgentId=LEAD_WORKER, spawnDepth=1),
    "a depth of 0": holding(spawnDepth=0),
    "a depth that is text": holding(parentAgentId=LEAD_WORKER, spawnDepth="2"),
    "a depth that is a boolean": holding(spawnDepth=True),
    "a parent that is no text": holding(parentAgentId=[LEAD_WORKER], spawnDepth=2),
    "a blank parent": holding(parentAgentId="", spawnDepth=2),
    "a parent that is no identity": holding(parentAgentId="a\x1b[2J", spawnDepth=2),
    "its own parent": holding(parentAgentId=REVIEWER, spawnDepth=2),
}


@pytest.mark.parametrize("write", UNREADABLE.values(), ids=UNREADABLE)
def test_metadata_that_cannot_be_read_leaves_the_parent_unknown(
    tmp_path: Path, transcripts: Path, write: Callable[[Path], object]
) -> None:
    main, first, second = reviewed(tmp_path, transcripts)
    write(metadata_path(transcripts, REVIEWER))

    publish(main, transcripts, "Stop")

    # The hook published, the session still runs for its sub-agents, and the
    # one of unknown parentage is said to be so, not to be the session's own.
    assert lead_run(LIVE, main).state == "running"
    assert parents(main) == {LEAD_WORKER: None}
    unknown = "1 sub-agent of unknown parentage, which a Worker may have started"
    assert show_issue_work(main, lookup=LIVE)[-1] == f"  {unknown}"
    assert groups_of(main, second) == (
        f"a Worker assigned to first, declared Worktree: {first}",
        unknown,
    )

    publish(main, transcripts, "SubagentStop", LEAD_WORKER)

    # No Issue claims it, and it blocks as before.
    assert issue_activity(main) == ()
    assert blocker_of(main, second).agents == (REVIEWER,)


@pytest.mark.parametrize(
    "agent", ["../outside", "..", "sub/agent", "a..b", "a\0b", "a b"]
)
def test_an_identity_that_could_leave_the_directory_reads_nothing(
    tmp_path: Path, transcripts: Path, agent: str
) -> None:
    main, _first, _second = lead(tmp_path)
    directory = metadata_path(transcripts, REVIEWER).parent
    (directory / "agent-..").mkdir()
    (directory / "agent-sub").mkdir()
    if "\0" not in agent:
        (directory / f"agent-{agent}.meta.json").write_text('{"spawnDepth": 1}')
    publish(main, transcripts, "SubagentStart", agent)

    publish(main, transcripts, "Stop")

    assert stored(main)["liveSubagents"] == [agent]
    assert parents(main) == {}


@pytest.mark.parametrize(
    "path",
    [
        None,
        17,
        "",
        f"{CLAUDE_SESSION}.jsonl",
        "<transcripts>/another-session.jsonl",
        "<transcripts>/" + CLAUDE_SESSION,
        "<transcripts>/\0/" + CLAUDE_SESSION + ".jsonl",
    ],
)
def test_a_transcript_path_that_is_not_the_sessions_reads_nothing(
    tmp_path: Path,
    transcripts: Path,
    monkeypatch: pytest.MonkeyPatch,
    path: object,
) -> None:
    main, _first, _second = lead(tmp_path)
    monkeypatch.chdir(transcripts)
    describe(transcripts, REVIEWER)
    named = (
        path.replace("<transcripts>", str(transcripts))
        if isinstance(path, str)
        else path
    )

    publish(main, transcripts, "SubagentStart", REVIEWER, transcript_path=named)

    assert stored(main)["liveSubagents"] == [REVIEWER]
    assert parents(main) == {}


def test_a_session_identity_that_names_a_directory_above_reads_nothing(
    tmp_path: Path, transcripts: Path
) -> None:
    main, _first, _second = arc(tmp_path)
    outside = transcripts.parent / "subagents"
    outside.mkdir()
    (outside / f"agent-{REVIEWER}.meta.json").write_text('{"spawnDepth": 1}')

    publish(main, transcripts, "SubagentStart", REVIEWER, session="..")

    assert parents(main, "..") == {}


def test_a_codex_sub_agents_parent_is_unknown_whatever_lies_beside_its_transcript(
    tmp_path: Path, transcripts: Path
) -> None:
    main, first, second = arc(tmp_path)
    leading(main, LEAD_WORKER, REVIEWER)
    assign(main, "first", LEAD_WORKER, first)
    metadata_path(transcripts, REVIEWER, CODEX_SESSION).write_text(
        json.dumps({"parentAgentId": LEAD_WORKER, "spawnDepth": 2})
    )

    publish_hook_event(
        event(main, transcripts, "Stop", session=CODEX_SESSION),
        process=DAEMON,
        harness="codex",
        lookup=present(DAEMON),
    )

    assert parents(main, CODEX_SESSION) == {}
    listing = blocker_of(main, second, present(DAEMON)).listing
    assert listing is not None
    assert listing.unknown_parentage == (REVIEWER,)


def test_parents_that_form_a_cycle_end_the_chain(
    tmp_path: Path, transcripts: Path
) -> None:
    main, first, second = reviewed(tmp_path, transcripts)
    describe(transcripts, REVIEWER, HELPER)
    describe(transcripts, HELPER, REVIEWER)
    publish(main, transcripts, "SubagentStart", HELPER)

    publish(main, transcripts, "Stop")

    assert parents(main) == {LEAD_WORKER: None, REVIEWER: HELPER, HELPER: REVIEWER}
    assert groups_of(main, second) == (
        f"a Worker assigned to first, declared Worktree: {first}",
        "2 sub-agents of unknown parentage, which a Worker may have started",
    )
    assert first_worker(main).descendants == 0


def test_a_record_reads_whatever_parents_it_can(
    tmp_path: Path, transcripts: Path
) -> None:
    main, _first, second = reviewed(tmp_path, transcripts)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "SubagentStart", HELPER)
    publish(main, transcripts, "SubagentStop", LEAD_WORKER)
    path = session_directory(main) / f"{CLAUDE_SESSION}.json"
    document = stored(main)
    document["subagentParents"][HELPER] = {"spawnDepth": "?"}

    # One malformed entry leaves its sibling's.
    path.write_text(json.dumps(document))
    assert first_worker(main).descendants == 1

    # A record written before parents were kept knows none, until a hook
    # event reads them again.
    del document["subagentParents"]
    path.write_text(json.dumps(document))
    assert first_worker(main).state is None
    publish(main, transcripts, "Stop")
    assert first_worker(main).descendants == 1

    document["subagentParents"] = "?"
    path.write_text(json.dumps(document))
    assert first_worker(main).state is None
    assert blocker_of(main, second).agents == (REVIEWER, HELPER)


def test_the_task_text_beside_a_parent_is_never_kept_or_shown(
    tmp_path: Path,
    transcripts: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main, _first, second = reviewed(tmp_path, transcripts)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "SubagentStart", HELPER)
    metadata_path(transcripts, HELPER).write_text(
        json.dumps({"description": TASK_TEXT, "spawnDepth": TASK_TEXT})
    )
    monkeypatch.setenv(LEVEL_VARIABLE, "debug")
    log = tmp_path / "events"
    # The hook entry point, for the fixture's Host Process and not the test's.
    monkeypatch.setattr(
        hook,
        "publish_hook_event",
        partial(publish_hook_event, process=CLAUDE, lookup=LIVE),
    )
    monkeypatch.setattr(
        "sys.stdin", io.StringIO(json.dumps(event(main, transcripts, "Stop")))
    )

    assert hook.claude_code_main(event_log=EventLogDestination(log)) == 0

    (outcome,) = written_events(log, "hook.outcome")
    assert outcome["dashpot.outcome.result"] == "succeeded"
    assert parents(main)[REVIEWER] == LEAD_WORKER
    found = preview(main, second)
    shown = [
        *show_issue_work(main, lookup=LIVE),
        *describe_cleanup_preview(found),
        json.dumps(cleanup_preview_document(found)),
        lead_run(LIVE, main).model_dump_json(),
        *capsys.readouterr(),
    ]
    assert TASK_TEXT not in "\n".join(shown)
    kept = [
        path
        for path in tmp_path.rglob("*")
        if path.is_file() and TASK_TEXT.encode() in path.read_bytes()
    ]
    assert sorted(kept) == sorted(
        metadata_path(transcripts, agent) for agent in (LEAD_WORKER, REVIEWER, HELPER)
    )


# --- What a listing outlives ----------------------------------------------------


@pytest.mark.parametrize("source", ["compact", "startup", "resume"])
def test_the_sessions_own_start_keeps_parentage(
    tmp_path: Path, transcripts: Path, source: str
) -> None:
    main, _first, _second = reviewed(tmp_path, transcripts)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "SubagentStop", LEAD_WORKER)
    metadata_path(transcripts, REVIEWER).unlink()

    publish(main, transcripts, "SessionStart", source=source)

    assert parents(main) == {LEAD_WORKER: None, REVIEWER: LEAD_WORKER}
    assert issue_activity(main) == ("running",)


def test_an_ended_record_keeps_the_parents_of_the_sub_agents_it_keeps(
    tmp_path: Path, transcripts: Path
) -> None:
    main, first, second = reviewed(tmp_path, transcripts)
    (work,) = WorkStore(main).active()[0]
    describe(transcripts, REVIEWER, LEAD_WORKER)
    # The end itself is the first event to find the reviewer's metadata.
    publish(main, transcripts, "SessionEnd", reason="other")
    metadata_path(transcripts, REVIEWER).unlink()
    # The run stands while a deferred end is being settled.
    WorkStore(main).start(work)

    publish(main, transcripts, "SubagentStop", LEAD_WORKER)

    assert (stored(main)["state"], stored(main)["liveSubagents"]) == (
        "ended",
        [REVIEWER],
    )
    assert parents(main) == {LEAD_WORKER: None, REVIEWER: LEAD_WORKER}
    worker = first_worker(main)
    assert (worker.state, worker.listed, worker.descendants) == ("unknown", False, 1)
    assert groups_of(main, second) == (
        "1 sub-agent of a Worker assigned to first that is not itself listed, "
        f"declared Worktree: {first}",
    )

    publish(main, transcripts, "SubagentStop", REVIEWER)
    assert not (session_directory(main) / f"{CLAUDE_SESSION}.json").exists()


def test_a_session_that_enters_a_worktree_takes_parentage_along(
    tmp_path: Path, transcripts: Path
) -> None:
    main, first, second = reviewed(tmp_path, transcripts)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "Stop")
    # Its transcript moves too; nothing is read again for what is known.
    moved = tmp_path / "claude" / "projects" / "-repo-second"
    moved.mkdir()

    publish(second, moved, "PostToolUse", tool_name="EnterWorktree")
    publish(second, moved, "SubagentStop", LEAD_WORKER)

    for left in (main, second):
        assert stored(left)["liveSubagents"] == [REVIEWER]
        assert parents(left) == {LEAD_WORKER: None, REVIEWER: LEAD_WORKER}
    assert issue_activity(main, first, second) == ("running",)
    publish(second, moved, "SubagentStop", REVIEWER)
    assert issue_activity(main, first, second) == ()
    assert "subagentParents" not in stored(main)


def test_a_conversation_switch_takes_parentage_to_the_next_session(
    tmp_path: Path, transcripts: Path
) -> None:
    main, _first, _second = reviewed(tmp_path, transcripts)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "SessionEnd", reason="clear")

    publish(main, transcripts, "SessionStart", session=NEXT_SESSION, source="clear")
    publish(main, transcripts, "SubagentStop", LEAD_WORKER, session=NEXT_SESSION)

    assert parents(main, NEXT_SESSION) == {LEAD_WORKER: None, REVIEWER: LEAD_WORKER}


def test_forgetting_a_worker_leaves_its_reviewer_traced_to_it(
    tmp_path: Path, transcripts: Path
) -> None:
    main, _first, _second = reviewed(tmp_path, transcripts)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    publish(main, transcripts, "Stop")

    forget_named_subagents(main, CLAUDE_SESSION, [LEAD_WORKER])

    assert parents(main) == {LEAD_WORKER: None, REVIEWER: LEAD_WORKER}
    assert issue_activity(main) == ("running",)

    forget_named_subagents(main, CLAUDE_SESSION, [REVIEWER])

    assert "subagentParents" not in stored(main)
    assert issue_activity(main) == ()


# --- Worktree Cleanup -----------------------------------------------------------


def test_a_parent_changes_what_a_blocker_says_and_nothing_it_blocks(
    tmp_path: Path, transcripts: Path
) -> None:
    main, first, second = reviewed(tmp_path, transcripts)
    unknown = preview(main, second)
    describe(transcripts, REVIEWER)
    publish(main, transcripts, "Stop")
    sessions_own = preview(main, second)
    record = session_directory(main) / f"{CLAUDE_SESSION}.json"
    document = stored(main)
    document["subagentParents"][REVIEWER] = {
        "parentAgentId": LEAD_WORKER,
        "spawnDepth": 2,
    }
    record.write_text(json.dumps(document))
    workers_own = preview(main, second)

    declared = f"declared Worktree: {first}"
    said = [unknown, sessions_own, workers_own]
    assert [groups_of_preview(one, second) for one in said] == [
        (
            f"a Worker assigned to first, {declared}",
            "1 sub-agent of unknown parentage, which a Worker may have started",
        ),
        (
            f"a Worker assigned to first, {declared}",
            "1 sub-agent assigned to no Issue",
        ),
        (f"a Worker assigned to first and 1 of its sub-agents, {declared}",),
    ]
    for one in said:
        (blocker,) = one.targets[0].blockers
        assert blocker.kind == "sub-agent"
        assert blocker.agents == (LEAD_WORKER, REVIEWER)
        assert one.fingerprint == unknown.fingerprint
        assert override_offer(one) == override_offer(unknown)
    # Nor does a Worktree no Worker was sent to become easier to remove.
    assert blocker_of(main, first).agents == (LEAD_WORKER, REVIEWER)


def groups_of_preview(found: CleanupPreview, path: Path) -> tuple[str, ...]:
    (blocker,) = found.targets[0].blockers
    explanation = explain_sub_agents(blocker, path)
    assert explanation is not None
    return explanation.groups


def test_a_blocker_groups_each_sub_agent_under_the_nearest_worker(
    tmp_path: Path, transcripts: Path
) -> None:
    main, first, second = reviewed(tmp_path, transcripts)
    # The Lead assigned the Worker's own sub-agent too, to another Issue.
    assign_worker(main, "second", REVIEWER, second, lookup=LIVE, environ=CLAUDE_ENVIRON)
    describe(transcripts, REVIEWER, LEAD_WORKER)
    for agent, parent, depth in (
        (HELPER, REVIEWER, 3),
        ("a-fourth", REVIEWER, 3),
        (OWN, None, 1),
        ("a-stray", "a-gone", 3),
        ("a-traced", "a-gone-too", 2),
    ):
        publish(main, transcripts, "SubagentStart", agent)
        describe(transcripts, agent, parent, depth=depth)
    publish(main, transcripts, "SubagentStop", REVIEWER)

    blocker = blocker_of(main, first)

    assert groups_of(main, first) == (
        "a Worker assigned to first, declared Worktree: this one",
        "2 sub-agents of a Worker assigned to second that is not itself listed, "
        f"declared Worktree: {second}",
        "2 sub-agents assigned to no Issue",
        "1 sub-agent of unknown parentage, which a Worker may have started",
    )
    assert blocker.listing is not None
    assert [
        (worker.worker_id, worker.listed, worker.sub_agents)
        for worker in blocker.listing.workers
    ] == [(LEAD_WORKER, True, ()), (REVIEWER, False, ("a-fourth", HELPER))]
    assert blocker.listing.unknown_parentage == ("a-stray",)
    assert agent_lines(blocker) == [
        "a-fourth (under the Worker assigned to second)",
        "a-stray (unknown parentage)",
        "a-traced",
        f"{LEAD_WORKER} (Worker assigned to first)",
        f"{HELPER} (under the Worker assigned to second)",
        OWN,
    ]
    # Each Issue is active for every sub-agent that descends from its Worker.
    run = lead_run(LIVE, main)
    assert {one.worker_id: one.descendants for one in run.workers} == {
        LEAD_WORKER: 2,
        REVIEWER: 2,
    }
    assert show_issue_work(main, lookup=LIVE)[-4:] == [
        f"  assigned Worker {LEAD_WORKER} to first (I_first) at {first}; listed as "
        "working, with 2 of its sub-agents",
        f"  assigned Worker {REVIEWER} to second (I_second) at {second}; not itself "
        f"listed as working, but 2 of its sub-agents are{WAITS}",
        "  2 sub-agents assigned to no Issue",
        "  1 sub-agent of unknown parentage, which a Worker may have started",
    ]

"""A person forgets named sub-agents of a session, live or not (#475).

A sub-agent stopped with ``TaskStop`` (#419), or a Codex child interrupted
through its own thread (#374), publishes no ``SubagentStop``, so its session
goes on listing it and blocking Cleanup. ``work forget-subagents --agent``
takes it out of every record of the session, and nothing else (ADR 0207).
"""

from __future__ import annotations

import errno
import json
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dashpot import cli
from dashpot.core.command_outcomes import OutcomeNote
from dashpot.core.event_log import EventLogDestination
from dashpot.event_logs import LEVEL_VARIABLE
from dashpot.repository.cleanup.obstacles import assess_worktree_occupancy
from dashpot.repository.cleanup.sub_agents import RecordedRuns
from dashpot.repository.cleanup.unlisted_workers import unlisted_workers
from dashpot.sessions.hook_publish import publish_hook_event
from dashpot.sessions.hook_records import (
    HookRecordStore,
    session_directory,
    state_directory,
)
from dashpot.sessions.processes import ProcessIdentity, ProcessLookup
from dashpot.sessions.session_identity import IssueWorkError
from dashpot.sessions.session_matching import session_storage_key
from dashpot.sessions.work import (
    forget_named_subagents,
    forget_session_subagents,
    start_issue_work,
)
from dashpot.sessions.work_store import WorkStore
from dashpot.sessions.worker_assignments import assign_worker, unassign_worker
from factories import CLAUDE, git, hook_record_document
from helpers import present, unobservable, written_events
from test_codex_follow_up_turns import follow_up
from test_deferred_session_end import DAEMON
from test_retained_subagents import WORKER as CODEX_WORKER
from test_retained_subagents import sessions
from test_work import CLAUDE_ENVIRON, CLAUDE_SESSION, CODEX_SESSION, two_worktrees
from test_work_write_failures import ended_with
from test_worker_assignments import arc, assign, leading

STOPPED = "a014e2c4c1bea3efe"
WORKING = "a7b1c9d2e3f405162"
OTHER_HOST = replace(CLAUDE, pid=CLAUDE.pid + 1)
LIVE = present(CLAUDE)


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


def publish(
    at: Path,
    event: str,
    agent: str | None = None,
    *,
    host: ProcessIdentity = CLAUDE,
    **fields: object,
) -> None:
    """Publish one hook event of the lead, the sub-agent's when ``agent`` is given."""
    payload: dict[str, Any] = {
        "session_id": CLAUDE_SESSION,
        "cwd": str(at),
        "hook_event_name": event,
        **fields,
    }
    if agent is not None:
        payload["agent_id"] = agent
    publish_hook_event(
        payload, process=host, harness="claude-code", lookup=present(host)
    )


def record_path(at: Path) -> Path:
    return session_directory(at) / f"{CLAUDE_SESSION}.json"


def stored(at: Path) -> dict[str, Any]:
    """The lead's hook record in ``at``'s store."""
    return json.loads(record_path(at).read_text())


def rewrite(at: Path, **fields: object) -> None:
    """Change fields of the lead's stored record as another writer would leave them."""
    record_path(at).write_text(json.dumps({**stored(at), **fields}))


def delegating(at: Path, *agents: str) -> None:
    """A lead at ``at`` whose turn ended while it still lists ``agents``."""
    publish(at, "SessionStart")
    publish(at, "UserPromptSubmit")
    for agent in agents:
        publish(at, "SubagentStart", agent)
    publish(at, "Stop")


def blocked(path: Path, lookup: ProcessLookup, *worktrees: Path) -> list[str]:
    """The sub-agents whose listing blocks a Cleanup of ``path``."""
    return [
        agent
        for blocker in assess_worktree_occupancy(path, list(worktrees), lookup)
        for agent in blocker.agents
    ]


def forgot(at: Path, *agents: str, ended: bool = False) -> str:
    """The line the command prints for one record it changed."""
    count = f"{len(agents)} sub-agent" + ("" if len(agents) == 1 else "s")
    return (
        f"forgot {count} listed as working ({', '.join(agents)}) of "
        f"{'ended ' if ended else ''}session {CLAUDE_SESSION} at {at}"
    )


def unlisted(agent: str) -> str:
    """The line the command prints for a sub-agent no record lists."""
    return (
        f"no record of session {CLAUDE_SESSION} in this Repository lists "
        f"sub-agent {agent}"
    )


# --- Which sessions and which sub-agents ----------------------------------------


@pytest.mark.parametrize(
    "lookup", [LIVE, unobservable("no permission")], ids=["live", "unknown"]
)
def test_a_named_sub_agent_of_a_running_session_stops_blocking_and_the_rest_stay(
    tmp_path: Path, lookup: ProcessLookup
) -> None:
    a, b = two_worktrees(tmp_path)
    delegating(a, STOPPED, WORKING)
    before = stored(a)
    note = OutcomeNote()
    assert blocked(b, lookup, a, b) == [STOPPED, WORKING]

    assert forget_named_subagents(b, CLAUDE_SESSION, [STOPPED], outcome=note) == [
        forgot(a, STOPPED)
    ]

    assert blocked(b, lookup, a, b) == [WORKING]
    # Only the list changed: the session still runs for the other one.
    assert stored(a) == {**before, "liveSubagents": [WORKING]}
    assert (note.action, note.harness, note.session_id, note.agents) == (
        "forgotten",
        "claude-code",
        CLAUDE_SESSION,
        (STOPPED,),
    )


def test_a_session_that_ran_only_for_the_forgotten_sub_agent_waits(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    delegating(a, STOPPED)
    before = stored(a)
    (run,) = sessions(LIVE, a, b)
    assert run.state == "running"

    forget_named_subagents(a, CLAUDE_SESSION, [STOPPED])

    assert stored(a) == {**before, "liveSubagents": [], "state": "waiting"}
    (run,) = sessions(LIVE, a, b)
    assert run.state == "waiting"
    assert blocked(b, LIVE, a, b) == []


def test_a_session_in_its_own_turn_stays_running(tmp_path: Path) -> None:
    a, _b = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit")
    publish(a, "SubagentStart", STOPPED)
    before = stored(a)

    forget_named_subagents(a, CLAUDE_SESSION, [STOPPED])

    assert before["state"] == "running"
    assert stored(a) == {**before, "liveSubagents": []}


def test_every_record_of_the_session_stops_listing_it(tmp_path: Path) -> None:
    # The lead moved to the second Worktree, and its record in the global
    # store is from a checkout that had no Project configuration yet.
    a, b = two_worktrees(tmp_path)
    delegating(a, STOPPED, WORKING)
    publish(b, "UserPromptSubmit")
    state_directory().mkdir(parents=True)
    HookRecordStore(state_directory()).replace(
        CLAUDE_SESSION,
        {
            **hook_record_document(a, CLAUDE_SESSION, "claude-code", CLAUDE),
            "liveSubagents": [STOPPED],
        },
    )
    assert stored(b)["liveSubagents"] == [STOPPED, WORKING]

    messages = forget_named_subagents(a, CLAUDE_SESSION, [STOPPED])

    assert messages == [forgot(a, STOPPED), forgot(b, STOPPED), forgot(a, STOPPED)]
    assert stored(a)["liveSubagents"] == stored(b)["liveSubagents"] == [WORKING]
    # The session itself occupies the second Worktree.
    assert blocked(a, LIVE, a, b) == [WORKING]


def test_a_gone_sessions_sub_agent_of_another_process_is_forgotten(
    tmp_path: Path,
) -> None:
    # The lead went on in another process, which is gone, while its first one
    # still runs the sub-agent (ADR 0107).
    a, b = two_worktrees(tmp_path)
    delegating(a, STOPPED, WORKING)
    publish_hook_event(
        {
            "session_id": CLAUDE_SESSION,
            "cwd": str(a),
            "hook_event_name": "UserPromptSubmit",
        },
        process=OTHER_HOST,
        harness="claude-code",
        lookup=LIVE,
    )
    assert stored(a)["subagentProcesses"].keys() == {STOPPED, WORKING}
    assert blocked(b, LIVE, a, b) == [STOPPED, WORKING]

    forget_named_subagents(b, CLAUDE_SESSION, [STOPPED])
    assert stored(a)["subagentProcesses"].keys() == {WORKING}
    assert blocked(b, LIVE, a, b) == [WORKING]

    forget_named_subagents(b, CLAUDE_SESSION, [WORKING])
    assert "subagentProcesses" not in stored(a)
    assert blocked(b, LIVE, a, b) == []


def test_an_ended_record_goes_with_the_last_sub_agent_it_lists(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    delegating(a, STOPPED, WORKING)
    publish(a, "SessionEnd")

    assert forget_named_subagents(b, CLAUDE_SESSION, [STOPPED]) == [
        forgot(a, STOPPED, ended=True)
    ]
    assert (stored(a)["state"], stored(a)["liveSubagents"]) == ("ended", [WORKING])

    assert forget_named_subagents(b, CLAUDE_SESSION, [WORKING]) == [
        forgot(a, WORKING, ended=True)
    ]
    assert not record_path(a).exists()
    assert blocked(b, LIVE, a, b) == []


def test_naming_a_sub_agent_the_session_does_not_list_does_nothing(
    tmp_path: Path,
) -> None:
    a, _b = two_worktrees(tmp_path)
    delegating(a, STOPPED, WORKING)
    note = OutcomeNote()

    first = forget_named_subagents(a, CLAUDE_SESSION, [STOPPED, "a-typo", STOPPED])
    before = record_path(a).read_bytes()
    again = forget_named_subagents(a, CLAUDE_SESSION, [STOPPED], outcome=note)

    assert first == [forgot(a, STOPPED), unlisted("a-typo")]
    assert again == [unlisted(STOPPED)]
    assert record_path(a).read_bytes() == before
    assert (note.action, note.agents, note.result()) == (None, (), "succeeded")


def test_another_session_listing_the_same_id_is_left_alone(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    delegating(a, STOPPED)

    assert forget_named_subagents(b, "another-session", [STOPPED]) == [
        f"no record of session another-session in this Repository lists "
        f"sub-agent {STOPPED}"
    ]

    assert blocked(b, LIVE, a, b) == [STOPPED]


# --- What happens to it next ------------------------------------------------------


def test_a_later_start_lists_a_forgotten_sub_agent_again(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    delegating(a, STOPPED)
    forget_named_subagents(a, CLAUDE_SESSION, [STOPPED])

    publish(a, "SubagentStart", STOPPED)

    assert blocked(b, LIVE, a, b) == [STOPPED]
    assert stored(a)["state"] == "running"


def test_a_forgotten_starts_late_end_does_not_unlist_the_resumed_sub_agent(
    tmp_path: Path,
) -> None:
    # The start's end may still arrive, once another start has listed the
    # sub-agent again (ADR 0192).
    a, _b = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", prompt_id="p1")
    publish(a, "SubagentStart", STOPPED, prompt_id="p1")
    forget_named_subagents(a, CLAUDE_SESSION, [STOPPED])
    assert stored(a)["subagentPrompts"] == {STOPPED: ["p1"]}

    publish(a, "UserPromptSubmit", prompt_id="p2")
    publish(a, "SubagentStart", STOPPED, prompt_id="p2")
    publish(a, "StopFailure", STOPPED, prompt_id="p1")

    assert stored(a)["liveSubagents"] == [STOPPED]


# --- What is left as it was -------------------------------------------------------


def test_fields_this_dashpot_cannot_read_are_kept(tmp_path: Path) -> None:
    a, _b = two_worktrees(tmp_path)
    delegating(a, STOPPED, WORKING)
    odd = {
        "aNewerField": {"kept": [1, None]},
        "branch": 7,
        "subagentProcesses": {STOPPED: "malformed", WORKING: "malformed"},
    }
    rewrite(a, **odd)
    before = stored(a)

    forget_named_subagents(a, CLAUDE_SESSION, [STOPPED])

    assert stored(a) == {
        **before,
        "liveSubagents": [WORKING],
        "subagentProcesses": {WORKING: "malformed"},
    }


def test_a_hooks_concurrent_update_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, _b = two_worktrees(tmp_path)
    delegating(a, STOPPED)
    before_write(
        monkeypatch, lambda: rewrite(a, liveSubagents=[STOPPED, WORKING], branch="new")
    )

    assert forget_named_subagents(a, CLAUDE_SESSION, [STOPPED]) == [forgot(a, STOPPED)]

    assert (stored(a)["liveSubagents"], stored(a)["branch"]) == ([WORKING], "new")


@pytest.mark.parametrize(
    "change",
    [
        lambda at: rewrite(at, liveSubagents=[]),
        lambda at: rewrite(at, sessionId="another-session"),
        lambda at: record_path(at).unlink(),
    ],
    ids=["stopped", "another session's", "removed"],
)
def test_a_record_that_stopped_listing_it_meanwhile_is_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: Callable[[Path], None]
) -> None:
    a, _b = two_worktrees(tmp_path)
    delegating(a, STOPPED)
    before_write(monkeypatch, lambda: change(a))
    note = OutcomeNote()

    messages = forget_named_subagents(a, CLAUDE_SESSION, [STOPPED], outcome=note)

    assert messages == [unlisted(STOPPED)]
    assert (note.action, note.agents) == (None, ())


def test_records_that_cannot_be_read_are_reported_and_left(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    delegating(a, STOPPED)
    publish(b, "UserPromptSubmit")
    record_path(b).write_text("{")

    messages = forget_named_subagents(
        a, CLAUDE_SESSION, [STOPPED], harness="claude-code"
    )

    assert messages == [
        forgot(a, STOPPED),
        f"1 hook record(s) named {CLAUDE_SESSION} cannot be read and were left "
        f"as they are",
    ]
    assert record_path(b).read_text() == "{"


def test_the_record_is_changed_only_while_its_locks_are_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, _b = two_worktrees(tmp_path)
    delegating(a, STOPPED)
    locked, write = HookRecordStore.locked_identity, HookRecordStore.replace
    holding: list[tuple[str, str]] = []
    written_under: list[list[tuple[str, str]]] = []

    @contextmanager
    def watched(
        store: HookRecordStore, session_id: str, harness: str, *, create: bool = True
    ) -> Generator[bool]:
        with locked(store, session_id, harness, create=create) as held:
            holding.append((session_id, harness))
            try:
                yield held
            finally:
                holding.pop()

    def written(store: HookRecordStore, key: str, record: dict[str, Any]) -> None:
        written_under.append(list(holding))
        write(store, key, record)

    monkeypatch.setattr(HookRecordStore, "locked_identity", watched)
    monkeypatch.setattr(HookRecordStore, "replace", written)

    forget_named_subagents(a, CLAUDE_SESSION, [STOPPED])

    assert written_under == [[(CLAUDE_SESSION, "claude-code")]]


def before_write(monkeypatch: pytest.MonkeyPatch, change: Callable[[], object]) -> None:
    """Let another writer ``change`` the record just before the command takes its locks."""
    locked = HookRecordStore.locked_identity

    def changed(
        store: HookRecordStore, session_id: str, harness: str, *, create: bool = True
    ) -> object:
        change()
        return locked(store, session_id, harness, create=create)

    monkeypatch.setattr(HookRecordStore, "locked_identity", changed)


# --- One ID, two harnesses --------------------------------------------------------


def test_an_id_two_harnesses_share_is_refused_until_one_is_chosen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, _b = two_worktrees(tmp_path)
    delegating(a, STOPPED)
    codex = session_storage_key("codex", CLAUDE_SESSION)
    HookRecordStore(session_directory(a)).replace(
        codex,
        {
            **hook_record_document(a, CLAUDE_SESSION, "codex", CLAUDE),
            "liveSubagents": [STOPPED],
        },
    )

    with pytest.raises(IssueWorkError, match="choose one with --harness"):
        forget_named_subagents(a, CLAUDE_SESSION, [STOPPED])
    assert stored(a)["liveSubagents"] == [STOPPED]

    monkeypatch.chdir(a)
    chosen = ["--agent", STOPPED, "--harness", "claude-code"]
    assert cli.main(["work", "forget-subagents", CLAUDE_SESSION, *chosen]) == 0

    assert stored(a)["liveSubagents"] == []
    kept = json.loads((session_directory(a) / f"{codex}.json").read_text())
    assert kept["liveSubagents"] == [STOPPED]


# --- An assigned Worker -----------------------------------------------------------


def test_a_forgotten_worker_is_warned_of_until_its_lead_unassigns_it(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    delegating(a, STOPPED, WORKING)
    start_issue_work(a, "build-observer", lookup=LIVE, environ=CLAUDE_ENVIRON)
    assign_worker(a, "fix-crash", STOPPED, b, lookup=LIVE, environ=CLAUDE_ENVIRON)
    runs = WorkStore(a).active()
    assert unlisted_workers(b, [a, b], RecordedRuns.read([a, b]), LIVE) == ()

    assigned = (
        f"Worker {STOPPED} is still assigned to fix-crash, so Cleanup may warn "
        f"of it at {b} until its Lead runs 'dashpot work unassign {STOPPED}'"
    )

    assert forget_named_subagents(b, CLAUDE_SESSION, [STOPPED, WORKING]) == [
        forgot(a, STOPPED, WORKING),
        assigned,
    ]
    # Said again of one no longer listed, as after a refusal partway.
    assert forget_named_subagents(b, CLAUDE_SESSION, [STOPPED]) == [
        unlisted(STOPPED),
        assigned,
    ]
    # An assignment under another session or harness is not this Worker's.
    assert forget_named_subagents(b, "another-session", [STOPPED]) == [
        unlisted(STOPPED).replace(CLAUDE_SESSION, "another-session")
    ]
    assert forget_named_subagents(b, CLAUDE_SESSION, [STOPPED], harness="codex") == [
        unlisted(STOPPED)
    ]
    # The Agent Run, its Issue Binding and its Worker Assignment stand.
    assert WorkStore(a).active() == runs
    (warned,) = unlisted_workers(b, [a, b], RecordedRuns.read([a, b]), LIVE)
    assert warned.worker_id == STOPPED

    unassign_worker(a, STOPPED, lookup=LIVE, environ=CLAUDE_ENVIRON)
    assert unlisted_workers(b, [a, b], RecordedRuns.read([a, b]), LIVE) == ()


def test_nothing_is_said_of_a_codex_worker_cleanup_would_not_warn_of(
    tmp_path: Path,
) -> None:
    main, first, _second = arc(tmp_path)
    leading(main, CODEX_WORKER)
    assign(main, "first", CODEX_WORKER, first)

    assert forget_named_subagents(main, CODEX_SESSION, [CODEX_WORKER]) == [
        f"forgot 1 sub-agent listed as working ({CODEX_WORKER}) of session "
        f"{CODEX_SESSION} at {main}"
    ]


def test_a_codex_follow_up_lists_a_forgotten_sub_agent_again(tmp_path: Path) -> None:
    # A follow-up turn publishes no start, so the call that begins it lists
    # the sub-agent (ADR 0161).
    main, first, _second = arc(tmp_path)
    leading(main, CODEX_WORKER)
    forget_named_subagents(main, CODEX_SESSION, [CODEX_WORKER])
    assert blocked(first, present(DAEMON), main, first) == []

    follow_up(main, CODEX_WORKER, host=DAEMON)

    assert blocked(first, present(DAEMON), main, first) == [CODEX_WORKER]


# --- A write that fails, and the command line -------------------------------------


def refusing_replace(monkeypatch: pytest.MonkeyPatch, at: Path) -> None:
    """Refuse to replace a hook record in ``at``'s store."""
    write = HookRecordStore.replace

    def refuse(store: HookRecordStore, key: str, record: dict[str, Any]) -> None:
        if store.directory == session_directory(at):
            raise OSError(errno.ENOSPC, "No space left on device")
        write(store, key, record)

    monkeypatch.setattr(HookRecordStore, "replace", refuse)


def test_a_failed_write_names_the_record_and_what_was_already_forgotten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = two_worktrees(tmp_path)
    delegating(a, STOPPED)
    publish(b, "UserPromptSubmit")
    note = OutcomeNote()

    with monkeypatch.context() as patched:
        refusing_replace(patched, b)
        with pytest.raises(IssueWorkError) as refused:
            forget_named_subagents(a, CLAUDE_SESSION, [STOPPED], outcome=note)

    assert str(refused.value) == (
        f"cannot change hook record {record_path(b)}: [Errno {errno.ENOSPC}] No "
        f"space left on device; this command already {forgot(a, STOPPED)}; fix "
        f"the cause, then run this command again"
    )
    assert note.agents == (STOPPED,)
    assert stored(b)["liveSubagents"] == [STOPPED]
    assert forget_named_subagents(a, CLAUDE_SESSION, [STOPPED]) == [forgot(b, STOPPED)]


def test_a_refusals_outcome_names_what_was_already_forgotten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = two_worktrees(tmp_path)
    delegating(a, STOPPED)
    publish(b, "UserPromptSubmit")
    monkeypatch.setenv(LEVEL_VARIABLE, "standard")
    monkeypatch.chdir(a)
    refusing_replace(monkeypatch, b)
    events = tmp_path / "events"

    code = cli.main(
        ["work", "forget-subagents", CLAUDE_SESSION, "--agent", STOPPED],
        event_log=EventLogDestination(events),
    )

    assert code == 2
    (recorded,) = written_events(events, "command.outcome")
    assert recorded["dashpot.outcome.result"] == "refused"
    assert recorded["dashpot.sub_agent.ids"] == [STOPPED]


@pytest.mark.parametrize("content", ["{", "[]", '{"version": 2}'])
def test_a_record_that_became_unreadable_is_refused_in_one_line_and_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str
) -> None:
    a, _b = two_worktrees(tmp_path)
    delegating(a, STOPPED)
    before_write(monkeypatch, lambda: record_path(a).write_text(content))

    with pytest.raises(IssueWorkError) as refused:
        forget_named_subagents(a, CLAUDE_SESSION, [STOPPED])

    assert str(refused.value).startswith(f"cannot change hook record {record_path(a)}:")
    assert "\n" not in str(refused.value)
    assert record_path(a).read_text() == content


def test_the_command_line_forgets_each_named_sub_agent_and_records_their_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    a, _b = two_worktrees(tmp_path)
    delegating(a, STOPPED, WORKING, "a-third")
    monkeypatch.setenv(LEVEL_VARIABLE, "standard")
    monkeypatch.chdir(a)
    events = tmp_path / "events"
    tokens = ["--agent", STOPPED, "--agent", WORKING]

    code = cli.main(
        ["work", "forget-subagents", CLAUDE_SESSION, *tokens],
        event_log=EventLogDestination(events),
    )

    assert (code, capsys.readouterr().out) == (0, forgot(a, STOPPED, WORKING) + "\n")
    assert stored(a)["liveSubagents"] == ["a-third"]
    (recorded,) = written_events(events, "command.outcome")
    assert recorded["dashpot.outcome.action"] == "forgotten"
    assert recorded["dashpot.sub_agent.ids"] == [STOPPED, WORKING]
    assert recorded["dashpot.agent_session.id"] == CLAUDE_SESSION


def test_the_command_line_without_a_name_forgets_an_ended_sessions_and_records_their_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    a, _b = two_worktrees(tmp_path)
    delegating(a, STOPPED, WORKING)
    publish(a, "SessionEnd")
    monkeypatch.setenv(LEVEL_VARIABLE, "standard")
    monkeypatch.chdir(a)
    events = tmp_path / "events"

    code = cli.main(
        ["work", "forget-subagents", CLAUDE_SESSION],
        event_log=EventLogDestination(events),
    )

    assert (code, capsys.readouterr().out) == (
        0,
        forgot(a, STOPPED, WORKING, ended=True) + "\n",
    )
    (recorded,) = written_events(events, "command.outcome")
    assert recorded["dashpot.sub_agent.ids"] == [STOPPED, WORKING]


def test_an_empty_name_never_means_every_sub_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, _b = two_worktrees(tmp_path)
    delegating(a, STOPPED)
    publish(a, "SessionEnd")
    monkeypatch.chdir(a)

    assert cli.main(["work", "forget-subagents", CLAUDE_SESSION, "--agent", ""]) == 0

    assert stored(a)["liveSubagents"] == [STOPPED]


def test_the_command_line_states_a_failed_write_in_one_line_and_ends_its_process(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    a, _b = two_worktrees(tmp_path)
    delegating(a, STOPPED)
    monkeypatch.setenv(LEVEL_VARIABLE, "standard")
    monkeypatch.chdir(a)
    refusing_replace(monkeypatch, a)
    events = tmp_path / "events"

    code = cli.main(
        ["work", "forget-subagents", CLAUDE_SESSION, "--agent", STOPPED],
        event_log=EventLogDestination(events),
    )

    printed = capsys.readouterr()
    assert (code, printed.out) == (2, "")
    (line,) = printed.err.splitlines()
    assert line.startswith(f"dashpot: cannot change hook record {record_path(a)}: ")
    assert ended_with(events) == [2]
    (recorded,) = written_events(events, "command.outcome")
    assert recorded["dashpot.outcome.result"] == "refused"
    assert "dashpot.sub_agent.ids" not in recorded


# --- Without a name: a record of an ended session that cannot be removed -----------


def kept_ended(at: Path, *agents: str) -> None:
    """An ended record at ``at`` that keeps ``agents`` listed."""
    session_directory(at).mkdir(parents=True, exist_ok=True)
    HookRecordStore(session_directory(at)).replace(
        CLAUDE_SESSION,
        {
            **hook_record_document(at, CLAUDE_SESSION, "claude-code", CLAUDE),
            "state": "ended",
            "event": "SessionEnd",
            "liveSubagents": list(agents),
        },
    )


def refusing_lock(monkeypatch: pytest.MonkeyPatch, at: Path) -> None:
    """Refuse the locks of the hook records in ``at``'s store."""
    locked = HookRecordStore.locked_identity

    def refuse(
        store: HookRecordStore, session_id: str, harness: str, *, create: bool = True
    ) -> object:
        if store.directory == session_directory(at):
            raise PermissionError(errno.EACCES, "Permission denied")
        return locked(store, session_id, harness, create=create)

    monkeypatch.setattr(HookRecordStore, "locked_identity", refuse)


def three_worktrees(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Three Worktrees of one Repository, in the order Git lists them."""
    a, b = two_worktrees(tmp_path)
    third = tmp_path / "third"
    git(a, "worktree", "add", "-q", "-b", "third", str(third))
    return a, b, third.resolve()


def test_a_failed_removal_says_what_was_forgotten_and_what_was_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, c = three_worktrees(tmp_path)
    kept_ended(a, STOPPED)
    kept_ended(b, STOPPED, WORKING)
    kept_ended(c, WORKING)
    note = OutcomeNote()

    with monkeypatch.context() as patched:
        refusing_lock(patched, b)
        with pytest.raises(IssueWorkError) as refused:
            forget_session_subagents(a, CLAUDE_SESSION, outcome=note)

    assert str(refused.value) == (
        f"cannot change hook record {record_path(b)}: [Errno {errno.EACCES}] "
        f"Permission denied; this command already {forgot(a, STOPPED, ended=True)}; "
        f"it did not forget 2 sub-agents listed as working ({STOPPED}, {WORKING}) "
        f"at {b}, 1 sub-agent listed as working ({WORKING}) at {c}; fix the cause, "
        f"then run this command again"
    )
    assert (note.action, note.agents) == (None, (STOPPED,))
    assert not record_path(a).exists()
    # Run again, it forgets the rest.
    assert forget_session_subagents(a, CLAUDE_SESSION) == [
        forgot(b, STOPPED, WORKING, ended=True),
        forgot(c, WORKING, ended=True),
    ]


def test_a_refusal_counts_a_record_that_changed_as_not_forgotten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = two_worktrees(tmp_path)
    kept_ended(a, STOPPED)
    kept_ended(b, WORKING)
    forget = HookRecordStore.forget_ended

    def raced(store: HookRecordStore, key: str, observed: dict[str, Any]) -> bool:
        if store.directory == session_directory(a):
            rewrite(a, liveSubagents=[STOPPED, "a-third"])
        return forget(store, key, observed)

    monkeypatch.setattr(HookRecordStore, "forget_ended", raced)
    refusing_lock(monkeypatch, b)

    with pytest.raises(IssueWorkError) as refused:
        forget_session_subagents(a, CLAUDE_SESSION)

    message = str(refused.value)
    assert "this command already" not in message
    assert (
        f"it did not forget 1 sub-agent listed as working ({STOPPED}) at {a}, "
        f"1 sub-agent listed as working ({WORKING}) at {b}; " in message
    )


def test_the_command_line_without_a_name_states_a_failed_removal_in_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    a, _b = two_worktrees(tmp_path)
    kept_ended(a, STOPPED)
    monkeypatch.setenv(LEVEL_VARIABLE, "standard")
    monkeypatch.chdir(a)
    refusing_lock(monkeypatch, a)
    events = tmp_path / "events"

    code = cli.main(
        ["work", "forget-subagents", CLAUDE_SESSION],
        event_log=EventLogDestination(events),
    )

    printed = capsys.readouterr()
    assert (code, printed.out) == (2, "")
    assert printed.err == (
        f"dashpot: cannot change hook record {record_path(a)}: [Errno "
        f"{errno.EACCES}] Permission denied; it did not forget 1 sub-agent listed "
        f"as working ({STOPPED}) at {a}; fix the cause, then run this command again\n"
    )
    assert ended_with(events) == [2]
    (recorded,) = written_events(events, "command.outcome")
    assert recorded["dashpot.outcome.result"] == "refused"
    assert "dashpot.sub_agent.ids" not in recorded
    assert stored(a)["liveSubagents"] == [STOPPED]


# --- Records that cannot be read, of no harness in particular ----------------------


@pytest.mark.parametrize("named", [True, False], ids=["with --agent", "without"])
def test_an_unreadable_record_is_counted_once_without_a_harness(
    tmp_path: Path, named: bool
) -> None:
    # A legacy filename is every harness's, and today's is one harness's.
    a, _b = two_worktrees(tmp_path)
    session_directory(a).mkdir(parents=True)
    scoped = session_directory(a) / (
        f"{session_storage_key('codex', CLAUDE_SESSION)}.json"
    )

    def warning() -> str:
        messages = (
            forget_named_subagents(a, CLAUDE_SESSION, [STOPPED])
            if named
            else forget_session_subagents(a, CLAUDE_SESSION)
        )
        return messages[-1]

    record_path(a).write_text("{")
    assert warning() == (
        f"1 hook record(s) named {CLAUDE_SESSION} cannot be read and were left "
        f"as they are"
    )
    scoped.write_text("{")
    assert warning().startswith("2 hook record(s) ")


def test_a_record_under_another_harness_filename_is_not_the_sessions(
    tmp_path: Path,
) -> None:
    a, _b = two_worktrees(tmp_path)
    kept_ended(a, STOPPED)
    misnamed = session_directory(a) / (
        f"{session_storage_key('codex', CLAUDE_SESSION)}.json"
    )
    record_path(a).rename(misnamed)

    assert forget_session_subagents(a, CLAUDE_SESSION) == [
        f"no ended session {CLAUDE_SESSION} lists sub-agents in this Repository"
    ]
    assert misnamed.exists()

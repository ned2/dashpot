"""A refused ``SessionEnd`` changes nothing, and an accepted one goes for every store (#507, #594).

The hook store refuses an end for a record that names another Host Process or
is newer (ADR 0132). The publisher asks it before reconciling anything, and an
accepted end speaks, in the Repository's other stores, for the process its own
store gave it to (ADR 0205). A replaced worker's end that continues its
session's orphaned run is not refused in that sense: ``test_claude_code_runtime``
and ``test_background_session_end`` hold it (ADR 0075).
"""

from __future__ import annotations

import io
import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from dashpot import hook
from dashpot.core.event_log import EventLogDestination
from dashpot.core.harness_names import Harness
from dashpot.event_logs import LEVEL_VARIABLE
from dashpot.repository.cleanup.obstacles import assess_worktree_occupancy
from dashpot.sessions.ended_run_notices import take_ended_run_notice
from dashpot.sessions.hook_publish import HookPublication, publish_hook_event
from dashpot.sessions.hook_records import (
    HookRecord,
    HookRecordStore,
    build_hook_record,
    session_directory,
    state_directory,
)
from dashpot.sessions.processes import ProcessIdentity, ProcessLookup
from dashpot.sessions.work import start_issue_work
from dashpot.sessions.work_store import ActiveWork, WorkStore
from factories import CLAUDE, CODEX, EARLIER, hook_record
from helpers import absent, present, table_lookup, unobservable
from test_background_session_end import RUNNING, WORKER
from test_deferred_session_end import DAEMON, Settlers
from test_work import (
    CLAUDE_ENVIRON,
    CLAUDE_SESSION,
    CODEX_ENVIRON,
    CODEX_SESSION,
    repository,
    two_worktrees,
)

FUTURE = "2099-01-01T00:00:00.000000Z"
OTHER_CLAUDE = ProcessIdentity(8888, 1, "claude", "Tue Aug 25 03:00:00 2026")
OTHER_CODEX = ProcessIdentity(5252, 1, "codex", "Sat Sep 05 05:20:00 2026")
OPENCODE = ProcessIdentity(6100, 1, "opencode", "Sat Sep 05 05:30:00 2026")
PROBE_FAILED = unobservable("ps timed out")
SUB_AGENT = "01a1055e-b174-72d2-af3e-1f0adc120810"
# What ``hook.outcome`` carries beside its envelope for a hook that kept no
# state and changed no run: ADR 0064 publishes these names.
OUTCOME_KEYS = {
    "event.name",
    "dashpot.hook.event",
    "dashpot.outcome.result",
    "dashpot.work_store.change",
}


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


def publish(
    at: Path,
    event: str,
    process: ProcessIdentity | None = CODEX,
    *,
    session: str = CODEX_SESSION,
    harness: Harness = "codex",
    lookup: ProcessLookup | None = None,
    settlers: Settlers | None = None,
    **fields: Any,
) -> HookPublication:
    """Publish one hook event of the session; no ``process`` is a failed ancestry probe."""
    if lookup is None:
        lookup = PROBE_FAILED if process is None else present(process)
    return publish_hook_event(
        {"session_id": session, "cwd": str(at), "hook_event_name": event, **fields},
        process=process,
        harness=harness,
        lookup=lookup,
        settle=Settlers() if settlers is None else settlers,
    )


def stored(
    worktree: Path, session: str = CODEX_SESSION, *, store: Path | None = None
) -> dict[str, Any] | None:
    """The session's stored record in the Worktree's own store, or in ``store``."""
    path = (store or session_directory(worktree)) / f"{session}.json"
    return json.loads(path.read_text()) if path.exists() else None


def bound(root: Path, harness: Harness, process: ProcessIdentity | None) -> ActiveWork:
    """Opt the harness's session into Issue work at ``root``, recording ``process``."""
    claude = harness == "claude-code"
    hook_record(root, CLAUDE_SESSION if claude else CODEX_SESSION, harness, process)
    start_issue_work(
        root,
        "build-observer",
        lookup=PROBE_FAILED if process is None else present(process),
        environ=CLAUDE_ENVIRON if claude else CODEX_ENVIRON,
    )
    (work,) = WorkStore(root).active()[0]
    assert (work.session_process is None) == (process is None)
    return work


@pytest.fixture
def ended_through_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., tuple[HookPublication, dict[str, Any]]]:
    """Run the harness's hook entry for a ``SessionEnd``: its publication and ``hook.outcome``."""
    monkeypatch.setenv(LEVEL_VARIABLE, "standard")

    def run(
        at: Path,
        harness: Harness,
        process: ProcessIdentity,
        lookup: ProcessLookup,
        settlers: Settlers,
    ) -> tuple[HookPublication, dict[str, Any]]:
        published: list[HookPublication] = []

        def pinned(event: dict[str, Any], harness: Harness) -> HookPublication:
            published.append(
                publish_hook_event(
                    event,
                    process=process,
                    harness=harness,
                    lookup=lookup,
                    settle=settlers,
                )
            )
            return published[-1]

        monkeypatch.setattr(hook, "publish_hook_event", pinned)
        claude = harness == "claude-code"
        payload = {
            "session_id": CLAUDE_SESSION if claude else CODEX_SESSION,
            "cwd": str(at),
            "hook_event_name": "SessionEnd",
        }
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        entry = hook.claude_code_main if claude else hook.main
        events = tmp_path / "events"
        assert entry(event_log=EventLogDestination(events)) == 0
        start, outcome, _end = [
            json.loads(line)
            for path in events.glob("*.jsonl")
            for line in path.read_bytes().splitlines()
        ]
        (publication,) = published
        # The envelope is what every event of the process shares.
        body = {
            key: value
            for key, value in outcome.items()
            if key not in start or key == "event.name"
        }
        return publication, body

    return run


def assert_refused(publication: HookPublication, outcome: dict[str, Any]) -> None:
    """The end reports, to its caller and the Event Log, that it changed nothing."""
    assert (publication.state, publication.work) == (None, "unchanged")
    assert publication.issue_id is None
    assert outcome.keys() == OUTCOME_KEYS
    assert outcome["event.name"] == "hook.outcome"
    assert outcome["dashpot.hook.event"] == "SessionEnd"
    assert outcome["dashpot.outcome.result"] == "succeeded"
    assert outcome["dashpot.work_store.change"] == "unchanged"


# --- A refused end changes nothing (#507) -----------------------------------


@pytest.mark.parametrize(
    ("harness", "process", "lookup"),
    [
        pytest.param("codex", CODEX, present(CODEX), id="ends-at-once"),
        pytest.param("codex", DAEMON, present(DAEMON), id="daemon"),
        pytest.param("claude-code", CLAUDE, present(CLAUDE), id="claude-code"),
        pytest.param("claude-code", WORKER, RUNNING, id="background-worker"),
    ],
)
def test_a_stale_end_leaves_its_live_sessions_run(
    tmp_path: Path,
    ended_through_hook: Callable[..., tuple[HookPublication, dict[str, Any]]],
    harness: Harness,
    process: ProcessIdentity,
    lookup: ProcessLookup,
) -> None:
    a, b = two_worktrees(tmp_path)
    session = CODEX_SESSION if harness == "codex" else CLAUDE_SESSION
    work = bound(a, harness, process)
    hook_record(b, session, harness, process)
    # The session went on after this end was sent and before it was stored.
    hook_record(a, session, harness, process, at=FUTURE)
    before = stored(a, session)
    settlers = Settlers()

    publication, outcome = ended_through_hook(a, harness, process, lookup, settlers)

    assert_refused(publication, outcome)
    assert WorkStore(a).active() == ([work], [])
    assert work.issue_id == "I_observer"
    assert settlers.started == []
    assert stored(a, session) == before
    assert stored(b, session) is not None


@pytest.mark.parametrize(
    ("harness", "owner", "other"),
    [
        pytest.param("codex", CODEX, OTHER_CODEX, id="codex"),
        pytest.param("codex", CODEX, DAEMON, id="daemon"),
        pytest.param("claude-code", CLAUDE, OTHER_CLAUDE, id="claude-code"),
    ],
)
def test_another_processs_end_stops_no_run_and_removes_no_record(
    tmp_path: Path,
    ended_through_hook: Callable[..., tuple[HookPublication, dict[str, Any]]],
    harness: Harness,
    owner: ProcessIdentity,
    other: ProcessIdentity,
) -> None:
    a, b = two_worktrees(tmp_path)
    session = CODEX_SESSION if harness == "codex" else CLAUDE_SESSION
    # The run was started where no process could be seen, so it records none.
    work = bound(a, harness, None)
    hook_record(a, session, harness, owner)
    # The ending process's own record elsewhere, and one that names none.
    hook_record(b, session, harness, other)
    hook_record(b, session, harness, None, store=state_directory())
    settlers = Settlers()

    publication, outcome = ended_through_hook(
        a,
        harness,
        other,
        table_lookup({owner.pid: owner, other.pid: other}),
        settlers,
    )

    assert_refused(publication, outcome)
    assert WorkStore(a).active() == ([work], [])
    assert settlers.started == []
    assert stored(a, session) is not None
    assert stored(b, session) is not None
    assert stored(b, session, store=state_directory()) is not None


def test_a_foreign_end_leaves_an_orphaned_run_whose_session_is_live_elsewhere(
    tmp_path: Path,
) -> None:
    # The session resumed in another process while the run's could not be
    # probed, so nothing continued the run. Its old process is gone by the
    # time a third one, as a refused ``claude --resume``, publishes an end.
    root = repository(tmp_path / "repo").resolve()
    work = bound(root, "claude-code", CLAUDE)
    hook_record(root, CLAUDE_SESSION, "claude-code", OTHER_CLAUDE)
    before = stored(root, CLAUDE_SESSION)
    third = ProcessIdentity(9100, 1, "claude", "Tue Aug 25 04:00:00 2026")

    publication = publish(
        root,
        "SessionEnd",
        third,
        session=CLAUDE_SESSION,
        harness="claude-code",
        lookup=table_lookup({OTHER_CLAUDE.pid: OTHER_CLAUDE, third.pid: third}),
    )

    assert (publication.state, publication.work) == (None, "unchanged")
    assert WorkStore(root).active() == ([work], [])
    assert stored(root, CLAUDE_SESSION) == before


def test_a_replaced_workers_end_removes_its_own_record_elsewhere(
    tmp_path: Path,
) -> None:
    # ADR 0075's end: refused for the killed worker's record, it still ends
    # the run it continues, and leaves no record of its own process.
    a, b = two_worktrees(tmp_path)
    bound(b, "claude-code", CLAUDE)
    hook_record(a, CLAUDE_SESSION, "claude-code", OTHER_CLAUDE)

    publication = publish(
        b, "SessionEnd", OTHER_CLAUDE, session=CLAUDE_SESSION, harness="claude-code"
    )

    assert (publication.state, publication.work) == (None, "ended")
    assert WorkStore(b).active() == ([], [])
    assert stored(a, CLAUDE_SESSION) is None


@pytest.mark.parametrize(
    "lookup", [present(OTHER_CLAUDE), absent()], ids=["running", "exited"]
)
def test_a_stale_end_does_not_continue_an_orphaned_run(
    tmp_path: Path, lookup: ProcessLookup
) -> None:
    # The run's process is gone and another now runs the session, whose own
    # stale end must not take the run over only to end it, nor when that
    # process has exited by the time its hook is published.
    root = repository(tmp_path / "repo").resolve()
    work = bound(root, "claude-code", CLAUDE)
    hook_record(root, CLAUDE_SESSION, "claude-code", OTHER_CLAUDE, at=FUTURE)

    publication = publish(
        root,
        "SessionEnd",
        OTHER_CLAUDE,
        session=CLAUDE_SESSION,
        harness="claude-code",
        lookup=lookup,
    )

    assert (publication.state, publication.work) == (None, "unchanged")
    assert WorkStore(root).active() == ([work], [])


def ending(root: Path, process: ProcessIdentity | None) -> HookRecord:
    """The record of a ``SessionEnd`` published now from ``process``."""
    return build_hook_record(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(root),
            "hook_event_name": "SessionEnd",
        },
        process=process,
        harness="codex",
        process_unobservable=None if process else "ps timed out",
    )


@pytest.mark.parametrize(
    ("previous", "at", "process", "refused"),
    [
        pytest.param(CODEX, EARLIER, CODEX, False, id="same-process"),
        pytest.param(None, EARLIER, CODEX, False, id="record-names-none"),
        pytest.param(CODEX, EARLIER, None, False, id="end-names-none"),
        pytest.param(OTHER_CODEX, EARLIER, CODEX, True, id="another"),
        pytest.param(CODEX, FUTURE, CODEX, True, id="newer-record"),
        pytest.param(None, FUTURE, CODEX, True, id="newer-and-names-none"),
    ],
)
def test_the_check_answers_as_the_write_decides(
    tmp_path: Path,
    previous: ProcessIdentity | None,
    at: str,
    process: ProcessIdentity | None,
    refused: bool,
) -> None:
    root = repository(tmp_path / "repo").resolve()
    hook_record(root, CODEX_SESSION, "codex", previous, at=at)
    store = HookRecordStore(session_directory(root))
    end = ending(root, process)

    assert (store.refusing_record(end) is not None) == refused
    assert (store.write(end).state is None) == refused


@pytest.mark.parametrize("stale", [True, False])
def test_the_check_reads_the_record_the_write_would(
    tmp_path: Path, stale: bool
) -> None:
    # Another harness's session holds the plain name, so this one's record is
    # stored under its harness-scoped key.
    root = repository(tmp_path / "repo").resolve()
    hook_record(root, CODEX_SESSION, "claude-code", CLAUDE)
    path = hook_record(
        root, CODEX_SESSION, "codex", CODEX, at=FUTURE if stale else EARLIER
    )
    assert path.stem != CODEX_SESSION
    store = HookRecordStore(session_directory(root))

    assert (store.refusing_record(ending(root, CODEX)) is not None) == stale
    assert (store.write(ending(root, CODEX)).state is None) == stale


def test_a_newer_cut_short_turn_does_not_have_the_check_refuse(tmp_path: Path) -> None:
    # ADR 0192: the hooks of ``/clear`` and of the turn before it run side by
    # side, so that turn's event can be stamped after the end.
    root = repository(tmp_path / "repo").resolve()
    bound(root, "claude-code", CLAUDE)
    for event in ("UserPromptSubmit", "Interrupt"):
        publish(
            root,
            event,
            CLAUDE,
            session=CLAUDE_SESSION,
            harness="claude-code",
            prompt_id="first",
        )
    path = session_directory(root) / f"{CLAUDE_SESSION}.json"
    path.write_text(
        json.dumps({**json.loads(path.read_text()), "lastActivityAt": FUTURE})
    )

    publication = publish(
        root, "SessionEnd", CLAUDE, session=CLAUDE_SESSION, harness="claude-code"
    )

    assert (publication.state, publication.work) == ("ended", "ended")
    assert WorkStore(root).active() == ([], [])


@pytest.mark.parametrize("stale", [True, False])
def test_an_end_written_to_a_named_store_is_checked_there(
    tmp_path: Path, stale: bool
) -> None:
    # An OpenCode root's event can be written to one store by name.
    a, b = two_worktrees(tmp_path)
    at = FUTURE if stale else EARLIER
    hook_record(a, CODEX_SESSION, "opencode", OPENCODE, at=at)
    hook_record(b, CODEX_SESSION, "opencode", None)

    publication = publish_hook_event(
        {"session_id": CODEX_SESSION, "cwd": str(b), "hook_event_name": "SessionEnd"},
        directory=session_directory(a),
        process=OPENCODE,
        harness="opencode",
        lookup=present(OPENCODE),
    )

    assert publication.state == (None if stale else "ended")
    assert (stored(a) is not None) == stale
    assert (stored(b) is not None) == stale


def test_the_check_writes_nothing(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo").resolve()
    store = HookRecordStore(session_directory(root))

    assert store.refusing_record(ending(root, CODEX)) is None

    assert not store.directory.exists()


def test_an_end_whose_record_cannot_be_read_still_ends_its_run(tmp_path: Path) -> None:
    # An unreadable record is no evidence against the end; the write then
    # fails the hook, as it does for any event.
    root = repository(tmp_path / "repo").resolve()
    bound(root, "codex", CODEX)
    session_directory(root).joinpath(f"{CODEX_SESSION}.json").write_text("{")

    with pytest.raises(ValueError):
        publish(root, "SessionEnd")

    assert WorkStore(root).active() == ([], [])


# --- The write decides when an event lands after the check -------------------


@pytest.fixture
def before_the_write(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Have ``act`` run once the check has answered and before the end is written."""

    def arrange(act: Callable[[], object]) -> None:
        write = HookRecordStore.write

        def raced(self: HookRecordStore, record: HookRecord, **kwargs: Any) -> Any:
            monkeypatch.setattr(HookRecordStore, "write", write)
            act()
            return write(self, record, **kwargs)

        monkeypatch.setattr(HookRecordStore, "write", raced)

    return arrange


def test_an_end_overtaken_after_the_check_reports_what_the_write_decided(
    tmp_path: Path, before_the_write: Callable[..., None]
) -> None:
    a, b = two_worktrees(tmp_path)
    work = bound(a, "codex", CODEX)
    hook_record(b, CODEX_SESSION, "codex", CODEX)
    before_the_write(lambda: hook_record(a, CODEX_SESSION, "codex", CODEX, at=FUTURE))

    publication = publish(a, "SessionEnd")

    assert (publication.state, publication.work) == (None, "unchanged")
    assert publication.issue_id is None
    assert stored(a) is not None
    assert stored(b) is not None
    # The one divergence the window allows: the run had already ended. The
    # session, which goes on, is told so.
    assert WorkStore(a).active() == ([], [])
    notice = take_ended_run_notice("codex", CODEX_SESSION, [a, b])
    assert notice is not None
    assert notice.issue_reference == work.issue_reference


def test_a_deferred_end_overtaken_after_the_check_starts_no_settler(
    tmp_path: Path, before_the_write: Callable[..., None]
) -> None:
    root = repository(tmp_path / "repo").resolve()
    work = bound(root, "codex", DAEMON)
    before_the_write(
        lambda: hook_record(root, CODEX_SESSION, "codex", DAEMON, at=FUTURE)
    )
    settlers = Settlers()

    publication = publish(root, "SessionEnd", DAEMON, settlers=settlers)

    assert (publication.state, publication.work) == (None, "unchanged")
    assert settlers.started == []
    assert WorkStore(root).active() == ([work], [])


def test_an_end_the_write_alone_accepts_keeps_the_run(
    tmp_path: Path, before_the_write: Callable[..., None]
) -> None:
    root = repository(tmp_path / "repo").resolve()
    work = bound(root, "codex", CODEX)
    record = hook_record(root, CODEX_SESSION, "codex", CODEX, at=FUTURE)
    before_the_write(record.unlink)

    publication = publish(root, "SessionEnd")

    assert (publication.state, publication.work) == ("ended", "unchanged")
    assert WorkStore(root).active() == ([work], [])


# --- An accepted end speaks for the process its store gave it to (#594) ------


def test_an_end_that_names_no_process_removes_its_sessions_named_record(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", DAEMON)
    publish(b, "UserPromptSubmit", DAEMON)

    publication = publish(b, "SessionEnd", None)

    assert publication.state == "ended"
    # The daemon outlives the thread, so this record would have read live.
    assert stored(a) is None
    assert assess_worktree_occupancy(a, [a, b], present(DAEMON)) == []


@pytest.mark.parametrize("elsewhere", ["worktree", "global"])
def test_a_named_processs_end_removes_its_sessions_unnamed_record(
    tmp_path: Path, elsewhere: str
) -> None:
    a, b = two_worktrees(tmp_path)
    store = state_directory() if elsewhere == "global" else None
    hook_record(a, CODEX_SESSION, "codex", None, store=store)
    publish(b, "UserPromptSubmit", DAEMON)

    publish(b, "SessionEnd", DAEMON)

    # It would have read unknown, and nothing would ever have pruned it.
    assert stored(a, store=store) is None
    assert assess_worktree_occupancy(a, [a, b], present(DAEMON)) == []


def test_two_that_name_no_process_match(tmp_path: Path) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", None)
    publish(b, "UserPromptSubmit", None)

    publish(b, "SessionEnd", None)

    assert stored(a) is None


@pytest.mark.parametrize("process", [DAEMON, None], ids=["named", "names-none"])
def test_an_accepted_end_keeps_another_named_processs_record(
    tmp_path: Path, process: ProcessIdentity | None
) -> None:
    a, b = two_worktrees(tmp_path)
    hook_record(a, CODEX_SESSION, "codex", OTHER_CODEX)
    publish(b, "UserPromptSubmit", DAEMON)

    assert publish(b, "SessionEnd", process).state == "ended"

    assert stored(a) is not None


def test_an_accepted_end_keeps_a_newer_record_that_names_no_process(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    publish(b, "UserPromptSubmit", DAEMON)
    hook_record(a, CODEX_SESSION, "codex", None, at=FUTURE)

    publish(b, "SessionEnd", DAEMON)

    assert stored(a) is not None


# --- No sub-agent is forgotten with the record that listed it ----------------


def dispatched_then_unnamed(a: Path) -> None:
    """A lead dispatches a sub-agent at ``a``, then stops with its probe failed."""
    publish(a, "UserPromptSubmit", DAEMON)
    publish(a, "SubagentStart", DAEMON, agent_id=SUB_AGENT)
    publish(a, "Stop", None)
    record = stored(a)
    assert record is not None
    assert (record["sessionProcess"], record["liveSubagents"]) == (None, [SUB_AGENT])


def blockers(a: Path, b: Path) -> set[str]:
    """The kinds of session blocker a Cleanup of ``a`` meets while the daemon runs."""
    return {
        blocker.kind
        for blocker in assess_worktree_occupancy(a, [a, b], present(DAEMON))
    }


def test_an_end_keeps_the_working_sub_agents_of_the_unnamed_record_it_removes(
    tmp_path: Path,
) -> None:
    a, b = two_worktrees(tmp_path)
    dispatched_then_unnamed(a)
    publish(b, "UserPromptSubmit", DAEMON)

    publish(b, "SessionEnd", DAEMON)

    assert stored(a) is None
    kept = stored(b)
    assert kept is not None
    assert (kept["state"], kept["liveSubagents"]) == ("ended", [SUB_AGENT])
    assert blockers(a, b) == {"sub-agent"}
    publish(b, "SubagentStop", DAEMON, agent_id=SUB_AGENT)
    assert stored(b) is None
    assert blockers(a, b) == set()


@pytest.mark.parametrize("process", [DAEMON, None], ids=["named", "names-none"])
def test_an_end_keeps_the_sub_agents_of_every_record_it_removes(
    tmp_path: Path, process: ProcessIdentity | None
) -> None:
    # A probe that failed in between had neither later record take the
    # sub-agent over, so only the first Worktree's, not the freshest, lists it.
    a, b = two_worktrees(tmp_path)
    c = (tmp_path / "repo-third").resolve()
    subprocess.run(
        ["git", "worktree", "add", "-q", "-b", "third", str(c)], cwd=a, check=True
    )
    publish(a, "UserPromptSubmit", DAEMON)
    publish(a, "SubagentStart", DAEMON, agent_id=SUB_AGENT)
    publish(c, "PostToolUse", None)
    publish(b, "UserPromptSubmit", DAEMON)

    publish(b, "SessionEnd", process)

    assert (stored(a), stored(c)) == (None, None)
    kept = stored(b)
    assert kept is not None
    assert (kept["state"], kept["liveSubagents"]) == ("ended", [SUB_AGENT])
    assert {
        blocker.kind
        for blocker in assess_worktree_occupancy(a, [a, b, c], present(DAEMON))
    } == {"sub-agent"}


def test_an_end_does_not_list_another_processs_sub_agents(tmp_path: Path) -> None:
    # Their own record stays where it is and goes on listing them.
    a, b = two_worktrees(tmp_path)
    publish(a, "UserPromptSubmit", OTHER_CODEX)
    publish(a, "SubagentStart", OTHER_CODEX, agent_id=SUB_AGENT)
    left = stored(a)
    hook_record(b, CODEX_SESSION, "codex", CODEX)
    lookup = table_lookup({CODEX.pid: CODEX, OTHER_CODEX.pid: OTHER_CODEX})

    publish(b, "SessionEnd", CODEX, lookup=lookup)

    assert stored(a) == left
    assert stored(b) is None


def test_a_kept_sub_agents_prompts_are_kept_with_it(tmp_path: Path) -> None:
    # They tell the late end of an earlier start from a current one (ADR 0192).
    a, b = two_worktrees(tmp_path)

    def claude(
        at: Path, event: str, process: ProcessIdentity | None, **fields: Any
    ) -> None:
        publish(
            at,
            event,
            process,
            session=CLAUDE_SESSION,
            harness="claude-code",
            **fields,
        )

    claude(a, "UserPromptSubmit", CLAUDE, prompt_id="first")
    claude(a, "SubagentStart", CLAUDE, prompt_id="first", agent_id=SUB_AGENT)
    claude(a, "Stop", None, prompt_id="first")
    claude(b, "UserPromptSubmit", CLAUDE, prompt_id="second")

    claude(b, "SessionEnd", CLAUDE)

    kept = stored(b, CLAUDE_SESSION)
    assert kept is not None
    assert kept["subagentPrompts"] == {SUB_AGENT: ["first"]}


def test_an_end_given_to_no_process_keeps_an_unnamed_record_that_lists_sub_agents(
    tmp_path: Path,
) -> None:
    # Such an end keeps no sub-agents itself, so the listing stays where it is.
    a, b = two_worktrees(tmp_path)
    dispatched_then_unnamed(a)
    publish(b, "UserPromptSubmit", None)

    publish(b, "SessionEnd", None)

    assert stored(b) is None
    record = stored(a)
    assert record is not None
    assert record["liveSubagents"] == [SUB_AGENT]
    # The record names no process, so the session itself still blocks there.
    assert blockers(a, b) == {"agent-session"}

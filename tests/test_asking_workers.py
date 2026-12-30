"""A Worker that waits on a permission ask reads asking, where its harness names it (#926).

OpenCode's plugin names the session that asks, so the Lead's hook record says
which Worker waits on a person, and that Worker's Issue shows it. Dashpot is
told no asker for Claude Code or Codex, so their Workers read running throughout
(ADR 0249).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dashpot.core.assigned_worker import AssignedWorker
from dashpot.core.model import AgentRun
from dashpot.core.timestamps import observed_instant
from dashpot.sessions.hook_records import HookRecordError, session_directory
from dashpot.sessions.processes import ProcessLookup
from dashpot.sessions.work import show_issue_work, start_issue_work
from dashpot.sessions.worker_assignments import assign_worker
from factories import CLAUDE
from helpers import present, table_lookup
from test_claude_code_permission_asks import publish as publish_claude
from test_deferred_session_end import DAEMON
from test_opencode import CHILD, ROOT, SERVER, Server, below, record, server
from test_retained_subagents import WORKER as CODEX_WORKER
from test_retained_subagents import publish as publish_codex
from test_work import CLAUDE_ENVIRON, CLAUDE_SESSION
from test_worker_assignments import (
    activity,
    arc,
    assign,
    issue_rows,
    lead_run,
    leading,
)

# The fixtures this module shares with ``test_opencode``.
__all__ = ["below", "server"]

SECOND = "ses_f05e56ef6ffevvmI30laCCAother"
NESTED = "ses_f05e56ef6ffevvmI30laCCnested"
CLAUDE_WORKER = "ab266d8dd4d57a42f"
CLAUDE_REVIEWER = "a514b3840d0c0ccfa"


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


@pytest.fixture
def main(tmp_path: Path, server: Server) -> Path:
    """An OpenCode Lead bound to the Arc, with a Worker on each of two Issues."""
    main, first, second = arc(tmp_path)
    server.turn(main)
    start_issue_work(main, "arc", lookup=server.lookup, environ=server.claim())
    for reference, worker, worktree in (
        ("first", CHILD, first),
        ("second", SECOND, second),
    ):
        server.turn(main, worker, root=ROOT)
        assign_opencode(server, main, reference, worker, worktree)
    return main


def assign_opencode(
    server: Server, main: Path, reference: str, worker: str, worktree: Path
) -> list[str]:
    """Assign ``worker`` from the OpenCode Lead's own shell."""
    return assign_worker(
        main,
        reference,
        worker,
        worktree,
        lookup=server.lookup,
        environ=server.claim(),
    )


def workers(run: AgentRun) -> dict[str, AssignedWorker]:
    """Each assigned Worker as published, whose ask's age goes with its state."""
    for worker in run.workers:
        assert (worker.asked_at is not None) == (worker.state == "asking")
    return {worker.worker_id: worker for worker in run.workers}


def states(run: AgentRun) -> list[str | None]:
    """The state of each assigned Worker, in the order they were assigned."""
    return [worker.state for worker in workers(run).values()]


def asked_at(main: Path, ask: str) -> str:
    """When the Lead's hook record says ``ask`` was opened."""
    kept = record(main)
    assert kept is not None
    return str(kept["permissionAsks"][ask]["askedAt"])


def shown(main: Path, lookup: ProcessLookup, worker: str) -> str:
    """What ``work show`` says of ``worker`` after where it was sent."""
    (line,) = [
        line
        for line in show_issue_work(main, lookup=lookup)
        if line.startswith(f"  assigned Worker {worker} ")
    ]
    return line.partition("; ")[2]


def rewrite(main: Path, **fields: Any) -> None:
    """Set ``fields`` of the Lead's hook record, as a publisher would have left them."""
    path = session_directory(main) / f"{ROOT}.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | fields))


# --- OpenCode names who asks --------------------------------------------------


def test_only_the_worker_that_asks_reads_asking_until_it_is_answered(
    main: Path, server: Server
) -> None:
    assert states(lead_run(server.lookup, main)) == ["running", "running"]

    server.asked(main, "per_child", CHILD, root=ROOT)

    run = lead_run(server.lookup, main)
    opened = asked_at(main, "per_child")
    assert states(run) == ["asking", "running"]
    assert workers(run)[CHILD].asked_at == opened
    assert (run.state, run.asked_at) == ("asking", opened)
    assert activity(run) == {
        "I_arc": ("asking",),
        "I_first": ("asking",),
        "I_second": ("running",),
    }
    published = run.model_dump(mode="json", by_alias=True)["workers"]
    assert [(item["state"], item["askedAt"]) for item in published] == [
        ("asking", opened),
        ("running", None),
    ]
    assert shown(main, server.lookup, CHILD) == (
        f"listed as working; asking a person for permission since {opened}"
    )
    assert shown(main, server.lookup, SECOND) == "listed as working"

    server.replied(main, "per_child", CHILD, root=ROOT)

    run = lead_run(server.lookup, main)
    assert states(run) == ["running", "running"]
    assert activity(run)["I_first"] == ("running",)
    assert shown(main, server.lookup, CHILD) == "listed as working"


def test_a_worker_has_been_asking_since_its_own_oldest_open_ask(
    main: Path, server: Server
) -> None:
    server.asked(main, "per_root")
    server.asked(main, "per_early", CHILD, root=ROOT)
    server.asked(main, "per_late", CHILD, root=ROOT)
    kept = record(main)
    assert kept is not None
    asks = kept["permissionAsks"]
    # The store keeps asks in no promised order, and a clock can repeat.
    asks["per_root"]["askedAt"] = "2026-12-30T09:00:00+00:00"
    asks["per_early"]["askedAt"] = "2026-12-30T09:01:00+00:00"
    asks["per_late"]["askedAt"] = "2026-12-30T09:02:00+00:00"
    rewrite(main, permissionAsks=dict(reversed(asks.items())))

    run = lead_run(server.lookup, main)

    assert run.asked_at == "2026-12-30T09:00:00+00:00"
    assert workers(run)[CHILD].asked_at == "2026-12-30T09:01:00+00:00"

    server.replied(main, "per_early", CHILD, root=ROOT)

    run = lead_run(server.lookup, main)
    assert workers(run)[CHILD].asked_at == "2026-12-30T09:02:00+00:00"


def test_the_leads_own_ask_and_an_unassigned_sub_agents_make_no_worker_asking(
    main: Path, server: Server
) -> None:
    # A reviewer the Worker started: OpenCode's plugin does not say by whom.
    server.turn(main, NESTED, root=ROOT)
    server.asked(main, "per_nested", NESTED, root=ROOT)
    server.asked(main, "per_root")

    for ask, asker in (("per_root", ROOT), ("per_nested", NESTED)):
        run = lead_run(server.lookup, main)
        assert run.state == "asking"
        assert states(run) == ["running", "running"]
        assert activity(run)["I_first"] == ("running",)
        assert "asking" not in shown(main, server.lookup, CHILD)
        server.replied(main, ask, asker, root=ROOT)
    assert lead_run(server.lookup, main).state == "running"


def test_an_ask_of_a_known_descendant_holds_its_worker_asking(
    main: Path, server: Server
) -> None:
    # Dashpot takes both who asks and what started a sub-agent from no harness
    # yet, so the parent is written into the record by hand.
    server.turn(main, NESTED, root=ROOT)
    server.asked(main, "per_nested", NESTED, root=ROOT)
    server.asked(main, "per_child", CHILD, root=ROOT)
    parents = {NESTED: {"parentAgentId": CHILD, "spawnDepth": 2}}
    rewrite(main, subagentParents=parents)
    opened = asked_at(main, "per_nested")
    assert observed_instant(opened) <= observed_instant(asked_at(main, "per_child"))

    run = lead_run(server.lookup, main)

    assert states(run) == ["asking", "running"]
    assert workers(run)[CHILD].asked_at == opened

    # The Worker's own turn ends, and its sub-agent still asks.
    server.finish(main, CHILD, root=ROOT)

    run = lead_run(server.lookup, main)
    worker = workers(run)[CHILD]
    assert (worker.state, worker.listed, worker.descendants) == ("asking", False, 1)
    assert worker.asked_at == opened
    assert shown(main, server.lookup, CHILD) == (
        "not itself listed as working, but 1 of its sub-agents is; "
        f"asking a person for permission since {opened}"
    )


def test_an_asking_worker_that_ends_shows_nothing(main: Path, server: Server) -> None:
    server.asked(main, "per_child", CHILD, root=ROOT)

    # An interruption publishes no answer to the ask it cancels.
    server.event("execution.interrupted", main, CHILD, root=ROOT)

    run = lead_run(server.lookup, main)
    assert states(run) == [None, "running"]
    assert activity(run)["I_first"] == ()


def test_an_asking_worker_whose_session_nothing_observes_is_unknown(
    main: Path, server: Server
) -> None:
    server.asked(main, "per_child", CHILD, root=ROOT)
    server.unobserved(main)

    run = lead_run(server.lookup, main)

    assert run.state == "unknown"
    assert states(run) == ["unknown", "unknown"]
    assert shown(main, server.lookup, CHILD) == (
        "listed as working, but its session's liveness is unknown"
    )


def test_an_asking_worker_of_a_gone_server_shows_nothing(
    main: Path, server: Server
) -> None:
    server.asked(main, "per_child", CHILD, root=ROOT)

    run = lead_run(table_lookup({}), main)

    assert run.orphaned
    assert states(run) == [None, None]


def test_an_ask_goes_with_the_server_that_ran_the_worker(
    main: Path, server: Server, below: Callable[..., ProcessLookup]
) -> None:
    # Another server resumed the Lead while the first still runs its Worker
    # (ADR 0107), so the ask is open for as long as the first one lives.
    server.asked(main, "per_child", CHILD, root=ROOT)
    kept = record(main)
    assert kept is not None
    first = replace(SERVER, pid=4999)
    other = kept["sessionProcess"] | {"pid": first.pid}
    rewrite(main, subagentProcesses={CHILD: other})

    run = lead_run(below(SERVER, first), main)

    assert run.state == "asking"
    assert states(run) == ["asking", "running"]

    # Once the first server is gone, the Lead still runs and this Worker does not.
    run = lead_run(server.lookup, main)

    assert run.state == "running"
    assert states(run) == [None, "running"]


def test_a_lead_assigns_a_worker_that_already_asks(
    tmp_path: Path, main: Path, server: Server
) -> None:
    server.turn(main, NESTED, root=ROOT)
    server.asked(main, "per_nested", NESTED, root=ROOT)

    (message,) = assign_opencode(
        server, main, "second", NESTED, tmp_path / "repo-second"
    )

    assert message.startswith(f"assigned Worker {NESTED} to second")
    run = lead_run(server.lookup, main)
    assert states(run) == ["running", "running", "asking"]
    # Another Worker on the Issue leaves the one that needs a person in view.
    assert issue_rows(run)["I_second"].session_states == ("running", "asking")


# --- Claude Code and Codex do not ---------------------------------------------


def test_a_claude_code_prompt_leaves_every_worker_running(tmp_path: Path) -> None:
    main, first, second = arc(tmp_path)
    publish_claude(main, "UserPromptSubmit")
    start_issue_work(main, "arc", lookup=present(CLAUDE), environ=CLAUDE_ENVIRON)
    for reference, worker, worktree in (
        ("first", CLAUDE_WORKER, first),
        ("second", CLAUDE_REVIEWER, second),
    ):
        publish_claude(main, "SubagentStart", worker)
        assign_worker(
            main,
            reference,
            worker,
            worktree,
            lookup=present(CLAUDE),
            environ=CLAUDE_ENVIRON,
        )
    before = workers(lead_run(present(CLAUDE), main))

    publish_claude(main, "PermissionAsked")

    # The Lead's own turn may be over: the prompt is then a sub-agent's, and
    # still nothing says whose.
    for event in ("Stop", None):
        run = lead_run(present(CLAUDE), main)
        assert (run.session_id, run.state) == (CLAUDE_SESSION, "asking")
        assert workers(run) == before
        assert states(run) == ["running", "running"]
        assert shown(main, present(CLAUDE), CLAUDE_WORKER) == "listed as working"
        if event is not None:
            publish_claude(main, event)


def test_a_codex_approval_prompt_leaves_its_worker_running(tmp_path: Path) -> None:
    main, first, _second = arc(tmp_path)
    leading(main, CODEX_WORKER)
    assign(main, "first", CODEX_WORKER, first)

    # Codex's hook for a prompt is not one Dashpot takes.
    with pytest.raises(HookRecordError, match="unsupported hook event"):
        publish_codex(main, "PermissionRequest", CODEX_WORKER)

    run = lead_run(present(DAEMON), main)
    assert states(run) == ["running"]
    assert shown(main, present(DAEMON), CODEX_WORKER) == "listed as working"

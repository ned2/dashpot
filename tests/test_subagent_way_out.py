"""Each listed Sub-agent's way out is said by the Host Process that runs it (#829).

Ending a session clears only what the session's own process runs. A Codex
thread the managed daemon unloaded and a client then resumed still lists the
Sub-agent the daemon runs, a second Host Process may run another, and one
recorded unreadably is cleared by no exit (ADR 0107, ADR 0225, ADR 0229). While
one client of the session still runs, the text speaks for that one, however
fresh the record of one that has gone or ended (#876, #894). An ended record
alone calls the session ended only where no other process it names may still run
it (#894). Each test builds such a listing
through the hook publisher, reads what the ``sub-agent`` blocker, the Cleanup
dialog and ``dashpot work show`` say of it, and takes the steps they name.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest

from dashpot.core.harness_names import Harness
from dashpot.repository.cleanup.obstacles import assess_worktree_occupancy
from dashpot.repository.cleanup.sub_agents import OVERRIDE_POINTER, explain_sub_agents
from dashpot.repository.cleanup.targets import CleanupBlocker
from dashpot.sessions.hook_publish import publish_hook_event
from dashpot.sessions.hook_records import session_directory
from dashpot.sessions.processes import (
    ProcessIdentity,
    ProcessLookup,
    ProcessObservation,
    ProcessUnobservable,
)
from dashpot.sessions.work import (
    forget_named_subagents,
    forget_session_subagents,
    show_issue_work,
    start_issue_work,
)
from helpers import table_lookup, unobservable
from test_deferred_session_end import CLIENT, DAEMON, Settlers, settle
from test_opencode import CHILD, ROOT
from test_second_host_process_subagents import (
    CLIENT as OPENCODE_CLIENT,
)
from test_second_host_process_subagents import (
    SERVICE,
    resumed_by_a_standalone_client,
    shell,
)
from test_work import CODEX_SESSION, two_worktrees

__all__ = ["shell"]

DAEMON_CHILD = "01a1055e-b174-72d2-af3e-1f0adc120810"
CLIENT_CHILD = "01a1055e-b174-72d2-af3e-1f0adc120811"
# Another client of the same thread, in a terminal of its own.
SECOND_CLIENT = ProcessIdentity(
    7575, 1, "codex", "Thu Oct 01 09:20:00 2026", arguments="codex resume --profile x"
)
FORGET = f"dashpot work forget-subagents {CODEX_SESSION} --harness codex"
MAY_NEVER = (
    "Dashpot lists a sub-agent until Codex reports that it stopped, which one that "
    "was stopped, was interrupted or failed may never do"
)
DAEMON_RUNS_ONE = (
    "Codex's managed daemon, which runs a sub-agent that session lists, goes on running"
)
UNREADABLE = (
    "Dashpot cannot read which process runs a sub-agent that session lists, so no "
    "process's exit clears that one"
)
RUN_IT = (
    "Wait for it to finish, or run the command under Details once none is still "
    "working."
)
MAY_STILL_RUN = (
    "One process ended that session, and Dashpot cannot tell whether another still "
    "runs it. Dashpot lists a sub-agent until Codex reports that it stopped"
)
END_THEN_RUN = (
    "A person who has checked that none is still working can end that session's "
    "client and, once the session has ended, run"
)


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


def running(*processes: ProcessIdentity) -> ProcessLookup:
    """A process table of only ``processes``; every other PID is gone."""
    return table_lookup({one.pid: one for one in processes})


EVERY = running(DAEMON, CLIENT, SECOND_CLIENT)


def publish(
    at: Path,
    event: str,
    agent: str | None = None,
    *,
    host: ProcessIdentity,
    lookup: ProcessLookup = EVERY,
    settlers: Settlers | None = None,
) -> None:
    """Publish one hook event of the lead from ``host``, its child's when ``agent`` is given."""
    publish_hook_event(
        {
            "session_id": CODEX_SESSION,
            "cwd": str(at),
            "hook_event_name": event,
            **({} if agent is None else {"agent_id": agent}),
        },
        process=host,
        harness="codex",
        lookup=lookup,
        settle=settlers or Settlers(),
    )


def bound(at: Path, host: ProcessIdentity) -> None:
    """Begin the lead's session at ``at`` in ``host``, and bind it to an Issue."""
    publish(at, "SessionStart", host=host)
    start_issue_work(
        at,
        "build-observer",
        lookup=running(host),
        environ={"CODEX_THREAD_ID": CODEX_SESSION},
    )


def resumed_after_the_daemon_unloaded_it(a: Path, resumed_at: Path) -> None:
    """Interrupt the daemon's child of a lead at ``a``, then resume the lead in a client.

    An interrupted child publishes nothing (#399), and a resume with launch
    options runs in a client process of its own.
    """
    bound(a, DAEMON)
    publish(a, "SubagentStart", DAEMON_CHILD, host=DAEMON)
    publish(a, "Stop", host=DAEMON)
    settlers = Settlers()
    publish(a, "SessionEnd", host=DAEMON, settlers=settlers)
    (deferred,) = settlers.started
    settle(deferred, EVERY)
    bound(resumed_at, CLIENT)


def damage(at: Path, agent: str) -> None:
    """Record the Host Process of ``agent`` unreadably in ``at``'s store."""
    path = session_directory(at) / f"{CODEX_SESSION}.json"
    stored = json.loads(path.read_text())
    hosts = {**stored.get("subagentProcesses", {}), agent: {"pid": 0}}
    path.write_text(json.dumps({**stored, "subagentProcesses": hosts}))


def blocker_at(
    path: Path, worktrees: tuple[Path, Path], lookup: ProcessLookup
) -> CleanupBlocker:
    """The ``sub-agent`` blocker that holds ``path``."""
    (blocker,) = [
        one
        for one in assess_worktree_occupancy(path, list(worktrees), lookup)
        if one.kind == "sub-agent"
    ]
    return blocker


def blocked(path: Path, worktrees: tuple[Path, Path], lookup: ProcessLookup) -> bool:
    """Whether a listed Sub-agent holds ``path``."""
    return any(
        one.kind == "sub-agent"
        for one in assess_worktree_occupancy(path, list(worktrees), lookup)
    )


def way_out(blocker: CleanupBlocker) -> str:
    """What the blocker says after its caveat, before the pointer to the override."""
    return blocker.detail.partition("to finish. ")[2].removesuffix(
        f". {OVERRIDE_POINTER}"
    )


def brief(blocker: CleanupBlocker, path: Path) -> str:
    """The way out the Cleanup dialog gives."""
    explanation = explain_sub_agents(blocker, path, brief=True)
    assert explanation is not None
    return explanation.way_out


def shown(at: Path, lookup: ProcessLookup) -> str:
    """What ``dashpot work show`` at ``at`` says of the listed Sub-agents."""
    (_run, line) = show_issue_work(at, lookup=lookup)
    return line.partition("). ")[2]


def run_named_command(
    at: Path, text: str, session: str = CODEX_SESSION, harness: Harness = "codex"
) -> None:
    """Run at ``at`` the ``forget-subagents`` command that ``text`` ends with."""
    words = shlex.split(text[text.index("dashpot work forget-subagents") :])
    assert words[3:6] == [session, "--harness", harness]
    agents = words[7::2]
    if agents:
        assert set(words[6::2]) == {"--agent"}
        forget_named_subagents(at, session, agents, harness=harness)
    else:
        forget_session_subagents(at, session, harness=harness)


# --- A child the managed daemon runs, of a lead in its own client ----------------


@pytest.mark.parametrize("elsewhere", [False, True], ids=["same", "another"])
def test_a_resumed_leads_daemon_child_takes_the_two_steps_every_surface_names(
    tmp_path: Path, elsewhere: bool
) -> None:
    worktrees = a, b = two_worktrees(tmp_path)
    resumed_at, asked = (b, a) if elsewhere else (a, b)
    resumed_after_the_daemon_unloaded_it(a, resumed_at)

    blocker = blocker_at(asked, worktrees, EVERY)

    said = (
        f"{MAY_NEVER}. Ending that session does not clear the listing by itself, "
        f"because {DAEMON_RUNS_ONE}. {END_THEN_RUN} {FORGET}"
    )
    assert way_out(blocker) == said
    assert shown(resumed_at, EVERY) == said
    assert brief(blocker, asked) == (
        "Wait for it to finish, or once none is still working, end that session, "
        "then run the command under Details."
    )
    # The command does nothing until the session has ended, so none is offered yet.
    assert blocker.command is None
    assert blocker.listing is not None
    assert blocker.listing.managed_daemon is False
    assert blocker.listing.hosts == ("managed-daemon",)

    # First step: the client ends, and the daemon runs on.
    publish(resumed_at, "SessionEnd", host=CLIENT)
    after = running(DAEMON)
    assert blocker_at(asked, worktrees, after).command == f"cd {asked} && {FORGET}"

    # Second step: the command already named.
    run_named_command(asked, said)
    assert not blocked(asked, worktrees, after)


def test_a_client_that_lists_its_own_child_too_is_given_the_two_steps(
    tmp_path: Path,
) -> None:
    worktrees = a, b = two_worktrees(tmp_path)
    resumed_after_the_daemon_unloaded_it(a, a)
    publish(a, "SubagentStart", CLIENT_CHILD, host=CLIENT)

    blocker = blocker_at(b, worktrees, EVERY)

    assert blocker.listing is not None
    assert blocker.listing.hosts == ("session", "managed-daemon")
    assert f"because {DAEMON_RUNS_ONE}. {END_THEN_RUN} {FORGET}" in way_out(blocker)

    # Once only its own child is left, its client's exit is the whole way out.
    publish(a, "SubagentStop", DAEMON_CHILD, host=DAEMON)
    left = blocker_at(b, worktrees, EVERY)
    assert left.listing is not None
    assert left.listing.hosts == ("session",)
    assert way_out(left) == shown(a, EVERY)
    assert way_out(left) == (
        f"{MAY_NEVER}, so if none is still working, end that session's client (a "
        "daemon-hosted thread ends about 60 s after its last client leaves)"
    )
    assert not blocked(b, worktrees, running(DAEMON))


def test_a_lead_whose_client_is_gone_is_given_a_command_that_reaches_its_record(
    tmp_path: Path,
) -> None:
    # Killed, the client publishes no SessionEnd, so its record never is an
    # ended one and only the named form of the command reads it (ADR 0207).
    worktrees = a, b = two_worktrees(tmp_path)
    resumed_after_the_daemon_unloaded_it(a, a)
    after = running(DAEMON)

    blocker = blocker_at(b, worktrees, after)

    said = way_out(blocker)
    assert said == (
        "The session's own process is gone, but another process may still run what "
        "it lists: Dashpot lists a sub-agent there until Codex reports that it "
        "stopped, which one that was stopped, was interrupted or failed may never do, "
        f"or until that process exits. {DAEMON_RUNS_ONE}. A person who has checked "
        f"that none is still working can run {FORGET} --agent {DAEMON_CHILD}"
    )
    assert shown(a, after) == said
    assert blocker.command == f"cd {b} && {FORGET} --agent {DAEMON_CHILD}"
    assert brief(blocker, b) == RUN_IT
    run_named_command(b, said)
    assert not blocked(b, worktrees, after)


def test_a_gone_record_left_behind_is_reached_after_the_session_ends(
    tmp_path: Path,
) -> None:
    # The client at A was killed, and the lead resumed in another one at B:
    # the record at A stays gone whatever the session at B publishes.
    worktrees = a, b = two_worktrees(tmp_path)
    resumed_after_the_daemon_unloaded_it(a, a)
    publish(b, "SessionStart", host=SECOND_CLIENT, lookup=running(DAEMON))
    live = running(DAEMON, SECOND_CLIENT)

    said = way_out(blocker_at(a, worktrees, live))

    assert said.endswith(f"{END_THEN_RUN} {FORGET} --agent {DAEMON_CHILD}")
    publish(b, "SessionEnd", host=SECOND_CLIENT, lookup=live)
    after = running(DAEMON)
    assert blocked(a, worktrees, after)
    run_named_command(a, said)
    assert not blocked(a, worktrees, after)


@pytest.mark.parametrize("named", [True, False], ids=["another-client", "no-process"])
def test_a_live_record_another_process_holds_is_reached_after_the_session_ends(
    tmp_path: Path, named: bool
) -> None:
    # The daemon still holds the lead at A when it starts at B, whose end is
    # not the daemon's word: A's record stays live and keeps its child.
    worktrees = a, b = two_worktrees(tmp_path)
    bound(a, DAEMON)
    publish(a, "SubagentStart", DAEMON_CHILD, host=DAEMON)

    def at_b(event: str) -> None:
        publish_hook_event(
            {"session_id": CODEX_SESSION, "cwd": str(b), "hook_event_name": event},
            process=CLIENT if named else None,
            harness="codex",
            lookup=EVERY if named else unobservable("isolated-namespace"),
            settle=Settlers(),
        )

    at_b("SessionStart")
    (blocker,) = [
        one
        for one in assess_worktree_occupancy(tmp_path / "other", [a, b], EVERY)
        if one.kind == "sub-agent"
    ]
    said = way_out(blocker)
    assert blocker.listing is not None
    assert blocker.listing.forget_by_name is True
    assert said.endswith(f"{FORGET} --agent {DAEMON_CHILD}")

    at_b("SessionEnd")
    assert blocked(b, worktrees, EVERY)
    run_named_command(b, said)
    assert not blocked(b, worktrees, EVERY)


# --- A child another live process runs ---------------------------------------------


def second_client_took_over(a: Path) -> None:
    """A lead's client runs a child at ``a``, and a second client takes the lead on."""
    bound(a, CLIENT)
    publish(a, "SubagentStart", CLIENT_CHILD, host=CLIENT)
    publish(a, "SessionStart", host=SECOND_CLIENT)


def test_a_child_of_another_live_process_outlasts_the_session(tmp_path: Path) -> None:
    worktrees = a, b = two_worktrees(tmp_path)
    second_client_took_over(a)

    blocker = blocker_at(b, worktrees, EVERY)

    said = way_out(blocker)
    assert said == shown(a, EVERY)
    assert said == (
        f"{MAY_NEVER}. Ending that session does not clear the listing by itself, "
        "because another process, which may outlive it, may still run a sub-agent "
        f"that session lists. {END_THEN_RUN} {FORGET}"
    )
    publish(a, "SessionEnd", host=SECOND_CLIENT)
    left = running(CLIENT)
    ended = blocker_at(b, worktrees, left)
    # The first client never ended the session, and the record says only that
    # it runs the child, so nothing calls the session ended (#894).
    may_still_run = (
        f"{MAY_STILL_RUN} or the process that runs it exits, which one that was "
        "stopped, was interrupted, failed or ended with its session may never do, so "
        f"if none is still working, run {FORGET}"
    )
    assert way_out(ended) == shown(a, left) == may_still_run
    assert ended.detail.startswith(
        f"Codex session {CODEX_SESSION} at {a} (ended by one process, unknown "
        "whether another still runs it, bound to "
    )
    (_run, line) = show_issue_work(a, lookup=left)
    assert " has 1 sub-agent listed as working" in line
    assert ended.listing is not None
    assert (ended.listing.liveness, ended.listing.may_run_elsewhere) == ("ended", True)
    dialog = explain_sub_agents(ended, b, brief=True)
    assert dialog is not None
    assert "unknown whether another still runs it" in dialog.opening
    assert dialog.way_out == RUN_IT
    # A process whose liveness cannot be observed may still run it too.
    unseen = blocker_at(b, worktrees, unobservable("ps-timeout"))
    assert way_out(unseen) == may_still_run
    assert ended.command == f"cd {b} && {FORGET}"
    assert not blocked(b, worktrees, running())
    run_named_command(b, said)
    assert not blocked(b, worktrees, running(CLIENT))


def test_a_gone_session_is_given_one_way_out_by_the_blocker_and_work_show(
    tmp_path: Path,
) -> None:
    worktrees = a, b = two_worktrees(tmp_path)
    second_client_took_over(a)
    first_left = running(CLIENT)

    blocker = blocker_at(b, worktrees, first_left)

    assert way_out(blocker) == shown(a, first_left)
    assert way_out(blocker) == (
        "The session's own process is gone, but another process may still run what "
        "it lists: Dashpot lists a sub-agent there until Codex reports that it "
        "stopped, which one that was stopped, was interrupted or failed may never do, "
        "or until that process exits"
    )
    assert blocker.command is None
    assert brief(blocker, b) == (
        "Wait for it to finish, or for the other process that may run it to exit."
    )
    assert not blocked(b, worktrees, running())


def test_an_opencode_session_is_given_a_command_that_needs_no_end(
    tmp_path: Path, shell: None
) -> None:
    # Neither a stopped server nor a deletion the service publishes leaves an
    # ended record of a session a standalone client's server runs.
    worktrees = a, b = two_worktrees(tmp_path)
    resumed_by_a_standalone_client(a)

    both = running(SERVICE, OPENCODE_CLIENT)
    blocker = blocker_at(b, worktrees, both)

    assert blocker.agents == (CHILD,)
    command = f"dashpot work forget-subagents {ROOT} --harness opencode --agent {CHILD}"
    # OpenCode publishes the end of an execution that failed, so none is named.
    assert way_out(blocker).startswith(
        "Dashpot lists a sub-agent until OpenCode reports that it stopped, which one "
        "that was stopped or interrupted may never do. "
    )
    assert way_out(blocker).endswith(
        "because another process, which may outlive it, may still run a sub-agent "
        "that session lists. A person who has checked that none is still working "
        f"can run {command}"
    )
    assert blocker.command == f"cd {b} && {command}"
    assert brief(blocker, b) == RUN_IT
    run_named_command(b, way_out(blocker), ROOT, "opencode")
    assert not blocked(b, worktrees, both)


# --- A client gone or ended while another still runs the session ------------------------


# How the client that left did so: killed, its record reads gone, and one that
# published its ``SessionEnd`` leaves an ended record.
LEFT = pytest.mark.parametrize("ended", [False, True], ids=["gone", "ended"])


def client_left_beside_a_live_one(
    a: Path,
    b: Path,
    host: ProcessIdentity,
    child: str,
    *,
    ended: bool,
    moved_with_it: bool = True,
) -> None:
    """Leave a fresher record at ``a`` of a client that left while ``host`` runs the lead at ``b``.

    That client took on the record at ``a`` that lists the child ``host``
    runs, and published its ``SessionEnd`` where it ``ended``. The record at
    ``b``, bound to the Issue, lists the child too where it was
    ``moved_with_it``.
    """
    publish(a, "SessionStart", host=host)
    if moved_with_it:
        publish(a, "SubagentStart", child, host=host)
    bound(b, host)
    publish(a, "SessionStart", host=SECOND_CLIENT)
    if not moved_with_it:
        publish(a, "SubagentStart", child, host=host)
    publish(a, "Stop", host=SECOND_CLIENT)
    if ended:
        publish(a, "SessionEnd", host=SECOND_CLIENT)


@LEFT
@pytest.mark.parametrize("moved_with_it", [True, False], ids=["both", "left-only"])
def test_a_client_that_left_does_not_speak_for_one_that_still_runs(
    tmp_path: Path, moved_with_it: bool, ended: bool
) -> None:
    worktrees = a, b = two_worktrees(tmp_path)
    client_left_beside_a_live_one(
        a, b, CLIENT, CLIENT_CHILD, ended=ended, moved_with_it=moved_with_it
    )
    stored = json.loads((session_directory(a) / f"{CODEX_SESSION}.json").read_text())
    assert stored["liveSubagents"] == [CLIENT_CHILD]
    assert stored["sessionProcess"]["pid"] == SECOND_CLIENT.pid
    assert (stored["state"] == "ended") is ended
    left = running(CLIENT)

    blocker = blocker_at(a, worktrees, left)

    said = way_out(blocker)
    assert said == shown(b, left)
    assert said == (
        f"{MAY_NEVER}, so if none is still working, end that session's client (a "
        "daemon-hosted thread ends about 60 s after its last client leaves)"
    )
    assert brief(blocker, a) == (
        "Wait for it to finish, or end that session if none is still working."
    )
    assert blocker.agents == (CLIENT_CHILD,)
    assert blocker.command is None
    assert blocker.listing is not None
    assert (blocker.listing.liveness, blocker.listing.worktree) == ("live", str(b))
    assert blocker.listing.hosts == ("session",)
    (_run, line) = show_issue_work(b, lookup=left)
    assert " has 1 sub-agent listed as working" in line
    assert f"session {CODEX_SESSION} at {b} (live, " in blocker.detail

    # One whose liveness cannot be observed may still run it, so it speaks too.
    def unseen(pid: int) -> ProcessObservation:
        return (
            ProcessUnobservable(pid, "ps-timeout") if pid == CLIENT.pid else left(pid)
        )

    unknown = blocker_at(a, worktrees, unseen)
    assert unknown.listing is not None
    assert unknown.listing.liveness == "unknown"
    assert way_out(unknown) == shown(b, unseen) == said
    assert f"session {CODEX_SESSION} at {b} (liveness unknown, " in unknown.detail

    # The one step the text names: the running client ends and exits.
    publish(b, "SessionEnd", host=CLIENT, lookup=left)
    assert not blocked(a, worktrees, running())
    assert not blocked(b, worktrees, running())


@LEFT
def test_a_daemon_hosted_lead_beside_a_client_that_left_is_given_steps_that_clear_it(
    tmp_path: Path, ended: bool
) -> None:
    worktrees = a, b = two_worktrees(tmp_path)
    client_left_beside_a_live_one(a, b, DAEMON, DAEMON_CHILD, ended=ended)
    left = running(DAEMON)

    blocker = blocker_at(a, worktrees, left)

    said = way_out(blocker)
    assert said == shown(b, left)
    # A gone client's record never is an ended one, so the command names the child.
    named = "" if ended else f" --agent {DAEMON_CHILD}"
    assert said == (
        f"{MAY_NEVER}. Ending that session does not clear the listing by itself, "
        "because the daemon that hosts it goes on running. A person who has checked "
        "that none is still working can end that session's client, wait about 60 s "
        f"for the daemon to end the session, then run {FORGET}{named}"
    )

    settlers = Settlers()
    publish(b, "SessionEnd", host=DAEMON, lookup=left, settlers=settlers)
    (deferred,) = settlers.started
    settle(deferred, left)
    assert blocked(b, worktrees, left)
    run_named_command(b, said)
    assert not blocked(a, worktrees, left)
    assert not blocked(b, worktrees, left)


@LEFT
def test_a_third_processs_child_is_cleared_by_the_running_clients_two_steps(
    tmp_path: Path, ended: bool
) -> None:
    # The daemon runs the child listed by the record of the client that left,
    # and the lead runs on in a client that lists none.
    worktrees = a, b = two_worktrees(tmp_path)
    resumed_after_the_daemon_unloaded_it(a, b)
    publish(a, "SessionStart", host=SECOND_CLIENT)
    if ended:
        publish(a, "SessionEnd", host=SECOND_CLIENT)
    left = running(DAEMON, CLIENT)

    blocker = blocker_at(a, worktrees, left)

    said = way_out(blocker)
    assert blocker.listing is not None
    assert (blocker.listing.liveness, blocker.listing.worktree) == ("live", str(b))
    assert said == shown(b, left)
    named = "" if ended else f" --agent {DAEMON_CHILD}"
    assert said == (
        f"{MAY_NEVER}. Ending that session does not clear the listing by itself, "
        f"because {DAEMON_RUNS_ONE}. {END_THEN_RUN} {FORGET}{named}"
    )
    publish(b, "SessionEnd", host=CLIENT, lookup=left)
    after = running(DAEMON)
    assert blocked(b, worktrees, after)
    run_named_command(b, said)
    assert not blocked(b, worktrees, after)


def test_a_child_an_ended_client_still_runs_is_cleared_by_the_running_clients_two_steps(
    tmp_path: Path,
) -> None:
    # The second client ended the lead and has not exited, so the child it ran
    # may still work, while the first client runs the lead on at B.
    worktrees = a, b = two_worktrees(tmp_path)
    publish(a, "SessionStart", host=CLIENT)
    bound(b, CLIENT)
    publish(a, "SessionStart", host=SECOND_CLIENT)
    publish(a, "SubagentStart", CLIENT_CHILD, host=SECOND_CLIENT)
    publish(a, "SessionEnd", host=SECOND_CLIENT)
    left = running(CLIENT, SECOND_CLIENT)

    blocker = blocker_at(a, worktrees, left)

    said = way_out(blocker)
    assert blocker.listing is not None
    assert (blocker.listing.liveness, blocker.listing.worktree) == ("live", str(b))
    assert blocker.listing.hosts == ("other-process",)
    assert said == shown(b, left)
    assert said == (
        f"{MAY_NEVER}. Ending that session does not clear the listing by itself, "
        "because another process, which may outlive it, may still run a sub-agent "
        f"that session lists. {END_THEN_RUN} {FORGET}"
    )
    publish(b, "SessionEnd", host=CLIENT, lookup=left)
    after = running(SECOND_CLIENT)
    ended = blocker_at(a, worktrees, after)
    # Now both clients have ended the lead, and the text says that it ended.
    assert ended.listing is not None
    assert ended.listing.may_run_elsewhere is False
    assert way_out(ended).startswith("Dashpot lists a sub-agent of an ended session ")
    assert " ended with 1 sub-agent" in ended.detail
    run_named_command(a, said)
    assert not blocked(a, worktrees, after)
    assert not blocked(b, worktrees, after)


def test_a_session_whose_every_process_ended_it_reads_as_ended(tmp_path: Path) -> None:
    # Each client leaves its own child listed in its own ended record.
    worktrees = a, b = two_worktrees(tmp_path)
    publish(a, "SessionStart", host=SECOND_CLIENT)
    publish(a, "SubagentStart", DAEMON_CHILD, host=SECOND_CLIENT)
    publish(b, "SessionStart", host=CLIENT)
    publish(b, "SubagentStart", CLIENT_CHILD, host=CLIENT)
    publish(a, "SessionEnd", host=SECOND_CLIENT)
    publish(b, "SessionEnd", host=CLIENT)
    after = running(CLIENT, SECOND_CLIENT)

    ended = blocker_at(a, worktrees, after)

    assert ended.agents == tuple(sorted((DAEMON_CHILD, CLIENT_CHILD)))
    assert ended.listing is not None
    assert (ended.listing.liveness, ended.listing.may_run_elsewhere) == ("ended", False)
    said = way_out(ended)
    assert said.startswith("Dashpot lists a sub-agent of an ended session ")
    run_named_command(a, said)
    assert not blocked(a, worktrees, after)


def test_the_last_process_to_end_a_session_does_not_still_run_it(
    tmp_path: Path,
) -> None:
    # The second client's ended record at A tags the child with the first
    # client, whose own end at B is the freshest record.
    worktrees = a, b = two_worktrees(tmp_path)
    client_left_beside_a_live_one(a, b, CLIENT, CLIENT_CHILD, ended=True)
    publish(b, "SessionEnd", host=CLIENT)

    ended = blocker_at(a, worktrees, EVERY)

    assert ended.listing is not None
    assert (ended.listing.liveness, ended.listing.may_run_elsewhere) == ("ended", False)
    assert ended.listing.worktree == str(b)
    assert way_out(ended).startswith("Dashpot lists a sub-agent of an ended session ")


def test_a_process_only_an_older_record_names_may_still_run_an_ended_session(
    tmp_path: Path,
) -> None:
    # The second client's ended record at A tags the first one's child, and the
    # daemon's fresher ended record at B lists only the daemon's own.
    worktrees = a, b = two_worktrees(tmp_path)
    publish(b, "SessionStart", host=DAEMON)
    publish(b, "SubagentStart", DAEMON_CHILD, host=DAEMON)
    publish(a, "SessionStart", host=CLIENT)
    publish(a, "SubagentStart", CLIENT_CHILD, host=CLIENT)
    publish(a, "SessionStart", host=SECOND_CLIENT)
    publish(a, "SessionEnd", host=SECOND_CLIENT)
    publish(b, "SessionEnd", host=DAEMON)
    stored = json.loads((session_directory(b) / f"{CODEX_SESSION}.json").read_text())
    assert (stored["state"], stored["liveSubagents"]) == ("ended", [DAEMON_CHILD])
    assert not stored.get("subagentProcesses")

    blocker = blocker_at(a, worktrees, EVERY)

    assert blocker.listing is not None
    assert blocker.listing.worktree == str(b)
    assert blocker.listing.may_run_elsewhere is True
    assert "assigned to no Issue" in blocker.detail
    assert "an assignment ends with" not in blocker.detail
    said = way_out(blocker)
    assert said.startswith("One process ended that session, ")
    run_named_command(a, said)
    assert not blocked(a, worktrees, EVERY)


def recorded_before_configuration(b: Path, *children: str) -> None:
    """Begin the lead at ``b`` in ``CLIENT`` before ``b`` is configured.

    Its record is in the global store, and lists ``children``, which the
    daemon runs. What is published afterwards goes to ``b``'s own store.
    """
    config = b / ".dashpot" / "config.json"
    configured = config.read_text()
    config.unlink()
    publish(b, "SessionStart", host=CLIENT)
    for child in children:
        publish(b, "SubagentStart", child, host=DAEMON)
    config.write_text(configured)


def test_a_client_whose_end_a_record_without_sub_agents_refuses_is_reached_by_name(
    tmp_path: Path,
) -> None:
    # The second client was killed at B and ran no child, yet its record in B's
    # own store refuses the first one's end.
    worktrees = a, b = two_worktrees(tmp_path)
    recorded_before_configuration(b, DAEMON_CHILD)
    publish(b, "SessionStart", host=SECOND_CLIENT)

    said = way_out(blocker_at(a, worktrees, running(DAEMON, CLIENT)))

    assert said.endswith(f"{END_THEN_RUN} {FORGET} --agent {DAEMON_CHILD}")
    publish(b, "SessionEnd", host=CLIENT, lookup=running(DAEMON, CLIENT))
    after = running(DAEMON)
    # No ended record is left for the plain command to find.
    assert blocker_at(a, worktrees, after).agents == (DAEMON_CHILD,)
    run_named_command(a, said)
    assert not blocked(a, worktrees, after)


def test_a_refused_end_needs_no_name_where_only_an_ended_record_lists_a_child(
    tmp_path: Path,
) -> None:
    worktrees = a, b = two_worktrees(tmp_path)
    recorded_before_configuration(b)
    publish(b, "SessionStart", host=SECOND_CLIENT)
    publish(b, "SubagentStart", CLIENT_CHILD, host=SECOND_CLIENT)
    publish(b, "SessionEnd", host=SECOND_CLIENT)

    said = way_out(blocker_at(a, worktrees, EVERY))

    assert said.endswith(f"{END_THEN_RUN} {FORGET}")
    publish(b, "SessionEnd", host=CLIENT)
    run_named_command(a, said)
    assert not blocked(a, worktrees, running(DAEMON, SECOND_CLIENT))


def test_a_running_client_whose_end_is_refused_is_reached_by_name(
    tmp_path: Path,
) -> None:
    # The second client's ended record, in B's own store, refuses the first
    # one's end (ADR 0205).
    worktrees = a, b = two_worktrees(tmp_path)
    recorded_before_configuration(b, DAEMON_CHILD)
    publish(b, "SessionStart", host=SECOND_CLIENT)
    publish(b, "SubagentStart", CLIENT_CHILD, host=SECOND_CLIENT)
    publish(b, "SessionEnd", host=SECOND_CLIENT)

    blocker = blocker_at(a, worktrees, EVERY)

    said = way_out(blocker)
    assert blocker.listing is not None
    assert (blocker.listing.liveness, blocker.listing.worktree) == ("live", str(b))
    assert blocker.listing.hosts == ("other-process", "managed-daemon")
    assert blocker.agents == (DAEMON_CHILD, CLIENT_CHILD)
    assert said.endswith(
        f"{END_THEN_RUN} {FORGET} --agent {DAEMON_CHILD} --agent {CLIENT_CHILD}"
    )
    publish(b, "SessionEnd", host=CLIENT)
    after = running(DAEMON, SECOND_CLIENT)
    # The plain command forgets the ended record's child, and misses the other.
    forget_session_subagents(a, CODEX_SESSION, harness="codex")
    assert blocker_at(a, worktrees, after).agents == (DAEMON_CHILD,)
    run_named_command(a, said)
    assert not blocked(a, worktrees, after)
    assert not blocked(b, worktrees, after)


def test_an_opencode_service_beside_a_gone_client_speaks_for_its_root(
    tmp_path: Path, shell: None
) -> None:
    worktrees = a, b = two_worktrees(tmp_path)
    service, client = resumed_by_a_standalone_client(a)
    # The root runs on in the service, at the other Worktree, and the client
    # publishes once more before it exits.
    service.turn(b)
    client.sequences = dict(service.sequences)
    client.turn(a)
    left = running(SERVICE)
    stored = json.loads((session_directory(a) / f"{ROOT}.json").read_text())
    assert stored["liveSubagents"] == [CHILD]
    assert stored["sessionProcess"]["pid"] == OPENCODE_CLIENT.pid

    blocker = blocker_at(a, worktrees, left)

    assert blocker.agents == (CHILD,)
    assert blocker.command is None
    assert blocker.listing is not None
    assert (blocker.listing.liveness, blocker.listing.worktree) == ("live", str(b))
    assert "delete that session with opencode session delete" in way_out(blocker)

    # A deletion reaches the child first (#421), and the service runs on.
    for session in (CHILD, ROOT):
        service.event("deleted", b, session, root=ROOT)
    assert not blocked(a, worktrees, left)
    assert not blocked(b, worktrees, left)


def test_a_session_none_of_whose_clients_runs_is_said_to_be_gone(
    tmp_path: Path,
) -> None:
    # The daemon runs the child and hosts the session no more; both clients left.
    worktrees = a, b = two_worktrees(tmp_path)
    resumed_after_the_daemon_unloaded_it(a, a)
    publish(b, "SessionStart", host=SECOND_CLIENT)
    after = running(DAEMON)

    blocker = blocker_at(b, worktrees, after)

    said = way_out(blocker)
    assert said.startswith("The session's own process is gone, but another process ")
    assert said.endswith(f"can run {FORGET} --agent {DAEMON_CHILD}")
    run_named_command(b, said)
    assert not blocked(b, worktrees, after)


# --- A child whose process is recorded unreadably ------------------------------------


def test_no_exit_is_promised_for_a_child_whose_process_is_unreadable(
    tmp_path: Path,
) -> None:
    worktrees = a, b = two_worktrees(tmp_path)
    bound(a, CLIENT)
    publish(a, "SubagentStart", CLIENT_CHILD, host=CLIENT)
    damage(a, CLIENT_CHILD)

    unended = blocker_at(b, worktrees, EVERY)
    assert brief(unended, b) == (
        "Wait for it to finish, or once none is still working, end that session, "
        "then run the command under Details."
    )
    live = way_out(unended)
    assert live == shown(a, EVERY)
    assert live == (
        f"{MAY_NEVER}. Ending that session does not clear the listing by itself, "
        f"because {UNREADABLE}. {END_THEN_RUN} {FORGET}"
    )

    gone = blocker_at(b, worktrees, running())
    assert brief(gone, b) == RUN_IT
    assert way_out(gone) == shown(a, running())
    assert way_out(gone) == (
        f"The session's own process is gone. {MAY_NEVER}. {UNREADABLE}. A person who "
        f"has checked that none is still working can run {FORGET} --agent "
        f"{CLIENT_CHILD}"
    )

    publish(a, "SessionEnd", host=CLIENT)
    ended = way_out(blocker_at(b, worktrees, running()))
    assert ended == (
        f"{MAY_STILL_RUN}, which one that was stopped, was interrupted, failed or "
        f"ended with its session may never do. {UNREADABLE}. If none is still "
        f"working, run {FORGET}"
    )
    run_named_command(b, live)
    assert not blocked(b, worktrees, running())


def test_an_older_record_of_an_unnamed_process_is_reached_by_name(
    tmp_path: Path,
) -> None:
    # An end that names no process takes no record of another Worktree with it.
    worktrees = a, b = two_worktrees(tmp_path)

    def unnamed(at: Path, event: str, agent: str | None = None) -> None:
        publish_hook_event(
            {
                "session_id": CODEX_SESSION,
                "cwd": str(at),
                "hook_event_name": event,
                **({} if agent is None else {"agent_id": agent}),
            },
            harness="codex",
            lookup=unobservable("isolated-namespace"),
            settle=Settlers(),
        )

    unnamed(a, "SessionStart")
    unnamed(a, "SubagentStart", CLIENT_CHILD)
    unnamed(b, "SessionStart")
    damage(a, CLIENT_CHILD)
    (blocker,) = [
        one
        for one in assess_worktree_occupancy(tmp_path / "other", [a, b], EVERY)
        if one.kind == "sub-agent"
    ]
    said = way_out(blocker)
    assert said.endswith(f"{END_THEN_RUN} {FORGET} --agent {CLIENT_CHILD}")

    unnamed(b, "SessionEnd")
    assert blocked(b, worktrees, EVERY)
    run_named_command(b, said)
    assert not blocked(b, worktrees, EVERY)


def test_a_gone_session_with_an_unreadable_child_is_cleared_by_the_named_command(
    tmp_path: Path,
) -> None:
    worktrees = a, b = two_worktrees(tmp_path)
    bound(a, CLIENT)
    publish(a, "SubagentStart", CLIENT_CHILD, host=CLIENT)
    damage(a, CLIENT_CHILD)

    run_named_command(b, way_out(blocker_at(b, worktrees, running())))

    assert not blocked(b, worktrees, running())


def test_each_kind_of_process_is_named_where_one_session_lists_them_all(
    tmp_path: Path,
) -> None:
    worktrees = a, b = two_worktrees(tmp_path)
    resumed_after_the_daemon_unloaded_it(a, a)
    publish(a, "SubagentStart", "unread", host=CLIENT)
    publish(a, "SubagentStart", CLIENT_CHILD, host=CLIENT)
    publish(a, "SessionStart", host=SECOND_CLIENT)
    publish(a, "SubagentStart", "own", host=SECOND_CLIENT)
    damage(a, "unread")

    blocker = blocker_at(b, worktrees, EVERY)

    assert blocker.listing is not None
    assert blocker.listing.hosts == (
        "session",
        "other-process",
        "managed-daemon",
        "unreadable",
    )
    assert (
        f"because {DAEMON_RUNS_ONE}, and another process, which may outlive it, may "
        f"still run a sub-agent that session lists, and {UNREADABLE}. "
    ) in way_out(blocker)

    publish(a, "SessionEnd", host=SECOND_CLIENT)
    ended = blocker_at(b, worktrees, EVERY)
    assert (
        "stopped or the process that runs it exits, which one that was stopped, was "
        f"interrupted, failed or ended with its session may never do. {UNREADABLE}. "
        "If none"
    ) in way_out(ended)


def test_a_daemon_hosted_lead_with_an_unreadable_child_waits_for_the_unload(
    tmp_path: Path,
) -> None:
    worktrees = a, b = two_worktrees(tmp_path)
    bound(a, DAEMON)
    publish(a, "SubagentStart", DAEMON_CHILD, host=DAEMON)
    damage(a, DAEMON_CHILD)

    said = way_out(blocker_at(b, worktrees, EVERY))

    # The daemon runs no sub-agent the record can name, so it is no reason.
    assert f"by itself, because {UNREADABLE}. " in said
    assert said.endswith(
        f"wait about 60 s for the daemon to end the session, then run {FORGET}"
    )

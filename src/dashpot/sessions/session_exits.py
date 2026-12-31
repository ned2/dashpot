"""Name each harness's way out of a Worktree for its Agent Sessions.

Every session-derived Cleanup blocker and ``dashpot work show`` read it, so a
person is told one way to move or end a session, whichever surface asks,
including when a sub-agent the session lists may have ended unreported:
``subagent_way_out`` decides that from the Host Process that runs each one.
Each harness's resume command lives here too, which the Sessions pane copies
for an Orphaned Agent Run.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from ..core.harness_names import HARNESS_DISPLAY, Harness
from ..core.shell import in_directory, shell_command
from ..core.text import counted
from .harnesses import is_codex_managed_daemon
from .hook_records import SubagentHost, subagent_hosts
from .hook_scan import HookRecordClassification, HookRecordOutcome, SessionLocation

# The words of a resume template that stand for the session's identity and
# the directory it resumes at.
RESUME_SESSION_ID = "{session_id}"
RESUME_DIRECTORY = "{directory}"


@dataclass(frozen=True, slots=True)
class ResumeTemplate:
    """The command that resumes one harness's session at a directory.

    Each of ``argv``'s words is one argument; ``RESUME_SESSION_ID`` and
    ``RESUME_DIRECTORY`` stand for the session's identity and the directory,
    each quoted as one argument however it is spelled. With ``from_directory``
    the command runs from inside the directory, for a harness that files a
    conversation under the directory it was started in.
    """

    argv: tuple[str, ...]
    from_directory: bool = False

    def render(self, session_id: str, directory: str) -> str:
        """The command line resuming ``session_id`` at ``directory``."""
        values = {RESUME_SESSION_ID: session_id, RESUME_DIRECTORY: directory}
        argv = [values.get(word, word) for word in self.argv]
        if self.from_directory:
            return in_directory(directory, *argv)
        return shell_command(*argv)


@dataclass(frozen=True, slots=True)
class SessionExit:
    """How a person frees a Worktree from one harness's Agent Session.

    ``move`` takes the session, conversation and all, out of the Worktree;
    ``end`` ends it. Each is a clause that names the session as "that
    session"; ``{session_id}`` in either is replaced by its identity, or by
    ``<session id>`` where no one session is meant. ``resume``, where the
    harness has one, is the command that resumes a session whose process is
    gone. ``recorded_end`` is the end after which the session's own Host
    Process is known to publish it, so that an ended record is left for a
    person to clear; None for a harness without one.
    """

    move: str
    end: str
    resume: ResumeTemplate | None = None
    recorded_end: str | None = None


# Each harness's way out, which every session-derived Cleanup blocker and
# ``work show`` read, and its resume command: a harness adds its entry here,
# and one without an entry is given ``ANY_SESSION_EXIT``, which has none.
SESSION_EXITS: Mapping[Harness, SessionExit] = {
    # ExitWorktree(keep) returns only a session EnterWorktree brought here; a
    # shell cd back into the checkout the session started in places it there
    # without its run (ADR 0074); a session started here can only be ended.
    "claude-code": SessionExit(
        move="run ExitWorktree with action: keep in that session if "
        "EnterWorktree brought it here, or cd its shell back to the checkout "
        "it started in if it came by cd (leaving any Agent Run here)",
        end="end that session",
        # Claude Code files a conversation under the Worktree it entered, so
        # the resume starts there; it continues the session's Agent Run
        # (ADR 0053).
        resume=ResumeTemplate(
            ("claude", "--resume", RESUME_SESSION_ID), from_directory=True
        ),
        recorded_end="end that session",
    ),
    # The declared resume of ADR 0029 carries an Agent Run; a session without
    # one just resumes elsewhere. A daemon-hosted thread outlives its
    # terminal until the daemon unloads it (ADR 0072).
    "codex": SessionExit(
        move="resume that session elsewhere with codex resume {session_id} "
        "-C <worktree> once its client exits, running dashpot work relocate "
        "<worktree> in it first if it holds an Agent Run",
        end="end that session's client (a daemon-hosted thread ends about "
        "60 s after its last client leaves)",
        # An Orphaned Agent Run's thread resumes with its directory as -C,
        # which continues the conversation alone, not the run.
        resume=ResumeTemplate(
            ("codex", "resume", RESUME_SESSION_ID, "-C", RESUME_DIRECTORY)
        ),
        recorded_end="end that session's client",
    ),
    # Quitting an OpenCode client ends and moves nothing: the session lives in
    # its server. It leaves by a move, ends by its deletion, which its server
    # publishes, or reads gone once its server stops (ADR 0090).
    "opencode": SessionExit(
        move="move that session to another location in OpenCode",
        end="delete that session with opencode session delete {session_id}, "
        "or stop the OpenCode server it runs in, with opencode service stop or "
        "by quitting its --standalone client, which leaves every Agent Run on "
        "that server orphaned",
        # The session resumes once a server runs it again; its run continues
        # only by an explicit work start (ADR 0090).
        resume=ResumeTemplate(
            ("opencode", RESUME_DIRECTORY, "--session", RESUME_SESSION_ID)
        ),
        # It has no ``recorded_end``: a stopped server leaves the session gone
        # rather than ended, and a deletion is published by the shared service,
        # whose word a session in another server's process refuses.
    ),
}


ANY_SESSION_EXIT = SessionExit(
    move="move that session out of this Worktree with its harness's own tool",
    end="end that session",
)


def session_exit(harness: Harness) -> SessionExit:
    """The way out of a Worktree for a session of ``harness``."""
    return SESSION_EXITS.get(harness, ANY_SESSION_EXIT)


def resume_template(harness: Harness) -> ResumeTemplate | None:
    """How a session of ``harness`` is resumed, or None for a harness without one."""
    return session_exit(harness).resume


def listed_subagents(count: int) -> str:
    """``1 sub-agent listed as working``: how many sub-agents a session lists."""
    return f"{counted(count, 'sub-agent')} listed as working"


def named_subagents(agents: Sequence[str]) -> str:
    """``1 sub-agent listed as working (G)``: the sub-agents a session lists, by id."""
    return f"{listed_subagents(len(agents))} ({', '.join(agents)})"


def unknown_parentage(count: int) -> str:
    """Count the listed sub-agents nothing traces to a Worker or the session (ADR 0209)."""
    return (
        f"{counted(count, 'sub-agent')} of unknown parentage, which a Worker may "
        "have started"
    )


# What a harness's reported stop does not say, for one that reports a stop
# where the sub-agent's work may go on. Claude Code publishes the same
# ``SubagentStop`` when a sub-agent's turn ends with a background command or
# sub-agent of its own still running, and resumes it when that work ends
# (ADR 0188).
WAITING_SUBAGENTS_UNLISTED: Mapping[Harness, str] = {
    "claude-code": "A Claude Code sub-agent waiting on background work of its "
    "own is not listed until it resumes",
}


# The harnesses whose failed sub-agent may report no stop. A Codex turn that an
# API error ends runs no stop hook, read from its source at 0.180.0 and not
# measured (#394). Claude Code publishes ``StopFailure`` for one (ADR 0162), and
# OpenCode ``session.execution.failed``.
FAILED_SUBAGENTS_UNREPORTED: frozenset[Harness] = frozenset({"codex"})


def _unlisted_first(harness: Harness) -> str:
    """The sentence of ``WAITING_SUBAGENTS_UNLISTED`` for ``harness``, to put before another."""
    sentence = WAITING_SUBAGENTS_UNLISTED.get(harness)
    return "" if sentence is None else f"{sentence}. "


def forget_subagents_command(
    harness: Harness, session_id: str, agents: Sequence[str] = ()
) -> str:
    """The command that forgets the sub-agents an ended session still lists.

    With ``agents`` it forgets those alone, whether or not the session has
    ended (ADR 0207). It names the harness, so a session id two harnesses
    share is not refused.
    """
    named = [word for agent in agents for word in ("--agent", agent)]
    return shell_command(
        "dashpot",
        "work",
        "forget-subagents",
        session_id,
        "--harness",
        harness,
        *named,
    )


# What runs a listed sub-agent, as far as its way out goes: the session's own
# Host Process, or one no record names; the managed Codex daemon, where that is
# another process than the session's; another process; or one recorded
# unreadably, which no process's exit clears (ADR 0225).
SubagentHostKind = Literal["session", "managed-daemon", "other-process", "unreadable"]
# The kinds from the easiest listing to clear to the hardest: a sub-agent two
# records list under two processes goes only once both listings do.
_HOST_KINDS: tuple[SubagentHostKind, ...] = (
    "session",
    "other-process",
    "managed-daemon",
    "unreadable",
)


@dataclass(frozen=True, slots=True)
class SubagentStanding:
    """What decides the way out of one session's listed sub-agents (ADR 0229).

    ``hosts`` is every kind of process that runs one of ``agents``.
    ``managed_daemon`` says the managed Codex daemon is known to host the
    session itself. ``forget_by_name`` says that some record that lists one
    is not known to be an ended record once the session is over, so that only
    ``forget-subagents --agent`` is sure to reach it (ADR 0207).
    ``may_run_elsewhere`` says that one Host Process ended the session while one
    of ``agents`` is tagged with another, or with an unknown one, that is not
    known to be gone: that process may still run the session too (ADR 0230).
    """

    harness: Harness
    session_id: str
    agents: tuple[str, ...]
    liveness: HookRecordOutcome
    managed_daemon: bool
    hosts: tuple[SubagentHostKind, ...]
    forget_by_name: bool
    may_run_elsewhere: bool = False

    @property
    def outlasting(self) -> bool:
        """Whether the session's end leaves some of them listed."""
        return self.managed_daemon or self.hosts != ("session",)

    @property
    def forget_command(self) -> str:
        """The command that forgets them once the session is over."""
        return forget_subagents_command(
            self.harness, self.session_id, self.agents if self.forget_by_name else ()
        )


@dataclass(frozen=True, slots=True)
class SubagentWayOut:
    """How one session's listed sub-agents stop being listed.

    ``sentence`` has no closing full stop. ``brief`` completes "Wait for them
    to finish, or", full stop included. ``command`` is what a person can run
    now, once they have checked that none is still working; None where they
    must first end the session, or where only an exit is named.
    """

    sentence: str
    brief: str
    command: str | None = None


def subagent_standing(location: SessionLocation) -> SubagentStanding:
    """What the records behind ``location`` say of the sub-agents it lists.

    ``location`` is one of ``sessions_with_live_subagents``. Each record that
    lists a sub-agent is asked which process runs it, not only the freshest:
    the record a session left behind may be the only one to list it (ADR 0102).
    """
    session = location.record
    kinds: dict[str, SubagentHostKind] = {}
    for scanned in location.listings:
        hosts = subagent_hosts(scanned.record.published)
        for agent in scanned.record.live_subagents:
            kind = _host_kind(hosts[agent], session)
            kinds[agent] = max(kinds.get(agent, kind), kind, key=_HOST_KINDS.index)
    return SubagentStanding(
        harness=session.harness,
        session_id=session.session_id,
        agents=session.live_subagents,
        liveness=session.outcome,
        managed_daemon=session.on_managed_daemon,
        hosts=tuple(kind for kind in _HOST_KINDS if kind in kinds.values()),
        forget_by_name=session.outcome == "gone"
        or any(
            _outlives_as_unended(scanned.record, session)
            for scanned in location.listings[1:]
            if scanned.record.live_subagents
        )
        or (not session.over and session_exit(session.harness).recorded_end is None)
        or (
            # A refused end takes no record with it, nor becomes an ended one.
            location.end_refused
            and any(
                scanned.record.outcome != "ended" and scanned.record.live_subagents
                for scanned in location.listings
            )
        ),
        may_run_elsewhere=session.outcome == "ended"
        and any(
            _host_kind(subagent_hosts(scanned.record.published)[agent], session)
            != "session"
            for scanned in location.listings
            for agent in scanned.record.tagged_subagents
        ),
    )


def _host_kind(
    host: SubagentHost, session: HookRecordClassification
) -> SubagentHostKind:
    """Which kind of process ``host`` is to the ``session`` that lists its sub-agent."""
    if host == "unreadable":
        return "unreadable"
    if host is None or host.identity.key == session.process_key:
        return "session"
    return (
        "managed-daemon" if is_codex_managed_daemon(host.identity) else "other-process"
    )


def _outlives_as_unended(
    record: HookRecordClassification, session: HookRecordClassification
) -> bool:
    """Whether an older ``record`` is not ended, nor will be by its ``session``'s end.

    A gone record never is. A ``SessionEnd`` takes with it the older records
    that name its own Host Process or none (ADR 0205), and none at all where it
    names no process itself.
    """
    if record.outcome == "ended":
        return False
    taken = session.process_key is not None and record.process_key in (
        None,
        session.process_key,
    )
    return record.outcome == "gone" or not taken


def subagent_way_out(standing: SubagentStanding) -> SubagentWayOut:
    """Why sub-agents listed as working may not be, and the way out if none is.

    A session keeps a sub-agent in its live set until the harness's stop, or
    until the Host Process that runs it is gone (ADR 0107); an end of the
    session alone keeps it listed (ADR 0095). Some harnesses end a sub-agent
    without a stop: a Codex worker that ends with its deleted lead, a Codex
    child interrupted through its own thread (#374) or failed by an API error
    (#394), and a Claude Code sub-agent its session stops with ``TaskStop``, or
    one a headless SDK interrupt kills (#419). So the sentence names none of
    those mechanisms, covers a stopped sub-agent as well as an interrupted one,
    and a failed one for a harness of ``FAILED_SUBAGENTS_UNREPORTED``, and
    never guesses which one is still working. A harness whose sub-agents can go
    unlisted while they wait says so first.
    """
    if standing.liveness == "ended":
        way_out = _ended_session_way_out(standing)
    elif standing.liveness == "gone":
        way_out = _gone_session_way_out(standing)
    elif standing.outlasting:
        way_out = _outlasting_way_out(standing)
    else:
        end = session_exit(standing.harness).end
        way_out = SubagentWayOut(
            f"{_listed_until(standing.harness)}, so if none is still working, "
            f"{end.replace('{session_id}', '<session id>')}",
            "end that session if none is still working.",
        )
    return replace(
        way_out, sentence=f"{_unlisted_first(standing.harness)}{way_out.sentence}"
    )


def _may_never_report(harness: Harness, *, session_ended: bool = False) -> str:
    """The clause naming which sub-agents of ``harness`` may never be reported stopped."""
    fails_silently = harness in FAILED_SUBAGENTS_UNREPORTED
    if session_ended:
        failed = ", failed" if fails_silently else ""
        ending = f"was stopped, was interrupted{failed} or ended with its session"
    elif fails_silently:
        ending = "was stopped, was interrupted or failed"
    else:
        ending = "was stopped or interrupted"
    return f"one that {ending} may never do"


def _listed_until(harness: Harness) -> str:
    """That a sub-agent stays listed until a stop that may never be reported."""
    return (
        f"Dashpot lists a sub-agent until {HARNESS_DISPLAY[harness]} reports "
        f"that it stopped, which {_may_never_report(harness)}"
    )


# The dialog's words where the command can be run now.
_RUN_THE_COMMAND = "run the command under Details once none is still working."
# Why a listing outlasts its session, whichever way the session is over.
_DAEMON_HOST = (
    "Codex's managed daemon, which runs a sub-agent that session lists, goes on running"
)
_UNREADABLE_HOST = (
    "Dashpot cannot read which process runs a sub-agent that session lists, so "
    "no process's exit clears that one"
)


def _outlasting_way_out(standing: SubagentStanding) -> SubagentWayOut:
    """The way out for a session whose end leaves some of its sub-agents listed.

    The process that runs one goes on running after the session's end, whose
    ended record then keeps the listing (ADR 0095). So the end is only the
    first step, and the command a person runs after it is named here (#716,
    #829). For a harness whose end may leave no ended record, the command
    alone is the way out, by name.
    """
    reasons: list[str] = []
    if standing.managed_daemon and "session" in standing.hosts:
        reasons.append("the daemon that hosts it goes on running")
    if "managed-daemon" in standing.hosts:
        reasons.append(_DAEMON_HOST)
    if "other-process" in standing.hosts:
        reasons.append(
            "another process, which may outlive it, may still run a sub-agent "
            "that session lists"
        )
    if "unreadable" in standing.hosts:
        reasons.append(_UNREADABLE_HOST)
    because = (
        f"{_listed_until(standing.harness)}. Ending that session does not clear "
        f"the listing by itself, because {', and '.join(reasons)}. A person who "
        f"has checked that none is still working can"
    )
    end = session_exit(standing.harness).recorded_end
    if end is None:
        return SubagentWayOut(
            f"{because} run {standing.forget_command}",
            _RUN_THE_COMMAND,
            standing.forget_command,
        )
    if standing.managed_daemon:
        steps = (
            "end that session's client, wait about 60 s for the daemon to end "
            "the session, then run"
        )
    else:
        steps = f"{end} and, once the session has ended, run"
    return SubagentWayOut(
        f"{because} {steps} {standing.forget_command}",
        "once none is still working, end that session, then run the command "
        "under Details.",
    )


def _gone_session_way_out(standing: SubagentStanding) -> SubagentWayOut:
    """No session is left to end, and the record that lists them is no ended one.

    Another process that runs one may serve other sessions, so the sentence
    says its exit clears the listing and does not say to end it. The managed
    daemon goes on running, and no exit clears one whose process is
    unreadable, so for those it names the command as well.
    """
    if standing.hosts == ("unreadable",):
        sentence = (
            f"The session's own process is gone. {_listed_until(standing.harness)}"
        )
    else:
        sentence = (
            f"The session's own process is gone, but another process may still "
            f"run what it lists: Dashpot lists a sub-agent there until "
            f"{HARNESS_DISPLAY[standing.harness]} reports that it stopped, which "
            f"{_may_never_report(standing.harness)}, or until that process exits"
        )
    reasons: list[str] = []
    if "managed-daemon" in standing.hosts:
        reasons.append(_DAEMON_HOST)
    if "unreadable" in standing.hosts:
        reasons.append(_UNREADABLE_HOST)
    if not reasons:
        them = "it" if len(standing.agents) == 1 else "them"
        return SubagentWayOut(
            sentence, f"for the other process that may run {them} to exit."
        )
    return SubagentWayOut(
        f"{'. '.join([sentence, *reasons])}. A person who has checked that none "
        f"is still working can run {standing.forget_command}",
        _RUN_THE_COMMAND,
        standing.forget_command,
    )


def _ended_session_way_out(standing: SubagentStanding) -> SubagentWayOut:
    """An ended record keeps what its session left working, and a command forgets it.

    The end is the word of one Host Process. Where another may still run the
    session, the sentence says that Dashpot cannot tell, which holds as well
    where the session is over.
    """
    if standing.hosts == ("session",):
        exits = " or the session's process exits"
    elif standing.hosts == ("unreadable",):
        exits = ""
    else:
        exits = " or the process that runs it exits"
    condition = ", so if"
    if "unreadable" in standing.hosts:
        condition = f". {_UNREADABLE_HOST}. If"
    subject = "Dashpot lists a sub-agent of an ended session"
    if standing.may_run_elsewhere:
        subject = (
            "One process ended that session, and Dashpot cannot tell whether "
            "another still runs it. Dashpot lists a sub-agent"
        )
    return SubagentWayOut(
        f"{subject} until "
        f"{HARNESS_DISPLAY[standing.harness]} reports that it stopped{exits}, "
        f"which {_may_never_report(standing.harness, session_ended=True)}"
        f"{condition} none is still working, run {standing.forget_command}",
        _RUN_THE_COMMAND,
        standing.forget_command,
    )

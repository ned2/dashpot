"""Store hook Agent Session records."""

from __future__ import annotations

import json
from collections.abc import Callable, Collection, Generator, Iterable, Mapping
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, get_args, override

from pydantic import AfterValidator, BeforeValidator, Field, ValidationError

from ..core.git import Git, GitError
from ..core.harness_names import Harness
from ..core.json_records import HookRecordError, require_string
from ..core.pydantic import NonEmptyString, PersistedRecord, validate_degrading
from ..core.record_store import LockedRecordStore
from ..core.runtime_events import HookRecordState
from ..core.timestamps import observed_instant, utc_now
from .harnesses import (
    CODEX_MANAGED_DAEMON_ARGUMENTS,
    HarnessName,
    HookSessionIdentity,
    adapter,
    delegate_id,
    followed_up_subagent,
    is_codex_managed_daemon,
    reported_commands,
)
from .processes import ProcessIdentity, ProcessKey, SessionProcessRecord
from .record_places import SESSION_ID, session_directory, session_storage_key
from .record_places import state_directory as state_directory
from .subagent_parents import (
    SubagentParent,
    SubagentParents,
    parents_of_listed,
    readable_parents,
)
from .turn_reports import (
    HOOK_RECORD_VERSION,
    MOD_REPORTS,
    MODEL_REQUEST_EVENT,
    TURN_REPORT_EVENTS,
    TurnReport,
    changes_turn,
    turn_report,
)

# The state each hook event maps to, before the store reconciles it.
EVENT_STATES: dict[str, StoredState] = {
    # A session's start begins no turn: its harness publishes the prompt
    # that does, and a compaction keeps the turn it falls in (ADR 0106).
    "SessionStart": "waiting",
    "UserPromptSubmit": "running",
    "PreToolUse": "running",
    "PostToolUse": "running",
    # OpenCode's move of a session, which the OpenCode helper writes from
    # ``session.moved``; a move always falls inside an execution (ADR 0090).
    "SessionMoved": "running",
    # A permission ask opened or over, which the OpenCode helper writes from
    # ``permission.asked`` and ``permission.replied``, and Claude Code's mod
    # from ``session.state``. The tool that asks runs in a turn, and an answer
    # changes no turn (ADR 0219, ADR 0223).
    "PermissionAsked": "running",
    "PermissionReplied": "running",
    # What tells of a turn that no prompt announced: Codex's hook after each
    # model request, and what Claude Code's mod writes. Neither is stored as
    # the session's last event (ADR 0226).
    MODEL_REQUEST_EVENT: "running",
    **dict.fromkeys(MOD_REPORTS, "running"),
    "Stop": "waiting",
    # A turn an interrupt or, in Claude Code, an API error ends publishes one
    # of these in place of ``Stop`` (ADR 0162).
    "Interrupt": "waiting",
    "StopFailure": "waiting",
    "SessionEnd": "ended",
    # A sub-agent's boundaries are the session's too: the store reconciles
    # these base states against the sub-agents it knows to be alive.
    "SubagentStart": "running",
    "SubagentStop": "waiting",
}
SUBAGENT_EVENTS = frozenset({"SubagentStart", "SubagentStop"})
# A session's own events that leave its permission asks open: a move, which an
# arrival in another Project writes as a ``SessionStart``, and the asks
# themselves. Every other one is a boundary of its execution, past which none
# of its tools waits (ADR 0219).
ASK_KEEPING_EVENTS = frozenset(
    {"SessionMoved", "SessionStart", "PermissionAsked", "PermissionReplied"}
)
# The events of a turn cut short. Claude Code runs their hooks beside those of
# the prompt that follows, so one may be stored after it (ADR 0162).
CUT_SHORT_EVENTS = frozenset({"Interrupt", "StopFailure"})
TURN_ENDS = CUT_SHORT_EVENTS | {"Stop"}
# How many overtaken prompts a record keeps, how many of one sub-agent's
# starts, and of how many sub-agents it no longer lists. An end that never
# comes would otherwise leave its prompt for good; a late one comes within the
# hook's timeout, so few can be outstanding.
PROMPTS_KEPT = 8
# The ``source`` Claude Code and Codex give the ``SessionStart`` they publish
# when they compact a live session, which goes on in the same turn, or goes on
# waiting (ADR 0100).
COMPACTION_SOURCE = "compact"
# The ``source`` Claude Code 2.1.289 gives the ``SessionStart`` of the
# conversation its Host Process switches to with ``/clear``, ``/resume`` or
# ``/branch``, and the ``reason`` of the ``SessionEnd`` it publishes first for
# the conversation it leaves; its sub-agents follow the switch (ADR 0101).
CONVERSATION_SWITCH_SOURCES = frozenset({"clear", "resume", "fork"})
CONVERSATION_SWITCH_REASONS = frozenset({"clear", "resume"})
# What a session's own ``SessionStart`` says its Host Process did, when its
# ``source`` says anything Dashpot acts on.
SessionStartKind = Literal["compaction", "switch"]
# Which records a stopped sub-agent is released from: an ended record of any
# session of its Host Process (ADR 0101), or a live record its own session
# left behind at another Worktree (ADR 0102).
ReleasedRecord = Literal["ended", "left-behind"]
# The state a record stores: that of its turns and sub-agents alone. An open
# permission ask is kept beside it, so a record it holds ``asking`` stores
# ``running``, which is also what a Dashpot that knows no asks reads (ADR 0219).
StoredState = Literal["running", "waiting", "ended"]
# The states a live record stores; an ended record holds ``ended``.
LIVE_STATES = frozenset({"running", "waiting"})


def _hook_record_state(value: object) -> object:
    if value not in get_args(StoredState):
        raise ValueError(f"unsupported active state: {value!r}")
    return value


def _blank_to_none(value: str | None) -> str | None:
    # The hand reader these fields replace read "" as absent; keep that.
    return value or None


def _path_text(value: str | None) -> str | None:
    # No operating system path holds a NUL, and resolving one raises.
    if value is not None and "\0" in value:
        raise ValueError("must be a path without a NUL character")
    return value


def _readable_hosts(value: object) -> object:
    # Each sub-agent's Host Process is read alone: one named unreadably is
    # unknown (None), and never makes its siblings' the record's own.
    if not isinstance(value, dict):
        return value
    return {agent: _session_process(host) for agent, host in value.items()}


# The validator ahead of the union keeps the record's refusal naming the state.
StoredStateName = Annotated[StoredState, BeforeValidator(_hook_record_state)]
OptionalText = Annotated[str | None, AfterValidator(_blank_to_none)]
PathText = Annotated[NonEmptyString, AfterValidator(_path_text)]
OptionalPathText = Annotated[OptionalText, AfterValidator(_path_text)]


class PermissionAsk(PersistedRecord):
    """A permission ask a person has not answered, as a hook record keeps it."""

    # The sub-agent that asks; None for the session itself, or where its
    # harness does not say who asks (ADR 0223).
    agent_id: NonEmptyString | None = None
    # When the store first took the ask.
    asked_at: NonEmptyString


class HookRecord(PersistedRecord):
    """One version-2 hook Agent Session record, as its harness's hook published it.

    Only the fields in ``HOOK_RECORD_FATAL`` fail the record; every other
    field degrades to its default with a message, so a session whose record
    is partly malformed stays visible-but-degraded rather than lost.
    ``source``, ``reason``, ``turnId``, ``promptId`` and ``model`` are harness
    payload copied through unvalidated: a surprising payload must never make
    the hook itself fail.
    """

    version: Literal[2]
    session_id: HookSessionIdentity
    harness: HarnessName = "codex"
    state: StoredStateName
    cwd: PathText
    repository_root: OptionalPathText = None
    branch: OptionalText = None
    event: OptionalText = None
    source: Any = None
    reason: Any = None
    turn_id: Any = None
    # The prompt Claude Code says the session's latest turn began with, and
    # those of the turns overtaken before their ends were stored, oldest
    # first, whose ends may still arrive (ADR 0162, ADR 0192).
    prompt_id: Any = None
    overtaken_prompt_ids: list[Any] = Field(default_factory=list)
    model: Any = None
    agent_id: Any = None
    last_activity_at: OptionalText = None
    # Read back from a store, its ``arguments`` say only whether it is the
    # managed Codex daemon, as every other recorded process's do (ADR 0239).
    session_process: SessionProcessRecord | None = None
    # Why the host process is unknown, when it is: distinguishes a hook that
    # ran where the harness is unobservable from one with no harness. Beside a
    # named process, it says nothing observes the session in that process (an
    # OpenCode Host Process with no live plugin instance, ADR 0080), which
    # reads unknown while it lives.
    session_process_unobservable: OptionalText = None
    turn_started_at: OptionalText = None
    # The session's sub-agents observed started and not yet stopped; a
    # session whose main turn has ended is still running while any is alive,
    # and an ended record lists those its session left working (ADR 0095).
    live_subagents: list[str] = Field(default_factory=list)
    # The Host Process of each listed sub-agent that another process runs
    # than the one ``sessionProcess`` names, as a second Host Process's
    # events leave it; an agent absent here is the record's own (ADR 0107).
    # One whose entry is malformed maps to None: its Host Process is unknown.
    # So does one absent from a stored record whose ``sessionProcess`` is
    # malformed (ADR 0234), and every one of a stored record where this whole
    # field is no object (ADR 0262). A store writes that entry as null, which
    # reads the same (ADR 0225).
    subagent_processes: Annotated[
        dict[str, SessionProcessRecord | None], BeforeValidator(_readable_hosts)
    ] = Field(default_factory=dict)
    # The prompts Claude Code named at the starts of each sub-agent whose ends
    # the store has not taken, the latest last. A listed one's latest is that of
    # the start it is listed for; an end naming any other here is an earlier
    # start's, arriving after the sub-agent was resumed (ADR 0192).
    subagent_prompts: dict[str, list[Any]] = Field(default_factory=dict)
    # What started each listed sub-agent, and each one above it, listed or
    # not, as far as its harness has said. One absent here has an unknown
    # parent, which is not the session's own (ADR 0209).
    subagent_parents: Annotated[
        dict[str, SubagentParent], BeforeValidator(readable_parents)
    ] = Field(default_factory=dict)
    # When this store last saw the session begin an incarnation (its latest
    # ``SessionStart``), so a live move can be told from a restart (ADR
    # 0067); absent on a record written before it was kept, or by a store
    # that has seen none.
    last_session_start_at: OptionalText = None
    # The session's permission asks not yet over, its listed sub-agents'
    # included, by the id the harness gives each (ADR 0219).
    permission_asks: dict[str, PermissionAsk] = Field(default_factory=dict)
    # How many Background Commands the session's latest ``Stop`` reported
    # running, kept until anything says that the session has moved on from
    # that wait. No more of them is kept (ADR 0227).
    background_commands: Annotated[int, Field(ge=0)] = 0
    # The running turn, where a turn report or a tool call that counts as one
    # began it, and the turn that last ended with an event naming it. Codex and
    # Claude Code's mod name each turn; a Claude Code hook names its prompt
    # instead (ADR 0226).
    reported_turn_id: OptionalText = None
    ended_turn_id: OptionalText = None
    # The ask a permission event is about. ``permissionAsks`` says what became
    # of it, so it is never stored.
    ask_id: str | None = Field(default=None, exclude=True)
    # The Sub-agent an accepted follow-up call gave a new turn, which the
    # store lists as it lists a starting one (ADR 0161). It says what this
    # event did, so it is never stored.
    follow_up: str | None = Field(default=None, exclude=True)
    # What a turn report says of the turn it names. The turn clock says what
    # became of it, so it is never stored (ADR 0226).
    turn_report: TurnReport | None = Field(default=None, exclude=True)
    # How many Background Commands this event lists as running, or None where
    # it lists no tasks. ``backgroundCommands`` says what the session waits on
    # after it, so it is never stored (ADR 0227).
    listed_commands: int | None = Field(default=None, exclude=True)

    @property
    def unreadable_subagent_hosts(self) -> list[str]:
        """The sub-agents whose Host Process is recorded unreadably, so unknown."""
        return sorted(
            agent for agent, host in self.subagent_processes.items() if host is None
        )

    @property
    def has_global_binding(self) -> bool:
        # Retired records bound an Issue in the hook record itself; the Work
        # Store is the sole authority now, so the fields are only detected.
        extra = self.model_extra or {}
        return (
            extra.get("issueId") is not None
            or extra.get("issueReferenceHint") is not None
        )

    @property
    def delegate(self) -> str | None:
        """The Sub-agent whose event this record was published for, if any."""
        return delegate_id(self.agent_id)

    @property
    def worktree(self) -> Path:
        """The Worktree the record places its session at: its root, else its cwd."""
        return Path(self.repository_root or self.cwd)

    @property
    def process_key(self) -> ProcessKey | None:
        """The key of the Host Process the record names, if it names one."""
        process = self.session_process
        return None if process is None else process.identity.key

    @property
    def lifecycle_state(self) -> HookRecordState:
        """The state the session is in: the stored one, or ``asking`` while an ask is open."""
        return "asking" if self.permission_asks and not self.ended else self.state

    @property
    def ended(self) -> bool:
        """Whether the record says its session ended, kept or about to be written."""
        return self.state == "ended"


# A harness that is present but unsupported is fatal too: defaulting it to
# codex would report another harness's session as a Codex one.
HOOK_RECORD_FATAL = frozenset({"version", "sessionId", "harness", "state", "cwd"})


def read_degraded_record(raw: Mapping[str, Any]) -> tuple[HookRecord, tuple[str, ...]]:
    """A stored hook record as a ``HookRecord``, with each malformed field it was read without.

    A malformed non-fatal field falls back to its default; a malformed fatal
    one raises a ``ValidationError``. Two defaults would say something false.
    A record whose ``sessionProcess`` is malformed reads as naming no process,
    as one that holds null or no such field does, but a process did run the
    sub-agents it lists untagged (ADR 0234). One whose ``subagentProcesses``
    is no object, null included, reads as tagging no sub-agent, as one without
    the field does, but which it tagged is lost (ADR 0262). So in either, each
    listed sub-agent without an entry of its own is read as tagged with an
    unreadable process, and any rewrite keeps that.
    """
    record, degraded = validate_degrading(HookRecord, raw, fatal=HOOK_RECORD_FATAL)
    malformed_tags = tuple(
        f"subagentProcesses.{agent} names no readable Host Process"
        for agent in record.unreadable_subagent_hosts
    )
    own_lost = raw.get("sessionProcess") is not None and record.session_process is None
    tags_lost = not isinstance(raw.get("subagentProcesses", {}), dict)
    if own_lost or tags_lost:
        unknown = dict.fromkeys(record.live_subagents)
        record = record.model_copy(
            update={"subagent_processes": unknown | record.subagent_processes}
        )
    return record, (*degraded, *malformed_tags)


def read_stored_record(raw: Mapping[str, Any]) -> HookRecord:
    """A stored hook record as a ``HookRecord``, read as a scan reads it.

    A malformed fatal field raises ``ValueError`` (a ``ValidationError``).
    """
    record, _degraded = read_degraded_record(raw)
    return record


def build_hook_record(
    event: dict[str, Any],
    process: ProcessIdentity | None = None,
    harness: Harness = "codex",
    process_unobservable: str | None = None,
) -> HookRecord:
    """The hook record one harness event publishes, before the store derives its rest.

    ``turnStartedAt``, ``overtakenPromptIds``, ``liveSubagents``,
    ``subagentProcesses``, ``subagentPrompts``, ``subagentParents``,
    ``permissionAsks``, ``backgroundCommands``, ``lastSessionStartAt``,
    ``reportedTurnId`` and ``endedTurnId`` are the store's to derive against
    the previous record, so they are left at their defaults here.
    """
    session_id = require_string(event.get("session_id"), "session_id")
    if not SESSION_ID.fullmatch(session_id):
        raise HookRecordError("hook session_id contains unsupported characters")
    event_name = require_string(event.get("hook_event_name"), "hook_event_name")
    state = EVENT_STATES.get(event_name)
    if state is None:
        raise HookRecordError(f"unsupported hook event: {event_name}")
    cwd = Path(require_string(event.get("cwd"), "cwd")).expanduser().resolve()
    # Each answer stands alone: a detached HEAD has no symbolic ref but is
    # still inside a Worktree whose root routes the record. A hook must never
    # break its harness, so a Git that cannot answer at all — a vanished cwd,
    # no git binary — is recorded as unobserved rather than raised.
    git = Git(cwd, timeout=2)
    try:
        observed_target = git.maybe("rev-parse", "--show-toplevel")
    except GitError:
        observed_target = None
    try:
        branch = git.maybe("symbolic-ref", "--quiet", "--short", "HEAD")
    except GitError:
        branch = None
    return HookRecord(
        version=HOOK_RECORD_VERSION,
        session_id=session_id,
        harness=harness,
        state=state,
        cwd=str(cwd),
        repository_root=observed_target,
        branch=branch,
        event=event_name,
        source=event.get("source"),
        reason=event.get("reason"),
        turn_id=event.get("turn_id"),
        prompt_id=event.get("prompt_id"),
        model=event.get("model"),
        agent_id=event.get("agent_id"),
        ask_id=event.get("ask_id"),
        follow_up=followed_up_subagent(harness, event),
        turn_report=turn_report(event),
        listed_commands=reported_commands(harness, event),
        last_activity_at=utc_now(),
        session_process=SessionProcessRecord.of(process) if process else None,
        session_process_unobservable=None if process else process_unobservable,
    )


def stored_document(record: HookRecord) -> dict[str, Any]:
    """The JSON object a store writes for ``record``, fields a newer Dashpot wrote included.

    ``subagentProcesses`` is left out while no listed sub-agent runs in
    another process or one recorded unreadably, so a record of one Host
    Process keeps the shape it had before ADR 0107, ``lastSessionStartAt``
    while the store has seen no ``SessionStart``, ``promptId``,
    ``overtakenPromptIds`` and ``subagentPrompts`` while there is no such
    prompt, ``subagentParents`` while no listed sub-agent's parent is known,
    ``permissionAsks`` while no ask is open, ``backgroundCommands`` while the
    session waits on none, and ``reportedTurnId`` and ``endedTurnId`` while
    there is no such turn.
    """
    omitted: set[str] = set()
    if not record.subagent_processes:
        omitted.add("subagent_processes")
    if record.last_session_start_at is None:
        omitted.add("last_session_start_at")
    if record.prompt_id is None:
        omitted.add("prompt_id")
    if not record.overtaken_prompt_ids:
        omitted.add("overtaken_prompt_ids")
    if not record.subagent_prompts:
        omitted.add("subagent_prompts")
    if not record.subagent_parents:
        omitted.add("subagent_parents")
    if not record.permission_asks:
        omitted.add("permission_asks")
    if not record.background_commands:
        omitted.add("background_commands")
    if record.reported_turn_id is None:
        omitted.add("reported_turn_id")
    if record.ended_turn_id is None:
        omitted.add("ended_turn_id")
    return record.model_dump(mode="json", by_alias=True, exclude=omitted)


def unlist_subagents(stored: dict[str, Any], agents: Collection[str]) -> None:
    """Take ``agents`` out of a stored JSON record that lists them, tags included.

    Every other field keeps the form it was written in, and
    ``subagentProcesses`` goes with its last tag, as ``stored_document``
    leaves it out. So does ``subagentParents``, which keeps the entry of one
    above a sub-agent still listed (ADR 0209), and ``permissionAsks``, whose
    entries go with the sub-agent that asks (ADR 0219).
    """
    stored["liveSubagents"] = [
        agent for agent in stored["liveSubagents"] if agent not in agents
    ]
    hosts = stored.get("subagentProcesses")
    if isinstance(hosts, dict):
        for agent in agents:
            hosts.pop(agent, None)
        if not hosts:
            del stored["subagentProcesses"]
    parents = stored.get("subagentParents")
    if isinstance(parents, dict):
        known = read_stored_record(stored).subagent_parents
        kept = parents_of_listed(stored["liveSubagents"], known)
        for agent in {*known, *agents} - kept.keys():
            parents.pop(agent, None)
        if not parents:
            del stored["subagentParents"]
    asks = stored.get("permissionAsks")
    if isinstance(asks, dict):
        for ask_id, ask in list(asks.items()):
            if isinstance(ask, dict) and ask.get("agentId") in agents:
                del asks[ask_id]
        if not asks:
            del stored["permissionAsks"]


def is_child_record(record: HookRecord) -> bool:
    """Whether a hook record was published for a Sub-agent's event, not its session's."""
    return record.delegate is not None


def tells_only_of_asks(record: HookRecord) -> bool:
    """Whether an event says that an ask is open or over, and nothing else.

    One whose harness names no asker does: it is told beside the session's
    hooks and in no order with them, so it may be stored after the turn or
    the session it speaks of has ended, and name the Worktree the session
    has just left (ADR 0223).
    """
    return record.ask_id is not None and not adapter(record.harness).names_asker


def tells_only_of_turn(record: HookRecord) -> bool:
    """Whether an event is a turn report, which says nothing but that (ADR 0226)."""
    return record.event in TURN_REPORT_EVENTS


def follows_session_record(record: HookRecord) -> bool:
    """Whether an event belongs in its session's freshest record, wherever that is.

    A Sub-agent's says where the Sub-agent works, not its session (ADR 0067),
    and one that ``tells_only_of_asks`` or ``tells_only_of_turn`` says nothing
    of a place.
    """
    return (
        is_child_record(record)
        or tells_only_of_asks(record)
        or tells_only_of_turn(record)
    )


def ends_subagent(record: HookRecord) -> bool:
    """Whether a hook record reports a Sub-agent's end.

    A Claude Code sub-agent that an API error ends publishes a ``StopFailure``
    of its own and no ``SubagentStop`` (ADR 0162).
    """
    return record.event == "SubagentStop" or (
        record.event == "StopFailure" and is_child_record(record)
    )


def recorded_arguments(process: ProcessIdentity) -> str | None:
    """What a hook record keeps of a Host Process's command line, which can hold a secret.

    Only one question is asked of a Host Process read back from a record:
    whether it is the managed Codex daemon. Its answer is kept as fixed words
    that any Dashpot reads the same way, and for any other process nothing is
    kept. Nothing is copied from the command line (ADR 0239). Every
    other question about a command line is asked of an observed process.
    """
    return CODEX_MANAGED_DAEMON_ARGUMENTS if is_codex_managed_daemon(process) else None


def _host_as_kept(host: object) -> object:
    """A stored Host Process with ``recorded_arguments`` in place of its command line.

    Every other field keeps the form it was written in, so a process that
    cannot be read stays so, and loses its command line whole. An
    ``arguments`` that is no string, which no Dashpot writes, is what makes
    its process unreadable, and stays too (ADR 0225).
    """
    if not isinstance(host, dict) or not isinstance(host.get("arguments"), str):
        return host
    process = _session_process(host)
    arguments = None if process is None else recorded_arguments(process.identity)
    kept = {name: value for name, value in host.items() if name != "arguments"}
    return kept if arguments is None else {**kept, "arguments": arguments}


def _without_command_lines(stored: Mapping[str, Any]) -> dict[str, Any]:
    """``stored`` with each Host Process it names as ``_host_as_kept`` keeps it."""
    kept = dict(stored)
    if "sessionProcess" in kept:
        kept["sessionProcess"] = _host_as_kept(kept["sessionProcess"])
    hosts = kept.get("subagentProcesses")
    if isinstance(hosts, dict):
        kept["subagentProcesses"] = {
            agent: _host_as_kept(host) for agent, host in hosts.items()
        }
    return kept


# The Host Process recorded as running a listed sub-agent, in three cases kept
# apart (ADR 0225). A process is the one a record names. ``"unreadable"`` is a
# recorded process that cannot be read: nothing says which it is, so it is
# never taken for an event's, nor proved gone. None is a process no record
# names: that sub-agent is its session's own, as far as anything can tell, so
# it is written untagged and goes with the session's own process.
SubagentHost = SessionProcessRecord | Literal["unreadable"] | None
SubagentHosts = dict[str, SubagentHost]


def turn_started_at(current: HookRecord, previous: HookRecord | None) -> str | None:
    """When the running turn began: carried while running, cleared once not.

    A turn's age and a session's idle time are different questions, so the
    record keeps the turn's start rather than overloading its last activity.
    """
    if (
        current.event in SUBAGENT_EVENTS
        or current.event == "PermissionReplied"
        or is_child_record(current)
    ):
        # A sub-agent's event is not the main turn's, and an answer begins no
        # turn: the clock carries.
        return None if previous is None else previous.turn_started_at
    if current.state != "running":
        return None
    if (
        previous is not None
        and previous.state == "running"
        and previous.turn_started_at is not None
    ):
        return previous.turn_started_at
    return current.last_activity_at


def _carried_subagents(
    current: HookRecord,
    previous: HookRecord | None,
    gone_hosts: Collection[ProcessKey],
) -> SubagentHosts:
    """Each sub-agent of the session alive after this event, with its Host Process.

    A sub-agent belongs to the Host Process that runs it, which a session's
    resumption in another process does not end (ADR 0107). One the event's
    own process runs carries as the record's own; one another named process
    runs carries, tagged with that process, unless the publisher found that
    process among ``gone_hosts``. One whose process no record names carries
    unless the event is a ``SessionStart``: a session whose process cannot be
    named might have restarted unseen (ADR 0097). A starting sub-agent's
    process is the event's. One whose process is recorded unreadably carries
    through any event, still so recorded (ADR 0225).
    """
    hosts = (
        {}
        if previous is None
        else _carried_by_host(current, subagent_hosts(previous), gone_hosts)
    )
    return _crossing_boundary(current, hosts)


def _crossing_boundary(current: HookRecord, hosts: SubagentHosts) -> SubagentHosts:
    """``hosts`` after ``current``'s sub-agent boundary, if it is one.

    ``SubagentStart`` adds the agent, run by the event's Host Process, and
    its end removes it; an event that names no agent changes nothing rather
    than guessing. An accepted follow-up call adds the Sub-agent it gave a new
    turn, whichever thread made it, since that turn publishes no start; one
    already listed keeps its entry (ADR 0161). A sub-agent whose tool asks for
    permission is at work, so its ask lists it as its start does (ADR 0219).
    An event that names no Host Process does not say which one runs a
    sub-agent recorded unreadably (ADR 0225).
    """
    if current.follow_up is not None:
        hosts.setdefault(current.follow_up, current.session_process)
    agent = current.delegate
    if agent is None:
        return hosts
    if current.event in {"SubagentStart", "PermissionAsked"}:
        if current.session_process is not None or hosts.get(agent) != "unreadable":
            hosts[agent] = current.session_process
    elif ends_subagent(current):
        hosts.pop(agent, None)
    return hosts


def subagent_hosts(record: HookRecord) -> SubagentHosts:
    """Each sub-agent a stored record lists, with the Host Process recorded as running it.

    That is the agent's own entry in ``subagentProcesses``, else the
    record's ``sessionProcess`` (ADR 0107): the process named there, None
    where the record names no process of its own, and ``"unreadable"`` where
    the agent's own entry cannot be read (ADR 0225), or it has none and the
    record's ``sessionProcess`` (ADR 0234), or ``subagentProcesses`` as a
    whole (ADR 0262), cannot be.
    """
    unreadable = set(record.unreadable_subagent_hosts)
    return {
        agent: "unreadable"
        if agent in unreadable
        else record.subagent_processes.get(agent, record.session_process)
        for agent in record.live_subagents
    }


def hosts_subagent(
    record: HookRecord, agent: str, process: SessionProcessRecord | None
) -> bool:
    """Whether ``record`` lists ``agent`` as run by the Host Process ``process``."""
    return agent in subagents_hosted_by(record, process)


def subagents_hosted_by(
    record: HookRecord, process: SessionProcessRecord | None
) -> list[str]:
    """The sub-agents ``record`` lists as run by the Host Process ``process``."""
    if process is None:
        return []
    return sorted(
        agent
        for agent, host in subagent_hosts(record).items()
        if host != "unreadable" and _same_process(host, process)
    )


def may_host_subagent(
    record: HookRecord, agent: str, process: SessionProcessRecord | None
) -> bool:
    """Whether ``agent``'s own event from ``process`` may be of the one ``record`` lists.

    It is where the record lists the agent as run by that process, or by one
    recorded unreadably, which nothing says is another: an agent id names one
    sub-agent (ADR 0225).
    """
    return subagent_hosts(record).get(agent) == "unreadable" or hosts_subagent(
        record, agent, process
    )


def subagent_host_processes(
    record: HookRecord,
) -> dict[ProcessKey, SessionProcessRecord]:
    """The Host Processes ``record`` names for its listed sub-agents, by key.

    One named unreadably, such as by a PID no process can have, is left out.
    """
    return {
        host.identity.key: host
        for host in subagent_hosts(record).values()
        if host is not None and host != "unreadable"
    }


def _carried_by_host(
    current: HookRecord,
    hosts: SubagentHosts,
    gone_hosts: Collection[ProcessKey],
) -> SubagentHosts:
    """The sub-agents of ``hosts`` that ``current``'s event carries, by their Host Process.

    A tagged process the publisher did not probe, because a record named it
    only after the publisher read them, carries: that errs toward blocking
    Cleanup, and a scan stops listing it once the process is gone. One
    recorded unreadably always carries as it is, a ``SessionStart`` included:
    neither the event's process nor a gone one is known to run it (ADR 0225).
    """
    own = current.session_process
    starting = current.event == "SessionStart"
    carried: SubagentHosts = {}
    for agent, host in hosts.items():
        if host == "unreadable":
            carried[agent] = host
        elif own is not None and host is not None and _same_process(host, own):
            carried[agent] = own
        elif host is not None:
            if host.identity.key not in gone_hosts:
                carried[agent] = host
        elif not starting:
            # A process no record names is the session's own as far as
            # anything can tell.
            carried[agent] = None
    return carried


def _carried_from_replaced(
    current: HookRecord, replaced: HookRecord, gone_hosts: Collection[ProcessKey]
) -> SubagentHosts:
    """The sub-agents another Host Process runs that the record ``current`` replaces lists.

    The fresher seed is of the event's own process, so it says which of the
    sub-agents that process runs still work. Of another process's it says
    nothing: it may never have listed them (ADR 0225, ADR 0230). One that no
    record names a process for is left to the seed too: nothing says another
    process runs it, and its stop may have reached the seed alone.
    """
    own = current.session_process
    return {
        agent: host
        for agent, host in _carried_by_host(
            current, subagent_hosts(replaced), gone_hosts
        ).items()
        if host is not None and (host == "unreadable" or not _same_process(host, own))
    }


def _joined(
    hosts: SubagentHosts, others: SubagentHosts, *, followed_up: str | None = None
) -> SubagentHosts:
    """``hosts`` with the sub-agents only ``others`` lists, each with its Host Process.

    One both list has the process ``hosts`` gives it, except that a process
    nothing names does not stand for one ``others`` names, readably or not
    (ADR 0225, ADR 0230). Nor does the process of an event whose call newly
    listed the ``followed_up`` sub-agent: one already listed keeps its entry
    through that (ADR 0161).
    """
    kept = {
        agent
        for agent, host in hosts.items()
        if agent in others and (host is None or agent == followed_up)
    }
    return others | {agent: hosts[agent] for agent in hosts if agent not in kept}


def _with_listing(
    record: HookRecord,
    hosts: SubagentHosts,
    prompts: Mapping[str, list[Any]],
    parents: SubagentParents,
) -> HookRecord:
    """``record`` listing the sub-agents of ``hosts``, each tagged with a process not its own.

    The tags are omitted where every listed sub-agent is the record's own,
    so a record of one Host Process keeps the shape it had before ADR 0107.
    One whose process is recorded unreadably is tagged with null (ADR 0225).
    ``prompts`` are those the record keeps of sub-agents' starts, and
    ``parents`` every parent known, of which it keeps those that trace a
    sub-agent it lists (ADR 0209). An ask goes with the sub-agent that made
    it (ADR 0219).
    """
    own = record.session_process
    tags = {
        agent: None if host == "unreadable" else host
        for agent, host in sorted(hosts.items())
        if host is not None and (host == "unreadable" or not _same_process(host, own))
    }
    return record.model_copy(
        update={
            "live_subagents": sorted(hosts),
            "subagent_processes": tags,
            "subagent_prompts": dict(prompts),
            "subagent_parents": parents_of_listed(hosts, parents),
            "permission_asks": _asks_left(record, hosts),
        }
    )


def _asks_left(record: HookRecord, agents: Collection[str]) -> dict[str, PermissionAsk]:
    """The asks ``record`` keeps once it lists only ``agents``: theirs, and the session's own.

    An ask its harness names no asker for goes too, once no sub-agent is
    listed and no turn runs: nobody is left who can be asking (ADR 0223).
    """
    unasked = (
        not agents
        and record.turn_started_at is None
        and not adapter(record.harness).names_asker
    )
    return {
        ask_id: ask
        for ask_id, ask in record.permission_asks.items()
        if (not unasked if ask.agent_id is None else ask.agent_id in agents)
    }


def _subagent_may_ask(record: HookRecord) -> bool:
    """Whether an ask kept as the session's own may be a listed sub-agent's.

    So it is where the harness does not say who asks. With no sub-agent
    listed, the session itself is the only one that can (ADR 0223).
    """
    return bool(record.live_subagents) and not adapter(record.harness).names_asker


def _open_asks(
    current: HookRecord, previous: HookRecord | None
) -> dict[str, PermissionAsk]:
    """The permission asks open after this event, ``current`` listing who is at work.

    An ask lasts until it is answered or until the execution whose tool made
    it is over. The asker's own boundaries say so, and never another's: a root
    that starts, stops or is interrupted leaves its sub-agent's ask open, and
    a sub-agent's ask goes with its listing. A session's own ask also ends
    with the Host Process that held it, since the next one resumes the turn
    without the ask (ADR 0219). Where the harness does not say who asks, the
    session's boundaries leave the ask open while a listed sub-agent may be
    what asks (ADR 0223).
    """
    asks = {} if previous is None else _asks_left(previous, current.live_subagents)
    agent = current.delegate
    if current.event == "SubagentStart":
        asks = {key: ask for key, ask in asks.items() if ask.agent_id != agent}
    elif agent is None and (
        previous is None
        or not _same_host_process(current, previous)
        or (current.event not in ASK_KEEPING_EVENTS and not _subagent_may_ask(current))
    ):
        asks = {key: ask for key, ask in asks.items() if ask.agent_id is not None}
    return _with_ask(asks, current)


def _with_ask_told(record: HookRecord, told: HookRecord) -> HookRecord:
    """``record`` with the ask ``told`` says is open, or without the one it says is over.

    The rest of the record is what the session's own events left: its last
    event and activity, which judge an end, and its turn, which an ask neither
    begins nor ends (ADR 0223).
    """
    asks = _with_ask(record.permission_asks, told)
    if asks == record.permission_asks:
        return record
    at_work = asks or record.live_subagents or record.turn_started_at is not None
    return record.model_copy(
        update={
            "permission_asks": asks,
            "state": "running" if at_work else "waiting",
        }
    )


def _with_turn_told(record: HookRecord, told: HookRecord) -> HookRecord:
    """``record`` once ``told`` has reported on a turn, if that changes its turn.

    As with an ask, the rest of the record stays what the session's own events
    left. A turn that ends takes the session's own ask with it, unless a listed
    sub-agent may be what asks (ADR 0226).
    """
    if told.turn_report is None or not changes_turn(
        told.turn_report,
        told.turn_id,
        running=record.turn_started_at is not None,
        reported_turn_id=record.reported_turn_id,
        ended_turn_id=record.ended_turn_id,
    ):
        return record
    if told.turn_report == "working":
        return record.model_copy(
            update={
                "state": "running",
                "turn_started_at": told.last_activity_at,
                "reported_turn_id": told.turn_id,
                "background_commands": 0,
            }
        )
    asks = {
        ask_id: ask
        for ask_id, ask in record.permission_asks.items()
        if ask.agent_id is not None or _subagent_may_ask(record)
    }
    return record.model_copy(
        update={
            "state": "running" if asks or record.live_subagents else "waiting",
            "turn_started_at": None,
            "reported_turn_id": None,
            "permission_asks": asks,
        }
    )


def _commands_waited_on(current: HookRecord, previous: HookRecord | None) -> int:
    """How many Background Commands the session waits on after this event.

    The session's own ``Stop`` says, and any other hook of its own ends the
    wait, save a compaction, which goes on with it (ADR 0100). A sub-agent's
    ``SubagentStop`` lists the session's commands too, so it can lower the
    count, but never raise it: one more may be that sub-agent's own. Its
    ``SubagentStart`` may mean that a command counted here has ended and
    resumed it. A count kept too long tells a person not to answer a session
    that waits for them, so that doubt drops it (ADR 0227).
    """
    if not is_child_record(current):
        if previous is not None and continues_turn(current, previous):
            return previous.background_commands
        return current.listed_commands or 0
    if previous is None or current.event == "SubagentStart":
        return 0
    if current.listed_commands is None:
        return previous.background_commands
    return min(previous.background_commands, current.listed_commands)


def _with_ask(
    asks: Mapping[str, PermissionAsk], told: HookRecord
) -> dict[str, PermissionAsk]:
    """``asks`` after the ask or the answer ``told`` reports, if it reports one."""
    after = dict(asks)
    if told.ask_id is None:
        return after
    if told.event == "PermissionReplied":
        after.pop(told.ask_id, None)
    elif told.event == "PermissionAsked":
        # One published again while it is kept, as after a reload, keeps its age.
        after.setdefault(
            told.ask_id,
            PermissionAsk(
                agent_id=told.delegate, asked_at=told.last_activity_at or utc_now()
            ),
        )
    return after


def _known_parents(
    learned: SubagentParents, *sources: HookRecord | None
) -> dict[str, SubagentParent]:
    """Every parent the event's publisher ``learned`` or one of ``sources`` keeps.

    A sub-agent's parent never changes, so what a record already keeps
    stands, the first of ``sources`` first.
    """
    known = dict(learned)
    for source in reversed(sources):
        if source is not None:
            known |= source.subagent_parents
    return known


def _prompts_left(record: HookRecord, agents: Collection[str]) -> dict[str, list[Any]]:
    """The prompts ``record`` keeps, without those of the sub-agents it unlists.

    ``agents`` are the ones it goes on listing. One it had already unlisted
    keeps the prompts of the starts whose ends are still to come.
    """
    return {
        agent: prompts
        for agent, prompts in record.subagent_prompts.items()
        if agent in agents or agent not in record.live_subagents
    }


def _start_prompts(
    current: HookRecord,
    hosts: SubagentHosts,
    *sources: HookRecord | None,
    adopted: Mapping[str, list[Any]] | None = None,
) -> dict[str, list[Any]]:
    """The prompts to keep of sub-agents' starts, once ``current`` leaves ``hosts`` listed.

    Each sub-agent's come from the first of ``sources`` that keeps any for it,
    or else from ``adopted``. A ``SubagentStart`` adds the prompt it names as
    the latest. An end that unlists the sub-agent is that of its latest start,
    so the prompts of earlier starts stay: their ends may still arrive, after
    another start has listed it again (ADR 0192).
    """
    agent = current.delegate
    ended = agent is not None and agent not in hosts and ends_subagent(current)
    prompts = {agent: starts for agent, starts in (adopted or {}).items() if starts}
    for source in reversed(sources):
        if source is not None:
            prompts |= _prompts_left(source, {*hosts, agent} if ended else hosts)
    if agent is not None and current.event == "SubagentStart":
        if current.prompt_id is not None:
            prompts[agent] = _latest_prompt(prompts.get(agent, []), current.prompt_id)
    elif agent is not None and ended and agent in prompts:
        listed = any(
            source is not None and agent in source.live_subagents for source in sources
        )
        left = prompts.pop(agent)
        left = [
            prompt
            for prompt in (left[:-1] if listed else left)
            if prompt != current.prompt_id
        ]
        if left:
            prompts[agent] = left
    unlisted = [kept for kept in prompts if kept not in hosts]
    for surplus in unlisted[:-PROMPTS_KEPT]:
        del prompts[surplus]
    return prompts


def _latest_prompt(prompts: list[Any], prompt: object) -> list[Any]:
    """``prompts`` with ``prompt`` as the latest, keeping no more than the limit."""
    return [*(kept for kept in prompts if kept != prompt), prompt][-PROMPTS_KEPT:]


def _retained_subagents(
    ending: HookRecord,
    previous: HookRecord | None,
    seed: HookRecord | None,
    gone_hosts: Collection[ProcessKey],
    left_behind: Iterable[HookRecord] = (),
) -> SubagentHosts:
    """The sub-agents a ``SessionEnd`` keeps listed in its ended record (ADR 0095).

    A session's end does not end the sub-agents it delegated to: a Codex
    thread the daemon unloads leaves its worker running. They stay listed
    until their ``SubagentStop``, or until the Host Process running them is
    gone, so an end given to no process keeps only those tagged with one,
    readably or not: nothing would ever clear the others (ADR 0225, ADR
    0230). They are those the session's records of that process list, with
    the process each runs in (ADR 0107). The previous record that the end was accepted beside is the
    ending process's even when it names no Host Process, since nothing says
    another runs the session (ADR 0132). So are those of the ``left_behind``
    records in other stores that the end speaks for, which the publisher then
    removes (ADR 0205).
    """
    sources = list(left_behind)
    if previous is not None and not names_another_process(previous, ending):
        sources.append(previous)
    if seed is not None and _same_host_process(seed, ending):
        sources.append(seed)
    kept: SubagentHosts = {}
    for record in sources:
        listed = _carried_by_host(ending, subagent_hosts(record), gone_hosts)
        kept = _joined(listed, kept)
    if ending.session_process is None:
        return {agent: host for agent, host in kept.items() if host is not None}
    return kept


def last_session_start_at(
    current: HookRecord, previous: HookRecord | None
) -> str | None:
    """When this store last saw the session begin an incarnation.

    Set by the session's own ``SessionStart`` and carried, like the turn
    clock, from the same store's previous record of the identity.
    """
    if current.event == "SessionStart" and not is_child_record(current):
        return current.last_activity_at
    return None if previous is None else previous.last_session_start_at


def session_start_kind(current: HookRecord) -> SessionStartKind | None:
    """What a session's ``SessionStart`` says its Host Process did, by its ``source``.

    The one place a ``SessionStart``'s ``source`` is read: a compaction goes
    on with the session it names (ADR 0100), and a Conversation Switch moves
    its Host Process on from another session (ADR 0101). Any other source,
    no source, and a Sub-agent's event say neither.
    """
    if current.event != "SessionStart" or is_child_record(current):
        return None
    source: object = current.source
    if source == COMPACTION_SOURCE:
        return "compaction"
    if isinstance(source, str) and source in CONVERSATION_SWITCH_SOURCES:
        return "switch"
    return None


def continues_turn(current: HookRecord, previous: HookRecord) -> bool:
    """Whether a ``SessionStart`` goes on with the turn of the record it follows.

    A compaction's ``SessionStart`` names the live session and the Host
    Process its record names, and begins no turn: an automatic one runs
    inside a turn whose ``Stop`` follows, and a manual Claude Code
    ``/compact`` publishes neither a prompt nor a ``Stop``. No other
    ``SessionStart`` continues the turn: not a Sub-agent's, nor one that
    follows an ended record or a record of another or unnamed Host Process
    (ADR 0100).
    """
    return (
        session_start_kind(current) == "compaction"
        and previous.state in LIVE_STATES
        and _same_named_process(current, previous)
    )


def switched_from(current: HookRecord, ended: HookRecord) -> bool:
    """Whether a ``SessionStart`` switched its Host Process here from ``ended``'s session.

    Claude Code's ``/clear``, ``/resume`` and ``/branch`` end the session
    with a switch ``reason``, then start another session id in the same Host
    Process, and the sub-agents the first session left working go on under
    the second (ADR 0101). Both sides must say so: a Codex daemon's
    ``SessionStart`` ``clear`` follows no end, while a thread it unloads,
    whose worker stays its own, ends with ``reason`` ``other``. A process
    neither record names, another harness, or the same session is no switch.
    """
    reason: object = ended.reason
    return (
        session_start_kind(current) == "switch"
        and ended.ended
        and isinstance(reason, str)
        and reason in CONVERSATION_SWITCH_REASONS
        and ended.harness == current.harness
        and ended.session_id != current.session_id
        and _same_named_process(current, ended)
    )


def arrives_late(
    current: HookRecord, previous: HookRecord | None, seed: HookRecord | None
) -> bool:
    """Whether ``current`` ends a turn the session, or its sub-agent, has moved on from.

    Claude Code goes on without waiting for an ``Interrupt`` or
    ``StopFailure`` hook, so what followed the turn it ends can be stored
    first. The session's freshest record says so: ``seed``, from another store,
    or else ``previous``. A seed of another Host Process says nothing of this
    one's turns. Only a prompt the record holds as overtaken, or as that of an
    earlier start of the sub-agent the event names, makes the event late. Any
    other prompt, or none, as in Codex's ``Interrupt``, ends the turn it finds,
    so neither a session nor a sub-agent is left working by a prompt Dashpot
    never saw (ADR 0162, ADR 0192).
    """
    prompt: object = current.prompt_id
    moved = seed is not None and not names_another_process(current, seed)
    record = seed if moved else previous
    if current.event not in CUT_SHORT_EVENTS or prompt is None or record is None:
        return False
    agent = current.delegate
    if agent is None:
        return prompt in record.overtaken_prompt_ids
    starts = record.subagent_prompts.get(agent, [])
    return prompt in (starts[:-1] if agent in record.live_subagents else starts)


def ends_turn_of_no_live_session(
    current: HookRecord, *records: HookRecord | None
) -> bool:
    """Whether ``current`` ends a turn of a session none of ``records`` holds as live.

    A turn's end lists no session: ``/clear`` straight after Esc ends the
    session before the turn's ``Interrupt`` is stored, and nothing the session
    publishes later could clear a record made of it. Only an event that names
    its prompt, as Claude Code's does, is known to arrive so late (ADR 0192).
    """
    return (
        current.event in CUT_SHORT_EVENTS
        and current.prompt_id is not None
        and not is_child_record(current)
        and all(record is None or record.ended for record in records)
    )


def refuses_end(ending: HookRecord, previous: HookRecord) -> bool:
    """Whether ``previous`` shows a ``SessionEnd`` to be another process's, or stale.

    Only another named Host Process, or a newer record, refuses an end: a side
    that names none is no evidence (ADR 0132). Nor is a newer record that a
    cut-short turn of the same process left, unless the session started again
    after the end: Claude Code runs the hooks of ``/clear`` and of the turn
    before it side by side, so the turn's event can be stamped after the end
    and stored before it (ADR 0192).
    """
    if names_another_process(previous, ending):
        return True
    ended_at = observed_instant(ending.last_activity_at)
    if (
        previous.event in CUT_SHORT_EVENTS
        and previous.prompt_id is not None
        and _same_named_process(ending, previous)
        and observed_instant(previous.last_session_start_at) <= ended_at
    ):
        return False
    return observed_instant(previous.last_activity_at) > ended_at


def _prompts(current: HookRecord, previous: HookRecord | None) -> dict[str, object]:
    """The prompt of the session's latest turn, and those of the turns it overtook.

    The session's own ``UserPromptSubmit`` begins a turn, whether or not it
    names its prompt. A prompt queued behind a running turn is announced under
    that turn's own and then runs under one nothing announced, so the first of
    its tool's events, or its end, to name another prompt tells of it. A turn
    overtakes the one it finds running under another prompt, whose end may
    still arrive, even after the new turn has ended. One of another Host
    Process it does not: only the process that goes on past a turn can leave
    its end late. A tool's event of a turn already overtaken does not make it
    the running one again (ADR 0192).
    """
    latest = None if previous is None else previous.prompt_id
    overtaken = [] if previous is None else previous.overtaken_prompt_ids
    running = previous is not None and previous.turn_started_at is not None
    named: object = current.prompt_id
    if is_child_record(current) or not (
        current.event == "UserPromptSubmit"
        or (current.event in TURN_ENDS and named is not None)
        or (
            current.event == "PostToolUse"
            and named is not None
            and not (running and named in overtaken)
        )
    ):
        return {"prompt_id": latest, "overtaken_prompt_ids": overtaken}
    if (
        running
        and latest is not None
        and previous is not None
        and not names_another_process(current, previous)
    ):
        overtaken = _latest_prompt(overtaken, latest)
    return {
        "prompt_id": named,
        "overtaken_prompt_ids": [prompt for prompt in overtaken if prompt != named],
    }


def _turn_ids(
    current: HookRecord, previous: HookRecord | None, started: str | None
) -> dict[str, object]:
    """The turn a report began, while it runs, and the turn that last ended.

    ``started`` is the turn clock this event leaves. A prompt that joins the
    reported turn leaves it reported, and any other prompt begins a turn of its
    own. A tool call that starts the clock tells of a turn no prompt announced,
    as a report does: Codex runs its hook beside the report's, so either may be
    stored first (ADR 0226).
    """
    reported = None if previous is None else previous.reported_turn_id
    ended = None if previous is None else previous.ended_turn_id
    if not is_child_record(current):
        turn: object = current.turn_id
        if current.event == "UserPromptSubmit" and turn != reported:
            reported = None
        if current.event == "PostToolUse" and (
            previous is None or previous.turn_started_at is None
        ):
            reported = turn if isinstance(turn, str) else None
        if current.event in TURN_ENDS and isinstance(turn, str):
            ended = turn
    return {
        "reported_turn_id": None if started is None else reported,
        "ended_turn_id": ended,
    }


def carried_state(current: HookRecord, previous: HookRecord | None) -> StoredState:
    """The base state a record starts from before its sub-agents are reconciled.

    A Sub-agent's own events (its prompt, tool calls, or an end of its own)
    say nothing about its parent's turn, so the parent keeps the state its
    previous record held; only the sub-agent boundaries change it (ADR 0016).
    A child-scoped event never ends its parent. Nor does an answer to a
    permission ask say anything of a turn (ADR 0219). A session's own
    ``SessionStart`` begins no turn, so it waits (ADR 0106), save a
    compaction's. That keeps the main turn's state: running while the
    previous record's turn clock runs, and waiting otherwise. A compaction
    with no live record of its Host Process to follow reads running, as an
    automatic one inside a turn would (ADR 0100).
    """
    if previous is not None and continues_turn(current, previous):
        # The recorded state counts the sub-agents too; only the turn clock
        # says whether the main turn itself was in flight.
        return "running" if previous.turn_started_at is not None else "waiting"
    if session_start_kind(current) == "compaction":
        return "running"
    if current.event != "PermissionReplied" and (
        not is_child_record(current)
        or current.event in SUBAGENT_EVENTS
        or ends_subagent(current)
    ):
        return current.state
    # A parent record whose state cannot be read is taken as busy: its
    # Sub-agent is evidently at work.
    recorded = None if previous is None else previous.state
    return recorded if recorded is not None and recorded in LIVE_STATES else "running"


def observed_state(current: HookRecord) -> StoredState:
    """The state to store once the session's live sub-agents are accounted for.

    A main turn that stops while a sub-agent it delegated to is still working
    leaves the session running; a sub-agent stopping while the main turn is
    still in flight leaves it running too. So does an open permission ask,
    which a turn waits on: a session that arrives in another Project with one
    is in the middle of that turn (ADR 0219).
    """
    if current.state == "waiting" and (
        current.live_subagents or current.permission_asks
    ):
        return "running"
    if ends_subagent(current) and current.turn_started_at:
        return "running"
    return current.state


def _same_host_process(one: HookRecord, other: HookRecord) -> bool:
    """Whether two hook records name the same Host Process: its pid and start time.

    The parent and the argument vector are what a process was observed with,
    not its identity (ADR 0067): a Codex daemon that a terminal autostarted
    is reparented when that terminal exits and still serves the same
    sessions. Two records without a process match, as do two whose process
    cannot be read; a process on one side only never matches.
    """
    return _same_process(one.session_process, other.session_process)


def _same_process(
    first: SessionProcessRecord | None, second: SessionProcessRecord | None
) -> bool:
    """Whether two recorded Host Processes are the same one, or both unnamed."""
    if first is None or second is None:
        return first is None and second is None
    return first.identity.key == second.identity.key


def names_another_process(one: HookRecord, other: HookRecord) -> bool:
    """Whether two hook records each name a Host Process, and not the same one.

    A record that names none, as a hook whose ancestry probe failed leaves,
    is no evidence of another process (ADR 0132).
    """
    return (
        one.session_process is not None
        and other.session_process is not None
        and not _same_host_process(one, other)
    )


def _speaking_for(record: HookRecord, previous: HookRecord) -> HookRecord:
    """``record`` naming the Host Process ``previous`` names, and its observability."""
    return record.model_copy(
        update={
            "session_process": previous.session_process,
            "session_process_unobservable": previous.session_process_unobservable,
        }
    )


def _ending_record(ending: HookRecord, previous: HookRecord | None) -> HookRecord:
    """``ending`` naming the Host Process ``previous`` names, when it names none itself.

    An end accepted beside a named process is that process's end, so an
    ended record it keeps for its sub-agents waits on that process rather
    than on one nothing can observe (ADR 0132).
    """
    if (
        previous is None
        or ending.session_process is not None
        or previous.session_process is None
    ):
        return ending
    return _speaking_for(ending, previous)


def _same_named_process(current: HookRecord, previous: HookRecord) -> bool:
    """Whether an event names a Host Process, and the one ``previous`` names.

    A session whose process cannot be named might have restarted unseen, so
    its sub-agents are never taken to have survived its ``SessionStart``.
    """
    return current.session_process is not None and _same_host_process(current, previous)


@dataclass(frozen=True, slots=True)
class HookRecordWrite:
    """Where the store published one hook event, and the state it stored.

    ``state`` is the state the session's record was left in, which may differ
    from the one the event maps to. It is ``ended`` when the event
    ended the session, whether its record was removed or kept for its
    sub-agents, and when a sub-agent's boundary changed or removed such a
    kept record (ADR 0095); None when the store kept nothing of the event.
    ``late`` says that was because the event ends a turn that the session, or
    its sub-agent, has moved on from, or whose session has ended (ADR 0192).
    ``ended_by`` is the Host Process an accepted ``SessionEnd`` was given to:
    the one it names, else the one the previous record named (ADR 0132).
    ``accounted`` are the sub-agents listed by the records in other stores the
    end speaks for, each kept here unless its Host Process is gone (ADR 0205).
    """

    path: Path
    state: HookRecordState | None
    late: bool = False
    ended_by: ProcessKey | None = None
    accounted: frozenset[str] = frozenset()


class HookRecordStore(LockedRecordStore):
    """Own the lifecycle of hook Agent Session records in one directory.

    Events are published atomically, a graceful ``SessionEnd`` removes the
    session's record, or keeps it ended for the sub-agents it still lists
    (ADR 0095), and confirmed stale records can be pruned without racing a
    concurrent hook write. A Project-local store names its
    ``checkout`` (see ``project_session_store``). Every record is derived as
    a ``HookRecord`` and becomes its stored JSON object only when written.
    """

    def __init__(self, directory: Path, *, checkout: Path | None = None) -> None:
        super().__init__(
            directory,
            SESSION_ID,
            "hook sessionId contains unsupported characters",
            checkout=checkout,
        )

    @override
    def replace(self, key: str, record: dict[str, Any]) -> None:
        """Replace the key's record, keeping no Host Process's command line.

        Every write to a hook store passes here, a rewrite in place included,
        so a record an older Dashpot wrote loses its command lines at the
        first one (ADR 0239).
        """
        super().replace(key, _without_command_lines(record))

    def refusing_record(self, ending: HookRecord) -> HookRecord | None:
        """The record for which this store would refuse the ``SessionEnd`` ``ending``, if any.

        Nothing is written or locked, so the publisher can ask before it
        reconciles anything, and ``write`` decides again, by the same rule,
        under its lock. A record that cannot be read is no evidence against
        the end; the write then fails as it does for any event (ADR 0205).
        """
        try:
            _key, stored = self._stored(ending)
        except (OSError, ValueError, HookRecordError):
            return None
        previous = _readable(stored)
        refused = previous is not None and refuses_end(ending, previous)
        return previous if refused else None

    def _stored(self, record: HookRecord) -> tuple[str, dict[str, Any] | None]:
        """The key ``record``'s identity is stored under here, and what is stored there.

        Raises ``ValueError`` when another identity's record holds the key.
        """
        session_id, harness = record.session_id, record.harness
        # The store keeps what a harness published; a record naming an
        # unsupported harness is refused by the read model, as a diagnostic.
        native_key = (harness, session_id)
        scoped_key = session_storage_key(harness, session_id)
        scoped = self._read(self.record_path(scoped_key))
        legacy = self._read(self.record_path(session_id))
        if scoped is not None:
            key, stored = scoped_key, scoped
        elif (
            legacy is None
            or (legacy.get("harness"), legacy.get("sessionId")) == native_key
        ):
            key, stored = session_id, legacy
        else:
            key, stored = scoped_key, None
        if (
            stored is not None
            and (stored.get("harness"), stored.get("sessionId")) != native_key
        ):
            raise ValueError(
                "hook destination is occupied by another Agent Session Identity"
            )
        return key, stored

    def write(
        self,
        record: HookRecord,
        *,
        seed: HookRecord | None = None,
        adopted: Mapping[str, list[Any]] | None = None,
        gone_hosts: Collection[ProcessKey] = (),
        left_behind: Iterable[HookRecord] = (),
        parents: SubagentParents | None = None,
    ) -> HookRecordWrite:
        """Publish one native identity without overwriting another harness.

        ``seed`` is the session's freshest record in another store, when the
        publisher found one: a session-scoped event of the same Host Process
        that moves the session's freshest record here derives its live
        sub-agents and turn clock from it rather than from an older record of
        this store, so a move never forgets a live Sub-agent (ADR 0067). Of
        that older record it keeps the sub-agents another process runs, of
        which the seed says nothing (ADR 0230). A
        child-scoped event instead keeps this store's previous record's
        location, never ends it, and writes nothing but a sub-agent's start
        where there is no record. A ``SessionEnd`` keeps nothing when the
        previous record is newer, save one a cut-short turn's event left
        (ADR 0192), or names a different Host Process from the one the end
        names. Where only one of the two names a process, as when
        a hook's ancestry probe failed, the end is accepted as that process's
        (ADR 0132). A ``SessionEnd`` whose session still lists
        live sub-agents keeps them in an ended record of its Host Process,
        which only their boundaries change and which a ``SessionStart`` of
        that process carries on (ADR 0095), as it carries a live record's
        (ADR 0097). ``adopted`` names the sub-agents a Conversation Switch's
        ``SessionStart`` takes over from the session its Host Process switched
        from (ADR 0101), each with the prompts that session's record keeps of
        its starts; the record lists them beside its own.
        ``gone_hosts`` are the Host Processes, other than the event's, that
        the publisher found gone among those running the sub-agents the
        session's records list: a sub-agent of one of them goes, and one of
        any other process stays listed, tagged with its process (ADR 0107).
        ``left_behind`` are the session's older records in other stores, of
        which an end given to a Host Process keeps the sub-agents of those
        naming that process or none: the publisher then removes them (ADR
        0205). ``parents`` are the parents of sub-agents the publisher knows,
        read before this store takes its locks; the record keeps those that
        trace a sub-agent it lists (ADR 0209).
        The result names the state the record was stored with, which a
        caller reports rather than the state the event maps to. A previous record
        whose identity this store cannot read is no evidence, and the event
        replaces it. The late end of a turn Claude Code cut short changes
        nothing here, whether the session has moved on from that turn or has
        ended with it (ADR 0192). An ask whose harness names no asker, and a
        turn report, change only the asks or the turn of a live record of
        their Host Process (ADR 0223, ADR 0226).
        """
        learned = parents or {}
        with self.locked_identity(record.session_id, record.harness):
            key, stored = self._stored(record)
            previous = _readable(stored)
            unreadable = stored is not None and previous is None
            destination = self.record_path(key)
            child = is_child_record(record)
            if tells_only_of_asks(record) or tells_only_of_turn(record):
                if (
                    previous is None
                    or previous.ended
                    or names_another_process(record, previous)
                ):
                    # No session is live here for the event to tell of.
                    return HookRecordWrite(destination, None)
                tell = _with_turn_told if tells_only_of_turn(record) else _with_ask_told
                told = tell(previous, record)
                if told != previous:
                    self._replace(key, told)
                return HookRecordWrite(destination, told.lifecycle_state)
            if record.ended and not child:
                if previous is not None and refuses_end(record, previous):
                    return HookRecordWrite(destination, None)
                ending = _ending_record(record, previous)
                spoken_for = [
                    item
                    for item in left_behind
                    if ending.session_process is not None
                    and not names_another_process(item, ending)
                ]
                retained = _retained_subagents(
                    ending, previous, seed, gone_hosts, spoken_for
                )
                if retained:
                    prompts = _start_prompts(
                        ending, retained, previous, seed, *spoken_for
                    )
                    known = _known_parents(learned, previous, seed, *spoken_for)
                    self._replace(key, _with_listing(ending, retained, prompts, known))
                else:
                    destination.unlink(missing_ok=True)
                return HookRecordWrite(
                    destination,
                    "ended",
                    ended_by=ending.process_key,
                    accounted=frozenset(
                        agent for item in spoken_for for agent in item.live_subagents
                    ),
                )
            if (
                child
                and previous is not None
                and previous.ended
                and not previous.live_subagents
            ):
                # A retired record is as good as removed to a Sub-agent's
                # event: it is left for observation alone (ADR 0230).
                previous = None
            ended_elsewhere: HookRecord | None = None
            if (
                previous is not None
                and previous.ended
                and not _same_host_process(previous, record)
                and not (
                    record.delegate is not None
                    and may_host_subagent(
                        previous, record.delegate, record.session_process
                    )
                )
            ):
                # An ended record another Host Process kept for its sub-agents
                # says nothing about this one's session (ADR 0095), save the
                # sub-agents it lists by the process each runs in: a child's
                # event of one this process runs, or may run, is that agent's
                # (ADR 0107, ADR 0225).
                ended_elsewhere, previous = previous, None
            if arrives_late(record, previous, seed) or (
                # A record this store cannot read is no evidence of an end.
                not unreadable and ends_turn_of_no_live_session(record, previous, seed)
            ):
                return HookRecordWrite(destination, None, late=True)
            if child and previous is not None and previous.ended:
                # Only the sub-agent boundaries change a retained record: none
                # of its sub-agents' events revives the ended session.
                hosts = _crossing_boundary(record, subagent_hosts(previous))
                prompts = _start_prompts(record, hosts, previous)
                remaining = _with_listing(
                    previous, hosts, prompts, _known_parents(learned, previous)
                )
                if not hosts:
                    self._retire_emptied(key, stored_document(remaining))
                elif remaining != previous:
                    self._replace(key, remaining)
                else:
                    # The record is as it was: the store kept nothing.
                    return HookRecordWrite(destination, None)
                return HookRecordWrite(destination, "ended")
            if previous is None and (
                record.event == "PermissionReplied"
                or (child and record.event != "SubagentStart")
            ):
                # With no parent record here, only a starting Sub-agent has
                # anything to say: it is live. Any other Sub-agent event would
                # invent a parent at the Sub-agent's location (ADR 0067), and
                # a stop has no live set to leave: one arriving after its
                # parent's SessionEnd would list the ended session as waiting
                # for as long as a shared Host Process lives. Nor does an
                # answer say anything to a store that never took its ask.
                return HookRecordWrite(destination, None)
            current = record
            origin = previous
            if child and previous is not None:
                # A Sub-agent's event never places or routes its parent, nor
                # makes its record older: one stamped before its parent moved
                # here but written after would let the record left behind
                # read as the freshest again.
                current = current.model_copy(
                    update={
                        "cwd": previous.cwd,
                        "repository_root": previous.repository_root,
                        "branch": previous.branch,
                        "last_activity_at": max(
                            current.last_activity_at,
                            previous.last_activity_at,
                            key=observed_instant,
                        ),
                    }
                )
            elif (
                seed is not None
                # Another process's sub-agents and turn are not this one's. A
                # SessionStart seeds too, so a session that came back here
                # without a hook carries what it lists now (ADR 0097).
                and _same_named_process(current, seed)
                and observed_instant(seed.last_activity_at)
                > observed_instant(
                    None if previous is None else previous.last_activity_at
                )
            ):
                origin = seed
            # A child-scoped event's origin is this store's previous record;
            # a compaction's state follows the record it carries from.
            current = current.model_copy(
                update={"state": carried_state(current, origin)}
            )
            hosts = _carried_subagents(current, origin, gone_hosts)
            ended = (
                previous if previous is not None and previous.ended else ended_elsewhere
            )
            # A follow-up call lists only a sub-agent the carried record did not.
            called = current.follow_up
            if origin is not None and called in origin.live_subagents:
                called = None
            if ended is not None:
                # The session goes on in the Host Process that kept its ended
                # record's sub-agents, which may still be working, even where
                # a fresher record elsewhere seeded this one; an ended record
                # of another process keeps those of a process still running
                # (ADR 0107).
                hosts = _joined(
                    hosts,
                    _carried_by_host(current, subagent_hosts(ended), gone_hosts),
                    followed_up=called,
                )
            starts = dict(adopted or {})
            if origin is seed and previous is not None:
                # The fresher record that seeds this one may never have listed
                # a sub-agent that only the record replaced here does.
                others = _carried_from_replaced(current, previous, gone_hosts)
                hosts = _joined(hosts, others, followed_up=called)
                kept = previous.subagent_prompts
                starts = {agent: kept.get(agent, []) for agent in others} | starts
            if not child:
                hosts.update(dict.fromkeys(adopted or (), current.session_process))
            elif (
                previous is not None
                and previous.session_process is not None
                and not _same_host_process(previous, current)
            ):
                # A sub-agent another Host Process runs speaks for itself,
                # not for its session's process: the record keeps naming the
                # process its session's own events named (ADR 0107).
                current = _speaking_for(current, previous)
            prompts = _start_prompts(current, hosts, origin, ended, adopted=starts)
            known = _known_parents(learned, origin, ended, previous)
            current = _with_listing(current, hosts, prompts, known)
            started = turn_started_at(current, origin)
            current = current.model_copy(
                update={
                    "turn_started_at": started,
                    **_prompts(current, origin),
                    **_turn_ids(current, origin, started),
                    "last_session_start_at": last_session_start_at(current, previous),
                    "permission_asks": _open_asks(current, origin),
                    "background_commands": _commands_waited_on(current, origin),
                }
            )
            current = current.model_copy(update={"state": observed_state(current)})
            self._replace(key, current)
            return HookRecordWrite(destination, current.lifecycle_state)

    @contextmanager
    def locked_identity(
        self, session_id: str, harness: str, *, create: bool = True
    ) -> Generator[bool]:
        """Hold both record locks of one Agent Session Identity, in sorted key order.

        A record of the identity is named by its plain session id or by its
        harness-scoped key, and a writer may move it from one to the other,
        so every path that reads a record of the identity, decides, and
        writes or removes it takes both locks, and none can act on a record
        another has just changed. Yields whether the locks are held: a
        conditional change (``create`` false) never creates the store's
        directory, and finds nothing to change where it is gone.
        """
        keys = sorted(set(_identity_keys(session_id, harness)))
        with ExitStack() as stack:
            for key in keys:
                if not stack.enter_context(self.locked(key, create=create)):
                    yield False
                    return
            yield True

    def release_subagents(
        self,
        key: str,
        agents: Iterable[str],
        by: HookRecord,
        *,
        session_id: str,
    ) -> bool:
        """Stop listing ``agents`` in the ended record ``key``, if ``by``'s Host Process kept it.

        A sub-agent an ended record keeps (ADR 0095) leaves it once it stops,
        whichever of its Host Process's sessions reports the stop, or once a
        Conversation Switch has listed it on the session that now runs it
        (ADR 0101). The record is re-read under its lock: a live record, one
        of another harness or Host Process, or one already rid of them, is
        left as it is, and an ended record left listing none goes, unless it
        names no Host Process (ADR 0230). Returns whether the record changed. ``session_id`` is the session whose
        record ``key`` names, which may be another session of ``by``'s Host
        Process.
        """
        return self._release(key, agents, by, "ended", session_id)

    def release_left_behind(
        self, key: str, agents: Iterable[str], by: HookRecord
    ) -> bool:
        """Stop listing ``agents`` in the live record ``key`` ``by``'s session left.

        A session that moves to another Worktree carries its sub-agents to
        the record it moves to, and the record it left keeps listing them;
        once a sub-agent stops, that record lets it go too (ADR 0102). The
        record is re-read under its lock, and only one of ``by``'s own
        session, harness and Host Process that is not ended changes. Only its
        list changes: its state, turn clock and stamp stay, so it never reads
        as fresher than the record the session moved to, and it stays when
        it lists none. Returns whether the record changed.
        """
        return self._release(key, agents, by, "left-behind", by.session_id)

    def _release(
        self,
        key: str,
        agents: Iterable[str],
        by: HookRecord,
        kind: ReleasedRecord,
        session_id: str,
    ) -> bool:
        """Remove ``agents`` from record ``key`` under its identity's locks, if it is ``kind``.

        An ``ended`` record may be any session's, and is retired once it
        lists none (``_retire_emptied``); a ``left-behind`` record is a live one of ``by``'s own session,
        and stays. Either names ``by``'s harness, and only the agents it
        lists as run by ``by``'s Host Process leave it: those of a record
        naming that process, and those tagged with it (ADR 0107). One whose
        process is recorded unreadably leaves it only at its own stop, from
        whichever process that comes (ADR 0225). A sub-agent's own stop that
        names no process takes it from a record of its session that names
        none either, whichever process runs it (ADR 0230). ``key``
        must be one of the names of ``session_id``'s record of that harness,
        so the locks taken are those every other writer of it takes. A
        record this store cannot read is left as it is.
        """
        released = set(agents)
        destination = self.record_path(key)
        if key not in _identity_keys(session_id, by.harness):
            return False
        with self.locked_identity(session_id, by.harness, create=False) as held:
            if not held:
                return False
            try:
                previous = _readable(self._read(destination))
            except (HookRecordError, ValueError):
                return False
            if previous is None:
                return False
            if kind == "ended":
                eligible = previous.ended
            else:
                eligible = not previous.ended and previous.session_id == by.session_id
            if not eligible or previous.harness != by.harness:
                return False
            hosts = subagent_hosts(previous)
            stopped = by.delegate if ends_subagent(by) else None
            unnamed_stop = (
                stopped is not None
                and by.session_process is None
                and previous.session_process is None
                and previous.session_id == by.session_id
            )
            remaining = {
                agent: host
                for agent, host in hosts.items()
                if agent not in released
                or not (
                    unnamed_stop
                    or may_host_subagent(previous, agent, by.session_process)
                    if agent == stopped
                    else hosts_subagent(previous, agent, by.session_process)
                )
            }
            if remaining.keys() == hosts.keys():
                return False
            if not remaining and kind == "ended":
                left = _with_listing(previous, {}, {}, {})
                self._retire_emptied(key, stored_document(left))
            elif previous.subagent_processes:
                prompts = _prompts_left(previous, remaining)
                parents = previous.subagent_parents
                self._replace(key, _with_listing(previous, remaining, prompts, parents))
            else:
                # A record of one Host Process changes only its list.
                self._replace(
                    key,
                    previous.model_copy(
                        update={
                            "live_subagents": [
                                agent
                                for agent in previous.live_subagents
                                if agent in remaining
                            ],
                            "subagent_prompts": _prompts_left(previous, remaining),
                            "subagent_parents": parents_of_listed(
                                remaining, previous.subagent_parents
                            ),
                            "permission_asks": _asks_left(previous, remaining),
                        }
                    ),
                )
            return True

    def forget_subagents(
        self, key: str, agents: Collection[str], *, session_id: str, harness: Harness
    ) -> list[str]:
        """Stop listing ``agents`` in one session's record ``key``, as a person asked.

        Whatever the record's state and whichever Host Process runs them, the
        record is re-read under its identity's locks, so a hook's concurrent
        update is kept, and is changed as the JSON object it is, so every
        other field stays as it was written, one this Dashpot cannot read
        included. An ended record left listing none is retired as its last
        ``SubagentStop`` would retire it. A record that read running only for
        these sub-agents waits, since no stop will say so. Their start
        prompts stay: the ends of those starts have not come, and one that
        does must not end a later start (ADR 0192). Returns the sub-agents it
        forgot, in the order the record listed them; one it does not list is
        none of them. Raises ``HookRecordError`` or ``ValueError`` for a
        record that cannot be read.
        """
        destination = self.record_path(key)
        with self.locked_identity(session_id, harness, create=False) as held:
            stored = self._read(destination) if held else None
            if stored is None:
                return []
            record = _readable(stored)
            if record is None:
                raise HookRecordError("its fields cannot be read")
            if (record.harness, record.session_id) != (harness, session_id):
                return []
            forgotten = [
                agent
                for agent in dict.fromkeys(record.live_subagents)
                if agent in agents
            ]
            if not forgotten:
                return []
            unlist_subagents(stored, forgotten)
            remaining = stored["liveSubagents"]
            if record.ended and not remaining:
                self._retire_emptied(key, stored)
                return forgotten
            if record.permission_asks and not _asks_left(record, remaining):
                stored.pop("permissionAsks", None)
            if (
                not remaining
                and record.state == "running"
                and record.turn_started_at is None
                # The session's own ask still waits in a turn (ADR 0219).
                and not stored.get("permissionAsks")
            ):
                stored["state"] = "waiting"
            self.replace(key, stored)
            return forgotten

    def prune(self, key: str, observed: Mapping[str, Any]) -> bool:
        """Delete the stale record ``key`` only if it still equals ``observed``.

        The conditional re-read under the identity's locks means a record that
        a hook updated between observation and cleanup is kept, and a prune
        never creates the store's directory: a store a Cleanup removed has
        nothing to prune. The comparison is of the stored JSON objects, not
        of their models, which cannot tell an absent field from a null one
        (ADR 0013). The lock files are left for ``prune_lock`` to reclaim on
        a later pass. Returns whether the record was removed.
        """
        return self._change_unchanged(key, observed, self._remove)

    def forget_ended(self, key: str, observed: Mapping[str, Any]) -> bool:
        """Forget every sub-agent the ended record ``key`` lists, as a person asked.

        The record is retired as its last ``SubagentStop`` would retire it,
        and only if it still equals ``observed``, as ``prune`` compares it.
        Returns whether it was.
        """
        emptied = deepcopy(dict(observed))
        unlist_subagents(emptied, tuple(emptied["liveSubagents"]))
        return self._change_unchanged(
            key, observed, lambda name: self._retire_emptied(name, emptied)
        )

    def _retire_emptied(self, key: str, emptied: dict[str, Any]) -> None:
        """Retire the ended record ``key``, which lists no sub-agent any more.

        One that names a Host Process is deleted. One that names none is left
        as ``emptied`` for observation to prune: it may supersede an older
        record that names none either, which its end left in place and which
        would be current again without it (ADR 0230).
        """
        if read_stored_record(emptied).session_process is None:
            self.replace(key, emptied)
        else:
            self._remove(key)

    def _remove(self, key: str) -> None:
        """Delete the record ``key``, if it is there."""
        self.record_path(key).unlink(missing_ok=True)

    def _change_unchanged(
        self, key: str, observed: Mapping[str, Any], change: Callable[[str], None]
    ) -> bool:
        """``change`` the record ``key`` under its locks, if it still equals ``observed``."""
        destination = self.record_path(key)
        # A record without a harness is a Codex one, as ``HookRecord`` reads it.
        session_id = observed.get("sessionId")
        harness = observed.get("harness", "codex")
        if (
            not isinstance(session_id, str)
            or not isinstance(harness, str)
            or key not in _identity_keys(session_id, harness)
        ):
            return False
        with self.locked_identity(session_id, harness, create=False) as held:
            if not held:
                return False
            try:
                current = self._read(destination)
            except (HookRecordError, ValueError):
                return False
            if current is None or current != dict(observed):
                return False
            change(key)
            return True

    def _replace(self, key: str, record: HookRecord) -> None:
        """Write ``record`` as the key's stored JSON object."""
        self.replace(key, stored_document(record))

    @staticmethod
    def _read(path: Path) -> dict[str, Any] | None:
        try:
            raw: Any = json.loads(path.read_text())
        except FileNotFoundError:
            return None
        if not isinstance(raw, dict):
            raise HookRecordError(f"hook record is not an object: {path}")
        return raw


def _session_process(raw: object) -> SessionProcessRecord | None:
    """A raw ``sessionProcess`` value as a record, or ``None`` if malformed."""
    try:
        return SessionProcessRecord.model_validate(raw)
    except ValidationError:
        return None


def _readable(stored: Mapping[str, Any] | None) -> HookRecord | None:
    """A stored record as a ``HookRecord``, or None where there is none it can read."""
    if stored is None:
        return None
    try:
        return read_stored_record(stored)
    except ValueError:
        return None


def _identity_keys(session_id: str, harness: str) -> tuple[str, str]:
    """The two keys a record of one Agent Session Identity may be stored under."""
    return session_id, session_storage_key(harness, session_id)


def project_session_store(worktree: Path) -> HookRecordStore:
    """The Project-local hook store of one Worktree, whose writes keep it out of Git."""
    return HookRecordStore(session_directory(worktree), checkout=worktree)

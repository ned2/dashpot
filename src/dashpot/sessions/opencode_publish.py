"""Translate an OpenCode plugin publication into the shared hook record rules.

Dashpot's OpenCode plugin reports OpenCode v2's own session events, each but
a permission event with its durable sequence, and its own registration and
last cleanup; this module decides what they mean (ADR 0090):

- a root session's creation or fork starts its record, an execution's start
  is a running turn and its end, however it ended, a waiting one; a move is
  its designated location evidence, and its deletion its end;
- a child session, one with a native parent, is a Sub-agent of its root:
  only its executions and its deletion change the root's live Sub-agents,
  and it is never an Agent Session of its own (ADR 0016, ADR 0067);
- a root's publication begins an incarnation, writing ``SessionStart`` first,
  where its hook store holds no record of the session or one that names
  another Host Process; a move does only in the store of another Project it
  takes the session to, which takes over the session's Sub-agents from the
  store it left (ADR 0109);
- a permission ask and its answer are written on the root, a child's as its
  Sub-agent's; OpenCode numbers neither, so they are ordered by the plugin's
  queue alone, and an answer never begins a record or an incarnation: it ends
  its ask and says nothing else of the session (ADR 0219);
- a root session the plugin finds busy when it loads, with no start of its
  own received, is written as an execution's start is, so a turn a restarted
  server resumed reads running (ADR 0218);
- a root's move that no plugin instance received, found once one is set up,
  is written as a move, and as saying nothing of the session's turn (ADR 0244);
- an execution's end that no plugin instance received, a root's or a child's,
  is written as a received one is, where the record still has it running
  (ADR 0251);
- a question whether a root's Agent Run is orphaned writes nothing, and its
  answer is what the plugin is to tell the session's agent (ADR 0265).

A publication is written to the hook store of the Worktree holding its root
session's OpenCode location, under that store's Publisher Record lock, so
the sequence check, the hook record writes and the record's update are one
ordered step. A location outside every Project is not published. The hook
record and Work Store are reached through ``publish_hook_event``, which owns
their rules, save for the marker a Host Process's last cleanup leaves on its
running sessions and the Sub-agents a later publication forgets with it.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import ConfigDict, Field, ValidationError, model_validator

from ..core.git import Git, GitError
from ..core.pydantic import NonEmptyString, PublishedModel
from ..core.record_store import list_records
from ..core.state_paths import ensure_state_directory, is_configured_checkout
from ..core.timestamps import observed_instant
from ..core.worktree_paths import repository_worktrees, same_path
from .harnesses import HookSessionIdentity
from .hook_publish import HookPublication, publish_hook_event
from .hook_records import (
    HookRecord,
    HookRecordStore,
    session_directory,
    subagents_hosted_by,
    unlist_subagents,
)
from .hook_scan import stored_session_records
from .opencode_publisher_records import (
    NO_LIVE_INSTANCE,
    PUBLISHER_KEY,
    PublisherGeneration,
    PublisherStore,
    SessionEntry,
)
from .orphaned_runs import OrphanedRun, orphaned_session_run
from .processes import (
    ProcessIdentity,
    ProcessLookup,
    SessionProcessRecord,
    host_process_lookup,
    observe_agent_ancestry,
)
from .session_matching import session_storage_key

PLUGIN_PROTOCOL = 2
RequestKind = Literal[
    "register",
    "event",
    "busy",
    "ended",
    "moved",
    "gone",
    "unobserved",
    "orphaned",
]
EventType = Literal[
    "session.created",
    "session.forked",
    "session.execution.started",
    "session.execution.succeeded",
    "session.execution.failed",
    "session.execution.interrupted",
    "session.moved",
    "session.deleted",
    "permission.asked",
    "permission.replied",
]
AcknowledgmentResult = Literal["accepted", "stale", "refused", "rejected"]
# OpenCode's own reason words, such as an interruption's ``inactivity``.
NativeReason = str
# What each OpenCode event is written as on a root session, and on the root
# of a child session; ``None`` writes nothing.
TRANSLATION: dict[EventType, tuple[str | None, str | None]] = {
    "session.created": ("SessionStart", None),
    "session.forked": ("SessionStart", None),
    "session.execution.started": ("UserPromptSubmit", "SubagentStart"),
    "session.execution.succeeded": ("Stop", "SubagentStop"),
    "session.execution.failed": ("Stop", "SubagentStop"),
    "session.execution.interrupted": ("Stop", "SubagentStop"),
    "session.moved": ("SessionMoved", None),
    "session.deleted": ("SessionEnd", "SubagentStop"),
    "permission.asked": ("PermissionAsked", "PermissionAsked"),
    "permission.replied": ("PermissionReplied", "PermissionReplied"),
}
PERMISSION_EVENTS: frozenset[EventType] = frozenset(
    {"permission.asked", "permission.replied"}
)
# The hook events of a Sub-agent that name it.
CHILD_EVENTS = frozenset(
    {"SubagentStart", "SubagentStop", "PermissionAsked", "PermissionReplied"}
)
# The Host Processes' registrations recover at most this many sessions.
RECOVERY_LIMIT = 64


class PluginSession(PublishedModel):
    """One OpenCode session a publication is about, as the plugin placed it.

    ``location`` is the OpenCode location of its root session, which routes
    the publication; a move's is the location it left.
    """

    model_config = ConfigDict(extra="forbid")

    id: HookSessionIdentity
    root: HookSessionIdentity
    location: NonEmptyString


class PluginEvent(PublishedModel):
    """One OpenCode session event: its id, type and the session's durable sequence.

    A permission event has no sequence, and names its ask instead.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=128)
    type: EventType
    sequence: int | None = Field(default=None, ge=0)
    request: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._:-]{1,128}$")
    reason: NativeReason | None = Field(
        default=None, pattern=r"^[a-z][a-z0-9_-]{0,63}$"
    )
    # Where a move took its session.
    to: NonEmptyString | None = None

    @model_validator(mode="after")
    def _ordered_or_asking(self) -> Self:
        permission = self.type in PERMISSION_EVENTS
        if permission != (self.request is not None):
            raise ValueError("a permission event, and no other, names its ask")
        if permission != (self.sequence is None):
            raise ValueError("every event but a permission event has a sequence")
        return self


class PluginRequest(PublishedModel):
    """One request from Dashpot's OpenCode plugin to its helper."""

    model_config = ConfigDict(extra="forbid")

    protocol: Literal[2]
    kind: RequestKind
    generation: PublisherGeneration
    pid: int = Field(gt=0)
    deadline_ms: int = Field(gt=0)
    location: NonEmptyString | None = None
    locations: list[NonEmptyString] = Field(default_factory=list, max_length=256)
    session: PluginSession | None = None
    event: PluginEvent | None = None
    # Where a move no instance received took its session.
    to: NonEmptyString | None = None

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.kind == "register" and self.location is None:
            raise ValueError("a registration names its instance's location")
        about_session = {"event", "busy", "ended", "moved", "gone", "orphaned"}
        if self.kind in about_session and self.session is None:
            raise ValueError(f"a publication of kind {self.kind!r} names its session")
        if (
            self.kind in {"busy", "moved", "orphaned"}
            and self.session is not None
            and self.session.id != self.session.root
        ):
            raise ValueError(
                f"a publication of kind {self.kind!r} names a root session"
            )
        if (self.kind == "moved") != (self.to is not None):
            raise ValueError("only a missed move names where it took its session")
        if (self.kind == "event") != (self.event is not None):
            raise ValueError("only an event publication carries an event")
        if self.event is not None and (self.event.type == "session.moved") != (
            self.event.to is not None
        ):
            raise ValueError("only a move names where it took its session")
        return self


def parse_request(raw: str) -> PluginRequest:
    """Validate one plugin request, raising ``ValueError`` with its wire path."""
    try:
        return PluginRequest.model_validate_json(raw)
    except ValidationError as exc:
        error = exc.errors()[0]
        where = ".".join(str(part) for part in error["loc"])
        raise ValueError(f"OpenCode plugin request: {where}: {error['msg']}") from exc


class RecoveredSession(PublishedModel):
    """A root hosted here or listing Sub-agents hosted here, with only those Sub-agents."""

    id: HookSessionIdentity
    subagents: list[HookSessionIdentity] = Field(default_factory=list)


class PluginAcknowledgment(PublishedModel):
    """The helper's answer to one plugin request: the line it prints on stdout."""

    result: AcknowledgmentResult
    reason: str | None = None
    sessions: list[RecoveredSession] | None = None
    # What the plugin is to tell the session's agent, as OpenCode's own input.
    context: str | None = None

    def wire(self) -> str:
        """The acknowledgment as the plugin reads it: only the fields it was given."""
        return self.model_dump_json(by_alias=True, exclude_unset=True)


@dataclass(frozen=True, slots=True)
class OpenCodeOutcome:
    """What one plugin request did: its acknowledgment and hook publications.

    ``written`` names the shared hook events in the order they were written.
    ``orphaned`` is the Orphaned Agent Run the session's agent is to be told
    of, left as it was.
    """

    acknowledgment: PluginAcknowledgment
    publications: tuple[HookPublication, ...] = ()
    written: tuple[str, ...] = ()
    orphaned: OrphanedRun | None = None

    @property
    def result(self) -> AcknowledgmentResult:
        return self.acknowledgment.result


def _acknowledge(
    result: AcknowledgmentResult,
    reason: str | None = None,
    publications: tuple[HookPublication, ...] = (),
    written: tuple[str, ...] = (),
    **fields: object,
) -> OpenCodeOutcome:
    if reason is not None:
        fields["reason"] = reason
    acknowledgment = PluginAcknowledgment.model_validate({"result": result, **fields})
    return OpenCodeOutcome(acknowledgment, publications, written)


def corroborate_host_process(
    request: PluginRequest, lookup: ProcessLookup
) -> ProcessIdentity | str:
    """The Host Process the helper runs under, or why it is not the one the plugin named.

    The plugin starts the helper itself, so the nearest OpenCode process in
    the helper's ancestry is the server it runs in, and its pid must be the
    one the plugin reported; the process's start time then names the Host
    Process in every record, which a reused pid cannot imitate.
    """
    ancestry = observe_agent_ancestry(lookup, harness="opencode")
    if ancestry.located is None:
        return ancestry.unobservable_reason or "host-process-not-found"
    _harness, host = ancestry.located
    if host.pid != request.pid:
        return "host-process-not-corroborated"
    return host


def publish_opencode(
    request: PluginRequest, lookup: ProcessLookup = host_process_lookup
) -> OpenCodeOutcome:
    """Apply one plugin request from the Host Process that ran its helper."""
    host = corroborate_host_process(request, lookup)
    if not isinstance(host, ProcessIdentity):
        return _acknowledge("rejected", host)
    if request.kind == "register":
        return _register(request, host)
    if request.kind == "unobserved":
        return _unobserved(request, host)
    if request.kind == "moved":
        return _missed_move(request, host, lookup)
    if request.kind == "orphaned":
        return _find_orphaned(request, lookup)
    return _publish(request, host, lookup)


@dataclass(frozen=True, slots=True)
class Place:
    """The Worktree of a configured Project holding an OpenCode location."""

    worktree: Path

    @property
    def store(self) -> Path:
        return session_directory(self.worktree)

    def holds_repository_of(self, other: Place) -> bool:
        """Whether ``other`` is a Worktree of this one's Git Repository."""
        try:
            worktrees = repository_worktrees(self.worktree, Git(self.worktree, 2))
        except (GitError, OSError):
            return False
        return any(same_path(worktree, other.worktree) for worktree in worktrees)


def place_of(location: Path) -> Place | None:
    """The configured Project Worktree holding ``location``; ``None`` outside every Project."""
    try:
        root = Git(location, timeout=2).maybe("rev-parse", "--show-toplevel")
    except GitError:
        return None
    if not root or not is_configured_checkout(Path(root)):
        return None
    return Place(Path(root))


def _location(raw: str) -> Path:
    return Path(raw).expanduser().resolve()


def _register(request: PluginRequest, host: ProcessIdentity) -> OpenCodeOutcome:
    """Accept a registration, returning the root sessions to recover there.

    They are roots its location's store records on this Host Process, or
    listing Sub-agents it hosts. Only this process's Sub-agents are offered,
    which the plugin reads back from OpenCode to repair a deletion no live
    instance received (ADR 0107).
    """
    place = None if request.location is None else place_of(_location(request.location))
    if place is None:
        return _acknowledge("accepted", sessions=[])
    sessions: list[RecoveredSession] = []
    for record in _opencode_roots(place.store):
        subagents = subagents_hosted_by(record, SessionProcessRecord.of(host))
        process = record.session_process
        if subagents or (process is not None and process.identity.key == host.key):
            sessions.append(RecoveredSession(id=record.session_id, subagents=subagents))
    return _acknowledge("accepted", sessions=sessions[:RECOVERY_LIMIT])


def _find_orphaned(request: PluginRequest, lookup: ProcessLookup) -> OpenCodeOutcome:
    """Find the Orphaned Agent Run a root is to be told of, writing nothing (ADR 0265)."""
    if request.session is None:
        # Unreachable past validation, which requires it here.
        return _acknowledge("rejected", "incomplete-publication")
    place = place_of(_location(request.session.location))
    if place is None:
        return _acknowledge("refused", "outside-project")
    try:
        worktrees = repository_worktrees(place.worktree, Git(place.worktree, 2))
    except (GitError, OSError):
        return _acknowledge("accepted")
    orphaned = orphaned_session_run("opencode", request.session.root, worktrees, lookup)
    return replace(_acknowledge("accepted"), orphaned=orphaned)


def _opencode_roots(store: Path) -> Iterator[HookRecord]:
    """Every readable root OpenCode record in ``store``, in record-path order.

    A store that cannot be listed yields none: a publication never fails for
    it, and observation and Cleanup report it.
    """
    try:
        paths = list_records(store)
    except OSError:
        return
    for path in paths:
        try:
            record = HookRecord.model_validate(json.loads(path.read_text()))
        except (OSError, ValueError):
            continue
        # A Sub-agent's events are written on its root's record, so every
        # OpenCode record is a root's.
        if record.harness == "opencode":
            yield record


def _unobserved(request: PluginRequest, host: ProcessIdentity) -> OpenCodeOutcome:
    """Mark the running roots of a Host Process whose last live instance went.

    Nothing observes them any more, and the end of their execution may have
    reached no instance, so while the Host Process lives they read unknown
    rather than as last published (ADR 0080, ADR 0090). A root holding
    Sub-agents is marked too, since their ends may be lost as well. The
    record keeps naming its Host Process, whose exit still reads gone.
    """
    stores: list[Path] = []
    for raw in request.locations:
        place = place_of(_location(raw))
        if place is not None and not any(same_path(place.store, s) for s in stores):
            stores.append(place.store)
    for store in stores:
        for record in _opencode_roots(store):
            process = record.session_process
            if process is not None and process.identity.key == host.key:
                _rewrite_record(store, record.session_id, host, _mark_unobserved_record)
    return _acknowledge("accepted")


def _mark_unobserved_record(raw: dict[str, Any]) -> bool:
    # Decided under the record's lock, so a publication that ended the
    # execution since the scan leaves nothing to mark.
    if raw.get("state") != "running" and not raw.get("liveSubagents"):
        return False
    raw["sessionProcessUnobservable"] = NO_LIVE_INSTANCE
    return True


def _keep_turn(raw: dict[str, Any], *, left: HookRecord) -> bool:
    """Give the record a missed move wrote the turn of the one it ``left``.

    Only the session's location was learned (ADR 0244). A turn that ran there
    may have ended unheard, and so may its Sub-agents, so the record is then
    marked as ``_mark_unobserved_record`` marks one; an idle session is idle.
    """
    raw["state"] = left.state
    raw["turnStartedAt"] = left.turn_started_at
    if left.state == "running" or left.live_subagents:
        raw["sessionProcessUnobservable"] = NO_LIVE_INSTANCE
    return True


def _forget_subagents(raw: dict[str, Any]) -> bool:
    """Forget only the marked root's own Host Process's Sub-agents (ADR 0107)."""
    record = HookRecord.model_validate(raw)
    forgotten = set(subagents_hosted_by(record, record.session_process))
    if not forgotten:
        return False
    unlist_subagents(raw, forgotten)
    return True


def _rewrite_record(
    store: Path,
    session_id: str,
    host: ProcessIdentity,
    change: Callable[[dict[str, Any]], bool],
    *,
    only_marked: bool = False,
) -> None:
    """Change one OpenCode record of ``host`` in place, under its record locks.

    This is the one hook record write that does not pass through
    ``publish_hook_event``: the marker is no hook event of the session's,
    and must change only who observes it. The record is found under either
    name the store may have given it, and every other field is kept;
    ``change`` answers whether there is anything to write.
    """
    records = HookRecordStore(store)
    scoped = session_storage_key("opencode", session_id)
    with records.locked_identity(session_id, "opencode", create=False) as held:
        if not held:
            return
        # The store's own order: the scoped name, once another harness's
        # record took the plain one, else the plain name.
        for key in (scoped, session_id):
            try:
                raw: Any = json.loads(records.record_path(key).read_text())
                record = HookRecord.model_validate(raw)
            except (OSError, ValueError):
                continue
            if (record.harness, record.session_id) == ("opencode", session_id):
                break
        else:
            return
        process = record.session_process
        if process is None or process.identity.key != host.key:
            return
        if only_marked and record.session_process_unobservable != NO_LIVE_INSTANCE:
            return
        if change(raw):
            records.replace(key, raw)


@dataclass(frozen=True, slots=True)
class Route:
    """Where one publication is written: its hook store, and the location it names."""

    place: Place
    cwd: Path
    # Where the session was, which a move within its Repository is not
    # written at.
    origin: Place
    # The one store every record is written to, for a move written where the
    # session was; otherwise ``publish_hook_event`` routes by ``cwd``.
    directory: Path | None = None
    # The other Project a move took the session to, whose store begins its
    # incarnation there with the Sub-agents it had (ADR 0109).
    arrival: Place | None = None


def _route(session: PluginSession, to: str | None) -> Route | None:
    """Route a publication to the store of its root's location, or ``None``.

    A move within one Git Repository is written at the new location's store,
    where a bound run follows it (ADR 0067). Any other move is written where
    the session was, naming where it went, so it no longer reads as there;
    one to another Project then arrives there too (ADR 0109).
    """
    origin = _location(session.location)
    here = place_of(origin)
    if here is None:
        return None
    if to is None:
        return Route(here, origin, here)
    destination = _location(to)
    there = place_of(destination)
    if there is not None and here.holds_repository_of(there):
        return Route(there, destination, here)
    return Route(here, destination, here, directory=here.store, arrival=there)


def _publish(
    request: PluginRequest, host: ProcessIdentity, lookup: ProcessLookup
) -> OpenCodeOutcome:
    """Write one session's event, or what the plugin found it missed, under its store's lock."""
    session, event = request.session, request.event
    if session is None:
        # Unreachable past validation, which requires it here.
        return _acknowledge("rejected", "incomplete-publication")
    child = session.id != session.root
    caught_up = request.kind == "busy"
    missed_end = request.kind == "ended"
    if caught_up:
        # Its execution began before any instance of this server listened, so
        # it is written as the start none of them received (ADR 0218).
        name = TRANSLATION["session.execution.started"][0]
    elif missed_end:
        # However it ended, it is written as the end no instance received.
        name = TRANSLATION["session.execution.succeeded"][1 if child else 0]
    elif event is None:
        # A recovered deletion: OpenCode answered that it has no such session.
        name = "SubagentStop" if child else "SessionEnd"
    else:
        name = TRANSLATION[event.type][1 if child else 0]
    route = _route(session, None if event is None else event.to)
    if route is None:
        return _acknowledge("refused", "outside-project")
    ensure_state_directory(route.place.worktree)
    publishers = PublisherStore(route.place.store, checkout=route.place.worktree)
    with publishers.locked(PUBLISHER_KEY):
        record = publishers.read()
        # Recovery may clear another Host Process's retained child after
        # the root was deleted. Activity and a deleted child's own id stay
        # refused; the hook store still checks the stopping child's host.
        recovering_child = child and request.kind == "gone"
        if record.refuses(session.id, session.root) and (
            not recovering_child or session.id in record.deleted
        ):
            return _acknowledge("refused", "session-deleted")
        entry = record.sessions.get(session.id)
        sequence = None if event is None else event.sequence
        if sequence is not None and entry is not None and sequence <= entry.sequence:
            return _acknowledge("stale")
        if caught_up and _reads_running(route.place.store, session.root, host):
            return _acknowledge("stale")
        if missed_end and not _lists_turn(route.place.store, session, host):
            return _acknowledge("stale")
        if (
            name == "PermissionReplied"
            and event is not None
            and not _hears_answer(route.place.store, session, host)
        ):
            # A marked root stays unknown, but must not read asking again once
            # its next event clears the mark.
            _rewrite_record(
                route.place.store,
                session.root,
                host,
                partial(_end_ask, request=event.request),
            )
            return _acknowledge("stale")
        names: list[str] = []
        if name is not None:
            # A missed end says nothing of a root another Host Process runs.
            if (
                not missed_end
                and session.root not in record.deleted
                and _begins_incarnation(route.place.store, session.root, host, name)
            ):
                names.append("SessionStart")
            if name != "SessionStart" or not names:
                names.append(name)
        # This server's Sub-agents may have ended unseen; a live one's next
        # event adds it again (ADR 0090). Another server still observes its
        # own, so their listings stay (ADR 0107). A missed end is written only
        # where there is no mark, so one made since that was read, which takes
        # no lock, must not make it forget those that still work (ADR 0251).
        if names and names[0] != "SessionStart" and not missed_end:
            _rewrite_record(
                route.place.store,
                session.root,
                host,
                _forget_subagents,
                only_marked=True,
            )
        publications = tuple(
            publish_hook_event(
                _hook_event(written, session, route.cwd, event),
                directory=route.directory,
                process=host,
                harness="opencode",
                lookup=lookup,
            )
            for written in names
        )
        # A catch-up, a missed end and a permission event carry no sequence, so
        # the session's next event is judged against the last one published.
        if request.kind == "gone" or sequence is not None:
            sessions = dict(record.sessions)
            deleted = list(record.deleted)
            sessions.pop(session.id, None)
            if event is None or event.type == "session.deleted":
                deleted.append(session.id)
            elif sequence is not None:
                sessions[session.id] = SessionEntry(
                    sequence=sequence, root=session.root if child else None
                )
            publishers.write(
                record.model_copy(update={"sessions": sessions, "deleted": deleted})
            )
    if route.arrival is not None and sequence is not None and names:
        arrived = _arrive(route, route.arrival, session, sequence, host, lookup)
        if arrived is not None:
            publications = (*publications, arrived)
            names.append("SessionStart")
    reason = None if event is None else event.reason
    return _acknowledge("accepted", reason, publications, tuple(names))


def _missed_move(
    request: PluginRequest, host: ProcessIdentity, lookup: ProcessLookup
) -> OpenCodeOutcome:
    """Write a root's move that no plugin instance received (ADR 0244).

    It carries no sequence, so the records themselves say whether it is news:
    ``host`` must hold the root's record where the session was, and no fresher
    one where it went. It is written as a received move is, and changes no
    Publisher Record. Only where the session is was learned, so the record
    there keeps the turn it had, and one that was running reads unknown until
    the publication behind this one, which clears the marker and forgets the
    Sub-agents that may have stopped unheard.
    """
    session = request.session
    if session is None or request.to is None:
        # Unreachable past validation, which requires both here.
        return _acknowledge("rejected", "incomplete-publication")
    route = _route(session, request.to)
    if route is None:
        return _acknowledge("refused", "outside-project")
    arrival = route.arrival
    ensure_state_directory(route.place.worktree)
    publishers = PublisherStore(route.place.store, checkout=route.place.worktree)
    with publishers.locked(PUBLISHER_KEY):
        if publishers.read().refuses(session.id, session.root):
            return _acknowledge("refused", "session-deleted")
        left = _held_record(route.origin.store, session.root, host)
        if left is None:
            return _acknowledge("stale")
        if arrival is None and _holds_fresher(route.place.store, left):
            return _acknowledge("stale")
        superseded = arrival is not None and _holds_fresher(arrival.store, left)
        publications = (
            publish_hook_event(
                _hook_event("SessionMoved", session, route.cwd),
                directory=route.directory,
                process=host,
                harness="opencode",
                lookup=lookup,
            ),
        )
        if route.directory is None:
            _rewrite_record(
                route.place.store, session.root, host, partial(_keep_turn, left=left)
            )
    names = ["SessionMoved"]
    if arrival is not None and not superseded:
        arrived = _arrive(route, arrival, session, left, host, lookup)
        if arrived is not None:
            publications = (*publications, arrived)
            names.append("SessionStart")
    return _acknowledge("accepted", None, publications, tuple(names))


def _arrive(
    move: Route,
    arrival: Place,
    session: PluginSession,
    heard: int | HookRecord,
    host: ProcessIdentity,
    lookup: ProcessLookup,
) -> HookPublication | None:
    """Begin a root's incarnation in ``arrival``, the other Project ``move`` took it to.

    Written once the move is written where the session was, under the new
    store's own Publisher Record lock, never both at once. The
    ``SessionStart`` seeds from the record the move left, as ADR 0097 has a
    ``SessionStart`` of the same Host Process do, so the new record lists
    the Sub-agents this Host Process still runs, and the record left behind
    then stops listing them: their later events reach only the new
    Project's stores (ADR 0109). The plugin publishes a root's events and
    its children's in order, so none of them is written there before the
    move. A store that refuses the session, or has seen a later event of
    it, takes nothing. ``heard`` is the move's sequence. A move no instance
    received has none, so it is the record that move left: no sequence is
    recorded, and the new record keeps that one's turn (``_missed_move``).
    """
    sequence = None if isinstance(heard, HookRecord) else heard
    ensure_state_directory(arrival.worktree)
    publishers = PublisherStore(arrival.store, checkout=arrival.worktree)
    with publishers.locked(PUBLISHER_KEY):
        record = publishers.read()
        entry = record.sessions.get(session.id)
        if record.refuses(session.id, session.root) or (
            sequence is not None and entry is not None and sequence <= entry.sequence
        ):
            return None
        publication = publish_hook_event(
            _hook_event("SessionStart", session, move.cwd),
            process=host,
            harness="opencode",
            lookup=lookup,
            moved_from=move.place.store,
        )
        if isinstance(heard, HookRecord):
            _rewrite_record(
                arrival.store, session.root, host, partial(_keep_turn, left=heard)
            )
            return publication
        sessions = dict(record.sessions)
        sessions[session.id] = SessionEntry(sequence=heard, root=None)
        publishers.write(record.model_copy(update={"sessions": sessions}))
    return publication


def _begins_incarnation(
    store: Path, root: str, host: ProcessIdentity, name: str
) -> bool:
    """Whether a publication on ``root`` begins an incarnation in ``store``.

    It does where the store holds no record of the root, or one naming
    another Host Process: the session began there, or resumed in a new
    server. A move never begins one where it is written, nor does an end or
    an answer to a permission ask, nor a Sub-agent's stop where there is no
    record to stop it on; a move to another Project begins one in that
    Project's store (``_arrive``).
    """
    if name in {"SessionMoved", "SessionEnd", "PermissionReplied"}:
        return False
    records, unreadable = stored_session_records([store], "opencode", root)
    if not records:
        # A record that cannot be read is no evidence that the session began
        # here; its next readable publication decides.
        return not unreadable and name != "SubagentStop"
    process = records[0].record.session_process
    return process is None or process.identity.key != host.key


def _held_record(store: Path, root: str, host: ProcessIdentity) -> HookRecord | None:
    """The record ``store`` holds of ``root``, if it names ``host``."""
    records, _unreadable = stored_session_records([store], "opencode", root)
    if not records:
        return None
    process = records[0].record.session_process
    here = process is not None and process.identity.key == host.key
    return records[0].record if here else None


def _holds_fresher(store: Path, record: HookRecord) -> bool:
    """Whether ``store`` holds a record of ``record``'s session published after it."""
    records, _unreadable = stored_session_records(
        [store], record.harness, record.session_id
    )
    return any(
        observed_instant(item.record.last_activity_at)
        > observed_instant(record.last_activity_at)
        for item in records
    )


def _observed_here(store: Path, root: str, host: ProcessIdentity) -> HookRecord | None:
    """The record ``store`` holds of ``root``, if ``host`` runs and observes it."""
    record = _held_record(store, root, host)
    if record is None or record.session_process_unobservable is not None:
        return None
    return record


def _hears_answer(store: Path, session: PluginSession, host: ProcessIdentity) -> bool:
    """Whether an answer on ``host`` is an event of the record ``store`` holds.

    It is where ``host`` runs and observes the root, and where the asker is a
    Sub-agent ``host`` runs of a root another Host Process does (ADR 0107).
    """
    if _observed_here(store, session.root, host) is not None:
        return True
    records, _unreadable = stored_session_records([store], "opencode", session.root)
    if not records:
        return False
    record = records[0].record
    process = record.session_process
    return (
        process is not None
        and process.identity.key != host.key
        and session.id in subagents_hosted_by(record, SessionProcessRecord.of(host))
    )


def _end_ask(raw: dict[str, Any], *, request: str | None) -> bool:
    """Drop one permission ask from a stored record, keeping all else it says."""
    asks = raw.get("permissionAsks")
    if not isinstance(asks, dict) or request not in asks:
        return False
    del asks[request]
    if not asks:
        del raw["permissionAsks"]
    return True


def _reads_running(store: Path, root: str, host: ProcessIdentity) -> bool:
    """Whether ``root`` is already running on ``host``, leaving nothing to catch up.

    An asking root's record stores ``running`` too, so a catch-up never ends
    an ask opened since the server started (ADR 0219).
    """
    record = _observed_here(store, root, host)
    return record is not None and record.state == "running"


def _lists_turn(store: Path, session: PluginSession, host: ProcessIdentity) -> bool:
    """Whether the record ``store`` holds still has ``session``'s turn running on ``host``.

    A Sub-agent's turn is its place among the root's live Sub-agents, which
    ``host`` may run under a root another Host Process does (ADR 0107). A root
    marked unobserved keeps its mark: its next event settles it, and an end
    written before that would forget the Sub-agents still working (ADR 0090).
    """
    if session.id == session.root:
        return _reads_running(store, session.root, host)
    records, _unreadable = stored_session_records([store], "opencode", session.root)
    if not records:
        return False
    record = records[0].record
    process = record.session_process
    here = process is not None and process.identity.key == host.key
    if here and record.session_process_unobservable is not None:
        return False
    return session.id in subagents_hosted_by(record, SessionProcessRecord.of(host))


def _hook_event(
    name: str, session: PluginSession, cwd: Path, publication: PluginEvent | None = None
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "session_id": session.root,
        "hook_event_name": name,
        "cwd": str(cwd),
        "source": "opencode-plugin",
    }
    if session.id != session.root and name in CHILD_EVENTS:
        event["agent_id"] = session.id
    if publication is not None and publication.request is not None:
        event["ask_id"] = publication.request
    return event

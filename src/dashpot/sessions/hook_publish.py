"""Publish hook events to their Agent Session record stores."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.harness_names import Harness
from ..core.runtime_events import HookRecordState, WorkStoreChange
from ..core.state_paths import is_configured_checkout
from ..core.worktree_paths import same_path
from .deferred_end import (
    DeferredEnd,
    Settler,
    pending_session_end,
    session_end_settles_by,
    spawn_settler,
)
from .ended_run_notices import (
    NOTIFIED_HARNESS,
    EndedRunNotice,
    leave_ended_run_notices,
    take_ended_run_notice,
)
from .harnesses import adapter
from .hook_records import (
    HookRecord,
    HookRecordStore,
    build_hook_record,
    ends_subagent,
    follows_session_record,
    is_child_record,
    may_host_subagent,
    names_another_process,
    project_session_store,
    session_start_kind,
    state_directory,
    subagent_host_processes,
    subagents_hosted_by,
    switched_from,
)
from .hook_scan import (
    StoredSessionRecord,
    freshest_stored_record,
    reachable_hook_stores,
    stored_process_records,
    stored_session_records,
)
from .liveness import session_liveness
from .orphaned_runs import OrphanedRun, orphaned_session_run
from .processes import (
    ProcessIdentity,
    ProcessKey,
    ProcessLookup,
    SessionProcessRecord,
    host_process_lookup,
    observe_agent_ancestry,
)
from .subagent_parents import SubagentParent
from .work_reconciliation import (
    carry_live_session_work,
    complete_session_work_relocation,
    continue_session_work,
    end_session_work,
    event_worktrees,
    hook_store_at,
    records_left_behind,
    remove_ended_session_records,
)
from .work_store import ActiveWork

# The events whose hook output Claude Code and Codex both add to the model's
# context. A message for the agent is taken from its store on these alone. Codex
# publishes ``PostToolUse`` only for the tools its matcher names, so a Codex
# turn already under way may bring no further one (ADR 0176).
CONTEXT_EVENTS = frozenset({"SessionStart", "UserPromptSubmit", "PostToolUse"})


@dataclass(frozen=True, slots=True)
class HookPublication:
    """Where one hook event was published, and what it did to its session's Agent Run.

    ``state`` is the state the session's record was stored with, which may
    differ from the one the hook event maps to, and None when the store kept
    nothing of the event; a deferred end's settler reports ``ended`` without
    writing a record. ``work`` names the Work Store change, with the Issue of
    the run it changed. ``notice`` is the Ended-Run Notice the session's agent
    is to be told, already taken from its store. ``orphaned`` is the Orphaned
    Agent Run it is to be told of instead, never beside a notice, and left as
    it was.
    """

    path: Path
    continued: ActiveWork | None = None
    state: HookRecordState | None = None
    work: WorkStoreChange = "unchanged"
    issue_id: str | None = None
    notice: EndedRunNotice | None = None
    orphaned: OrphanedRun | None = None


def route_record_store(record: HookRecord) -> HookRecordStore:
    """Choose the Project-local store for a configured checkout, else global."""
    root = record.repository_root
    if root and is_configured_checkout(Path(root)):
        return project_session_store(Path(root))
    return HookRecordStore(state_directory())


def publish_hook_event(
    event: dict[str, Any],
    directory: Path | None = None,
    process: ProcessIdentity | None = None,
    harness: Harness = "codex",
    lookup: ProcessLookup = host_process_lookup,
    settle: Settler = spawn_settler,
    moved_from: Path | None = None,
) -> HookPublication:
    """Publish one hook event and reconcile its session's Agent Run.

    A Sub-agent's event is written to the store that holds its parent's
    freshest record, with that record's location, and reconciles nothing: it
    changes only the parent's live sub-agents (ADR 0067). So is an ask whose
    harness names no asker, which changes only the session's asks (ADR 0223),
    and a turn report, which changes only its turn (ADR 0226).
    A Sub-agent's stop also leaves every ended record of its Host Process
    that kept it (ADR 0095, ADR 0101), and every live record its session left
    behind at another Worktree (ADR 0102). A Conversation Switch's
    ``SessionStart`` takes over the sub-agents of the session its Host
    Process switched from, which stop listing them once the new record does
    (ADR 0101). A ``SessionEnd`` first continues an orphaned run the session
    holds here (ADR 0075), then ends the session's run before its record is
    removed, and removes its older records elsewhere in the Repository. One
    its store refuses reconciles and removes nothing (ADR 0205), unless the
    refusing record's Host Process is gone and the end continued such a run:
    it is then the session's own. A ``SessionEnd`` from a managed Codex
    daemon instead leaves its runs to a settler ``settle`` starts once the
    record is written, which ends them only if the daemon keeps running (ADR
    0086), and so does one from a worker of Claude Code's supervisor, whose
    settler ends them only if the session does not start again (ADR 0187).
    Any other event is reconciled by at most one route, in order: a declared
    relocation's completion (ADR 0029), a Live Relocation (ADR 0067), or an
    orphan continuation (ADR 0053). The late end of a turn Claude Code cut
    short reconciles nothing (ADR 0192). A Codex run ended here leaves its
    session an Ended-Run Notice, which the session's next event that can
    reach its agent takes (ADR 0176). A Codex ``SessionStart`` that takes none
    looks for the session's Orphaned Agent Run instead, to tell the agent of it
    (ADR 0255), and so does the first prompt after a Claude Code session's
    start (ADR 0265). ``directory``, when given, is the one
    store every record is written to. ``moved_from``, when given, is the
    store of another Project that the session's move left: its records are
    read beside the session's own, so they seed this one with the sub-agents
    the event's Host Process runs, and once this record lists those they stop
    listing them (ADR 0109).
    """
    identity = process
    process_unobservable: str | None = None
    if identity is None:
        ancestry = observe_agent_ancestry(lookup, harness=harness)
        identity = None if ancestry.located is None else ancestry.located[1]
        process_unobservable = ancestry.unobservable_reason
    record = build_hook_record(
        event,
        process=identity,
        harness=harness,
        process_unobservable=process_unobservable,
    )
    child = is_child_record(record)
    follows = follows_session_record(record)
    worktrees = event_worktrees(record)
    session_records = _session_records(record, worktrees, directory, moved_from)
    freshest = _freshest_elsewhere(
        session_records,
        follows=follows,
        listing=_listed_by(record),
    )
    if directory is not None:
        store = HookRecordStore(directory)
    elif follows and freshest is not None:
        # The session's freshest record routes it, as a parent's does its
        # Sub-agent's event.
        store = hook_store_at(freshest.store, worktrees)
    else:
        store = route_record_store(record)
    # The state the hook event maps to decides whether this is an end that
    # reconciles the Work Store; the publication reports the stored state.
    ending = record.ended and not child
    # The runs this end ended, or left to a settler when it is ``deferred``.
    reconciled: list[tuple[Path, ActiveWork]] = []
    deferred: DeferredEnd | None = None
    # Asked before anything is reconciled: a refused end changes nothing. The
    # write below decides again, under its lock (ADR 0205).
    refusing = store.refusing_record(record) if ending else None
    # A replaced Claude Code worker can end before any other hook of its
    # new Host Process reaches the Worktree holding its orphaned run, so
    # the end continues that run first and then ends it (ADR 0075). The store
    # there refuses the end for the record the old process left; with that
    # process proved gone too, the end still takes effect.
    replaces = False
    if ending and (refusing is None or _left_by_gone_process(refusing, record, lookup)):
        continued = continue_session_work(record, identity, lookup)
        replaces = refusing is not None and continued is not None
    if ending and (refusing is None or replaces):
        settles_by = (
            None
            if identity is None
            else session_end_settles_by(record, identity, lookup)
        )
        if identity is not None and settles_by is not None:
            # A managed Codex daemon ends a thread the same way when it
            # unloads it and when it is stopped or restarted, and waits for
            # this hook before it exits. A Claude Code worker ends the same
            # way when it is stopped and when its supervisor will bring its
            # session back. Only a settler outliving the hook can tell.
            pending = pending_session_end(
                record, identity, settles_by, worktrees=worktrees
            )
            if pending is not None:
                deferred, reconciled = pending
        else:
            # Reconcile the Work Store before removing the old location
            # evidence. A target hook therefore either sees the old client
            # and waits, or sees that SessionEnd has already preserved the
            # pending run.
            reconciled = end_session_work(record, identity, worktrees=worktrees)
    seed = (
        None
        if follows or freshest is None or same_path(freshest.store, store.directory)
        else freshest.record
    )
    if (
        seed is not None
        and freshest is not None
        and moved_from is not None
        and same_path(freshest.store, moved_from)
    ):
        seed = _own_listing(seed, record.session_process)
    switched = _records_switched_from(record, identity, worktrees, directory)
    adopted: dict[str, list[Any]] = {}
    for item in switched:
        for agent in subagents_hosted_by(item.record, record.session_process):
            starts = item.record.subagent_prompts.get(agent, [])
            adopted[agent] = starts or adopted.get(agent, [])
    left_behind = (
        records_left_behind(
            session_records, record, worktrees=worktrees, written=store.directory
        )
        if ending
        else []
    )
    written = store.write(
        record,
        seed=seed,
        adopted=adopted,
        gone_hosts=_gone_hosts(session_records, identity, lookup),
        left_behind=[item.record for item in left_behind],
        parents=_subagent_parents(record, event, [*session_records, *switched]),
    )
    destination, state = written.path, written.state
    if written.late:
        # What the event would reconcile belongs to a later turn, start or
        # conversation than its own (ADR 0192).
        return HookPublication(destination)
    # Released only once the new record lists them: a publisher that fails
    # between the two writes leaves them listed twice, which errs toward
    # blocking Cleanup rather than toward forgetting a working sub-agent.
    for item in switched:
        HookRecordStore(item.store).release_subagents(
            item.path.stem, adopted, record, session_id=item.record.session_id
        )
    if moved_from is not None:
        _release_moved_from(record, moved_from, session_records, destination)
    if ending:
        accepted = state == "ended"
        if not accepted and not replaces:
            # A run the check let this end stop, before a newer event had the
            # write refuse it, is over all the same: its session is told.
            if deferred is None:
                leave_ended_run_notices(reconciled, ended_at=record.last_activity_at)
            return HookPublication(destination)
        # The store kept nothing of a replaced worker's end, which speaks for
        # the process it came from.
        ended_by = written.ended_by if accepted else record.process_key
        remove_ended_session_records(
            record,
            ended_by,
            accounted=written.accounted,
            worktrees=worktrees,
            written=destination.parent,
            global_store=directory,
        )
        if deferred is not None:
            # Started last, so a settler that cannot start leaves the runs
            # as they are, recoverable as orphans, and fails only the hook.
            settle(deferred)
        else:
            # After the removal, which no failure here can then prevent.
            leave_ended_run_notices(reconciled, ended_at=record.last_activity_at)
        work: WorkStoreChange = (
            "deferred"
            if deferred is not None
            else "ended"
            if reconciled
            else "unchanged"
        )
        changed = reconciled[0][1] if reconciled else None
        return HookPublication(
            destination,
            state=state,
            work=work,
            issue_id=None if changed is None else changed.issue_id,
        )
    if follows:
        if ends_subagent(record):
            _stop_kept_elsewhere(
                record,
                identity,
                worktrees,
                directory,
                written_to=destination,
                session_records=session_records,
            )
        return HookPublication(destination, state=state)
    relocated = complete_session_work_relocation(
        record, identity, lookup, global_store=directory, worktrees=worktrees
    )
    carried = (
        None
        if relocated is not None
        else carry_live_session_work(
            record,
            event,
            identity,
            worktrees=worktrees,
            written=destination.parent,
            global_store=directory,
        )
    )
    moved = relocated if relocated is not None else carried
    # One event takes at most one route: a run that moved has continued.
    continued = (
        continue_session_work(record, identity, lookup) if moved is None else None
    )
    if moved is not None:
        work, changed = "relocated", moved
    elif continued is not None:
        work, changed = "continued", continued
    else:
        work, changed = "unchanged", None
    name = event.get("hook_event_name")
    notice = (
        take_ended_run_notice(record.harness, record.session_id, worktrees)
        if name in CONTEXT_EVENTS
        else None
    )
    # Read after the notice: a run the settler ends between the two is then
    # told by its notice at the next event, and by nothing here.
    orphaned = (
        orphaned_session_run(record.harness, record.session_id, worktrees, lookup)
        if notice is None and _tells_of_orphan(record, session_records)
        else None
    )
    return HookPublication(
        destination,
        continued,
        state=state,
        work=work,
        issue_id=None if changed is None else changed.issue_id,
        notice=notice,
        orphaned=orphaned,
    )


def _tells_of_orphan(record: HookRecord, before: Iterable[StoredSessionRecord]) -> bool:
    """Whether this event of a session is one that tells it of its orphaned run.

    A Codex session's every ``SessionStart`` is (ADR 0255). A Claude Code
    session's is not: where a supervisor replaced a background session's process,
    it names the directory the session was dispatched from, and the run
    continues at the next prompt, in its own Worktree (ADR 0075). So the first
    prompt after the start tells it, which ``before``, the session's records
    from before this event, shows: the freshest is its own Host Process's
    ``SessionStart``. A compaction's starts nothing again (ADR 0265).
    OpenCode's plugin asks for itself.
    """
    if record.harness == NOTIFIED_HARNESS:
        return record.event == "SessionStart"
    if record.harness != "claude-code" or record.event != "UserPromptSubmit":
        return False
    freshest = freshest_stored_record(before)
    return (
        freshest is not None
        and freshest.record.event == "SessionStart"
        and session_start_kind(freshest.record) != "compaction"
        and freshest.process_key is not None
        and freshest.process_key == record.process_key
    )


def _subagent_parents(
    record: HookRecord, event: dict[str, Any], records: Iterable[StoredSessionRecord]
) -> dict[str, SubagentParent]:
    """What started each Sub-agent ``records`` list, or the event names, as far as known.

    What a record keeps is never read again. The harness is asked of the
    rest, and of each one above them, on every event of the session: Claude
    Code writes a Sub-agent's metadata after its first ``SubagentStart``, so
    a later event learns it, and at the latest its parent's own stop, which
    is when it first matters (ADR 0209). Read here, before the store takes
    its locks.
    """
    known: dict[str, SubagentParent] = {}
    wanted = [record.delegate, record.follow_up]
    for item in records:
        for agent, parent in item.record.subagent_parents.items():
            known.setdefault(agent, parent)
        wanted.extend(item.record.live_subagents)
    asked: set[str] = set()
    while wanted:
        agent = wanted.pop()
        if agent is None or agent in asked:
            continue
        asked.add(agent)
        parent = known.get(agent) or adapter(record.harness).subagent_parent(
            event, agent
        )
        if parent is not None:
            known[agent] = parent
            wanted.append(parent.parent_agent_id)
    return known


def _left_by_gone_process(
    refusing: HookRecord, ending: HookRecord, lookup: ProcessLookup
) -> bool:
    """Whether another Host Process, now proved gone, left the record refusing ``ending``."""
    process = refusing.session_process
    return (
        process is not None
        and names_another_process(refusing, ending)
        and session_liveness(
            process.identity.key, lookup, namespace=process.pid_namespace
        ).liveness
        == "gone"
    )


def _gone_hosts(
    records: Iterable[StoredSessionRecord],
    identity: ProcessIdentity | None,
    lookup: ProcessLookup,
) -> frozenset[ProcessKey]:
    """The Host Processes besides the event's that run a listed sub-agent and are gone.

    A sub-agent stays listed while the process running it lives, even when
    another process takes its session on (ADR 0107). Probed here, before the
    store takes its locks, so only a process proved gone is named: one a
    record names after this read is not probed, and its sub-agents carry
    until the next write probes it. A session of one Host Process probes
    nothing.
    """
    own = None if identity is None else identity.key
    hosts = {
        key: host
        for item in records
        for key, host in subagent_host_processes(item.record).items()
        if key != own
    }
    return frozenset(
        key
        for key, host in hosts.items()
        if session_liveness(key, lookup, namespace=host.pid_namespace).liveness
        == "gone"
    )


def _stop_kept_elsewhere(
    record: HookRecord,
    identity: ProcessIdentity | None,
    worktrees: list[Path],
    directory: Path | None,
    written_to: Path,
    session_records: Iterable[StoredSessionRecord],
) -> None:
    """Remove a stopped Sub-agent from the other records of its Host Process that keep it.

    Those are the process's ended records and the records the stop's own
    session left behind.

    A session that ended at one Worktree and started again at another routes
    its Sub-agents' events to its live record there, while the record its
    end kept at the first still lists them (ADR 0095). A Claude Code
    Conversation Switch moves a working sub-agent to another session of the
    same process, so the stop may name a session other than the one whose
    ended record kept it (ADR 0101): an agent id names one sub-agent, so its
    stop clears it from every ended record of the process. A session that
    moved to another Worktree carried its sub-agents to the record there,
    and the record it left behind lists them too, so the stop clears it from
    the session's own live records as well (ADR 0102); another live
    session's records are left as they are. A record of the stop's own
    session that names another Host Process lists the sub-agent under its
    own process's tag, and lets it go too (ADR 0107), as does one that
    records the sub-agent's process unreadably, whichever process the stop
    comes from, if any is known (ADR 0225). A stop whose hook could name no
    process clears it from each of its session's records that names none
    either, whichever process runs it: nothing says the stop is another's,
    and no other will come (ADR 0230). The record the stop
    was written to is skipped: a start of the same agent may already have
    listed it there again. Each store re-reads its record under its lock.
    """
    agent = record.delegate
    if agent is None:
        return
    candidates = (
        {}
        if identity is None
        else {
            item.path: item
            for item in _process_records(record, identity, worktrees, directory)
        }
    )
    for item in session_records:
        unnamed = record.session_process is None and item.process_key is None
        if unnamed or may_host_subagent(item.record, agent, record.session_process):
            candidates.setdefault(item.path, item)
    for item in candidates.values():
        if agent not in item.record.live_subagents or same_path(item.path, written_to):
            continue
        store = HookRecordStore(item.store)
        if item.record.state == "ended":
            store.release_subagents(
                item.path.stem, [agent], record, session_id=item.record.session_id
            )
        elif item.record.session_id == record.session_id:
            store.release_left_behind(item.path.stem, [agent], record)


def _records_switched_from(
    record: HookRecord,
    identity: ProcessIdentity | None,
    worktrees: list[Path],
    directory: Path | None,
) -> list[StoredSessionRecord]:
    """The ended records of the sessions a Conversation Switch's Host Process left.

    Claude Code's ``/clear``, ``/resume`` and ``/branch`` end one session and
    start another in the same process, and the sub-agents the first left
    working go on under the second (ADR 0101). Read from every store the
    session could be in, without probing a process; none for any other event.
    """
    if identity is None or session_start_kind(record) != "switch":
        return []
    return [
        item
        for item in _process_records(record, identity, worktrees, directory)
        if item.record.live_subagents and switched_from(record, item.record)
    ]


def _process_records(
    record: HookRecord,
    identity: ProcessIdentity,
    worktrees: list[Path],
    directory: Path | None,
) -> list[StoredSessionRecord]:
    """Every record of ``record``'s harness and Host Process the session could reach."""
    return stored_process_records(
        reachable_hook_stores(worktrees, directory),
        record.harness,
        identity.key,
    )


def _session_records(
    record: HookRecord,
    worktrees: list[Path],
    directory: Path | None,
    moved_from: Path | None,
) -> list[StoredSessionRecord]:
    """The session's readable records across the stores it could be in.

    Those are the stores of its Repository's Worktrees and the global one (or
    ``directory``), and the store of another Project its move left
    (``moved_from``); no process is probed.
    """
    stores = reachable_hook_stores(worktrees, directory)
    if moved_from is not None and not any(
        same_path(store, moved_from) for store in stores
    ):
        stores.append(moved_from)
    records, _unreadable = stored_session_records(
        stores, record.harness, record.session_id
    )
    return records


def _own_listing(seed: HookRecord, process: SessionProcessRecord | None) -> HookRecord:
    """``seed`` listing only the sub-agents the Host Process ``process`` names runs.

    A move to another Project takes along only the moving process's own
    sub-agents: another process's plugin never sees the move, so its
    sub-agents' events go on reaching the record left behind, and one listed
    in the new Project too would block there with no stop to clear it
    (ADR 0109).
    """
    return seed.model_copy(
        update={
            "live_subagents": subagents_hosted_by(seed, process),
            "subagent_processes": {},
        }
    )


def _release_moved_from(
    record: HookRecord,
    moved_from: Path,
    session_records: Iterable[StoredSessionRecord],
    written_to: Path,
) -> None:
    """Stop listing, in the records a move to another Project left, the sub-agents this record took.

    A session moved to another Project carries its sub-agents to the record
    it begins there, seeded from the record it left (ADR 0109). The Project
    it left is out of reach of their later stops, which reach only the
    stores of the Repository the session is in now (ADR 0102), so the
    records left there let them go at once, as a Conversation Switch's do
    (ADR 0101). Only the agents the written record lists leave, and only
    those listed as run by its Host Process: ``release_left_behind`` re-reads
    each record under its lock and changes only its list.
    """
    written, _unreadable = stored_session_records(
        [written_to.parent], record.harness, record.session_id
    )
    listed = {
        agent
        for item in written
        if same_path(item.path, written_to)
        for agent in item.record.live_subagents
    }
    for item in session_records:
        if not same_path(item.store, moved_from) or same_path(item.path, written_to):
            continue
        taken = [agent for agent in item.record.live_subagents if agent in listed]
        if taken:
            HookRecordStore(item.store).release_left_behind(
                item.path.stem, taken, record
            )


def _listed_by(record: HookRecord) -> str | None:
    """The Sub-agent an event shows to be at work, which its record then lists.

    A Sub-agent's start does, as do its own permission ask (ADR 0219) and the
    follow-up call that gives it a new turn (ADR 0161).
    """
    if record.follow_up is not None:
        return record.follow_up
    lists = record.event in {"SubagentStart", "PermissionAsked"}
    return record.delegate if lists else None


def _freshest_elsewhere(
    records: Sequence[StoredSessionRecord], *, follows: bool, listing: str | None
) -> StoredSessionRecord | None:
    """The session's freshest record of ``records``, the session's across its stores.

    It routes an event that ``follows`` it, as a Sub-agent's does, and seeds
    a session-scoped event that moves the session to another store. An ended
    record seeds nothing, but one kept for the sub-agents its session left
    working routes their events to it (ADR 0095). One that names no Host
    Process does so only where no record that is not ended names one, since it
    supersedes none of those (ADR 0225).

    Such a record also supersedes older ones that name none, and an event
    written to one of those would make it the fresher, and so current again.
    So the event goes to the ended record, though it lists none any more, or
    past both to a record that names a process (ADR 0230). The one exception
    is an event ``listing`` a Sub-agent that no record lists: it is at work,
    and an ended record that lists none is as good as removed to it.

    This differs on purpose from ``SessionHistory.freshest_current``: a hook
    probes no Host Process, so it cannot tell a gone record from a live one,
    and a record an end superseded may still seed. The tie-break is the same
    (``freshest_first``), and a seed counts only when it names the event's
    own process (ADR 0134).
    """
    begins = listing is not None and not any(
        listing in item.record.live_subagents for item in records
    )

    def names_no_process_at_its_end(item: StoredSessionRecord) -> bool:
        return item.record.ended and item.process_key is None

    routing = [
        item
        for item in records
        if not item.record.ended
        or (follows and item.record.live_subagents)
        or (follows and not begins and names_no_process_at_its_end(item))
    ]
    freshest = freshest_stored_record(routing)
    if freshest is None or not names_no_process_at_its_end(freshest):
        return freshest
    named = [item for item in routing if item.process_key is not None]
    if all(item.record.ended for item in named):
        return freshest
    if begins:
        return freshest_stored_record(
            item for item in routing if not names_no_process_at_its_end(item)
        )
    return freshest_stored_record(named)

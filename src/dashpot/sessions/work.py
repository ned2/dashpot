"""Declare, relocate, end, and show Issue work for the enclosing Agent Session.

``work forget-subagents`` lives here too: it forgets the sub-agents an ended
Agent Session still lists, or those a person names of any session, which hold
Worktree Cleanup as its Issue work did.
Every command that acts for the enclosing session finds it with
:func:`~dashpot.sessions.session_identity.enclosing_session`, and one that
changes its runs across the Repository finds them with :func:`session_runs`,
then applies its own policy to what they find and writes with
:func:`change_run`. A Lead's ``work assign`` and ``work unassign`` are in
:mod:`dashpot.sessions.worker_assignments`.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..core.assigned_worker import AssignedWorker
from ..core.command_outcomes import OutcomeNote
from ..core.diagnostics import Diagnostic
from ..core.errors import DashpotError
from ..core.event_log_files import (
    EventSelection,
    describe_runtime_event,
    event_log_directories,
    recent_events,
)
from ..core.git import LOCAL_GIT_TIMEOUT, Git
from ..core.harness_names import HARNESS_DISPLAY, Harness
from ..core.json_records import HookRecordError
from ..core.record_store import describe_unlistable
from ..core.text import counted
from ..core.timestamps import utc_now
from ..core.worktree_paths import repository_worktrees, same_path, worktree_root
from .hook_records import HookRecord, HookRecordStore
from .hook_scan import (
    SessionLocation,
    StoredSessionRecord,
    locate_agent_session,
    reachable_hook_stores,
    sessions_with_live_subagents,
    stored_session_records,
)
from .liveness import session_liveness
from .orphaned_runs import orphaned_process
from .processes import ProcessLookup, host_process_lookup
from .session_exits import (
    WAITING_SUBAGENTS_UNLISTED,
    named_subagents,
    subagent_standing,
    subagent_way_out,
    unknown_parentage,
)
from .session_identity import AgentSessionIdentity, IssueWorkError, enclosing_session
from .session_matching import SessionEvidence
from .work_store import (
    SESSION_KEY,
    ActiveWork,
    RelocationIntent,
    WorkStore,
    unlistable_work_store,
)
from .worker_evidence import (
    NO_WORKER_EVIDENCE,
    WorkerEvidence,
    assigned_workers,
)


def start_issue_work(
    current: Path,
    reference: str,
    *,
    timeout: float = 10,
    lookup: ProcessLookup = host_process_lookup,
    environ: Mapping[str, str] | None = None,
    outcome: OutcomeNote | None = None,
) -> list[str]:
    """Start or switch confirmed Issue work at the session's observed Worktree.

    ``outcome`` hears which session and Issue the command works for as soon
    as each is confirmed, and what it did.
    """
    note = outcome if outcome is not None else OutcomeNote()
    git = Git(current, timeout)
    root = worktree_root(current, git)
    worktrees = repository_worktrees(root, git)
    session, stores = enclosing_session(
        root, worktrees, command="start", lookup=lookup, environ=environ, note=note
    )
    # Loaded here because only a command that names an Issue asks its source.
    from ..issues.issue_resolution import resolve_issue

    issue = resolve_issue(root, reference, timeout)
    note.identify(issue_id=issue.id)
    location = _session_location(session, stores, lookup)
    if location is None:
        raise IssueWorkError(
            "this Agent Session has no current hook location; nothing was written"
        )
    if not same_path(location.worktree, root):
        raise IssueWorkError(
            f"{session.session_label} is at {location.worktree} according to "
            f"its freshest {HARNESS_DISPLAY[session.harness]} hook record, not "
            f"at {root}; Issue work is declared where the session itself runs "
            f"(a tool call that changes directory, or a sub-agent, does not "
            f"move the session), so nothing was written"
        )
    found_elsewhere, unreadable_elsewhere = session_runs(
        session,
        [candidate for candidate in worktrees if not same_path(candidate, root)],
    )
    selected_elsewhere: list[tuple[Path, ActiveWork]] = []
    for candidate, _store, pending in found_elsewhere:
        refuse_other_host_process(session, pending, lookup)
        selected_elsewhere.append((candidate, pending))
        if pending.relocation is None:
            continue
        intended = Path(pending.relocation.target_worktree)
        if not same_path(intended, root):
            raise IssueWorkError(
                f"this Agent Run was prepared to resume at {intended}, not {root}; "
                "the pending run was left unchanged"
            )
        raise IssueWorkError(
            f"this Agent Run is still pending relocation from {candidate} to "
            f"{root}; its target hook has not completed the move, so nothing "
            "was written"
        )
    if unreadable_elsewhere:
        raise IssueWorkError(
            "; ".join(item.message for item in unreadable_elsewhere)
            + "; cannot safely exclude a pending relocation for this Agent "
            "Session, so nothing was written"
        )
    store = WorkStore(root)
    previous, store_diagnostics = _session_work(store, session)
    if previous is not None:
        refuse_other_host_process(session, previous, lookup)
    if store_diagnostics:
        raise IssueWorkError(
            "; ".join(item.message for item in store_diagnostics)
            + "; cannot safely exclude a pending relocation for this Agent "
            "Session, so nothing was written"
        )
    branch = Git(root, timeout).maybe("symbolic-ref", "--quiet", "--short", "HEAD")
    replacement = ActiveWork(
        session_key=previous.session_key if previous else session.session_key,
        harness=session.harness,
        session_label=session.session_label,
        session_process=session.session_process,
        issue_id=issue.id,
        issue_reference=issue.reference,
        binding_provenance="explicit-reference",
        started_at=utc_now(),
        working_directory=str(current),
        branch=branch,
        session_id=session.session_id,
    )
    if previous is None:
        with _work_store_write(store, replacement.session_key):
            store.start(replacement)
    else:
        change_run(
            store,
            previous,
            replacement,
            changed="this Agent Run changed before replacement; nothing was overwritten",
        )
    # The hooks place the session here, so a run recorded at another Worktree
    # of the Repository is where it used to be, and nobody is left behind
    # there.
    elsewhere: list[tuple[Path, ActiveWork]] = []
    done = [
        *(_ended_run(root, previous) if previous is not None else ()),
        f"recorded the run on {issue.reference} at {root}",
    ]
    for candidate, expected in selected_elsewhere:
        change_run(
            WorkStore(candidate),
            expected,
            None,
            changed=f"this session's earlier Agent Run at {candidate} changed; "
            "it was not removed. Inspect 'dashpot work show' at both Worktrees",
            done=done,
        )
        done += _ended_run(candidate, expected)
        elsewhere.append((candidate, expected))
    if previous is None and elsewhere:
        (former_worktree, former), *rest = elsewhere
        messages = [
            f"switched from {former.issue_reference} at {former_worktree} to "
            f"{issue.reference} at {root} ({issue.id})"
        ]
        note.action = "switched"
        elsewhere = rest
    elif previous is None:
        messages = [f"started work on {issue.reference} ({issue.id})"]
        note.action = "started"
    elif previous.issue_id == issue.id:
        messages = [f"already working on {issue.reference}; run restarted"]
        note.action = "restarted"
    else:
        messages = [
            f"switched from {previous.issue_reference} to {issue.reference} "
            f"({issue.id})"
        ]
        note.action = "switched"
    messages.extend(
        f"ended this session's earlier run on {work.issue_reference} at {worktree}"
        for worktree, work in elsewhere
    )
    # A run's Worker Assignments end with it (ADR 0096): say so, since the
    # Workers themselves may still be working.
    messages.extend(
        ended_assignments(work)
        for work in (
            *(() if previous is None else (previous,)),
            *(work for _worktree, work in selected_elsewhere),
        )
        if work.workers
    )
    return messages


RELOCATING_RUN_CHANGED = (
    "this Agent Run changed while relocation was being prepared; "
    "nothing was overwritten, so inspect it with 'dashpot work show'"
)


def relocate_issue_work(
    current: Path,
    target: Path,
    *,
    lookup: ProcessLookup = host_process_lookup,
    environ: Mapping[str, str] | None = None,
    outcome: OutcomeNote | None = None,
) -> list[str]:
    """Prepare this Codex session's active Agent Run for a verified resume.

    ``outcome`` hears the session, the Agent Run's Issue and the target
    Worktree once each is known, and what the command did.
    """
    note = outcome if outcome is not None else OutcomeNote()
    git = Git(current, LOCAL_GIT_TIMEOUT)
    root = worktree_root(current, git)
    target_root = worktree_root(target, git)
    note.target_path = target_root
    worktrees = repository_worktrees(root, git)
    if not any(same_path(target_root, worktree) for worktree in worktrees):
        raise IssueWorkError(
            f"{target_root} is not a linked Worktree of the current Git Repository"
        )
    session, stores = enclosing_session(
        root, worktrees, command="relocate", lookup=lookup, environ=environ, note=note
    )
    if session.harness != "codex":
        raise IssueWorkError(
            "work relocate is for a sequential Codex resume; Claude Code moves "
            "its live session with EnterWorktree"
        )
    location = _session_location(session, stores, lookup)
    if location is None or not same_path(location.worktree, root):
        observed = "nowhere" if location is None else str(location.worktree)
        raise IssueWorkError(
            f"{session.session_label} is at {observed} according to its freshest "
            f"Codex hook record, not at {root}; nothing was written"
        )
    matches, diagnostics = session_runs(session, worktrees)
    if diagnostics:
        raise IssueWorkError(
            "; ".join(item.message for item in diagnostics)
            + "; repair the Work Store before preparing relocation"
        )
    if not matches:
        raise IssueWorkError(
            "this Agent Session has no active Issue work to preserve; resume at "
            "the target and run 'dashpot work start' there"
        )
    if len(matches) != 1:
        raise IssueWorkError(
            "this Agent Session has Issue work recorded at more than one Worktree; "
            "resolve the work-session-conflict before preparing relocation"
        )
    worktree, store, work = matches[0]
    note.identify(issue_id=work.issue_id)
    refuse_other_host_process(session, work, lookup)
    if not same_path(worktree, root):
        raise IssueWorkError(
            f"this Agent Session's active Agent Run is at {worktree}, not {root}; "
            "nothing was written"
        )
    branch = Git(root, timeout=2).maybe("symbolic-ref", "--quiet", "--short", "HEAD")
    if same_path(root, target_root):
        if work.relocation is None:
            raise IssueWorkError(
                "the relocation target is this session's current Worktree"
            )
        change_run(
            store,
            work,
            replace(
                work,
                session_label=session.session_label,
                session_process=session.session_process,
                working_directory=str(current),
                branch=branch,
                session_id=session.session_id,
                relocation=None,
            ),
            changed=RELOCATING_RUN_CHANGED,
        )
        note.action = "relocation-cancelled"
        return ["cancelled the pending relocation; this Agent Run remains here"]
    change_run(
        store,
        work,
        replace(
            work,
            session_label=session.session_label,
            session_process=session.session_process,
            working_directory=str(current),
            branch=branch,
            session_id=session.session_id,
            relocation=RelocationIntent(
                target_worktree=str(target_root), requested_at=utc_now()
            ),
        ),
        changed=RELOCATING_RUN_CHANGED,
    )
    note.action = "relocation-prepared"
    return [
        f"prepared this Agent Run to resume at {target_root}; exit this Codex "
        f"client before resuming session {session.session_id} there"
    ]


def stop_issue_work(
    current: Path,
    *,
    session_key: str | None = None,
    lookup: ProcessLookup = host_process_lookup,
    environ: Mapping[str, str] | None = None,
    outcome: OutcomeNote | None = None,
) -> list[str]:
    """End an active Agent Run of this session, or an orphaned one here.

    Without ``session_key`` the run belongs to the Agent Session enclosing this
    command, which stays alive; it is ended wherever among the Repository's
    Worktrees it is recorded, so a session that moved and simply stops does
    not leave its old Worktree live. With ``session_key`` the run is an
    Orphaned Agent Run left at this Worktree by a session that is no longer
    running, so no enclosing session is required; a session observed to be
    live is refused so its own run cannot be ended from outside. The Work
    Store's authority is unchanged either way. ``outcome`` hears which
    session's run, on which Issue, the command ended.
    """
    note = outcome if outcome is not None else OutcomeNote()
    git = Git(current, LOCAL_GIT_TIMEOUT)
    root = worktree_root(current, git)
    store = WorkStore(root)
    if session_key is None:
        worktrees = repository_worktrees(root, git)
        session, _stores = enclosing_session(
            root, worktrees, command="stop", lookup=lookup, environ=environ, note=note
        )
        stopped, diagnostics = _stop_session_runs(session, worktrees, lookup)
        # Unreadable records are surfaced beside the outcome: this session's
        # run may be among the records that could not be read.
        warnings = [diagnostic.message for diagnostic in diagnostics]
        if not stopped:
            if unlistable_work_store(diagnostics) is not None:
                raise IssueWorkError(
                    f"{'; '.join(warnings)}; whether this session has Issue work "
                    "there is unknown, so nothing was stopped"
                )
            note.action = "no-work"
            return ["no active Issue work for this session", *warnings]
        note.identify(issue_id=stopped[0][1].issue_id)
        note.action = "stopped"
        return [
            f"stopped work on {work.issue_reference}"
            + ("" if same_path(worktree, root) else f" at {worktree}")
            + (f"; {ended_assignments(work)}" if work.workers else "")
            for worktree, work in stopped
        ] + warnings
    previous, diagnostics = _session_work_by_key(store, session_key)
    if previous is None:
        unlistable = unlistable_work_store(diagnostics)
        if unlistable is not None:
            raise IssueWorkError(
                f"{unlistable.message}; whether session {session_key} has Issue "
                f"work here is unknown, so nothing was stopped"
            )
        unreadable = _own_record_diagnostic(store, session_key, diagnostics)
        if unreadable is not None:
            # An unreadable record cannot answer whether its session is live,
            # so ending it from outside is refused rather than guessed at.
            raise IssueWorkError(
                f"{unreadable.message}; remove the record by hand once the "
                f"session is confirmed over"
            )
        note.action = "no-work"
        return [f"no active Issue work recorded for session {session_key}"]
    note.identify(
        harness=previous.harness,
        session_id=previous.session_id,
        issue_id=previous.issue_id,
    )
    if _recorded_session_is_live(previous, root, lookup):
        raise IssueWorkError(
            f"session {session_key} is still running; run 'dashpot work stop' inside it"
        )
    if not _write_run(store, previous, None):
        note.action = "no-work"
        return [f"no active Issue work recorded for session {session_key}"]
    note.action = "stopped"
    return [
        f"stopped orphaned work on {previous.issue_reference} for "
        f"{previous.session_label}"
        + (f"; {ended_assignments(previous)}" if previous.workers else "")
    ]


def ended_assignments(work: ActiveWork) -> str:
    """Name the Worker Assignments that ended with a run (ADR 0096)."""
    count = len(work.workers)
    workers = ", ".join(
        f"{worker.worker_id} on {worker.issue_reference}" for worker in work.workers
    )
    return (
        f"ended {counted(count, 'Worker Assignment')} of the run "
        f"on {work.issue_reference} ({workers})"
    )


def _recorded_session_is_live(
    work: ActiveWork, root: Path, lookup: ProcessLookup
) -> bool:
    """Whether the session that recorded a run is still observed live.

    A run recorded with its host process is probed directly. One recorded by
    Agent Session Identity alone - the sandboxed route - has only its hook
    records to answer from: the freshest that is neither ended nor gone
    places a session that may still be running, and an unreadable record is
    not evidence that it is over.
    """
    if (recorded := work.session_process) is not None:
        return (
            session_liveness(
                recorded.key, lookup, namespace=recorded.pid_namespace
            ).liveness
            != "gone"
        )
    if work.session_id is None:
        return False
    try:
        location = locate_agent_session(
            reachable_hook_stores(
                repository_worktrees(root, Git(root, LOCAL_GIT_TIMEOUT))
            ),
            lookup,
            harness=work.harness,
            session_id=work.session_id,
        )
    except ValueError as exc:
        raise IssueWorkError(
            f"the lifecycle hook record for {work.session_label} cannot be "
            f"read: {exc}; run 'dashpot integrate {work.harness} --status'"
        ) from exc
    return location is not None and not location.record.over


def forget_session_subagents(
    current: Path,
    session_id: str,
    *,
    harness: Harness | None = None,
    outcome: OutcomeNote | None = None,
) -> list[str]:
    """Forget the sub-agents an ended Agent Session still lists in this Repository.

    A ``SessionEnd`` keeps the sub-agents its session left working in an
    ended record until each ``SubagentStop`` or until its Host Process is
    gone (ADR 0095). One that was stopped, was interrupted or ended with its
    session may report nothing, so a person who has checked that none still
    works drops those records here. Only ended records are touched: a live
    session's sub-agents are forgotten by name alone, with
    :func:`forget_named_subagents`. Each is changed only if it still reads as
    it was found, so one a hook changed since is kept. One that cannot be
    removed refuses the command, saying what was forgotten and what was not.
    """
    note = outcome if outcome is not None else OutcomeNote()
    git = Git(current, LOCAL_GIT_TIMEOUT)
    root = worktree_root(current, git)
    stores = reachable_hook_stores(repository_worktrees(root, git))
    found, warnings = _listing_records(
        stores,
        harness,
        session_id,
        lambda record: record.ended and bool(record.live_subagents),
    )
    if len(found) > 1:
        raise IssueWorkError(
            f"ended sessions of {' and '.join(HARNESS_DISPLAY[one] for one in found)} "
            f"are named {session_id}; choose one with --harness"
        )
    retained = [item for items in found.values() for item in items]
    if not retained:
        return [
            f"no ended session {session_id} lists sub-agents in this Repository",
            *warnings,
        ]
    note.identify(harness=next(iter(found)), session_id=session_id)
    messages: list[str] = []
    done: list[str] = []
    changed: list[StoredSessionRecord] = []
    for index, item in enumerate(retained):
        agents = item.record.live_subagents
        kept = [
            f"{named_subagents(one.record.live_subagents)} at {one.worktree}"
            for one in (*changed, *retained[index:])
        ]
        with _hook_record_write(item.path, done=done, kept=kept):
            forgotten = HookRecordStore(item.store).forget_ended(
                item.path.stem, item.raw
            )
        if forgotten:
            note.forgot(agents)
            line = f"forgot {named_subagents(agents)} of ended session {session_id} at {item.worktree}"
            done.append(line)
            messages.append(line)
        else:
            note.incomplete = True
            changed.append(item)
            messages.append(
                f"the record of session {session_id} at {item.worktree} "
                f"changed while it was read; nothing of it was forgotten: "
                f"run the command again"
            )
    if not note.incomplete:
        note.action = "forgotten"
    return messages + warnings


def forget_named_subagents(
    current: Path,
    session_id: str,
    agents: Sequence[str],
    *,
    harness: Harness | None = None,
    outcome: OutcomeNote | None = None,
) -> list[str]:
    """Forget the sub-agents a person names of one Agent Session, live or not.

    One that was stopped or interrupted may publish no ``SubagentStop``, and
    its session may go on for days, so a person who has checked that it no
    longer works names it here (ADR 0207). Every record of the session the
    Repository's sessions can publish to stops listing it, whether the
    session's Host Process is live, unknown or gone, so no process is probed.
    One the session does not list is left alone and is no refusal. The
    session's Agent Run and Worker Assignments are not changed, and a later
    ``SubagentStart`` lists the sub-agent again.
    """
    note = outcome if outcome is not None else OutcomeNote()
    git = Git(current, LOCAL_GIT_TIMEOUT)
    root = worktree_root(current, git)
    worktrees = repository_worktrees(root, git)
    named = tuple(dict.fromkeys(agents))
    found, warnings = _listing_records(
        reachable_hook_stores(worktrees),
        harness,
        session_id,
        lambda record: not set(named).isdisjoint(record.live_subagents),
    )
    if len(found) > 1:
        raise IssueWorkError(
            f"sessions of {' and '.join(HARNESS_DISPLAY[one] for one in found)} "
            f"named {session_id} list these sub-agents; choose one with --harness"
        )
    messages: list[str] = []
    for candidate, records in found.items():
        note.identify(harness=candidate, session_id=session_id)
        for item in records:
            store = HookRecordStore(item.store)
            with _hook_record_write(item.path, done=messages):
                forgotten = store.forget_subagents(
                    item.path.stem, named, session_id=session_id, harness=candidate
                )
            if not forgotten:
                # A hook stopped listing them since the record was read.
                continue
            note.forgot(forgotten)
            ended = "ended " if item.record.ended else ""
            messages.append(
                f"forgot {named_subagents(forgotten)} of {ended}session "
                f"{session_id} at {item.worktree}"
            )
    if note.agents:
        note.action = "forgotten"
    messages.extend(
        f"no record of session {session_id} in this Repository lists sub-agent {agent}"
        for agent in named
        if agent not in note.agents
    )
    chosen = next(iter(found), harness)
    messages.extend(_still_assigned(worktrees, chosen, session_id, named))
    return messages + warnings


def _listing_records(
    stores: Sequence[Path],
    harness: Harness | None,
    session_id: str,
    lists: Callable[[HookRecord], bool],
) -> tuple[dict[Harness, list[StoredSessionRecord]], list[str]]:
    """The session's records ``lists`` accepts, by harness, and a warning of unreadable ones.

    More than one harness means the session ID alone does not say whose
    sub-agents a person means.
    """
    records, unreadable = stored_session_records(stores, harness, session_id)
    listing = [item for item in records if lists(item.record)]
    found = {
        candidate: named
        for candidate in HARNESS_DISPLAY
        if (named := [item for item in listing if item.record.harness == candidate])
    }
    if not unreadable:
        return found, []
    return found, [
        f"{unreadable} hook record(s) named {session_id} cannot be read and "
        f"were left as they are"
    ]


def _still_assigned(
    worktrees: Sequence[Path],
    harness: Harness | None,
    session_id: str,
    agents: Collection[str],
) -> list[str]:
    """Say which of ``agents``, no longer listed, are Workers still assigned.

    A harness that stops listing a sub-agent while it waits has its assigned
    Workers warned of once they are not listed (ADR 0206), and a forgotten
    one reads the same until its Lead unassigns it. Without a ``harness``,
    the session is any harness's of that ID.
    """
    return [
        f"Worker {worker.worker_id} is still assigned to {worker.issue_reference}, "
        f"so Cleanup may warn of it at {worker.worktree} until its Lead runs "
        f"'dashpot work unassign {worker.worker_id}'"
        for worktree in worktrees
        for work in WorkStore(worktree).active()[0]
        if work.session_id == session_id
        and work.harness in WAITING_SUBAGENTS_UNLISTED
        and harness in (None, work.harness)
        for worker in work.workers
        if worker.worker_id in agents
    ]


def _orphaned(work: ActiveWork, lookup: ProcessLookup) -> bool:
    """Whether observation reports the run as an Orphaned Agent Run."""
    return (
        orphaned_process(
            work,
            lambda process: session_liveness(
                process.key, lookup, namespace=process.pid_namespace
            ),
        )
        is not None
    )


def _worker_standing(worker: AssignedWorker, may_wait: str | None) -> str:
    """What ``work show`` says of an assigned Worker, as the dashboard would report it.

    A Worker that is not listed is active while a sub-agent that descends
    from it is (ADR 0209), and one or the other may be what asks (ADR 0249).
    ``may_wait`` says that its harness does not list one that only waits.
    """
    count = worker.descendants
    if worker.listed:
        standing = "listed as working"
        if count:
            standing += f", with {count} of its sub-agents"
    elif count:
        verb = "is" if count == 1 else "are"
        standing = f"not itself listed as working, but {count} of its sub-agents {verb}"
    else:
        standing = "not listed as working"
    if worker.state == "unknown":
        joined = ", but" if worker.listed else ";"
        standing += f"{joined} its session's liveness is unknown"
    elif worker.state == "asking":
        standing += f"; asking a person for permission since {worker.asked_at}"
    if not worker.listed and may_wait:
        standing += f". {may_wait}"
    return standing


def show_issue_work(
    current: Path, *, lookup: ProcessLookup = host_process_lookup
) -> list[str]:
    """Read the active Agent Runs recorded at the current Worktree.

    A run whose session has sub-agents listed as working is followed by
    them: they hold the run running, and one that was stopped or interrupted
    may never be reported stopped, so the line names the harness's way out
    (#374, #419).
    Then come the Workers the run assigned (ADR 0096), each saying whether
    its session lists it as working and how many of its sub-agents, since when
    it or one of them asks a person for permission (ADR 0249), and, for a
    harness that stops listing one that only waits, that it may be waiting
    (ADR 0188). The sub-agents under no Worker are counted after them, those
    of unknown parentage apart (ADR 0209).
    """
    git = Git(current, LOCAL_GIT_TIMEOUT)
    root = worktree_root(current, git)
    active, diagnostics = WorkStore(root).active()
    delegating: list[SessionLocation] = []
    workers = NO_WORKER_EVIDENCE
    unlistable: dict[Path, OSError] = {}
    if active:
        worktrees = repository_worktrees(root, git)
        stores = reachable_hook_stores(worktrees)
        delegating = sessions_with_live_subagents(
            worktrees, stores, lookup, on_unlistable=unlistable.__setitem__
        )
        workers = WorkerEvidence.recorded(stores, lookup)
    messages: list[str] = []
    for work in active:
        messages.append(
            f"{work.session_label}: {work.issue_reference} ({work.issue_id}) "
            f"since {work.started_at}"
            + (
                f"; relocation pending to {work.relocation.target_worktree}"
                if work.relocation is not None
                else ""
            )
        )
        for location in delegating:
            if location.record.evidence.match(work.evidence) != "same":
                continue
            record = location.record
            standing = subagent_standing(location)
            ended = record.outcome == "ended" and not standing.may_run_elsewhere
            verb = "ended with" if ended else "has"
            messages.append(
                f"  {work.session_label} {verb} "
                f"{named_subagents(record.live_subagents)}. "
                f"{subagent_way_out(standing).sentence}"
            )
        orphaned = _orphaned(work, lookup)
        # Observation reports nothing of an Orphaned Agent Run's Workers, so
        # nothing is said of a wait either.
        may_wait = None if orphaned else WAITING_SUBAGENTS_UNLISTED.get(work.harness)
        messages.extend(
            f"  assigned Worker {worker.worker_id} to {worker.issue_reference_hint} "
            f"({worker.issue_id}) at {worker.worktree}; "
            + _worker_standing(worker, may_wait)
            for worker in assigned_workers(
                work,
                NO_WORKER_EVIDENCE if orphaned else workers,
            )
        )
        if work.workers and not orphaned:
            messages.extend(_under_no_worker(work, delegating))
    messages.extend(
        f"{describe_unlistable('hook store', store, exc)}; sub-agents listed "
        "there are not shown"
        for store, exc in unlistable.items()
    )
    messages.extend(diagnostic.message for diagnostic in diagnostics)
    if not messages:
        messages = ["no active Issue work at this worktree"]
    return messages


def _under_no_worker(
    work: ActiveWork, delegating: Sequence[SessionLocation]
) -> list[str]:
    """Count the sub-agents the run's session lists that no Worker of it accounts for."""
    assigned = {worker.worker_id for worker in work.workers}
    lines: list[str] = []
    for location in delegating:
        if location.record.evidence.match(work.evidence) != "same":
            continue
        groups = location.record.lineage.by_worker(assigned)
        if groups.sessions_own:
            count = counted(len(groups.sessions_own), "sub-agent")
            lines.append(f"  {count} assigned to no Issue")
        if groups.unknown:
            lines.append(f"  {unknown_parentage(len(groups.unknown))}")
    return lines


# How many of a session's recent events ``work show`` lists, from how far back.
RECENT_SESSION_EVENTS = 20
RECENT_SESSION_DAYS = 7


def show_session_events(
    current: Path,
    *,
    lookup: ProcessLookup = host_process_lookup,
    environ: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> list[str]:
    """List the enclosing Agent Session's recent outcomes from the Event Log.

    Its hook and command outcomes, Agent Session and Agent Run changes and
    failures, at most :data:`RECENT_SESSION_EVENTS` of them from the last
    :data:`RECENT_SESSION_DAYS` days, read from every Worktree of the
    Repository and the machine-local fallback. A command a Sub-agent runs
    lists its session's. A command no supported session encloses lists
    nothing, as does a session with no such events.
    """
    git = Git(current, LOCAL_GIT_TIMEOUT)
    root = worktree_root(current, git)
    worktrees = repository_worktrees(root, git)
    try:
        session, _stores = enclosing_session(
            root, worktrees, command=None, lookup=lookup, environ=environ
        )
    except DashpotError:
        # Whatever keeps the session from being identified, the Issue work
        # ``work show`` lists stands on its own.
        return []
    moment = now if now is not None else datetime.now(UTC)
    selection = EventSelection(
        session=session.session_id,
        harness=session.harness,
        since=moment - timedelta(days=RECENT_SESSION_DAYS),
        outcomes_only=True,
    )
    events = recent_events(
        event_log_directories(worktrees), selection, limit=RECENT_SESSION_EVENTS
    )
    if not events:
        return []
    return [
        f"recent events of {session.session_label}:",
        *(f"  {describe_runtime_event(event)}" for event in events),
    ]


def _session_location(
    session: AgentSessionIdentity, stores: Sequence[Path], lookup: ProcessLookup
) -> SessionLocation | None:
    """Where the session's hooks last placed it, if they have placed it at all.

    A record that is ended or whose process is gone describes a session that
    is over, never where this live one is.
    """
    try:
        location = locate_agent_session(
            stores,
            lookup,
            harness=session.harness,
            session_id=session.session_id,
        )
    except ValueError as exc:
        raise IssueWorkError(
            f"the lifecycle hook record for {session.session_label} cannot be "
            f"read: {exc}; run 'dashpot integrate {session.harness} --status'"
        ) from exc
    if location is None or location.record.over:
        return None
    return location


def _stop_session_runs(
    session: AgentSessionIdentity,
    worktrees: Sequence[Path],
    lookup: ProcessLookup,
) -> tuple[list[tuple[Path, ActiveWork]], list[Diagnostic]]:
    """End the session's active runs at every Worktree of the Repository.

    Each Worktree's unreadable Work Store records come back beside the runs:
    a corrupt record could hide the very run this session is looking for.
    """
    selected, diagnostics = session_runs(session, worktrees)
    for _worktree, _store, work in selected:
        refuse_other_host_process(session, work, lookup)
    if selected and diagnostics:
        raise IssueWorkError(
            "; ".join(item.message for item in diagnostics)
            + "; unreadable Work Store records prevent safe ownership "
            "selection; nothing was removed"
        )
    stopped: list[tuple[Path, ActiveWork]] = []
    done: list[str] = []
    for worktree, store, work in selected:
        change_run(
            store,
            work,
            None,
            changed="this Agent Run changed before stopping; the changed run was not removed",
            done=done,
        )
        done += _ended_run(worktree, work)
        stopped.append((worktree, work))
    return stopped, diagnostics


def refuse_other_host_process(
    session: AgentSessionIdentity, work: ActiveWork, lookup: ProcessLookup
) -> None:
    """Refuse to change a run that another live or unobservable Host Process may own."""
    recorded = work.session_process
    if (recorded.key if recorded else None) != session.process_key and (
        recorded is None
        or session_liveness(
            recorded.key, lookup, namespace=recorded.pid_namespace
        ).liveness
        != "gone"
    ):
        raise IssueWorkError(
            "this Agent Session has an Agent Run owned by another live or "
            "unobservable runtime; nothing was changed"
        )


def change_run(
    store: WorkStore,
    expected: ActiveWork,
    replacement: ActiveWork | None,
    *,
    changed: str,
    done: Sequence[str] = (),
) -> None:
    """Replace an Agent Run, or end it when ``replacement`` is ``None``, if unchanged.

    ``changed`` is the command's own refusal of a run that is no longer the
    ``expected`` one, which is left as it is. ``done`` is what the command
    has already changed, which the refusal of a failed write states.
    """
    if not _write_run(store, expected, replacement, done=done):
        raise IssueWorkError(changed)


def _write_run(
    store: WorkStore,
    expected: ActiveWork,
    replacement: ActiveWork | None,
    *,
    done: Sequence[str] = (),
) -> bool:
    """Replace or end a run, returning whether it was still the ``expected`` one."""
    with _work_store_write(store, expected.session_key, done=done):
        if replacement is None:
            return store.stop_current(expected)
        return store.replace_current(expected, replacement)


@contextmanager
def _work_store_write(
    store: WorkStore, session_key: str, *, done: Sequence[str] = ()
) -> Generator[None]:
    """Refuse, naming the Work Store record, when a write to it fails.

    A ``ValueError`` is a record that became unreadable since the command
    read it. The refusal states what the command had already ``done``, which
    running it again completes.
    """
    try:
        yield
    except (OSError, ValueError) as exc:
        raise _failed_write(
            "Work Store record", store.record_path(session_key), exc, done
        ) from exc


@contextmanager
def _hook_record_write(
    record: Path, *, done: Sequence[str], kept: Sequence[str] = ()
) -> Generator[None]:
    """Refuse, naming the hook record, when a change of it fails.

    As :func:`_work_store_write` does, the refusal states what the command
    had already ``done``, which running it again completes. ``kept`` is what
    it was to forget and has not.
    """
    try:
        yield
    except (OSError, ValueError, HookRecordError) as exc:
        raise _failed_write("hook record", record, exc, done, kept) from exc


def _failed_write(
    kind: str,
    record: Path,
    exc: Exception,
    done: Sequence[str],
    kept: Sequence[str] = (),
) -> IssueWorkError:
    """The refusal of a failed write, with what the command had ``done`` and ``kept``."""
    return IssueWorkError(
        f"cannot change {kind} {record}: {exc}"
        + (f"; this command already {', '.join(done)}" if done else "")
        + (f"; it did not forget {', '.join(kept)}" if kept else "")
        + "; fix the cause, then run this command again"
    )


def _ended_run(worktree: Path, work: ActiveWork) -> list[str]:
    """State a run's end, and that of its Worker Assignments, as changes made."""
    return [
        f"ended the run on {work.issue_reference} at {worktree}",
        *([ended_assignments(work)] if work.workers else []),
    ]


def session_runs(
    session: AgentSessionIdentity, worktrees: Sequence[Path]
) -> tuple[list[tuple[Path, WorkStore, ActiveWork]], list[Diagnostic]]:
    """The session's Agent Run at each of ``worktrees``, with unreadable records' Diagnostics.

    More than one run means the session's runs conflict. An unreadable Work
    Store record could be one of the session's runs, so each caller decides
    what its Diagnostic means for its command.
    """
    found: list[tuple[Path, WorkStore, ActiveWork]] = []
    diagnostics: list[Diagnostic] = []
    for worktree in worktrees:
        store = WorkStore(worktree)
        work, store_diagnostics = _session_work(store, session)
        diagnostics.extend(store_diagnostics)
        if work is not None:
            found.append((worktree, store, work))
    return found, diagnostics


def _session_work_by_key(
    store: WorkStore, session_key: str
) -> tuple[ActiveWork | None, list[Diagnostic]]:
    """One session's recorded run by key, with the store's diagnostics."""
    active, diagnostics = store.active()
    found = next((work for work in active if work.session_key == session_key), None)
    return found, diagnostics


def _own_record_diagnostic(
    store: WorkStore, session_key: str, diagnostics: Sequence[Diagnostic]
) -> Diagnostic | None:
    """The diagnostic for exactly this session key's record, if it has one."""
    if not SESSION_KEY.fullmatch(session_key):
        return None
    source = f"work:{store.record_path(session_key)}"
    return next(
        (diagnostic for diagnostic in diagnostics if diagnostic.source == source),
        None,
    )


def _session_work(
    store: WorkStore, session: AgentSessionIdentity
) -> tuple[ActiveWork | None, list[Diagnostic]]:
    """Select one named run while refusing unresolved legacy ownership."""
    active, diagnostics = store.active()
    identity = SessionEvidence(session.harness, session.session_id, session.process_key)
    matches: list[ActiveWork] = []
    for work in active:
        relation = identity.match(work.evidence)
        if relation == "unresolved":
            raise IssueWorkError(
                f"ownership of legacy Agent Run {work.session_key} at {store.directory} "
                "is unresolved; nothing was changed. After its recorded process is "
                f"proved gone, run 'dashpot work stop --session {work.session_key}' "
                "at that Worktree, then declare Issue work again"
            )
        if relation == "same":
            matches.append(work)
        elif work.session_key == session.session_key:
            raise IssueWorkError(
                "the destination is occupied by a conflicting identity"
            )
    if len(matches) > 1:
        raise IssueWorkError(
            "conflicting Agent Runs for this Agent Session; inspect 'dashpot work show' "
            "and end the exact obsolete run with 'dashpot work stop --session'"
        )
    return next(iter(matches), None), diagnostics

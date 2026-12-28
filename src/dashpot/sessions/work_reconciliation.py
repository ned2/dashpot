"""Reconcile Agent Runs from published hook events."""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable, Generator, Iterable, Sequence
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path

from ..core.git import GitError
from ..core.record_store import RecordKeyError
from ..core.timestamps import observed_instant
from ..core.worktree_paths import repository_worktrees, same_path
from .harnesses import HookEvent, adapter, locates_session
from .hook_records import HookRecord, HookRecordStore, session_directory
from .hook_scan import (
    StoredSessionRecord,
    freshest_stored_record,
    group_histories,
    reachable_hook_stores,
    scan_hook_stores,
    session_record_named,
    stored_session_records,
)
from .liveness import LivenessProbe, session_liveness
from .processes import (
    ProcessIdentity,
    ProcessKey,
    ProcessLookup,
    host_process_lookup,
)
from .session_labels import work_session_label
from .session_matching import SessionEvidence
from .work_store import (
    ActiveWork,
    SessionProcess,
    WorkStore,
    end_session_runs,
)


def event_worktrees(record: HookRecord) -> list[Path]:
    """Every Worktree of the Repository a hook record places its session in.

    A record outside any Repository, or one whose Repository Git cannot list
    now, has none: the hook is never failed for it.
    """
    root = record.repository_root
    if root is None:
        return []
    try:
        return repository_worktrees(Path(root), timeout=2)
    except (GitError, OSError):
        return []


def hook_store_at(store: Path, worktrees: Sequence[Path]) -> HookRecordStore:
    """The hook store at ``store``, naming the Worktree whose Project-local state it is.

    Locking a Worktree's hook store may create its state directory, and the
    named checkout keeps that state out of Git.
    """
    owners = {session_directory(worktree).resolve(): worktree for worktree in worktrees}
    return HookRecordStore(store, checkout=owners.get(store.resolve()))


@contextmanager
def locked_session_stores(
    stores: Sequence[Path],
    worktrees: Sequence[Path],
    session_id: str,
    harness: str,
    *,
    create: bool = True,
) -> Generator[None]:
    """Hold the session's record locks in every one of ``stores``, in path order.

    Each store's are both keys of the identity, as ``locked_identity`` takes
    them, so no writer, release or prune of one of the session's records
    runs while they are held, and two reconciling hooks never deadlock. A
    caller that only reads or removes records (``create`` false) creates no
    store directory, and skips a store whose directory is gone.
    """
    hook_stores = sorted(
        (hook_store_at(store, worktrees) for store in stores),
        key=lambda store: str(store.lock_path(session_id)),
    )
    with ExitStack() as stack:
        for store in hook_stores:
            stack.enter_context(
                store.locked_identity(session_id, harness, create=create)
            )
        yield


def end_session_work(
    record: HookRecord,
    process: ProcessIdentity | None,
    *,
    worktrees: Sequence[Path],
) -> list[tuple[Path, ActiveWork]]:
    """Reconcile the Agent Run of a gracefully ended client session.

    An undeclared end is the session's own state, so ending its run is the
    same housekeeping as removing the hook record (ADR 0015).
    It is looked for at every Worktree of the Repository the session ended
    in, since a session holds one run across them (ADR 0009). A declared Codex
    Relocation Intent instead preserves the run for target verification (ADR
    0029); a client that ends outside any Repository has no Work Store to
    reconcile. ``worktrees`` are the Repository's (``event_worktrees``).
    """
    if not worktrees:
        return []
    return end_session_runs(
        worktrees,
        record.harness,
        record.session_id,
        process.key if process else None,
        ended_at=record.last_activity_at,
    )


def continue_session_work(
    record: HookRecord,
    process: ProcessIdentity | None,
    lookup: ProcessLookup = host_process_lookup,
) -> ActiveWork | None:
    """Carry an Orphaned Agent Run over to its session's new host process.

    A session whose process ended without ``SessionEnd`` and that publishes
    again from a new process under the same Agent Session Identity is the same
    engagement continuing, so its run keeps its identity, ``startedAt``, and
    Issue Binding (ADR 0053). That holds only where the harness runs each
    session in its own process, the recorded process is proved gone rather
    than unobservable, and the hook arrives at the Worktree holding the run.
    Of two clients resuming together only the first continues the run
    (``continue_run_under``). Returns the continued run, or ``None`` when
    nothing was carried over.
    """
    harness = record.harness
    if process is None or not adapter(harness).exclusive_session_process:
        return None
    root = record.repository_root
    if root is None:
        return None
    store = WorkStore(Path(root))
    # Most hooks come from a session with no run here; they stop at this
    # check rather than paying for a process probe or Git.
    if not store.directory.is_dir():
        return None
    try:
        active, _diagnostics = store.active()
    except OSError:
        return None
    session_id = record.session_id
    identity = SessionEvidence(harness, session_id)
    for work in active:
        if identity.match(work.evidence) != "same" or work.relocation is not None:
            continue
        recorded = work.session_process
        if recorded is None or recorded.key == process.key:
            continue
        if (
            session_liveness(
                recorded.key, lookup, namespace=recorded.pid_namespace
            ).liveness
            != "gone"
        ):
            continue
        continued = continue_run_under(Path(root), work, session_id, process)
        if continued is not None:
            return continued
    return None


def continue_run_under(
    worktree: Path, work: ActiveWork, session_id: str, process: ProcessIdentity
) -> ActiveWork | None:
    """Record the run under its session's new Host Process, where it already is.

    The run keeps everything else: its identity, ``startedAt``, Issue Binding,
    Relocation Intent and Worker Assignments. The replacement compares the
    complete record under its lock, so a run changed since it was read, by a
    command or by another continuation, is left as it is. Returns the
    continued run, or ``None`` when nothing was written.
    """
    continued = replace(
        work,
        session_label=work_session_label(work.harness, session_id, pid=process.pid),
        session_process=SessionProcess.of(process),
    )
    try:
        replaced = WorkStore(worktree).replace_current(work, continued)
    except (OSError, RecordKeyError, ValueError):
        return None
    return continued if replaced else None


def complete_session_work_relocation(
    record: HookRecord,
    process: ProcessIdentity | None,
    lookup: ProcessLookup = host_process_lookup,
    *,
    global_store: Path | None = None,
    worktrees: Sequence[Path] | None = None,
) -> ActiveWork | None:
    """Complete a declared Codex relocation proved by this target hook record.

    ``worktrees`` are the Repository's, when the caller has them. Every
    reachable hook store is checked for a client still running elsewhere,
    the global one too (``global_store``, else the machine's), since it holds
    the records of Worktrees whose checkout is not configured (ADR 0069). A
    run already at the target with the same ``run_id`` and no intent is the
    move a crash interrupted between its two writes: completion adopts it,
    refreshed from this hook, and removes the origin's copy (ADR 0029).
    Returns the relocated Agent Run, or ``None`` when nothing moved.
    """
    if record.harness != "codex":
        return None
    root = record.repository_root
    if root is None:
        return None
    try:
        target = Path(root).resolve()
    except (OSError, ValueError):
        return None
    if worktrees is None:
        try:
            worktrees = repository_worktrees(target, timeout=2)
        except (GitError, OSError):
            return None
    session_id = record.session_id
    # Almost every hook comes from a session with no intent naming this
    # Worktree; it stops at this read rather than locking every hook store
    # of the Repository. Everything is read again under the locks.
    if not _declares_relocation_to(worktrees, session_id, target):
        return None
    # Locking a store creates it, so a store that does not exist, which holds
    # no record to check, is left uncreated.
    stores = [
        store
        for store in reachable_hook_stores(worktrees, global_store)
        if store.is_dir()
    ]
    with locked_session_stores(stores, worktrees, session_id, "codex", create=False):
        if not _sequential_target_is_confirmed(stores, session_id, target, lookup):
            return None
        matching: list[tuple[Path, WorkStore, ActiveWork]] = []
        for worktree in worktrees:
            store = WorkStore(worktree)
            try:
                active, diagnostics = store.active()
            except OSError:
                return None
            if diagnostics:
                return None
            for candidate in active:
                relation = SessionEvidence("codex", session_id).match(
                    candidate.evidence
                )
                if relation == "unresolved":
                    return None
                if relation == "same":
                    matching.append((worktree, store, candidate))
        pending_matches = [
            item for item in matching if _intends_relocation_to(item[2], target)
        ]
        if len(pending_matches) != 1:
            return None
        source_worktree, source, work = pending_matches[0]
        if any(
            not same_path(candidate_worktree, target)
            or candidate.session_key != work.session_key
            for candidate_worktree, _store, candidate in matching
            if candidate != work
        ):
            return None
        if same_path(source_worktree, target):
            return None
        session_process = SessionProcess.of(process) if process is not None else None
        # The crash window of an earlier completion left this run at both.
        repairing = next(
            (
                candidate
                for candidate_worktree, _store, candidate in matching
                if same_path(candidate_worktree, target)
                and candidate.run_id == work.run_id
                and candidate.relocation is None
            ),
            None,
        )
        relocated = replace(
            work if repairing is None else repairing,
            session_label=work_session_label(
                "codex", session_id, pid=process.pid if process is not None else None
            ),
            session_process=session_process,
            working_directory=record.cwd,
            branch=record.branch,
            relocation=None,
        )
        try:
            moved = source.complete_relocation(
                work, WorkStore(target), relocated, repairing=repairing
            )
        except (OSError, RecordKeyError, ValueError):
            return None
        return relocated if moved else None


def _declares_relocation_to(
    worktrees: Sequence[Path], session_id: str, target: Path
) -> bool:
    """Whether a run of the Codex session holds a Relocation Intent naming ``target``.

    Read without a lock: a record replaced meanwhile is read again under the
    locks before anything moves.
    """
    return _holds_run(
        worktrees,
        SessionEvidence("codex", session_id),
        lambda work: _intends_relocation_to(work, target),
        # Completion refuses while any record is unreadable.
        unreadable=False,
    )


def _holds_run(
    worktrees: Iterable[Path],
    identity: SessionEvidence,
    wanted: Callable[[ActiveWork], bool],
    *,
    unreadable: bool,
) -> bool:
    """Whether a Worktree holds a run of ``identity`` that ``wanted`` accepts.

    Read without a lock, to decide whether taking one is worthwhile.
    ``unreadable`` is the answer for a Work Store, or a record in one, that
    cannot be read.
    """
    for worktree in worktrees:
        store = WorkStore(worktree)
        try:
            # Listed here because ``active`` reads a directory it cannot list
            # as an empty one.
            if not any(name.endswith(".json") for name in os.listdir(store.directory)):
                continue
            active, diagnostics = store.active()
        except FileNotFoundError:
            continue
        except OSError:
            if unreadable:
                return True
            continue
        # A record listed but not read went, or its directory failed, between.
        if unreadable and (diagnostics or not active):
            return True
        if any(
            identity.match(work.evidence) == "same" and wanted(work) for work in active
        ):
            return True
    return False


def _intends_relocation_to(work: ActiveWork, target: Path) -> bool:
    """Whether the run holds a Relocation Intent naming ``target``."""
    intent = work.relocation
    return intent is not None and same_path(Path(intent.target_worktree), target)


def _sequential_target_is_confirmed(
    stores: Sequence[Path],
    session_id: str,
    target: Path,
    lookup: ProcessLookup,
) -> bool:
    """Whether no same-identity client may still run elsewhere.

    That is, no current record of the session's ``SessionHistory`` places it
    anywhere but ``target``, and every record of the identity was readable.
    """
    unreadable = False

    def named(path: Path) -> bool:
        return session_record_named(path, session_id, "codex")

    def reject_unreadable(_path: Path, _exc: Exception) -> None:
        nonlocal unreadable
        unreadable = True

    identity = SessionEvidence("codex", session_id)
    histories = group_histories(
        scanned
        for scanned in scan_hook_stores(
            stores,
            LivenessProbe(lookup),
            select=named,
            on_unreadable=reject_unreadable,
        )
        if identity.match(scanned.record.evidence) == "same"
    )
    if any(
        not same_path(scanned.record.worktree, target)
        for history in histories
        for scanned in history.current
    ):
        return False
    return not unreadable


def carry_live_session_work(
    record: HookRecord,
    event: HookEvent,
    process: ProcessIdentity | None,
    *,
    worktrees: Sequence[Path],
    written: Path,
    global_store: Path | None = None,
) -> ActiveWork | None:
    """Carry an active Agent Run to the Worktree its session now executes at.

    This is a Live Relocation (ADR 0067): the session kept its Agent Session
    Identity and Host Process and continues at another Worktree of the same
    Repository with no ``SessionEnd``, ``SessionStart`` or Relocation Intent
    to say so. ``record`` is the hook record H just written to the store at
    ``written``, at Worktree B; the run moves from Worktree A with its session
    key, ``run_id``, ``startedAt`` and Issue Binding, adopting B's ``cwd``
    and Branch, only under every condition the lifecycle design numbers:

    1. the run's recorded identity is H's; an unresolved legacy run never is;
    2. H's Host Process is the run's recorded one, both observed;
    3. H's event is its harness's designated, session-scoped location evidence;
    4. B is another Worktree of A's Repository;
    5. under the session's hook-store locks, H is the identity's freshest
       record, and the freshest record outside B is at A, from the same Host
       Process, and not ended;
    6. B's store has seen no ``SessionStart`` for the session since that
       record at A (``lastSessionStartAt``), so a restart is never a move;
    7. B holds no other run for the session;
    8. a pending Relocation Intent names exactly B, and the carry completes
       and clears it.

    It never creates a run, so an unbound session stays unbound. A crash
    between writing B and removing A leaves the same run at both; the next
    carry finds that pair and removes A's copy. Returns the carried run, or
    ``None`` when nothing moved.
    """
    harness = record.harness
    if process is None or not locates_session(harness, event):
        return None
    root = record.repository_root
    if root is None:
        return None
    target = next(
        (worktree for worktree in worktrees if same_path(worktree, Path(root))), None
    )
    if target is None:
        return None
    session_id = record.session_id
    # Most designated events come from a session with no run elsewhere; they
    # stop at this read rather than locking and reading every hook store.
    # Everything is read again under the locks. A run moving between two other
    # Worktrees meanwhile is written at its destination before it leaves its
    # origin, so one pass can miss it at both; the second then finds it.
    elsewhere = [worktree for worktree in worktrees if worktree != target]
    if not any(
        _holds_run(
            elsewhere,
            SessionEvidence(harness, session_id),
            lambda work: work.evidence.process_key == process.key,
            unreadable=True,
        )
        for _pass in range(2)
    ):
        return None
    # The store H was written to is one of these: the publisher routes only to
    # a reachable store.
    stores = [
        store
        for store in reachable_hook_stores(worktrees, global_store)
        if store.is_dir()
    ]
    with locked_session_stores(stores, worktrees, session_id, harness):
        origin = _live_origin(record, process, stores, written, target)
        if origin is None:
            return None
        return _carry_run(record, process, worktrees, target, origin)


def _live_origin(
    record: HookRecord,
    process: ProcessIdentity,
    stores: Sequence[Path],
    written: Path,
    target: Path,
) -> StoredSessionRecord | None:
    """The record at A that H follows in the same incarnation (conditions 5 and 6)."""
    harness = record.harness
    session_id = record.session_id
    records, unreadable = stored_session_records(stores, harness, session_id)
    # A record that cannot be read may be the freshest; nothing moves on it
    # (ADR 0070).
    if unreadable:
        return None
    stamp = observed_instant(record.last_activity_at)
    here = next((item for item in records if same_path(item.store, written)), None)
    # H must still be what the store holds: a later event decides for itself.
    if here is None or here.last_activity != stamp:
        return None
    if any(item.last_activity > stamp for item in records):
        return None
    origin = freshest_stored_record(
        item for item in records if not same_path(item.worktree, target)
    )
    if (
        origin is None
        or origin.record.state == "ended"
        or origin.process_key != process.key
    ):
        return None
    started = here.record.last_session_start_at
    if started is not None and observed_instant(started) > origin.last_activity:
        return None
    return origin


def _carry_run(
    record: HookRecord,
    process: ProcessIdentity,
    worktrees: Sequence[Path],
    target: Path,
    origin: StoredSessionRecord,
) -> ActiveWork | None:
    """Move the session's run from the origin's Worktree to ``target`` (conditions 1, 2, 7, 8)."""
    identity = SessionEvidence(
        record.harness,
        record.session_id,
    )
    at_target: list[ActiveWork] = []
    elsewhere: list[tuple[Path, WorkStore, ActiveWork]] = []
    for worktree in worktrees:
        store = WorkStore(worktree)
        try:
            active, diagnostics = store.active()
        except OSError:
            return None
        if worktree == target:
            # An unreadable or unresolved record at B may be a competing run
            # (ADR 0070).
            if diagnostics:
                return None
            for candidate in active:
                relation = identity.match(candidate.evidence)
                if relation == "unresolved":
                    return None
                if relation == "same":
                    at_target.append(candidate)
            continue
        elsewhere.extend(
            (worktree, store, candidate)
            for candidate in active
            if identity.match(candidate.evidence) == "same"
        )
    if len(elsewhere) != 1:
        return None
    source_worktree, source, work = elsewhere[0]
    if not same_path(source_worktree, origin.worktree):
        return None
    recorded = work.session_process
    if recorded is None or recorded.key != process.key:
        return None
    intent = work.relocation
    if intent is not None and not same_path(Path(intent.target_worktree), target):
        return None
    if any(candidate.session_key != work.session_key for candidate in at_target):
        return None
    relocated = replace(
        work,
        working_directory=record.cwd,
        branch=record.branch,
        relocation=None,
    )
    # The crash window of an earlier carry left this run at both; finishing
    # it removes A's copy and keeps B's as it is.
    repaired = next(
        (candidate for candidate in at_target if candidate.run_id == work.run_id),
        None,
    )
    if repaired is not None:
        relocated = repaired
    try:
        moved = source.complete_relocation(work, WorkStore(target), relocated)
    except (OSError, RecordKeyError, ValueError):
        return None
    return relocated if moved else None


def records_left_behind(
    records: Iterable[StoredSessionRecord],
    record: HookRecord,
    *,
    worktrees: Sequence[Path],
    written: Path,
) -> list[StoredSessionRecord]:
    """The session's older live records in stores other than the one at ``written``.

    ``records`` are the session's as the publisher read them before it writes
    the ``SessionEnd`` ``record``. The end keeps the working sub-agents of
    those it speaks for before ``remove_ended_session_records`` removes them
    (ADR 0205).
    """
    return [
        item
        for item in records
        if not same_path(item.store, written) and _left_before(item, record, worktrees)
    ]


def _left_before(
    item: StoredSessionRecord, ending: HookRecord, worktrees: Sequence[Path]
) -> bool:
    """Whether ``item`` is a live record of the Repository no newer than ``ending``."""
    return (
        # An ended record never reads live; one is kept only for the
        # sub-agents an earlier end left working (ADR 0095).
        not item.record.ended
        and item.last_activity <= observed_instant(ending.last_activity_at)
        and any(same_path(item.worktree, one) for one in worktrees)
    )


def remove_ended_session_records(
    record: HookRecord,
    ended_by: ProcessKey | None,
    *,
    accounted: frozenset[str],
    worktrees: Sequence[Path],
    written: Path,
    global_store: Path | None = None,
) -> None:
    """Remove the ended session's older records elsewhere in its Repository.

    A shared Host Process such as the Codex daemon outlives the session, so a
    record a session left at the Worktree it moved on from would otherwise
    become its freshest once its ``SessionEnd`` removed the newer one, and
    read live there until the process exits (ADR 0067). ``record`` is the
    ``SessionEnd`` just published to the store at ``written``. Under the
    session's hook-store locks, a record in any other reachable store is
    removed only when it carries the session's own identity, places it at a
    Worktree of the Repository, is not newer than the ``SessionEnd``, and
    names either ``ended_by``, the Host Process the end was given to, or none.
    A record naming another process is kept, as is any that names one when the
    end was given to none. So is one listing a sub-agent that is not among
    ``accounted``, the ones the end kept (ADR 0205). The global store counts as
    one of those stores, since it holds records of Worktrees whose checkout is
    not configured (ADR 0069).
    """
    if not worktrees:
        return
    harness = record.harness
    session_id = record.session_id
    stores = [
        store
        for store in reachable_hook_stores(worktrees, global_store)
        if store.is_dir() and not same_path(store, written)
    ]
    with locked_session_stores(stores, worktrees, session_id, harness, create=False):
        records, _unreadable = stored_session_records(stores, harness, session_id)
        for item in records:
            if (
                item.process_key not in (None, ended_by)
                or not _left_before(item, record, worktrees)
                or not accounted.issuperset(item.record.live_subagents)
            ):
                continue
            # A record that cannot be removed now is left for observation,
            # which reads it as the session's and prunes it once gone.
            with contextlib.suppress(OSError):
                item.path.unlink()

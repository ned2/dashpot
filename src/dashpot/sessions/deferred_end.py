"""Settle a deferred ``SessionEnd`` by what follows it.

A managed Codex daemon publishes the same ``SessionEnd`` for a thread it
unloads as for every thread it holds when it is stopped or restarted, and it
waits for the hook before it exits, so the hook cannot see which it was. The
publisher therefore hands such an end to a detached settler, which watches the
daemon for a bounded window: a daemon that keeps running unloaded the thread,
and the run ends as any ``SessionEnd`` ends it; a daemon that exits leaves the
run an Orphaned Agent Run, recoverable with ``work start`` (ADR 0086). A session
that starts again at its run's Worktree inside the window keeps the run, under
whichever Host Process it resumed in (ADR 0164). A run the settler ends leaves
the session an Ended-Run Notice, which its next turn is told of (ADR 0176).

Claude Code's background supervisor brings a ``--bg`` session back in a new
process when its worker is killed, and that worker's ``SessionEnd`` reads as a
stopped one's does. Its settler watches for the session instead: one that
starts again keeps its run, and one that does not ends it (ADR 0187).
"""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ..core.pydantic import NonEmptyString, PublishedModel
from ..core.timestamps import observed_instant
from ..core.worktree_paths import same_path
from .ended_run_notices import leave_ended_run_notices
from .harnesses import HarnessName, HookSessionIdentity, adapter
from .hook_records import HookRecord
from .hook_scan import (
    StoredSessionRecord,
    freshest_stored_record,
    reachable_hook_stores,
    stored_session_records,
)
from .liveness import session_liveness
from .processes import (
    ProcessIdentity,
    ProcessLookup,
    ProcessPresent,
    host_process_lookup,
    recorded_process_lookup,
)
from .work_reconciliation import continue_run_under
from .work_store import (
    ActiveWork,
    SessionProcess,
    WorkStore,
    end_session_runs,
    session_runs_to_end,
)

# Measured at 0.160.0, the daemon exits within about 0.1 s of its last
# SessionEnd hook, and Codex kills a SessionEnd hook at about 3 s although its
# configuration names 30 s: a stop or restart ended the daemon well inside
# this window.
SETTLE_SECONDS = 10.0
# At 2.1.358 Claude Code's supervisor starts a terminated worker's session
# again some 10 to 15 s after its ``SessionEnd`` (ADR 0187); twice that leaves
# room for a slower machine, and for the ``SessionStart`` hook that proves the
# return to use its whole 10 s timeout.
RETURN_SECONDS = 30.0
POLL_SECONDS = 0.5
# How long a settler watches a run it has handed over for an end the client's
# own SessionEnd hook missed. The hook has only its record left to remove.
CONFIRM_SECONDS = 2.0
# The module whose ``settle`` entry a settler runs; the root hook module, so
# the settler records its Event Log as the hook it completes.
SETTLER_MODULE = "dashpot.hook"
SETTLE_COMMAND = "settle"


# What settles a deferred end: whether its Host Process keeps running, or
# whether its session starts again.
type Settles = Literal["host-fate", "session-return"]


class DeferredEnd(PublishedModel):
    """A ``SessionEnd`` whose runs end only once what follows it is seen.

    ``settles_by`` says what that is. The end names the session, the Host
    Process it came from, when it ended, and every Worktree of its Repository,
    so the settler can end the same runs the publisher would have ended.
    """

    settles_by: Settles
    harness: HarnessName
    session_id: HookSessionIdentity
    host: SessionProcess
    ended_at: str | None
    worktrees: tuple[NonEmptyString, ...]
    cwd: NonEmptyString

    def wire(self) -> str:
        """The settler's argument: this end as JSON."""
        return self.model_dump_json(by_alias=True)

    @classmethod
    def parse(cls, text: str) -> DeferredEnd:
        """Read a settler's argument, raising ``ValueError`` when it is not one."""
        return cls.model_validate_json(text)


@dataclass(frozen=True, slots=True)
class Settlement:
    """What a settler did to the runs of one deferred end.

    ``ended`` when the unload stood, ``continued`` when the resumed session's
    other Host Process took its run over, and ``unchanged`` when every run was
    left as it was. ``runs`` are the runs it ended, or the one it handed
    over, each with its Worktree.
    """

    change: Literal["ended", "continued", "unchanged"] = "unchanged"
    runs: tuple[tuple[Path, ActiveWork], ...] = ()


@dataclass(frozen=True, slots=True)
class ResumedRun:
    """A deferred run whose session has started again at the run's Worktree.

    ``process`` is the Host Process the resumed session's hook record names,
    or ``None`` when its hook could not observe one.
    """

    worktree: Path
    work: ActiveWork
    process: ProcessIdentity | None


# Starts the settler for one deferred end; the suite substitutes a recorder.
Settler = Callable[[DeferredEnd], None]


def session_end_settles_by(
    record: HookRecord, process: ProcessIdentity, lookup: ProcessLookup
) -> Settles | None:
    """What settles this ``SessionEnd``'s runs, or ``None`` when they end at once.

    Only a Host Process its Harness Adapter names defers; every other end is
    the session's own and ends its run at once (ADR 0015).
    """
    harness = adapter(record.harness)

    def parent() -> ProcessIdentity | None:
        observed = recorded_process_lookup(lookup, process.pid_namespace)(
            process.parent_pid
        )
        return observed.identity if isinstance(observed, ProcessPresent) else None

    if harness.defers_session_end(process):
        return "host-fate"
    if harness.is_supervised(process, parent):
        return "session-return"
    return None


def pending_session_end(
    record: HookRecord,
    process: ProcessIdentity,
    settles_by: Settles,
    *,
    worktrees: Sequence[Path],
) -> tuple[DeferredEnd, list[tuple[Path, ActiveWork]]] | None:
    """The settler's end of the runs this ``SessionEnd`` would end, and those runs.

    Nothing is written: the runs stay as they are until the settler decides.
    A session with no run here, the common case, has none and needs no
    settler at all.
    """
    if not worktrees:
        return None
    harness = record.harness
    session_id = record.session_id
    ended_at = record.last_activity_at
    pending = session_runs_to_end(
        worktrees, harness, session_id, process.key, ended_at=ended_at
    )
    if not pending:
        return None
    deferred = DeferredEnd(
        settles_by=settles_by,
        harness=harness,
        session_id=session_id,
        host=SessionProcess.of(process),
        ended_at=ended_at,
        worktrees=tuple(str(worktree) for worktree in worktrees),
        cwd=record.cwd,
    )
    return deferred, pending


def settle_session_end(
    deferred: DeferredEnd,
    lookup: ProcessLookup = host_process_lookup,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Settlement:
    """End the deferred runs, or keep them, by what settles this end."""
    if deferred.settles_by == "session-return":
        return _settle_by_return(deferred, clock=clock, sleep=sleep)
    return _settle_by_host_fate(deferred, lookup, clock=clock, sleep=sleep)


def _settle_by_return(
    deferred: DeferredEnd,
    *,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> Settlement:
    """End the deferred runs unless the supervisor brings their session back.

    A session that has started again, at any Worktree, keeps its runs exactly
    as they are: its new Host Process's own hook continues the one at its
    Worktree (ADR 0053), and one elsewhere waits, orphaned, for the
    session's next turn there. When it is still unknown at the deadline
    whether the session has started again, nothing ends.
    """
    worktrees = [Path(worktree) for worktree in deferred.worktrees]
    deadline = clock() + RETURN_SECONDS
    while True:
        returned = _session_returned(deferred, worktrees)
        if returned:
            return Settlement()
        if clock() >= deadline:
            break
        sleep(POLL_SECONDS)
    if returned is None:
        return Settlement()
    ended = end_session_runs(
        worktrees,
        deferred.harness,
        deferred.session_id,
        deferred.host.key,
        ended_at=deferred.ended_at,
    )
    return Settlement("ended", tuple(ended)) if ended else Settlement()


def _session_returned(deferred: DeferredEnd, worktrees: Sequence[Path]) -> bool | None:
    """Whether the session has started again since its end; ``None`` when unknown.

    The evidence is a hook record of the session that carries a
    ``SessionStart`` later than the deferred end, which the record of a
    session that has ended again no longer does. A record that
    cannot be read may be that one, and an end with no time orders nothing.
    """
    if deferred.ended_at is None:
        return None
    ended_at = observed_instant(deferred.ended_at)
    records, unreadable = _session_records(deferred, worktrees)
    if any(
        observed_instant(item.record.last_session_start_at) > ended_at
        for item in records
    ):
        return True
    return None if unreadable else False


def _settle_by_host_fate(
    deferred: DeferredEnd,
    lookup: ProcessLookup,
    *,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> Settlement:
    """End the deferred runs, or keep the one whose session has resumed.

    A host proved gone was stopped or restarted, so its runs are left as
    Orphaned Agent Runs. A host still live unloaded the thread. At each poll
    that finds it live, a session that has started again at its run's
    Worktree (``_resumed_run``) keeps the run: the next end is the resumed
    session's own. One resumed on the same host still matches its run, which
    stays as it is. One resumed in another Host Process, as Codex does when
    the resume carries launch options, takes the run over once that process
    is observed live (``_hand_over``).

    Otherwise the runs end at the deadline, through the Work Store's
    compare-and-delete, so one a ``work start`` or ``work stop`` changed
    meanwhile is left as that command left it. A host, or a resumed session's
    process, that cannot be observed at the deadline ends nothing and is
    handed nothing: unknown is never evidence of either. A run that ends
    leaves its session an Ended-Run Notice (ADR 0176).
    """
    worktrees = [Path(worktree) for worktree in deferred.worktrees]
    key = deferred.host.key
    deadline = clock() + SETTLE_SECONDS
    while True:
        undecided = False
        liveness = session_liveness(
            key, lookup, namespace=deferred.host.pid_namespace
        ).liveness
        if liveness == "gone":
            return Settlement()
        resumed = _resumed_run(deferred, worktrees) if liveness == "live" else None
        if resumed is not None:
            process = resumed.process
            if process is None:
                undecided = True
            elif process.key == key:
                return Settlement()
            else:
                client = session_liveness(
                    process.key, lookup, namespace=process.pid_namespace
                ).liveness
                if client == "live":
                    return _hand_over(
                        deferred, worktrees, resumed, process, clock=clock, sleep=sleep
                    )
                undecided = client == "unknown"
        if clock() >= deadline:
            break
        sleep(POLL_SECONDS)
    if liveness != "live" or undecided:
        return Settlement()
    ended = end_session_runs(
        worktrees,
        deferred.harness,
        deferred.session_id,
        key,
        ended_at=deferred.ended_at,
    )
    leave_ended_run_notices(ended, ended_at=deferred.ended_at)
    return Settlement("ended", tuple(ended)) if ended else Settlement()


def _hand_over(
    deferred: DeferredEnd,
    worktrees: Sequence[Path],
    resumed: ResumedRun,
    process: ProcessIdentity,
    *,
    clock: Callable[[], float],
    sleep: Callable[[float], None],
) -> Settlement:
    """Hand a run to its resumed session's live Host Process, whose end then ends it.

    A ``SessionEnd`` hook of that process which looked for the run just before
    the hand-over found it still under the daemon, and ended nothing. So the
    settler watches the session's record a little longer, and ends the run
    itself once the record shows the session has ended.
    """
    continued = continue_run_under(
        resumed.worktree, resumed.work, deferred.session_id, process
    )
    if continued is None:
        return Settlement()
    # The unload stands for any other run of the session that still names the
    # daemon, such as the copy an interrupted Live Relocation leaves behind.
    # The session still holds the run handed over, so no notice is left.
    end_session_runs(
        worktrees,
        deferred.harness,
        deferred.session_id,
        deferred.host.key,
        ended_at=deferred.ended_at,
    )
    runs = ((resumed.worktree, continued),)
    deadline = clock() + CONFIRM_SECONDS
    while clock() < deadline:
        sleep(POLL_SECONDS)
        records, unreadable = _session_records(deferred, worktrees)
        freshest = freshest_stored_record(records)
        if unreadable or (freshest is not None and not freshest.record.ended):
            continue
        try:
            missed = WorkStore(resumed.worktree).stop_current(continued)
        except (OSError, ValueError):
            missed = False
        if missed:
            leave_ended_run_notices(
                runs,
                ended_at=None if freshest is None else freshest.record.last_activity_at,
            )
        return Settlement("ended" if missed else "continued", runs)
    return Settlement("continued", runs)


def _session_records(
    deferred: DeferredEnd, worktrees: Sequence[Path]
) -> tuple[list[StoredSessionRecord], int]:
    """The session's hook records in every store it can publish to."""
    return stored_session_records(
        reachable_hook_stores(worktrees), deferred.harness, deferred.session_id
    )


def _resumed_run(deferred: DeferredEnd, worktrees: Sequence[Path]) -> ResumedRun | None:
    """The deferred run whose session has started again where the run is.

    The evidence is the session's freshest hook record: it places the session
    at the run's Worktree, has not ended, and carries a ``SessionStart`` later
    than the deferred end. A start at another Worktree is no such evidence,
    since only a declared relocation takes a run there (ADR 0029).
    """
    if deferred.ended_at is None:
        return None
    # A record that cannot be read is no evidence of a resume, so it does not
    # hold back the end the daemon published.
    records, _unreadable = _session_records(deferred, worktrees)
    freshest = freshest_stored_record(records)
    if freshest is None or freshest.record.ended:
        return None
    started = observed_instant(freshest.record.last_session_start_at)
    if started <= observed_instant(deferred.ended_at):
        return None
    process = freshest.record.session_process
    for worktree, work in session_runs_to_end(
        worktrees,
        deferred.harness,
        deferred.session_id,
        deferred.host.key,
        ended_at=deferred.ended_at,
    ):
        if same_path(worktree, freshest.worktree):
            return ResumedRun(
                worktree, work, None if process is None else process.identity
            )
    return None


def settler_command(deferred: DeferredEnd) -> list[str]:
    """The command a detached settler runs: this interpreter and the hook module.

    ``-P`` keeps the working directory off the module path, so no module of
    the session's Project can shadow one the settler imports.
    """
    return [
        sys.executable,
        "-P",
        "-m",
        SETTLER_MODULE,
        SETTLE_COMMAND,
        deferred.wire(),
    ]


def spawn_settler(
    deferred: DeferredEnd,
    popen: Callable[..., object] = subprocess.Popen,
) -> None:
    """Start the settler in a session of its own, holding none of the hook's streams.

    Codex waits for its hook's output to close and kills the hook's process
    when it is slow, and the daemon, like an ended Claude Code worker, then
    exits; the settler must outlive all three, so it shares no stream, process
    group or session with the hook.
    It runs at the filesystem root rather than in the session's directory:
    every path it needs is in the deferred end, absolute.
    """
    popen(
        settler_command(deferred),
        cwd="/",
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True,
    )

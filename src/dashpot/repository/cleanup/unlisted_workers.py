"""Warn of a Worker declared to work in a Worktree and not listed as working.

A Claude Code sub-agent that waits on background work of its own is not
listed as working until it resumes, so no ``sub-agent`` blocker covers it
(ADR 0188). Its Lead's Worker Assignment may still name the Worktree a
person is about to remove. That says where the Lead sent it, never where it
is (ADR 0096), and a finished Worker looks the same, so it warns beside that
Worktree and blocks nothing (ADR 0206). A Work Store that could not be read
may hold such an assignment, which is said in the same place.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path

from ...core.harness_names import HARNESS_DISPLAY
from ...core.worktree_paths import same_path
from ...sessions.hook_scan import reachable_hook_stores, sessions_with_live_subagents
from ...sessions.liveness import LivenessProbe
from ...sessions.orphaned_runs import orphaned_process
from ...sessions.processes import ProcessLookup
from ...sessions.session_exits import WAITING_SUBAGENTS_UNLISTED
from .sub_agents import RecordedRuns
from .targets import UnlistedWorker, UnreadAssignments


def unlisted_workers(
    path: Path,
    worktrees: Sequence[Path],
    recorded: RecordedRuns,
    lookup: ProcessLookup,
) -> tuple[UnlistedWorker, ...]:
    """The Workers declared to work at ``path`` that no session lists as working.

    Only a harness that stops listing a sub-agent while it waits counts, and
    only a Lead whose Agent Run is not orphaned: observation reports nothing
    of an orphaned run's Workers either. A Lead of unknown liveness counts,
    as it does for the ``sub-agent`` blocker. Listed is what that blocker
    counts, so a Worker it lists itself is never warned of too, while one of
    which it lists only sub-agents is (ADR 0209). An assignment is
    made only by a session with a confirmed identity, so a run that names
    none has no Worker to report.
    """
    probe = LivenessProbe(lookup)
    declared = {
        (work.harness, work.session_id, worker.worker_id): UnlistedWorker(
            worker_id=worker.worker_id,
            issue_id=worker.issue_id,
            issue_reference_hint=worker.issue_reference,
            harness=work.harness,
            session_id=work.session_id,
            lead_worktree=work.working_directory,
        )
        for work in recorded.runs
        if work.session_id is not None and work.harness in WAITING_SUBAGENTS_UNLISTED
        for worker in work.workers
        if same_path(Path(worker.worktree), path)
        and orphaned_process(
            work,
            lambda process: probe.observe(process.key, namespace=process.pid_namespace),
        )
        is None
    }
    if not declared:
        return ()
    listed = {
        (location.record.harness, location.record.session_id, agent)
        for location in sessions_with_live_subagents(
            worktrees, reachable_hook_stores(worktrees), lookup
        )
        for agent in location.record.live_subagents
    }
    return tuple(worker for key, worker in declared.items() if key not in listed)


def unread_assignments(
    path: Path, recorded: RecordedRuns
) -> tuple[UnreadAssignments, ...]:
    """What could not be read and may assign a Worker to ``path``.

    The Work Store of ``path`` itself is left out: a ``work-store`` blocker
    already names it, and holds the Worktree (ADR 0282).
    """
    return tuple(
        UnreadAssignments(worktree=str(one.worktree), detail=one.reason)
        for one in recorded.unread
        if not same_path(one.worktree, path)
    )


def unlisted_worker_warnings(
    workers: Iterable[UnlistedWorker], unread: Iterable[UnreadAssignments]
) -> list[str]:
    """One sentence group for each Worker, saying what to do; alike ones once.

    A Lead that relaunched a Worker without unassigning the first has two on
    one Issue, which read the same without their agent IDs. What could not
    be read follows, and is not said to assign a Worker, only that it may.
    """
    warnings = list(
        dict.fromkeys(
            f"A Worker assigned to {worker.issue_reference_hint} was declared to "
            "work in this Worktree, and is not listed as working. It may have "
            "finished, or may be waiting on background work of its own. Check "
            f"with its Lead, {HARNESS_DISPLAY[worker.harness]} session "
            f"{worker.session_id} at {worker.lead_worktree}, before removing the "
            "Worktree."
            for worker in workers
        )
    )
    warnings.extend(
        f"{one.detail}. A Worker Assignment recorded there may name this "
        "Worktree, so a warning of a Worker may be missing here. Check with any "
        f"Lead at {one.worktree} before removing the Worktree."
        for one in unread
    )
    return warnings

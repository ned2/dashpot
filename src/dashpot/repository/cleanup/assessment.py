"""Assess removing one Worktree: the verdict the Cleanup preview and the check share."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ...core.shell import shell_command
from ...sessions.processes import ProcessLookup, host_process_lookup
from ...sessions.working_directories import ProcessScan
from .finished import FinishedCheck, assess_finished
from .obstacles import (
    LocatedWorktree,
    assess_detached_head_preservation,
    assess_nested_worktrees,
    assess_processes_inside,
    assess_unknown_checkout,
    assess_worktree_occupancy,
    assess_worktree_safety,
    ignored_content,
)
from .protection import assess_protected_checkouts
from .sub_agents import RecordedRuns, sub_agent_warning
from .targets import (
    CleanupBlocker,
    FinishedVerdict,
    SubagentWarning,
    UnlistedWorker,
    UnreadAssignments,
)
from .unlisted_workers import unlisted_workers, unread_assignments


@dataclass(frozen=True, slots=True)
class WorktreeAssessment:
    """Whether a Worktree can be removed: one verdict for Cleanup and ``worktree check``.

    ``blockers`` are every reason it cannot, ``ignored`` the ignored paths
    an unforced removal deletes with it, and ``unchecked_processes`` why the
    processes inside it could not all be checked, when they could not.
    ``unlisted_workers`` warn and block nothing (ADR 0206), as do
    ``unread_assignments``, which may hide one more, and
    ``sub_agent_warnings``, the listed sub-agents a person may remove a
    Finished Worktree despite. ``finished`` is that verdict when it was
    asked for, and ``person_doubt`` why it was not (ADR 0213).
    """

    blockers: tuple[CleanupBlocker, ...]
    ignored: tuple[str, ...]
    unchecked_processes: str | None
    unlisted_workers: tuple[UnlistedWorker, ...]
    unread_assignments: tuple[UnreadAssignments, ...]
    sub_agent_warnings: tuple[SubagentWarning, ...] = ()
    finished: FinishedVerdict | None = None
    person_doubt: str | None = None


def assess_worktree(
    located: LocatedWorktree,
    *,
    lookup: ProcessLookup = host_process_lookup,
    protected: Sequence[Path] = (),
    scan: ProcessScan | None = None,
    finished: FinishedCheck | None = None,
) -> WorktreeAssessment:
    """Assess removing one Worktree, the one sequence the preview and the check share.

    Git's own obstacles, a main checkout whose records cannot be read, its
    occupants, the processes inside it, the Worktrees inside it, an
    unreachable detached HEAD, the checkouts a Cleanup never removes, a record
    Git reports prunable or whose directory is gone, and its ignored content,
    whose inventory blocks only when Git refuses it. ``protected`` names the
    checkouts never removable, which block a Worktree that holds one too.

    Where sub-agents are listed, ``finished`` lets them warn a person rather
    than block, if the Worktree is a Finished Worktree. Without it, for an
    agent, and for any other Worktree, they block (ADR 0213). A ``finished``
    that is ``required`` gives its verdict whether or not any is listed.
    """
    path = located.path
    blockers = assess_worktree_safety(located, lookup)
    blockers.extend(assess_unknown_checkout(located))
    blockers.extend(assess_worktree_occupancy(path, located.worktrees, lookup))
    found, unchecked = assess_processes_inside(located, scan, lookup)
    blockers.extend(found)
    blockers.extend(assess_nested_worktrees(located))
    if located.detached:
        blockers.extend(assess_detached_head_preservation(located.git, located.head))
    blockers.extend(assess_protected_checkouts(located, protected))
    prunable = located.record.get("prunable")
    if prunable is not None or not path.is_dir():
        blockers.append(
            CleanupBlocker(
                kind="unavailable",
                detail=f"prunable: {prunable or 'no reason reported'}"
                if prunable is not None
                else f"{path} does not exist",
                command=shell_command("git", "worktree", "prune"),
            )
        )
    ignored, inventory_blockers = ignored_content(located.git, path)
    blockers.extend(inventory_blockers)
    listed = [blocker for blocker in blockers if blocker.kind == "sub-agent"]
    verdict: FinishedVerdict | None = None
    doubt: str | None = None
    if finished is not None and (listed or finished.required):
        doubt = finished.doubt()
        if doubt is None:
            verdict = assess_finished(
                located,
                blockers,
                unchecked_processes=unchecked,
                merged=finished.merged,
            )
    warned = verdict is not None and verdict.finished
    recorded = RecordedRuns.read(located.worktrees)
    return WorktreeAssessment(
        # A finished Worktree has no blocker but its listed sub-agents.
        () if warned else tuple(blockers),
        tuple(ignored),
        unchecked,
        unlisted_workers(path, located.worktrees, recorded, lookup),
        unread_assignments(path, recorded),
        tuple(sub_agent_warning(blocker, path) for blocker in listed) if warned else (),
        verdict,
        doubt,
    )

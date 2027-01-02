"""Assess whether a registered Worktree can be removed safely."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from ...core.git import Git
from ...core.pydantic import LaxSequence, PublishedModel
from ...core.shell import shell_command
from ...core.worktree_paths import worktree_paths, worktree_root
from ...sessions.processes import ProcessLookup, host_process_lookup
from ...sessions.working_directories import ProcessScan
from ..cleanup.assessment import assess_worktree
from ..cleanup.finished import FinishedCheck, finished_line, kept_block_note
from ..cleanup.obstacles import assess_branch_preservation, locate_worktree
from ..cleanup.preview import SUB_AGENT_SCOPE, ignored_consequence
from ..cleanup.sub_agents import blocker_lines, warning_lines
from ..cleanup.targets import (
    CleanupBlocker,
    FinishedVerdict,
    SubagentWarning,
    UnlistedWorker,
    UnreadAssignments,
)
from ..cleanup.unlisted_workers import unlisted_worker_warnings
from ..refs import LOCAL_REF_PREFIX
from .records import branch_in_use


class WorktreeRemovability(PublishedModel):
    """A read-only report of whether a Worktree can be removed, and why not.

    ``unchecked_processes`` says why the processes inside the Worktree could
    not all be checked, when they could not (ADR 0104). ``ignored`` lists
    the ignored paths an unforced removal deletes with it, as the Cleanup
    preview does. ``unlisted_workers`` are the Workers declared to work here
    that are not listed as working, and ``unread_assignments`` what could not
    be read and may name one more; both leave it ``removable`` (ADR 0206).
    ``sub_agent_warnings``, ``finished`` and ``person_doubt`` are the Cleanup
    preview's: the listed sub-agents a person may remove a Finished Worktree
    despite, and that verdict or why it was withheld (ADR 0213).
    """

    path: str
    branch: str | None
    head: str
    role: Literal["main", "linked"]
    removable: bool
    obstacles: LaxSequence[CleanupBlocker] = ()
    remove_commands: LaxSequence[str] = ()
    unchecked_processes: str | None = None
    ignored: LaxSequence[str] = ()
    unlisted_workers: LaxSequence[UnlistedWorker] = ()
    unread_assignments: LaxSequence[UnreadAssignments] = ()
    sub_agent_warnings: LaxSequence[SubagentWarning] = ()
    finished: FinishedVerdict | None = None
    person_doubt: str | None = None


def linked_worktrees(current: Path, *, timeout: float = 10) -> list[Path]:
    """List the linked Worktrees of the Repository ``current`` belongs to.

    The main Worktree is never removable, so a check of every Worktree is a
    check of the linked ones; a bare entry is not a Worktree.
    """
    git = Git(current, timeout)
    records = git.at(worktree_root(current, git)).worktree_records()
    return sorted(worktree_paths(records[1:]))


def check_worktree(
    current: Path,
    target: Path,
    *,
    lookup: ProcessLookup = host_process_lookup,
    protected: Sequence[Path] = (),
    timeout: float = 10,
    scan: ProcessScan | None = None,
    finished: FinishedCheck | None = None,
) -> WorktreeRemovability:
    """Report whether a Worktree could be removed, and each reason it cannot.

    The Worktree is assessed by the sequence the Cleanup preview applies,
    so ``protected`` names the checkouts a Cleanup never removes, and a
    Worktree reported removable is one a Cleanup would offer. Its Branch is
    then held to more: commits it has that no upstream or Integration
    Branch has are obstacles too, since the remove commands delete it.
    Dashpot removes nothing; each obstacle names the command that acts on it.
    While sub-agents are listed, a person is given Dashpot's own command,
    which checks everything again, as raw Git would not (ADR 0213). So is
    anyone while the main checkout is unknown (ADR 0235).
    """
    located = locate_worktree(current, target, checkouts=protected, timeout=timeout)
    git, path = located.git, located.path
    branch = located.branch
    assessment = assess_worktree(
        located, lookup=lookup, protected=protected, scan=scan, finished=finished
    )
    listed = bool(assessment.sub_agent_warnings) or any(
        blocker.kind == "sub-agent" for blocker in assessment.blockers
    )
    for_a_person = finished is not None and assessment.person_doubt is None
    unknown = any(blocker.kind == "checkout-unknown" for blocker in assessment.blockers)
    obstacles = list(assessment.blockers)
    content_integrated = False
    if branch is not None:
        branch_obstacles, content_integrated = assess_branch_preservation(
            git, path, branch
        )
        obstacles.extend(branch_obstacles)
    remove_commands: tuple[str, ...] = ()
    if located.role == "linked" and (unknown or (listed and for_a_person)):
        # A Branch another Worktree uses is one the command refuses to delete.
        shared = branch is not None and branch_in_use(
            git, located.records, f"{LOCAL_REF_PREFIX}{branch}", besides=path
        )
        flags = (
            *(() if branch is None or shared else ("--delete-branch",)),
            *(("--delete-ignored",) if assessment.ignored else ()),
        )
        remove_commands = (
            shell_command("dashpot", "worktree", "remove", path, *flags),
        )
    elif located.role == "linked":
        # ``branch -d`` refuses a squash-merged Branch, whose commits are not
        # reachable; the forced form is the command that acts on it.
        delete = "-D" if content_integrated else "-d"
        remove_commands = (shell_command("git", "worktree", "remove", path),) + (
            (shell_command("git", "branch", delete, branch),) if branch else ()
        )
    return WorktreeRemovability(
        path=str(path),
        branch=branch,
        head=located.head,
        role=located.role,
        removable=not obstacles,
        obstacles=tuple(obstacles),
        remove_commands=remove_commands,
        unchecked_processes=assessment.unchecked_processes,
        ignored=assessment.ignored,
        unlisted_workers=assessment.unlisted_workers,
        unread_assignments=assessment.unread_assignments,
        sub_agent_warnings=assessment.sub_agent_warnings,
        finished=assessment.finished,
        person_doubt=assessment.person_doubt,
    )


def describe_removability(report: WorktreeRemovability) -> list[str]:
    """Render a removability report as lines for a person.

    Field/value lines name the Worktree, its Branch, and the verdict; the
    obstacles and the commands to run are indented beneath them so a block
    scans as one Worktree and the commands stand apart from the facts. A
    removable verdict carries the occupancy gaps the Cleanup preview states
    (#357, ADR 0104) and its warnings of an unlisted Worker (ADR 0206),
    aligned beneath it; a blocked one claims no absence of occupants. A
    Finished Worktree's listed sub-agents are named under either (ADR 0213).
    """
    lines = [
        f"Worktree   {report.path}",
        f"Branch     {report.branch or '(detached)'}",
        f"Removable  {'yes' if report.removable else 'no'}",
    ]
    # The Branch may hold a finished Worktree up here, where it does not a Cleanup.
    if report.sub_agent_warnings and (merged := finished_line(report.finished)):
        lines.append(f"           {merged}")
        lines.extend(warning_lines(report.sub_agent_warnings, report.path, " " * 11))
    if report.removable:
        lines.append(f"           {SUB_AGENT_SCOPE}")
        if report.unchecked_processes:
            lines.append(f"           {report.unchecked_processes}")
        lines.extend(
            f"           {warning}"
            for warning in unlisted_worker_warnings(
                report.unlisted_workers, report.unread_assignments
            )
        )
    if report.obstacles:
        lines.append("Obstacles")
        for obstacle in report.obstacles:
            lines.extend(
                blocker_lines(obstacle, report.path, head="  - ", indent=" " * 6)
            )
            if obstacle.command:
                lines.append(f"      run: {obstacle.command}")
        if note := kept_block_note(
            report.obstacles, report.finished, report.person_doubt
        ):
            lines.append(f"  {note}")
    if report.removable and report.remove_commands:
        lines.append("Remove with")
        lines.extend(f"  $ {command}" for command in report.remove_commands)
        if report.ignored:
            lines.append(f"  which {ignored_consequence(len(report.ignored))}")
    return lines

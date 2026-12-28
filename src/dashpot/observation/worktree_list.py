"""The Worktrees pane read model: every observed Observation Target, once.

A row is one Observation Target joined to its Project and to the active Agent
Sessions located at it. Identity is `(Project Identity, target path)`: an
Observation Target is observed state, never Workspace membership, so a row
appears and disappears with the topology Git reports and is never persisted.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import PurePath

from ..core.model import (
    AgentRun,
    ObservationTarget,
    ProjectObservation,
    TargetRole,
    integration_state,
)
from .issue_list import row_key
from .list_result import ListResult

ROLE_ORDER: dict[TargetRole, int] = {"main": 0, "linked": 1}


@dataclass(frozen=True, slots=True)
class WorktreeListRow:
    """One Observation Target with its Project and located sessions joined."""

    key: str
    project: ProjectObservation
    target: ObservationTarget
    anchored: bool
    sessions: tuple[AgentRun, ...] = ()
    # Whether what is observed suggests a Finished Worktree. A hint only: no
    # merged Pull Request is asked for, and a lock, a process or an unread
    # record inside is not observed, so the Cleanup preview decides.
    looks_finished: bool = False

    @property
    def freshness(self) -> str:
        """``available``, ``unavailable`` or ``stale`` for a retained topology."""
        snapshot = self.project.snapshot
        if snapshot is not None and snapshot.target_status == "stale":
            return "stale"
        return self.target.availability


def query_indexed_worktree_list(
    *,
    projects: Mapping[str, ProjectObservation],
    observation_targets: Mapping[tuple[str, str], ObservationTarget],
    agent_runs: Mapping[str, AgentRun],
) -> ListResult[WorktreeListRow]:
    sessions_by_target: dict[tuple[str, str | None], list[AgentRun]] = {}
    for run in agent_runs.values():
        sessions_by_target.setdefault(
            (run.observation_project_id, run.observation_target), []
        ).append(run)
    assigned = {
        worker.worktree for run in agent_runs.values() for worker in run.workers
    }
    # Every directory above a Worktree: one that is a Worktree itself holds it.
    holding = {
        str(parent)
        for _project_id, path in observation_targets
        for parent in PurePath(path).parents
    }
    landed = {
        project_id: _landed_branches(project)
        for project_id, project in projects.items()
    }
    rows: list[WorktreeListRow] = []
    for (project_id, path), target in observation_targets.items():
        project = projects.get(project_id)
        if project is None:
            continue
        row = WorktreeListRow(
            row_key("worktree", project_id, path),
            project,
            target,
            anchored=path in project.anchors,
            sessions=tuple(sessions_by_target.get((project_id, path), ())),
        )
        rows.append(
            replace(
                row,
                looks_finished=target.branch in landed[project_id]
                and target.role == "linked"
                and target.dirty is False
                and row.freshness == "available"
                and not row.anchored
                and not row.sessions
                and path not in assigned
                and path not in holding,
            )
        )
    rows.sort(key=_sort_key)
    return ListResult(rows=tuple(rows), summary=None)


def _landed_branches(project: ProjectObservation) -> frozenset[str]:
    """The local Branches whose own work the Integration Branch is seen to hold.

    A Branch nobody has committed to yet reads as integrated too, so one that
    is integrated counts only with a sign that it was pushed: its remote
    Branch, or the upstream it had, now gone. The Integration Branch holds
    itself, which says nothing of a Worktree it is checked out in.
    """
    snapshot = project.snapshot
    if snapshot is None:
        return frozenset()
    pushed = {branch.name for branch in snapshot.branches if branch.remote is not None}
    integration = {
        branch.name
        for branch in snapshot.branches
        if branch.refname == snapshot.integration_ref
    }
    landed: set[str] = set()
    for branch in snapshot.branches:
        if branch.remote is not None or branch.name in integration:
            continue
        state = integration_state(
            branch.unintegrated_commits, branch.content_integrated
        )
        if state == "content-integrated" or (
            state == "integrated" and (branch.upstream_gone or branch.name in pushed)
        ):
            landed.add(branch.name)
    return frozenset(landed)


def _sort_key(row: WorktreeListRow) -> tuple[int, str]:
    """Main before linked, then path."""
    return (ROLE_ORDER[row.target.role], row.target.path)

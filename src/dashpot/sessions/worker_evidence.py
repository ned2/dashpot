"""Read what a Lead's hook records report of the Workers its Agent Run assigned."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ..core.assigned_worker import AssignedWorker, WorkerState
from ..core.harness_names import Harness
from .hook_scan import session_histories
from .processes import ProcessKey, ProcessLookup
from .subagent_parents import SubagentLineage
from .work_store import ActiveWork, WorkerAssignment

if TYPE_CHECKING:
    from .agent_runs import HookSessionObservation

SessionIdentityKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class ListedSubagents:
    """What one Agent Session's freshest current record lists."""

    process_key: ProcessKey | None
    live: bool
    lineage: SubagentLineage


@dataclass(frozen=True, slots=True)
class WorkerActivity:
    """What one listing reports of a Worker: its state, and what holds that state.

    ``listed`` says the listing holds the Worker itself, and ``descendants``
    are the Sub-agents it holds that descend from the Worker (ADR 0209).
    """

    state: WorkerState | None = None
    listed: bool = False
    descendants: frozenset[str] = frozenset()


NO_ACTIVITY = WorkerActivity()


class WorkerEvidence:
    """What each session's hook records report of its Sub-agents (ADR 0096).

    An assigned Worker is working while its Lead's freshest current
    record lists it, or a Sub-agent that descends from it (ADR 0209), and
    that record's Host Process is live, and unknown while that record's
    process cannot be observed. A Worker is unknown too while only a record
    the Lead kept when it ended (ADR 0095) lists either, whatever process
    wrote that record. A Worker of which no record lists either has nothing
    observed: its hooks reported it stopped, or never started. A Sub-agent
    whose parent is unknown is counted for no Worker.
    """

    def __init__(
        self,
        current: Mapping[SessionIdentityKey, ListedSubagents],
        kept: Mapping[SessionIdentityKey, SubagentLineage],
    ) -> None:
        self._current = current
        self._kept = kept

    @classmethod
    def observed(
        cls,
        sessions: Sequence[HookSessionObservation],
        kept: Mapping[SessionIdentityKey, SubagentLineage],
    ) -> WorkerEvidence:
        """The evidence of the sessions an observation pass placed."""
        return cls(
            {
                (session.run.harness, session.session_id): ListedSubagents(
                    session.process_key,
                    session.liveness.liveness == "live",
                    session.lineage,
                )
                for session in sessions
            },
            kept,
        )

    @classmethod
    def recorded(cls, stores: Sequence[Path], lookup: ProcessLookup) -> WorkerEvidence:
        """The evidence of every session's records in ``stores``, pruning none.

        A management command reads what the dashboard would report without
        the observation pass's pruning.
        """
        current: dict[SessionIdentityKey, ListedSubagents] = {}
        kept: dict[SessionIdentityKey, SubagentLineage] = {}
        for history in session_histories(stores, lookup):
            freshest = history.freshest_current
            if freshest is not None:
                record = freshest.record
                current[history.identity] = ListedSubagents(
                    record.process_key,
                    record.outcome == "live",
                    record.lineage,
                )
            if history.retained_subagents:
                kept[history.identity] = history.retained_lineage
        return cls(current, kept)

    def activity(
        self,
        harness: Harness,
        session_id: str | None,
        process_key: ProcessKey | None,
        worker_id: str,
    ) -> WorkerActivity:
        """What the Lead's records say of one of its Sub-agents, if anything."""
        if session_id is None:
            return NO_ACTIVITY
        identity = (harness, session_id)
        listed = self._current.get(identity)
        if (
            listed is not None
            # Another Host Process's record is not the run's session, as for
            # the run's own activity.
            and not (
                process_key is not None
                and listed.process_key is not None
                and listed.process_key != process_key
            )
        ):
            state: WorkerState = "running" if listed.live else "unknown"
            activity = _activity(listed.lineage, worker_id, state)
            if activity.state is not None:
                return activity
        kept = self._kept.get(identity)
        return NO_ACTIVITY if kept is None else _activity(kept, worker_id, "unknown")


def _activity(
    lineage: SubagentLineage, worker_id: str, state: WorkerState
) -> WorkerActivity:
    """The Worker in ``state`` if ``lineage`` lists it or one descending from it."""
    listed = worker_id in lineage.agents
    descendants = lineage.descendants(worker_id)
    if not listed and not descendants:
        return NO_ACTIVITY
    return WorkerActivity(state, listed, descendants)


NO_WORKER_EVIDENCE = WorkerEvidence({}, {})


def assigned_workers(
    work: ActiveWork, evidence: WorkerEvidence
) -> tuple[AssignedWorker, ...]:
    """Each Worker the run assigned, with what its Lead's hooks report of it."""
    return tuple(
        assigned_worker(
            worker,
            evidence.activity(
                work.harness,
                work.session_id,
                work.evidence.process_key,
                worker.worker_id,
            ),
        )
        for worker in work.workers
    )


def assigned_worker(
    worker: WorkerAssignment, activity: WorkerActivity
) -> AssignedWorker:
    """Publish one Worker Assignment with its observed activity."""
    return AssignedWorker(
        worker_id=worker.worker_id,
        issue_id=worker.issue_id,
        issue_reference_hint=worker.issue_reference,
        worktree=worker.worktree,
        assigned_at=worker.assigned_at,
        state=activity.state,
        listed=activity.listed,
        descendants=len(activity.descendants),
    )

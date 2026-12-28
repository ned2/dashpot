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
from .work_store import ActiveWork, WorkerAssignment

if TYPE_CHECKING:
    from .agent_runs import HookSessionObservation

SessionIdentityKey = tuple[str, str]


@dataclass(frozen=True, slots=True)
class ListedSubagents:
    """What one Agent Session's freshest current record lists."""

    process_key: ProcessKey | None
    live: bool
    agents: frozenset[str]


class WorkerEvidence:
    """What each session's hook records report of its Sub-agents (ADR 0096).

    An assigned Worker is working while its Lead's freshest current
    record lists it and that record's Host Process is live, and unknown
    while that record's process cannot be observed. A Worker is unknown too
    while only a record the Lead kept when it ended with the Worker listed
    (ADR 0095) lists it, whatever process wrote that record. A Worker no
    record lists has nothing observed: its hooks reported it stopped, or
    never started.
    """

    def __init__(
        self,
        current: Mapping[SessionIdentityKey, ListedSubagents],
        kept: Mapping[SessionIdentityKey, frozenset[str]],
    ) -> None:
        self._current = current
        self._kept = kept

    @classmethod
    def observed(
        cls,
        sessions: Sequence[HookSessionObservation],
        kept: Mapping[SessionIdentityKey, frozenset[str]],
    ) -> WorkerEvidence:
        """The evidence of the sessions an observation pass placed."""
        return cls(
            {
                (session.run.harness, session.session_id): ListedSubagents(
                    session.process_key,
                    session.liveness.liveness == "live",
                    frozenset(session.live_subagents),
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
        kept: dict[SessionIdentityKey, frozenset[str]] = {}
        for history in session_histories(stores, lookup):
            freshest = history.freshest_current
            if freshest is not None:
                record = freshest.record
                current[history.identity] = ListedSubagents(
                    record.process_key,
                    record.outcome == "live",
                    frozenset(record.live_subagents),
                )
            if history.retained_subagents:
                kept[history.identity] = history.retained_subagents
        return cls(current, kept)

    def state(
        self,
        harness: Harness,
        session_id: str | None,
        process_key: ProcessKey | None,
        worker_id: str,
    ) -> WorkerState | None:
        """What the Lead's records say of one of its Sub-agents, or nothing."""
        if session_id is None:
            return None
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
            and worker_id in listed.agents
        ):
            return "running" if listed.live else "unknown"
        if worker_id in self._kept.get(identity, frozenset()):
            return "unknown"
        return None


NO_WORKER_EVIDENCE = WorkerEvidence({}, {})


def assigned_workers(
    work: ActiveWork, evidence: WorkerEvidence
) -> tuple[AssignedWorker, ...]:
    """Each Worker the run assigned, with what its Lead's hooks report of it."""
    return tuple(
        assigned_worker(
            worker,
            evidence.state(
                work.harness,
                work.session_id,
                work.evidence.process_key,
                worker.worker_id,
            ),
        )
        for worker in work.workers
    )


def assigned_worker(
    worker: WorkerAssignment, state: WorkerState | None
) -> AssignedWorker:
    """Publish one Worker Assignment with its observed state."""
    return AssignedWorker(
        worker_id=worker.worker_id,
        issue_id=worker.issue_id,
        issue_reference_hint=worker.issue_reference,
        worktree=worker.worktree,
        assigned_at=worker.assigned_at,
        state=state,
    )

"""Tell an Orphaned Agent Run by the one rule observation, ``work``, Cleanup and hooks share."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..core.harness_names import Harness
from ..core.timestamps import observed_instant
from .liveness import LivenessObservation, LivenessProbe
from .processes import ProcessLookup
from .session_matching import SessionEvidence
from .work_store import ActiveWork, SessionProcess, WorkStore

# Session Liveness of one recorded Host Process, as the caller probes it.
ProcessObserver = Callable[[SessionProcess], LivenessObservation]


def orphaned_process(
    work: ActiveWork, observe: ProcessObserver
) -> SessionProcess | None:
    """The gone Host Process of an Orphaned Agent Run, or None for any other run.

    A run is orphaned when its recorded Host Process is gone. A run whose
    relocation is pending is not: its old client exits before the session
    resumes at the target, so its process is expected to be gone until the
    resume carries the run there. A run that records no process cannot be
    shown gone.
    """
    process = work.session_process
    if work.relocation is not None or process is None:
        return None
    return process if observe(process).liveness == "gone" else None


@dataclass(frozen=True, slots=True)
class OrphanedRun:
    """An Orphaned Agent Run and the Worktree whose Work Store holds it."""

    worktree: Path
    work: ActiveWork


def orphaned_session_run(
    harness: Harness,
    session_id: str,
    worktrees: Sequence[Path],
    lookup: ProcessLookup,
) -> OrphanedRun | None:
    """The Orphaned Agent Run a session that has started again is to be told of.

    ``None`` unless ``work start`` is what the session needs (ADR 0255, ADR
    0265). A run of the session's that is not orphaned means it holds work, may
    hold it, or is relocating. A record that cannot be read, and a legacy run
    that names no session, may each be such a run, and ``work start`` refuses
    beside one. Another session's run at the same Worktree, unless that
    session's Host Process is gone, means the Worktree has been taken over.
    Nothing is written.
    """
    probe = LivenessProbe(lookup)

    def observe(process: SessionProcess) -> LivenessObservation:
        return probe.observe(process.key, namespace=process.pid_namespace)

    identity = SessionEvidence(harness, session_id)
    found: list[tuple[OrphanedRun, list[ActiveWork]]] = []
    for worktree in worktrees:
        try:
            active, unreadable = WorkStore(worktree).active()
        except OSError:
            return None
        matches = [(identity.match(work.evidence), work) for work in active]
        if unreadable or any(match == "unresolved" for match, _work in matches):
            return None
        others = [work for match, work in matches if match == "different"]
        for match, work in matches:
            if match != "same":
                continue
            if orphaned_process(work, observe) is None:
                return None
            found.append((OrphanedRun(worktree, work), others))
    if not found:
        return None
    # A crash while a run moved can leave it at two Worktrees.
    latest, others = max(
        found, key=lambda item: observed_instant(item[0].work.started_at)
    )
    if any(
        other.session_process is None
        or observe(other.session_process).liveness != "gone"
        for other in others
    ):
        return None
    return latest

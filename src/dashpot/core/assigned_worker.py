"""Publish one Worker a Lead's Agent Run assigned to an Issue, as observed."""

from __future__ import annotations

from typing import Literal

from .pydantic import NonEmptyString, ObservationModel

# What a Worker's harness reports of it: working while its Lead's live hook
# record lists it, or unknown while only a record whose process cannot be
# observed, or one its ended Lead kept (ADR 0095), lists it. No harness
# reports a Worker waiting, so a Worker never is (ADR 0096).
WorkerState = Literal["running", "unknown"]


class AssignedWorker(ObservationModel):
    """A Worker its Lead's Agent Run assigned to an Issue, as observed (ADR 0096).

    The run that carries it is its Lead's, which keeps the relationship for
    a person to read. ``worktree`` is where the Lead declared the Worker's
    commands run, never evidence that it is there; ``state`` is ``None``
    while no hook record of the Lead lists the Worker as working, whether it
    finished, failed, was stopped, or has not started.
    """

    worker_id: NonEmptyString
    issue_id: NonEmptyString
    issue_reference_hint: NonEmptyString
    worktree: NonEmptyString
    assigned_at: NonEmptyString
    state: WorkerState | None = None

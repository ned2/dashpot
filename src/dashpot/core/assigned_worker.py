"""Publish one Worker a Lead's Agent Run assigned to an Issue, as observed."""

from __future__ import annotations

from typing import Literal

from .pydantic import NonEmptyString, ObservationModel

# What a Worker's harness reports of it: working while its Lead's live hook
# record lists it, or a Sub-agent that descends from it (ADR 0209), and then
# asking while a permission ask open in that record names one of them (ADR
# 0249); or unknown while only a record whose process cannot be observed, or
# one its ended Lead kept (ADR 0095), lists either. No harness reports a
# Worker waiting, so a Worker never is (ADR 0096).
WorkerState = Literal["asking", "running", "unknown"]


class AssignedWorker(ObservationModel):
    """A Worker its Lead's Agent Run assigned to an Issue, as observed (ADR 0096).

    The run that carries it is its Lead's, which keeps the relationship for
    a person to read. ``worktree`` is where the Lead declared the Worker's
    commands run, never evidence that it is there; ``state`` is ``None``
    while no hook record of the Lead lists the Worker or a Sub-agent that
    descends from it as working, whether it finished, failed, was stopped, or
    has not started. ``asked_at`` is when the oldest ask that holds the Worker
    ``asking`` was opened, and ``None`` in every other state; a Worker whose
    harness does not say who asks reads ``running`` while its Lead asks (ADR
    0249). ``listed`` says the record lists the Worker itself, and
    ``descendants`` how many Sub-agents known to descend from it, at any
    depth: one whose parent is unknown is not counted (ADR 0209).
    """

    worker_id: NonEmptyString
    issue_id: NonEmptyString
    issue_reference_hint: NonEmptyString
    worktree: NonEmptyString
    assigned_at: NonEmptyString
    state: WorkerState | None = None
    asked_at: str | None = None
    listed: bool = False
    descendants: int = 0

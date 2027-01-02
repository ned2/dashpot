"""Adapt Cleanup inspection and execution for the dashboard."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .finished import FinishedCheck
from .finished_worktrees import (
    FinishedWorktree,
    FinishedWorktreeList,
    WorktreeRemoval,
    list_finished_worktrees,
    remove_finished_worktrees,
)
from .perform import (
    CleanupConfirmation,
    CleanupReport,
    Vacate,
    cleanup_git,
    cleanup_git_at,
    perform_cleanup,
)
from .preview import inspect_cleanup
from .targets import CleanupPreview, CleanupRequest


class CleanupAdapter(Protocol):
    """What the dashboard injects to preview and perform a Cleanup.

    Both calls run off the event loop. ``protected`` is the checkout Dashpot
    runs from and the Project's Repository Anchors, which are never targets.
    A Worktree is removed inside ``vacated``, which has what Dashpot itself
    runs there end first.
    """

    def inspect(
        self, request: CleanupRequest, *, protected: Sequence[Path]
    ) -> CleanupPreview: ...

    def perform(
        self,
        confirmation: CleanupConfirmation,
        *,
        protected: Sequence[Path],
        vacated: Vacate,
    ) -> CleanupReport: ...


@dataclass(frozen=True, slots=True)
class GitCleanupAdapter:
    """The production adapter: real Git, non-interactive, under one timeout.

    Without ``finished``, listed sub-agents block every Worktree (ADR 0213).
    """

    timeout: float
    finished: FinishedCheck | None = None

    def inspect(
        self, request: CleanupRequest, *, protected: Sequence[Path]
    ) -> CleanupPreview:
        return inspect_cleanup(
            request,
            protected=protected,
            timeout=self.timeout,
            git=cleanup_git(request, self.timeout, preview=True),
            finished=self.finished,
        )

    def perform(
        self,
        confirmation: CleanupConfirmation,
        *,
        protected: Sequence[Path],
        vacated: Vacate = nullcontext,
    ) -> CleanupReport:
        return perform_cleanup(
            confirmation,
            protected=protected,
            timeout=self.timeout,
            git=cleanup_git(confirmation.request, self.timeout),
            finished=self.finished,
            vacated=vacated,
        )


class FinishedCleanupAdapter(Protocol):
    """What the dashboard injects to list and remove a Project's Finished Worktrees.

    Both calls run off the event loop. ``anchors`` are the Project's
    Repository Anchors. A removal asks ``stopping`` between two Worktrees and
    gives ``progress`` each outcome, on the thread it runs on (ADR 0214).
    """

    def list(
        self, anchors: Sequence[Path], *, protected: Sequence[Path]
    ) -> FinishedWorktreeList: ...

    def remove(
        self,
        confirmed: Sequence[FinishedWorktree],
        *,
        protected: Sequence[Path],
        stopping: Callable[[], bool],
        progress: Callable[[WorktreeRemoval], None],
        vacated: Vacate,
    ) -> tuple[WorktreeRemoval, ...]: ...


@dataclass(frozen=True, slots=True)
class GitFinishedCleanupAdapter:
    """The production adapter: the check a single Cleanup makes, over real Git."""

    timeout: float
    finished: FinishedCheck

    def list(
        self, anchors: Sequence[Path], *, protected: Sequence[Path]
    ) -> FinishedWorktreeList:
        return list_finished_worktrees(
            anchors,
            finished=self.finished,
            protected=protected,
            timeout=self.timeout,
            git=cleanup_git_at(anchors[0], self.timeout, preview=True),
        )

    def remove(
        self,
        confirmed: Sequence[FinishedWorktree],
        *,
        protected: Sequence[Path],
        stopping: Callable[[], bool],
        progress: Callable[[WorktreeRemoval], None],
        vacated: Vacate = nullcontext,
    ) -> tuple[WorktreeRemoval, ...]:
        return remove_finished_worktrees(
            confirmed,
            finished=self.finished,
            protected=protected,
            timeout=self.timeout,
            stopping=stopping,
            progress=progress,
            vacated=vacated,
        )

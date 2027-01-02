"""Run the Cleanup of a Project's Finished Worktrees: list, confirm once, remove each.

The flow holds the Project as a single Cleanup does, from the moment the
list is taken until every outcome is in. The removals run on a thread of
their own that outlives the dashboard, so quitting ends them after the
Worktree in progress, and what was not shown is printed afterwards
([ADR 0214](../../../docs/adr/0214-remove-finished-worktrees-together-after-one-confirmation.md)).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from functools import partial
from pathlib import Path

from ..core.errors import failure_text
from ..observation.paged_store import PagedObservationStore
from ..repository.cleanup import (
    FinishedCleanupAdapter,
    FinishedWorktree,
    FinishedWorktreeList,
    Vacate,
    WorktreeRemoval,
    describe_removals,
    protected_checkouts,
)
from .cleanup_flow import CleanupFlow, CleanupHost
from .finished_view import FinishedRemovalScreen, FinishedWorktreesScreen
from .messages import (
    FinishedRemovalEnded,
    FinishedWorktreeRemoved,
    FinishedWorktreesFound,
)

TITLE = "Dashpot cleanup"
# What a refusal names while the Project is held.
SUBJECT = "finished Worktrees"


class FinishedRemoval:
    """One confirmed run of removals, which the dashboard may leave behind.

    Its thread is its own: the dashboard's pools drop what has not begun when
    it quits, and interrupt the reads of what has.
    """

    def __init__(
        self,
        label: str,
        confirmed: Sequence[FinishedWorktree],
        remove: Callable[
            [Callable[[], bool], Callable[[WorktreeRemoval], None]], object
        ],
    ) -> None:
        self.label = label
        self.confirmed = tuple(confirmed)
        self.executor = ThreadPoolExecutor(1, thread_name_prefix="finished-worktrees")
        self.outcomes: list[WorktreeRemoval] = []
        self.failure: str | None = None
        self._remove = remove
        self._stop = threading.Event()

    def stop(self) -> None:
        """End the removals after the Worktree in progress."""
        self._stop.set()

    def run(self, progress: Callable[[WorktreeRemoval], None]) -> None:
        """Remove each confirmed Worktree, keeping every outcome as it is known."""

        def keep(removal: WorktreeRemoval) -> None:
            self.outcomes.append(removal)
            progress(removal)

        try:
            self._remove(self._stop.is_set, keep)
        except Exception as exc:
            # Kept for the exit, when no message is left to carry it.
            self.failure = failure_text(exc)
            raise

    def results(self) -> tuple[WorktreeRemoval, ...]:
        """Every confirmed Worktree's outcome, those never reached included."""
        known = tuple(self.outcomes)
        return (
            *known,
            *(
                WorktreeRemoval(
                    one.path, "not-attempted", "the removals ended before its turn"
                )
                for one in self.confirmed[len(known) :]
            ),
        )

    def wait(self) -> None:
        """Wait until the removals have ended."""
        self.executor.shutdown(wait=True)


class FinishedCleanupFlow:
    """Hold a Project through the Cleanup of its Finished Worktrees."""

    def __init__(
        self,
        cleaner: FinishedCleanupAdapter | None,
        store: PagedObservationStore,
        cleanups: CleanupFlow,
        host: CleanupHost,
    ) -> None:
        # Without one the key is refused, as ``x`` is without its own seam.
        self.cleaner = cleaner
        self.store = store
        self.cleanups = cleanups
        self.host = host
        # Each run whose end the dashboard has not shown, with its screen.
        self.runs: dict[str, tuple[FinishedRemoval, FinishedRemovalScreen]] = {}

    def request(self, key: str) -> None:
        """List the Finished Worktrees of the Project the row ``key`` belongs to."""
        cleaner = self.cleaner
        if cleaner is None:
            self.warn("Deleting is not available in this view")
            return
        project_id = next(
            (
                row.project.project_id
                for row in self.store.query_worktrees().rows
                if row.key == key
            ),
            None,
        )
        if project_id is None:
            self.warn("The highlighted row is no longer observed")
            return
        if not self.cleanups.hold(project_id, SUBJECT):
            return
        self.host.notify(
            f"{self.label(project_id)}: checking which Worktrees are finished…",
            title=TITLE,
            markup=False,
        )
        self.host.run_off_loop(
            f"list finished worktrees {project_id}",
            f"cleanup:{project_id}",
            partial(
                _list,
                cleaner,
                self.cleanups.anchors(project_id),
                self.host.git_timeout,
            ),
            partial(FinishedWorktreesFound, project_id),
        )

    def show_list(self, message: FinishedWorktreesFound) -> None:
        """Show the list for one confirmation, or report why there is none."""
        if self.host.closing:
            return
        project_id = message.project_id
        if message.found is None:
            self.cleanups.release(project_id)
            self.host.notify(
                f"{self.label(project_id)}: {message.error}",
                severity="error",
                title=TITLE,
                markup=False,
            )
            return
        self.cleanups.withdraw_successes()
        self.host.push_screen(
            FinishedWorktreesScreen(self.label(project_id), message.found),
            partial(self.confirm, project_id),
        )

    def confirm(
        self, project_id: str, confirmed: tuple[FinishedWorktree, ...] | None
    ) -> None:
        """Remove exactly the Worktrees confirmed, or release the Project on cancel."""
        cleaner = self.cleaner
        if not confirmed or cleaner is None:
            self.cleanups.release(project_id)
            return
        run = FinishedRemoval(
            self.label(project_id),
            confirmed,
            partial(
                _remove,
                cleaner,
                confirmed,
                self.cleanups.anchors(project_id),
                self.host.git_timeout,
                self.host.vacated,
            ),
        )
        screen = FinishedRemovalScreen(
            run.label, [one.path for one in confirmed], run.stop
        )
        self.runs[project_id] = (run, screen)
        self.host.push_screen(screen)
        self.host.run_off_loop(
            f"remove finished worktrees {project_id}",
            f"cleanup:{project_id}",
            partial(run.run, partial(self.report_progress, project_id)),
            partial(FinishedRemovalEnded, project_id),
            executor=run.executor,
        )

    def report_progress(self, project_id: str, removal: WorktreeRemoval) -> None:
        """Pass one outcome to the dashboard from the thread the removals run on."""
        # The loop may have closed: the run keeps the outcome for the exit.
        with suppress(RuntimeError):
            self.host.post_message(FinishedWorktreeRemoved(project_id, removal))

    def show_progress(self, message: FinishedWorktreeRemoved) -> None:
        """Show one outcome while the others still run."""
        held = self.runs.get(message.project_id)
        if held is not None and not self.host.closing:
            held[1].add(message.removal)

    def finish(self, message: FinishedRemovalEnded) -> None:
        """Show every outcome, and observe what changed rather than infer it."""
        if self.host.closing:
            return
        run, screen = self.runs.pop(message.project_id)
        run.executor.shutdown(wait=False)
        screen.finish(run.results(), message.error)
        self.cleanups.release(message.project_id)
        self.cleanups.reobserve(message.project_id)

    def stop(self) -> None:
        """End every run after the Worktree in progress, as the dashboard quits."""
        for run, _screen in self.runs.values():
            run.stop()

    def settle(self, say: Callable[[str], None]) -> None:
        """Wait for each run the dashboard left, and say what became of it.

        Called once the dashboard is gone, so a person who quit while
        removals ran still learns what was removed.
        """
        for run, _screen in self.runs.values():
            run.stop()
            say(
                f"{run.label}: finishing the removal of the Worktree in progress; "
                "any after it is left in place."
            )
            self.wait_out(run, say)
            if run.failure is not None:
                say(run.failure)
            for line in describe_removals(run.results()):
                say(line)
        self.runs.clear()

    def wait_out(self, run: FinishedRemoval, say: Callable[[str], None]) -> None:
        """Wait for a run to end through any interrupt, so its outcomes are said.

        An interrupt reaches neither a Git command in progress nor a request to
        GitHub, each of which runs in a session of its own.
        """
        while True:
            try:
                run.wait()
            except KeyboardInterrupt:
                say(f"{run.label}: still finishing that removal; its result follows.")
            else:
                return

    def label(self, project_id: str) -> str:
        return self.cleanups.fetches.label(project_id)

    def warn(self, message: str) -> None:
        self.host.notify(message, severity="warning", title=TITLE)


def _list(
    cleaner: FinishedCleanupAdapter, anchors: tuple[Path, ...], timeout: float
) -> FinishedWorktreeList:
    return cleaner.list(
        anchors, protected=protected_checkouts(anchors, timeout=timeout)
    )


def _remove(
    cleaner: FinishedCleanupAdapter,
    confirmed: tuple[FinishedWorktree, ...],
    anchors: tuple[Path, ...],
    timeout: float,
    vacated: Vacate,
    stopping: Callable[[], bool],
    progress: Callable[[WorktreeRemoval], None],
) -> None:
    cleaner.remove(
        confirmed,
        protected=protected_checkouts(anchors, timeout=timeout),
        stopping=stopping,
        progress=progress,
        vacated=vacated,
    )

"""Run the Cleanup a person asks for with ``x``: preview, confirm, perform, re-observe.

The flow holds a Project from the moment its preview is taken until the
modal is dismissed or the report is in, refuses a second Cleanup or a Remote
Fetch there meanwhile, and lets the open preview fetch its remotes and
rebuild its evidence without confirming anything
([ADR 0019](../../../docs/adr/0019-remove-branches-and-worktrees-on-explicit-confirmation.md),
[ADR 0036](../../../docs/adr/0036-keep-cleanup-subjects-fixed-and-fetch-in-previews.md)).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Protocol

from textual.notifications import Notification, Notify
from textual.worker import get_current_worker

from ..core.errors import DashpotError, failure_text
from ..core.model import LastFetch
from ..observation.keys import ObservationKey
from ..observation.paged_store import PagedObservationStore
from ..repository.cleanup import (
    BranchCleanupRequest,
    CleanupAdapter,
    CleanupConfirmation,
    CleanupPreview,
    CleanupReport,
    CleanupRequest,
    TargetResult,
    Vacate,
    WorktreeCleanupRequest,
    protected_checkouts,
)
from .cleanup_view import CleanupReportScreen, CleanupScreen
from .fetch_flow import FlowHost, RemoteFetchFlow
from .messages import CleanupFinished, CleanupInspected, FetchFinished
from .observation_runner import ObservationRunner

if TYPE_CHECKING:
    from textual.message import Message
    from textual.screen import Screen

    from .messages import ObservationFinished


class RefreshError(DashpotError):
    """A post-fetch Git observation that did not land, stated as the preview's status."""


class CleanupHost(FlowHost, Protocol):
    """What the Cleanup flow asks of the app: its screens and its workers."""

    NOTIFICATION_TIMEOUT: ClassVar[float]
    # The run's ``--timeout``, for the Git reads made outside the cleaner.
    git_timeout: float

    @property
    def screen(self) -> Screen[Any]: ...

    def vacated(self, worktree: Path, /) -> AbstractContextManager[object]: ...

    @property
    def screen_stack(self) -> list[Screen[Any]]: ...

    def push_screen(
        self, screen: Screen[Any], callback: Callable[[Any], None] | None = None
    ) -> object: ...

    def run_worker(
        self,
        work: Callable[[], Any],
        *,
        name: str | None = "",
        group: str = "default",
        exit_on_error: bool = True,
    ) -> object: ...

    def post_message(self, message: Message) -> bool: ...

    async def off_loop[T](self, operation: Callable[[], T]) -> T: ...


@dataclass(frozen=True, slots=True)
class CleanupSelection:
    """The pane row a person pressed ``x`` on: which list, and its row key."""

    kind: Literal["branch", "worktree"]
    key: str


@dataclass(frozen=True, slots=True)
class CleanupPreviewHold:
    """One Project's open preview and the Remote Fetch anchor captured with it."""

    screen: CleanupScreen
    anchor: Path | None


def protected_inspection(
    cleaner: CleanupAdapter,
    request: CleanupRequest,
    anchors: Sequence[Path],
    timeout: float,
) -> CleanupPreview:
    """Inspect a Cleanup off the event loop, protecting the checkouts it never removes."""
    return cleaner.inspect(
        request, protected=protected_checkouts(anchors, timeout=timeout)
    )


def protected_performance(
    cleaner: CleanupAdapter,
    confirmation: CleanupConfirmation,
    anchors: Sequence[Path],
    timeout: float,
    vacated: Vacate,
) -> CleanupReport:
    """Perform a confirmed Cleanup off the event loop, under the same protection."""
    return cleaner.perform(
        confirmation,
        protected=protected_checkouts(anchors, timeout=timeout),
        vacated=vacated,
    )


def cleanup_subject(request: CleanupRequest) -> str:
    """What a Cleanup in progress is about, for the refusals that name it."""
    if isinstance(request, BranchCleanupRequest):
        return request.name
    return str(request.path)


def cleanup_result_line(result: TargetResult) -> str:
    """Render one concise Cleanup outcome for a toast."""
    if result.outcome == "deleted":
        verb = "Removed" if result.kind == "worktree" else "Deleted"
        return f"{verb} {result.label}"
    if result.outcome == "already-absent":
        return f"{result.label} already absent"
    return f"{result.outcome.capitalize()} {result.label}"


def cleanup_summary(report: CleanupReport) -> str:
    """List each target's outcome for a toast, or why nothing ran."""
    if report.refusals:
        return "\n".join(report.refusals)
    return "\n".join(cleanup_result_line(result) for result in report.results)


class CleanupFlow:
    """Hold each Project through its Cleanup, from preview to report."""

    def __init__(
        self,
        cleaner: CleanupAdapter | None,
        store: PagedObservationStore,
        observations: ObservationRunner,
        fetches: RemoteFetchFlow,
        host: CleanupHost,
    ) -> None:
        # The explicit Cleanup seam (``x``): without one the key is refused,
        # so no observation-only construction can ever delete.
        self.cleaner = cleaner
        self.store = store
        self.observations = observations
        self.fetches = fetches
        self.host = host
        # Projects with a Cleanup in progress, from the preview being taken
        # until the modal is dismissed or the report is in, by the subject
        # the refusals name; a fetch there is refused meanwhile, and a
        # Cleanup while a fetch is in flight.
        self.cleaning: dict[str, str] = {}
        self.previews: dict[str, CleanupPreviewHold] = {}
        self._refresh_waiters: list[
            tuple[dict[ObservationKey, int], asyncio.Future[None]]
        ] = []
        self.refresh_timeout = 30.0
        # The toasts of successful Cleanups, for the next dialog to withdraw.
        self._successes: list[Notification] = []
        observations.landings.append(self.finish_observation)

    def request(self, selection: CleanupSelection | None) -> None:
        """Preview a Cleanup of the highlighted row, off the event loop.

        The row is resolved through the observation store to a Cleanup
        request at the Project's Branch anchor (a Branch) or the Repository
        the path belongs to (a Worktree). A Project being fetched, or already
        in a Cleanup, is refused rather than mutated twice.
        """
        cleaner = self.cleaner
        if cleaner is None:
            self.host.notify(
                "Deleting is not available in this view",
                severity="warning",
                title="Dashpot cleanup",
            )
            return
        if selection is None:
            self.host.notify(
                "Highlight a Branch or a Worktree to delete",
                severity="warning",
                title="Dashpot cleanup",
            )
            return
        resolved = self.resolve_request(selection)
        if resolved is None:
            self.host.notify(
                "The highlighted row is no longer observed",
                severity="warning",
                title="Dashpot cleanup",
            )
            return
        project_id, request = resolved
        if not self.hold(project_id, cleanup_subject(request)):
            return
        self.host.run_off_loop(
            f"inspect cleanup {project_id}",
            f"cleanup:{project_id}",
            partial(
                protected_inspection,
                cleaner,
                request,
                self.anchors(project_id),
                self.host.git_timeout,
            ),
            partial(CleanupInspected, project_id, request),
        )

    def hold(self, project_id: str, subject: str) -> bool:
        """Take the Project for a Cleanup about ``subject``, or say why it cannot be.

        A Project being fetched, or already in a Cleanup, is refused.
        """
        label = self.fetches.label(project_id)
        if project_id in self.fetches.fetching:
            self.host.notify(
                f"Fetching {label}; delete after it finishes",
                severity="warning",
                title="Dashpot cleanup",
                markup=False,
            )
            return False
        if project_id in self.cleaning:
            self.host.notify(
                f"Already cleaning up {label}",
                severity="warning",
                title="Dashpot cleanup",
                markup=False,
            )
            return False
        self.cleaning[project_id] = subject
        return True

    def resolve_request(
        self, selection: CleanupSelection
    ) -> tuple[str, CleanupRequest] | None:
        """Turn a highlighted row into the Cleanup request its observation names."""
        if selection.kind == "branch":
            for branch_row in self.store.query_branches().rows:
                if branch_row.key != selection.key:
                    continue
                snapshot = branch_row.project.snapshot
                anchor = snapshot.branch_anchor if snapshot is not None else None
                if anchor is None:
                    return None
                return branch_row.project.project_id, BranchCleanupRequest(
                    Path(anchor), branch_row.name
                )
            return None
        for worktree_row in self.store.query_worktrees().rows:
            if worktree_row.key == selection.key:
                return worktree_row.project.project_id, WorktreeCleanupRequest(
                    Path(worktree_row.project.primary_anchor),
                    Path(worktree_row.target.path),
                )
        return None

    def anchors(self, project_id: str) -> tuple[Path, ...]:
        """The Project's Repository Anchors, which a Cleanup of it never removes.

        ``protected_checkouts`` adds Dashpot's own checkout and its Worktree
        root, off the event loop, as it does for a Cleanup command.
        """
        project = self.store.project(project_id)
        return tuple(Path(anchor) for anchor in project.anchors) if project else ()

    def release(self, project_id: str) -> None:
        """Let the Project go: no preview is open and no Cleanup is in progress."""
        self.previews.pop(project_id, None)
        self.cleaning.pop(project_id, None)

    def holds(self, project_id: str, screen: CleanupScreen) -> bool:
        """Whether ``screen`` is still the preview held for the Project."""
        hold = self.previews.get(project_id)
        return hold is not None and hold.screen is screen

    def finish_inspection(self, message: CleanupInspected) -> None:
        """Show the preview an inspection produced, or report why there is none."""
        if self.host.closing:
            return
        if message.preview is None:
            self.release(message.project_id)
            self.host.notify(
                f"{self.fetches.label(message.project_id)}: {message.error}",
                severity="error",
                title="Dashpot cleanup",
                markup=False,
            )
            return
        self.show_preview(message.project_id, message.request, message.preview)

    def show_preview(
        self,
        project_id: str,
        request: CleanupRequest,
        preview: CleanupPreview,
        *,
        changed: bool = False,
    ) -> None:
        """Capture the preview's Project and Remote Fetch anchor once."""
        self.withdraw_successes()
        project = self.store.project(project_id)
        previous = self.previews.get(project_id) if changed else None
        screen = CleanupScreen(
            request,
            preview,
            changed=changed,
            last_fetch=project.snapshot.last_fetch
            if project and project.snapshot
            else LastFetch(unknown=True),
            previous=previous.screen if previous is not None else None,
        )
        anchor = (
            project.snapshot.branch_anchor if project and project.snapshot else None
        )
        captured_anchor = Path(anchor) if anchor else None
        if previous is not None:
            captured_anchor = previous.anchor
        self.previews[project_id] = CleanupPreviewHold(screen, captured_anchor)
        self.host.push_screen(screen, partial(self.confirm, project_id))

    def fetch_requested(self, screen: CleanupScreen) -> None:
        """Fetch the remotes behind an open preview, when nothing forbids it."""
        owner = next(
            (
                (project_id, hold.anchor)
                for project_id, hold in self.previews.items()
                if hold.screen is screen
            ),
            None,
        )
        if owner is None or self.host.screen is not screen or screen.busy:
            return
        project_id, anchor = owner
        if self.fetches.fetcher is None or anchor is None:
            screen.fetch_status = (
                "Remote Fetch is unavailable in this view."
                if self.fetches.fetcher is None
                else "No Repository Anchor supplies this Project's Branch facts. Refresh and reopen the preview."
            )
            return
        if project_id in self.fetches.fetching:
            screen.fetch_status = "A Remote Fetch is already running for this Project."
            return
        if project_id not in self.cleaning:
            return
        screen.begin_fetch()
        self.fetches.hold(project_id, anchor)
        self.host.run_worker(
            partial(self.fetch_preview, project_id, anchor, screen),
            name=f"fetch cleanup preview {project_id}",
            group=f"fetch:{project_id}",
            exit_on_error=False,
        )
        self.host.update_alert()

    async def fetch_preview(
        self, project_id: str, anchor: Path, screen: CleanupScreen
    ) -> None:
        """Fetch, observe, and re-inspect one captured Cleanup without confirming it."""
        fetcher, cleaner = self.fetches.fetcher, self.cleaner
        assert fetcher is not None and cleaner is not None
        worker = get_current_worker()
        preview = None
        report = None
        error = None
        last_fetch = screen.last_fetch
        try:
            try:
                report = await self.host.off_loop(partial(fetcher, anchor))
            except Exception as exc:  # UI boundary: a fetcher failure is the
                # preview's status and a Diagnostics line, never an exit.
                error = failure_text(exc)
            if worker.is_cancelled or self.host.closing:
                return
            status = (
                report.summary() if report is not None else f"Fetch failed: {error}"
            )
            verified = frozenset(report.fetched if report is not None else ())
            self.fetches.record(
                FetchFinished(project_id, report=report, error=error),
                release=False,
                observe=False,
            )
            screen.refreshing(status)
            try:
                await self.observe_fetch(project_id)
                project = self.store.project(project_id)
                last_fetch = (
                    project.snapshot.last_fetch
                    if project and project.snapshot
                    else LastFetch(unknown=True)
                )
                if self.holds(project_id, screen):
                    preview = await self.host.off_loop(
                        partial(
                            protected_inspection,
                            cleaner,
                            screen.request,
                            self.anchors(project_id),
                            self.host.git_timeout,
                        )
                    )
            except TimeoutError:
                # ``observe_fetch`` waited ``refresh_timeout`` for the Git
                # observations; the built-in timeout carries no text of its own.
                status += (
                    "\nCould not refresh the preview: Refresh timed out; "
                    "retry or cancel."
                )
            except Exception as exc:  # UI boundary: a failed observation or
                # inspection leaves the preview invalid with its reason, never exits.
                reason = failure_text(exc)
                status += f"\nCould not refresh the preview: {reason}"
            if self.holds(project_id, screen) and screen in self.host.screen_stack:
                await screen.finish_fetch(
                    preview, status, verified_remotes=verified, last_fetch=last_fetch
                )
        finally:
            self.fetches.release(project_id)
            self.host.update_alert()

    async def observe_fetch(self, project_id: str) -> None:
        """Wait for post-fetch Git observations before accepting refreshed evidence."""
        keys = self.observations.git_keys(project_id)
        if not keys:
            raise RefreshError(
                "No Git observation is available; refresh and reopen the preview."
            )
        pending = {key: self.observations.in_flight.get(key, 0) for key in keys}
        future = asyncio.Future[None]()
        waiter = (pending, future)
        self._refresh_waiters.append(waiter)
        try:
            self.observations.schedule(keys, "fetch", rerun_in_flight=True)
            await asyncio.wait_for(future, self.refresh_timeout)
        finally:
            self._refresh_waiters.remove(waiter)
        project = self.store.project(project_id)
        if (
            project is None
            or project.snapshot is None
            or project.snapshot.target_status != "fresh"
        ):
            raise RefreshError(
                "Git observation is unavailable or stale; inspect Diagnostics and retry."
            )

    def finish_observation(self, message: ObservationFinished) -> None:
        """Resolve only post-fetch observation completions after publication."""
        key = message.ticket.key
        for pending, future in self._refresh_waiters:
            if (
                future.done()
                or key not in pending
                or message.ticket.generation <= pending[key]
            ):
                continue
            if message.error or message.outcome is None or not message.outcome.accepted:
                future.set_exception(
                    RefreshError(message.error or "Git refresh was not accepted.")
                )
            else:
                del pending[key]
                if not pending:
                    future.set_result(None)

    def confirm(
        self, project_id: str, confirmation: CleanupConfirmation | None
    ) -> None:
        """Perform what the modal confirmed, or release the Project on cancel."""
        if confirmation is None:
            self.release(project_id)
            return
        if project_id in self.fetches.fetching:
            self.release(project_id)
            self.host.notify(
                "Remote Fetch is still running; reopen Cleanup after it finishes.",
                severity="warning",
            )
            return
        cleaner = self.cleaner
        if cleaner is None:  # pragma: no cover - request refuses first.
            return
        self.host.run_off_loop(
            f"perform cleanup {project_id}",
            f"cleanup:{project_id}",
            partial(
                protected_performance,
                cleaner,
                confirmation,
                self.anchors(project_id),
                self.host.git_timeout,
                self.host.vacated,
            ),
            partial(CleanupFinished, project_id, confirmation),
        )

    def finish_cleanup(self, message: CleanupFinished) -> None:
        """Report a performed Cleanup, or hold the Project for a revised preview."""
        if self.host.closing:
            return
        label = self.fetches.label(message.project_id)
        report = message.report
        if report is None:
            self.release(message.project_id)
            self.host.notify(
                f"{label}: {message.error}",
                severity="error",
                title="Dashpot cleanup",
                markup=False,
            )
            # The adapter may have mutated before failing: re-observe anyway.
            self.reobserve(message.project_id)
            return
        if report.changed:
            # The Project stays held: the revised preview needs another
            # explicit confirmation, and nothing was performed.
            self.host.notify(
                f"{label}: {report.refusals[0]}",
                severity="warning",
                title="Dashpot cleanup",
                markup=False,
            )
            self.show_preview(
                message.project_id,
                message.confirmation.request,
                report.preview,
                changed=True,
            )
            return
        self.release(message.project_id)
        title = f"{label} cleanup"
        if report.succeeded:
            self.announce_success(cleanup_summary(report), title)
        else:
            self.host.notify(
                cleanup_summary(report), severity="error", title=title, markup=False
            )
            # A successful report is already complete in the toast. Keep the
            # detailed screen only where a person needs the refusal or unknown
            # outcome and its recovery context.
            self.host.push_screen(CleanupReportScreen(report))
        if report.performed:
            self.reobserve(message.project_id)

    def announce_success(self, summary: str, title: str) -> None:
        """Say in a toast what a Cleanup removed, until the next removal dialog.

        ``notify`` keeps the notification it makes to itself, so this posts
        one as ``notify`` does and holds it for ``withdraw_successes``.
        """
        notification = Notification(
            summary, title, timeout=self.host.NOTIFICATION_TIMEOUT
        )
        self._successes.append(notification)
        self.host.post_message(Notify(notification))

    def withdraw_successes(self) -> None:
        """End each earlier success's toast, before a removal dialog opens.

        A notification whose time is up is never drawn on the screen opened
        next, nor again on the one beneath, while every other is left alone.
        """
        for notification in self._successes:
            notification.timeout = 0
        self._successes.clear()

    def reobserve(self, project_id: str) -> None:
        """Observe what a Cleanup changed the passive way, never inferring it."""
        self.observations.schedule(self.observations.git_keys(project_id), "cleanup")

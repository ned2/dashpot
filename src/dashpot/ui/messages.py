"""The messages the dashboard posts to itself: off-loop outcomes and a layout.

Each is a dataclass whose fields are its payload: Textual's ``Message``
initialises its own state (sender, time, propagation) in ``__post_init__``,
which the generated ``__init__`` calls, so no message hand-writes one.
They are neither frozen nor slotted, unlike the internal values, because
``Message`` mutates that state and keeps its own ``__slots__``; ``eq=False``
keeps a message's identity as its equality. Each off-loop outcome ends
with its value and then ``error``, one of them set, in that order, which
is what an ``OffLoopHost`` builds it from.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from textual.geometry import Size
from textual.message import Message

from ..observation.keys import ObservationOutcome, ObservationTicket
from ..queries.page_navigation import ContinuationRefused, PageTicket
from ..queries.pages import (
    PageObservation,
    ResolvedIssue,
    ResourceKind,
)
from ..repository.cleanup import (
    CleanupConfirmation,
    CleanupPreview,
    CleanupReport,
    CleanupRequest,
    FinishedWorktreeList,
    WorktreeRemoval,
)
from ..repository.fetch import FetchReport

# What asked for an observation: the first load, a person's key press, an
# automatic tick, or a Remote Fetch or Cleanup that changed the Repository.
ObservationTrigger = Literal["initial", "manual", "timer", "fetch", "cleanup"]


class OffLoopHost(Protocol):
    """What runs one operation off the event loop and posts its outcome.

    ``on_done`` makes the message from the value, or from the failure's
    text: the one error boundary for off-loop work, where a failure is a
    message and never an exit.
    """

    def run_off_loop[T](
        self,
        name: str,
        group: str,
        operation: Callable[[], T],
        on_done: Callable[[T | None, str | None], Message],
        *,
        executor: ThreadPoolExecutor | None = None,
    ) -> None: ...


@dataclass(eq=False)
class PageFinished(Message):
    """One Query Page and its Project Totals were observed, or the query failed.

    A continuation the source refused is an outcome rather than a failure:
    the navigation begins again at page one.
    """

    kind: ResourceKind
    ticket: PageTicket
    observation: PageObservation | ContinuationRefused | None = None
    error: str | None = None


@dataclass(eq=False)
class IdentitiesFinished(Message):
    """The requested Issue Identities were resolved, or the query failed."""

    outcomes: tuple[ResolvedIssue, ...] | None = None
    error: str | None = None


@dataclass(eq=False)
class ObservationFinished(Message):
    """One keyed observation ran; the outcome says whether it was accepted."""

    ticket: ObservationTicket
    trigger: ObservationTrigger
    outcome: ObservationOutcome | None = None
    error: str | None = None


@dataclass(eq=False)
class CleanupInspected(Message):
    """One Cleanup's preview was taken off the event loop, or failed."""

    project_id: str
    request: CleanupRequest
    preview: CleanupPreview | None = None
    error: str | None = None


@dataclass(eq=False)
class CleanupFinished(Message):
    """One confirmed Cleanup was performed, or the adapter failed."""

    project_id: str
    confirmation: CleanupConfirmation
    report: CleanupReport | None = None
    error: str | None = None


@dataclass(eq=False)
class FinishedWorktreesFound(Message):
    """A Project's Finished Worktrees were listed off the event loop, or not."""

    project_id: str
    found: FinishedWorktreeList | None = None
    error: str | None = None


@dataclass(eq=False)
class FinishedWorktreeRemoved(Message):
    """One confirmed Finished Worktree came to its outcome while others wait."""

    project_id: str
    removal: WorktreeRemoval


@dataclass(eq=False)
class FinishedRemovalEnded(Message):
    """The confirmed Finished Worktrees' removals ended, or the adapter failed."""

    project_id: str
    done: None = None
    error: str | None = None


@dataclass(eq=False)
class FetchFinished(Message):
    """One Project's explicit remote fetch ran; ``error`` is a fetcher failure."""

    project_id: str
    report: FetchReport | None = None
    error: str | None = None


@dataclass(eq=False)
class EventLogMeasured(Message):
    """The dashboard's Event Log directory was measured, in bytes, or could not be."""

    size: int | None = None
    error: str | None = None


@dataclass(eq=False)
class HarnessesChecked(Message):
    """The harnesses' configuration was read for whether any is integrated.

    ``integrated`` is None when that could not be told.
    """

    integrated: bool | None = None
    error: str | None = None


@dataclass(eq=False)
class AttachmentProbed(Message):
    """The dashboard's tmux session was asked whether a client is attached.

    ``attached`` is None when that could not be told.
    """

    attached: bool | None = None
    error: str | None = None


@dataclass(eq=False)
class WorktreeLaunched(Message):
    """A Worktree launch request completed for ``path``, or failed."""

    path: Path | None = None
    error: str | None = None


@dataclass(eq=False)
class SessionPaneShown(Message):
    """A request to show a session's tmux pane completed, or was refused."""

    done: None = None
    error: str | None = None


@dataclass(eq=False)
class ReviewOpened(Message):
    """A request to review a Worktree's changes completed, or was refused.

    ``title`` says what the review compares.
    """

    title: str | None = None
    error: str | None = None


@dataclass(eq=False)
class BodyResized(Message):
    """The dashboard body was laid out at a new size."""

    size: Size

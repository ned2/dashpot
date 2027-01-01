"""Leave a Codex session word of the Agent Run its end ended, and hand it over once.

A Codex session's ``SessionEnd`` ends its run (ADR 0015), at once or through a
settler (ADR 0086), and the same session can start again later, holding no
Issue Binding and not knowing it. An Ended-Run Notice is left at the Worktree
the run was at. The session's next turn takes it, and its hook tells the
agent (ADR 0176). A notice is a message, never an Agent Run: nothing lists it,
and only ``work start`` declares the work again.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Literal

from pydantic import Field

from ..core.harness_names import Harness
from ..core.pydantic import NonEmptyString, PersistedRecord
from ..core.record_store import LockedRecordStore
from ..core.state_paths import project_state_directory
from ..core.timestamps import observed_instant
from .harnesses import HarnessName, HookSessionIdentity
from .session_matching import SessionEvidence, session_storage_key
from .work_store import SESSION_KEY, ActiveWork, WorkStore

# The harness whose sessions are left notices, and told of an Orphaned Agent
# Run at their ``SessionStart`` (ADR 0255). Its client's exit and its daemon's
# unload both end a session that is ordinarily resumed later.
NOTIFIED_HARNESS: Harness = "codex"


class EndedRunNotice(PersistedRecord):
    """What a resumed session is told of the Agent Run its previous end ended."""

    version: Literal[1] = 1
    harness: HarnessName
    session_id: HookSessionIdentity
    issue_reference: NonEmptyString
    started_at: NonEmptyString
    worktree: NonEmptyString
    ended_at: NonEmptyString | None
    # How many Worker Assignments ended with the run (ADR 0096).
    workers: int = Field(default=0, ge=0)


class EndedRunNotices(LockedRecordStore):
    """The Ended-Run Notices waiting at one Worktree, one for each session."""

    def __init__(self, worktree: Path) -> None:
        super().__init__(
            project_state_directory(worktree) / "ended-runs",
            SESSION_KEY,
            "Ended-Run Notice key contains unsupported characters",
            checkout=worktree,
        )

    def leave(self, notice: EndedRunNotice) -> None:
        """Keep the notice, in place of an earlier one for the same session."""
        key = session_storage_key(notice.harness, notice.session_id)
        with self.locked(key):
            self.replace(key, notice.model_dump(by_alias=True))

    def take(self, harness: Harness, session_id: str) -> EndedRunNotice | None:
        """Remove the session's notice and return it, or ``None`` without a readable one.

        One that cannot be read is removed too, since it can never be told.
        """
        key = session_storage_key(harness, session_id)
        path = self.record_path(key)
        # Most hooks come from a session with no notice; they stop here.
        if not path.is_file():
            return None
        with self.locked(key, create=False) as held:
            if not held:
                return None
            try:
                content = path.read_bytes()
            except FileNotFoundError:
                return None
            path.unlink()
        self.prune_lock(key)
        try:
            notice = EndedRunNotice.model_validate_json(content)
        except ValueError:
            return None
        named = (notice.harness, notice.session_id)
        return notice if named == (harness, session_id) else None


def leave_ended_run_notices(
    ended: Iterable[tuple[Path, ActiveWork]], *, ended_at: str | None
) -> None:
    """Leave a notice at the Worktree of each run a Codex session's end just ended.

    A notice that cannot be written never fails the end it follows: the run
    has ended either way.
    """
    for worktree, work in ended:
        if work.harness != NOTIFIED_HARNESS or work.session_id is None:
            continue
        # A Worktree a Cleanup removed meanwhile is not created again.
        if not WorkStore(worktree).directory.is_dir():
            continue
        with contextlib.suppress(OSError, ValueError):
            EndedRunNotices(worktree).leave(
                EndedRunNotice(
                    harness=work.harness,
                    session_id=work.session_id,
                    issue_reference=work.issue_reference,
                    started_at=work.started_at,
                    worktree=str(worktree),
                    ended_at=ended_at,
                    workers=len(work.workers),
                )
            )


def take_ended_run_notice(
    harness: Harness, session_id: str, worktrees: Sequence[Path]
) -> EndedRunNotice | None:
    """Take the notice a session's turn should be told, wherever its run was.

    Every notice of the session at a Worktree of its Repository is removed,
    and the one of the latest end returned. A session that holds a run again,
    because it ran ``work start`` first, is told nothing.
    """
    if harness != NOTIFIED_HARNESS:
        return None
    taken: list[EndedRunNotice] = []
    for worktree in worktrees:
        # One that cannot be read or removed now waits for the next turn.
        with contextlib.suppress(OSError):
            notice = EndedRunNotices(worktree).take(harness, session_id)
            if notice is not None:
                taken.append(notice)
    if not taken or _holds_run(harness, session_id, worktrees):
        return None
    return max(taken, key=lambda notice: observed_instant(notice.ended_at))


def _holds_run(harness: Harness, session_id: str, worktrees: Iterable[Path]) -> bool:
    """Whether the session has an active run at any of ``worktrees``."""
    identity = SessionEvidence(harness, session_id)
    return any(
        identity.match(work.evidence) == "same"
        for worktree in worktrees
        for work in WorkStore(worktree).active()[0]
    )

"""Request what changed in the Worktree a table row names, from the keyboard alone."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import override

from textual.message import Message
from textual.reactive import reactive
from textual.widgets.data_table import CellType

from ..observation.related_rows import FocusedSource
from ..observation.session_list import SessionListRow
from ..observation.worktree_list import WorktreeListRow
from .focus_table import FocusCursorTable
from .key_actions import action_binding
from .keyed_table import capture_selection
from .list_pane import ListPane

# Each table lists it among its own keys, which the Legend reads.
REVIEW_BINDING = action_binding(
    "dashboard.review-changes", "review_changes", "Review changes"
)

CHANGES_BINDING = action_binding("dashboard.map-changes", "map_changes", "Map changes")


def row_worktree(record: FocusedSource) -> Path | None:
    """The Worktree a Sessions or Worktrees row names; none outside the Project."""
    if isinstance(record, WorktreeListRow):
        return Path(record.target.path)
    if (
        isinstance(record, SessionListRow)
        and record.project is not None
        and record.session.observation_target is not None
    ):
        return Path(record.session.observation_target)
    return None


class ReviewTable(FocusCursorTable[CellType]):
    """A table whose rows name Worktrees to review, a Worker's row aside."""

    # Whether a review requested from either table is still being opened.
    reviewing = reactive(False, bindings=True)

    @dataclass(eq=False)
    class ReviewRequested(Message):
        """Review the changes of ``worktree``, the one the row named at the key press."""

        worktree: Path | None

    @dataclass(eq=False)
    class ChangesRequested(Message):
        """Show what changed in ``worktree``, as functions, as the key press named it."""

        worktree: Path | None

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # Every row offers the key, a Worker's aside, which the Sessions table
        # answers for: one with nothing to review answers why.
        if action == "review_changes":
            return True if self.row_count and not self.reviewing else None
        if action == "map_changes":
            return True if self.row_count else None
        return True

    def action_review_changes(self) -> None:
        """Request a review for the row selected by this key press."""
        record = None if self.reviewing else self._selected_record()
        if record is not None:
            self.post_message(self.ReviewRequested(row_worktree(record)))

    def action_map_changes(self) -> None:
        """Request the changed functions of the row selected by this key press."""
        record = self._selected_record()
        if record is not None:
            self.post_message(self.ChangesRequested(row_worktree(record)))

    def _selected_record(self) -> FocusedSource | None:
        key, _ = capture_selection(self)
        if key is None or not isinstance(self.parent, ListPane):
            return None
        return self.parent.record(key)

"""Dispatch Worktree keyboard activation independently of mouse selection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, override

from rich.text import Text
from textual.binding import BindingType
from textual.message import Message
from textual.reactive import reactive

from .key_actions import action_binding
from .keyed_table import capture_selection
from .review_table import CHANGES_BINDING, REVIEW_BINDING, ReviewTable


class WorktreeTable(ReviewTable[str | Text]):
    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding("worktrees.open", "open_worktree", "Open Worktree"),
        REVIEW_BINDING,
        CHANGES_BINDING,
        action_binding("worktrees.copy-path", "copy_path", "Copy path"),
        action_binding(
            "worktrees.remove-finished", "remove_finished", "Remove finished"
        ),
    ]
    opening = reactive(False, bindings=True)
    launch_available = reactive(False, bindings=True)

    @dataclass(eq=False)
    class OpenRequested(Message):
        """Open the Worktree of the row ``key`` names, on this key press."""

        key: str

    @dataclass(eq=False)
    class CopyRequested(Message):
        """Copy the path of the Worktree row ``key`` names."""

        key: str

    @dataclass(eq=False)
    class RemoveFinishedRequested(Message):
        """List the Finished Worktrees of the Project the row ``key`` is in."""

        key: str

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in {"open_worktree", "copy_path", "remove_finished"}:
            available = bool(self.row_count)
            if action == "open_worktree":
                available = available and self.launch_available and not self.opening
            return True if available else None
        return super().check_action(action, parameters)

    def action_open_worktree(self) -> None:
        """Request Open Worktree for the row selected by this key press."""
        key, _ = capture_selection(self)
        if key is not None and self.launch_available and not self.opening:
            self.post_message(self.OpenRequested(key))

    def action_copy_path(self) -> None:
        """Request copying the row selected by this key press."""
        key, _ = capture_selection(self)
        if key is not None:
            self.post_message(self.CopyRequested(key))

    def action_remove_finished(self) -> None:
        """Request the Finished Worktrees of the selected row's Project."""
        key, _ = capture_selection(self)
        if key is not None:
            self.post_message(self.RemoveFinishedRequested(key))

"""Dispatch Sessions pane keyboard actions independently of mouse selection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, override

from textual.binding import BindingType
from textual.message import Message
from textual.reactive import reactive
from textual.widgets import DataTable

from ..observation.session_list import SessionListRow, resume_command
from .key_actions import action_binding
from .keyed_table import capture_selection
from .list_pane import ListPane
from .list_rows import ListCell
from .review_table import REVIEW_BINDING, ReviewTable


class SessionTable(ReviewTable[ListCell]):
    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding("sessions.show-pane", "show_pane", "Show tmux pane"),
        REVIEW_BINDING,
        action_binding("sessions.copy-resume", "copy_resume", "Copy resume command"),
    ]
    showing = reactive(False, bindings=True)

    @dataclass(eq=False)
    class PaneRequested(Message):
        """Show the tmux pane of the session row ``key`` names, on this key press."""

        key: str

    @dataclass(eq=False)
    class ResumeCopyRequested(Message):
        """Copy the resume command of the session row ``key`` names."""

        key: str

    # Whether the footer was last told the key is offered.
    offers_resume: bool = False

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        # Only an Orphaned Agent Run has a session to resume, so the key is
        # offered on that row alone rather than crowding every row's footer.
        if action == "copy_resume":
            self.offers_resume = self.resumable()
            return self.offers_resume
        # Every row offers the pane: a session whose pane cannot be shown
        # answers with the reason.
        if action == "show_pane":
            return True if self.row_count and not self.showing else None
        return super().check_action(action, parameters)

    def resumable(self) -> bool:
        """Whether the highlighted row is a session that can be resumed."""
        key, _ = capture_selection(self)
        if key is None or not isinstance(self.parent, ListPane):
            return False
        record = self.parent.record(key)
        return (
            isinstance(record, SessionListRow)
            and resume_command(record.session) is not None
        )

    def on_data_table_row_highlighted(self, _: DataTable.RowHighlighted) -> None:
        # Refreshing bindings rebuilds the whole footer, and every refresh of
        # the rows highlights one, so ask only when the offer would change.
        # Gaining focus and a change of records refresh bindings already.
        if self.has_focus and self.resumable() != self.offers_resume:
            self.refresh_bindings()

    def action_show_pane(self) -> None:
        """Request the tmux pane of the row selected by this key press."""
        key, _ = capture_selection(self)
        if key is not None and not self.showing:
            self.post_message(self.PaneRequested(key))

    def action_copy_resume(self) -> None:
        """Request the resume command for the row selected by this key press."""
        key, _ = capture_selection(self)
        if key is not None:
            self.post_message(self.ResumeCopyRequested(key))

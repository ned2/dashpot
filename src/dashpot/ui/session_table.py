"""Dispatch Sessions pane keyboard actions independently of mouse selection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar, override

from textual.binding import BindingType
from textual.message import Message
from textual.reactive import reactive
from textual.widgets import DataTable

from ..observation.related_rows import FocusedSource
from ..observation.session_list import (
    SessionListRow,
    WorkerListRow,
    resume_command,
)
from .key_actions import action_binding
from .keyed_table import capture_selection
from .list_pane import ListPane
from .list_rows import ListCell
from .review_table import CHANGES_BINDING, REVIEW_BINDING, ReviewTable


@dataclass(frozen=True, slots=True)
class RowOffer:
    """The keys a Sessions row offers: any of the pane's own, and the resume key."""

    keys: bool = True
    resume: bool = False


class SessionTable(ReviewTable[ListCell]):
    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding("sessions.show-pane", "show_pane", "Show tmux pane"),
        REVIEW_BINDING,
        CHANGES_BINDING,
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

    # What the highlighted row offered when the bindings were last refreshed
    # for it. Only the highlight moves it: a key press checks its action too,
    # and may do so before the highlight that the press before it caused.
    offered: RowOffer = RowOffer()

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in ("show_pane", "review_changes", "map_changes", "copy_resume"):
            offer = self.offers()
            # Only an Orphaned Agent Run has a session to resume, so the key is
            # offered on that row alone rather than crowding every row's footer.
            if action == "copy_resume":
                return offer.resume
            # A Worker's row is no session, so none of the keys is its.
            if not offer.keys:
                return False
        # Every session offers the pane: one whose pane cannot be shown
        # answers with the reason.
        if action == "show_pane":
            return True if self.row_count and not self.showing else None
        return super().check_action(action, parameters)

    def offers(self) -> RowOffer:
        """What the highlighted row offers."""
        record = self.highlighted_record()
        return RowOffer(
            keys=not isinstance(record, WorkerListRow),
            resume=isinstance(record, SessionListRow)
            and resume_command(record.session) is not None,
        )

    def highlighted_record(self) -> FocusedSource | None:
        """The read-model record of the highlighted row, if there is one."""
        key, _ = capture_selection(self)
        if key is None or not isinstance(self.parent, ListPane):
            return None
        return self.parent.record(key)

    def on_data_table_row_highlighted(self, _: DataTable.RowHighlighted) -> None:
        # Refreshing bindings rebuilds the whole footer, and every refresh of
        # the rows highlights one, so ask only when the offer would change.
        # Gaining focus and a change of records refresh bindings already.
        offer = self.offers()
        if offer != self.offered:
            self.offered = offer
            if self.has_focus:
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

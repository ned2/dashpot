"""What one file defines, listed to choose from: the step from a file to a function."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.message import Message
from textual.widget import Widget

from ..codeflow.model import Symbol
from ..codeflow.outline import Outline, draw_outline, read_outline
from .key_actions import action_binding, effective_keys_of
from .map_step import MapStep, StepStatus, outcome, why
from .picture_view import PictureView


class FileFunctionsView(MapStep):
    """Move over what a file defines, and go into one of them.

    The file is read on a thread, and no language server is asked.
    """

    DEFAULT_CSS = """
    FileFunctionsView { height: 1fr; }
    FileFunctionsView > PictureView { height: 1fr; }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("up", "move(-1)", "Move", show=False),
        Binding("down", "move(1)", "Move", show=False),
        action_binding("map.go-in", "go_in", "In"),
        action_binding("map.go-back", "go_back", "Out"),
        action_binding("map.open-in-editor", "open_in_editor", "Edit"),
        action_binding("map.read-again", "read_again", "Read"),
    ]

    @dataclass
    class Answered(Message):
        """What the file defines, read on a thread, or why it could not be read."""

        number: int
        found: Outline | Exception

    def __init__(self, root: Path, path: Path) -> None:
        super().__init__()
        self._root = root
        self._path = path
        self._outline: Outline | None = None
        self._selected = ""
        # Counts the reads; an answer to any but the last is of an older file.
        self._asked = 0
        # Why there is no list to show, until it is read again.
        self._problem = ""
        self._remark = ""
        self._is_failure = False
        # Held, and not looked up, as an answer can come while this is removed.
        self._view = PictureView()
        self._status = StepStatus(id="functions-status", markup=False)

    @override
    def compose(self) -> ComposeResult:
        """The list, and what is selected in it."""
        yield self._view
        yield self._status

    @property
    @override
    def keys(self) -> Widget:
        """The list."""
        return self._view

    @property
    @override
    def selected_path(self) -> Path | None:
        """The file."""
        return self._path

    def on_mount(self) -> None:
        """Read the file."""
        self._read()

    def on_resize(self) -> None:
        """Draw the list again for its new size, once it is laid out."""
        self.call_after_refresh(self._show)

    @override
    def come_back(self) -> None:
        """Read the file again, which may have changed since."""
        self._read()

    def _read(self) -> None:
        self._asked += 1
        number, self._problem = self._asked, ""

        def work() -> None:
            found = outcome(lambda: read_outline(self._root, self._path))
            self.post_message(self.Answered(number, found))

        self.run_worker(work, thread=True, exit_on_error=False)
        self._say()

    def on_file_functions_view_answered(self, message: Answered) -> None:
        """Show what was read, with the same selected, or say why it was not."""
        message.stop()
        if message.number != self._asked:
            return
        found = message.found
        if isinstance(found, Outline):
            self._is_failure = False
            self._selected, self._outline = found.key_of(self._symbol), found
            self._show()
        else:
            key = effective_keys_of(self.app).fill("{map.read-again}")
            said = f"could not read {self._path.as_posix()}: {why(found)}"
            said += f"; {key} tries again"
            if self._outline is None:
                self._problem = said
            self.say(said, is_failure=True)

    def _show(self) -> None:
        if not self.children:
            # A drawing that waited for the layout can come after the removal.
            return
        if self._outline is not None:
            picture = draw_outline(self._outline, width=self._view.room.width)
            self._view.show(picture, self._selected)
        self._say()
        # What is in view is known once it is laid out.
        self.call_after_refresh(self._say)

    @property
    def _symbol(self) -> Symbol | None:
        return self._outline.symbol(self._selected) if self._outline else None

    @on(PictureView.Scrolled)
    def _look_again(self, message: PictureView.Scrolled) -> None:
        """Say whether what is not listed is said out of view."""
        message.stop()
        self._say()

    @override
    def say(self, remark: str, *, is_failure: bool = False) -> None:
        """Say something until the next key."""
        self._remark, self._is_failure = remark, is_failure
        self._say()

    def _say(self) -> None:
        if not self.children:
            return
        problem = self._remark if self._is_failure else self._problem
        if problem and not self.awaited:
            self._status.tell_failure(problem)
        else:
            self._status.tell(self._said(), self._lacking())

    def _said(self) -> Iterator[str]:
        if self.awaited:
            yield self.awaited
        elif self._remark:
            yield self._remark
        if self._outline is None:
            yield f"reading {self._path.as_posix()}…"
        elif (symbol := self._symbol) is not None:
            yield f"{symbol.kind} {symbol.name}  ·  {symbol.place}"

    def _lacking(self) -> Iterator[str]:
        picture = self._view.picture
        if picture is not None and not self._view.is_in_view(picture.notes):
            yield "what is not listed is said under the list"

    def action_move(self, by: int) -> None:
        """Select the one before or after, or read on past the last."""
        self.say("")
        picture = self._view.picture
        node = picture.node(self._selected) if picture else None
        if picture is None or node is None:
            return
        other = picture.neighbour(node, "down" if by > 0 else "up")
        if other is None:
            self._view.read_on(by)
        else:
            self._selected = other.key
            self._show()

    def action_go_in(self) -> None:
        """Go into the selected function, class or value."""
        self.say("")
        if self._problem:
            self._read()
            return
        if (symbol := self._symbol) is not None:
            self.post_message(self.WentInto(self, symbol))

    @override
    def go_out(self) -> None:
        """Leave the file."""
        self.post_message(self.Left(self))

    def action_read_again(self) -> None:
        """Read the file again."""
        self.post_message(self.ReadAgain())
        self.say("")
        self._read()

    def action_open_in_editor(self) -> None:
        """Ask for what is selected to be opened, or the file where nothing is."""
        symbol = self._symbol
        line = 1 if symbol is None else symbol.name_line
        # It is for the app to say whether it did open.
        self.say(f"asked for {self._path.as_posix()}:{line} in an editor")
        self.post_message(self.OpenPlace(self._root, self._path, line))

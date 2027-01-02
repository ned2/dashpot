"""What one file defines, listed to choose from: the step from a file to a function."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.message import Message
from textual.widget import Widget

from ..codeflow.map_notes import MapNotes, notes_of_outline
from ..codeflow.model import Symbol
from ..codeflow.outline import Outline, draw_outline, read_outline
from .key_actions import action_binding
from .map_marks import LIST_MARKS
from .map_step import MapStep, outcome, why
from .map_strip import (
    NOT_KNOWN,
    NOT_SOUGHT,
    READING,
    Doubts,
    Fact,
    Pair,
    Whole,
    place,
    told,
)
from .picture_view import PictureView


class FileFunctionsView(MapStep):
    """Move over what a file defines, and go into one of them.

    The file is read on a thread, and no language server is asked.
    """

    DEFAULT_CSS = """
    FileFunctionsView { height: 1fr; }
    FileFunctionsView > PictureView { height: 1fr; }
    """

    marks = LIST_MARKS

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("up", "move(-1)", "Move", show=False, tooltip="select another"),
        Binding("down", "move(1)", "Move", show=False, tooltip="select another"),
        action_binding(
            "map.go-in", "go_in", "In", explained="go to the map of the selected one"
        ),
        action_binding("map.go-back", "go_back", "Out", explained="go back"),
        action_binding(
            "map.open-in-editor",
            "open_in_editor",
            "Edit",
            explained="open the selection in your editor",
        ),
        action_binding(
            "map.read-again", "read_again", "Read", explained="read the file again"
        ),
    ]

    @dataclass
    class Answered(Message):
        """What the file defines, read on a thread, or why it could not be read."""

        number: int
        found: Outline | Exception

    def __init__(self, root: Path, path: Path) -> None:
        super().__init__(root)
        self._root = root
        self._path = path
        self._outline: Outline | None = None
        self._selected = ""
        # Counts the reads; an answer to any but the last is of an older file.
        self._asked = 0
        # Held, and not looked up, as an answer can come while this is removed.
        self._view = PictureView()

    @override
    def compose(self) -> ComposeResult:
        """The list, and what is selected in it."""
        yield self.title
        yield self._no_map
        yield self._view
        yield self._strip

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
            if self._is_failure:
                # It was of an earlier read, or as good as.
                self._remark, self._is_failure = "", False
            self._selected, self._outline = found.key_of(self._symbol), found
            self._show()
        else:
            key = self._key("map.read-again")
            said = f"could not read {self._path.as_posix()}: {why(found)}"
            said += f"; {key} tries again"
            if self._outline is None:
                self._problem, said = said, ""
            self.say(said, is_failure=bool(said))

    def _show(self) -> None:
        if not self.children:
            # A drawing that waited for the layout can come after the removal.
            return
        if self._outline is not None:
            picture = draw_outline(self._outline, width=self._view.room.width)
            self._view.show(picture, self._selected)
        self._say()

    @property
    def _symbol(self) -> Symbol | None:
        return self._outline.symbol(self._selected) if self._outline else None

    @property
    @override
    def notes(self) -> MapNotes | None:
        """What the list leaves out."""
        return None if self._outline is None else notes_of_outline()

    @override
    def _under_way(self) -> Iterator[str]:
        if self._outline is None and not self._problem:
            yield f"reading {self._path.as_posix()}…"

    @override
    def _pairs(self) -> tuple[Pair, Pair, Pair]:
        symbol, path = self._symbol, self._path.as_posix()
        if self._outline is None:
            kind = NOT_KNOWN if self._problem else READING
        else:
            kind = NOT_SOUGHT if symbol is None else symbol.kind
        return (
            place("Path", path if symbol is None else symbol.place),
            told("Kind", kind),
            Pair(),
        )

    @override
    def _whole(self) -> Whole | None:
        if self._outline is None:
            return None
        key = self._key("app.legend")
        # As on a function's map, there is always what the list does not look for.
        return Whole((Fact("some names", f"press {key}"),), Doubts())

    def action_move(self, by: int) -> None:
        """Select the one before or after, or scroll to the end past the last."""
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

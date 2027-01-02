"""The Import Map to move over: every import of a checkout, in layers.

It is one step of the way to a function. Going into a file is for whatever holds
it, and so is going back to what was shown before.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, override

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Container, VerticalScroll
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Static

from ..codeflow.import_details import Line, details, doubts_of, files_in
from ..codeflow.import_map import Files, ImportMap
from ..codeflow.import_picture import Box, ImportPicture, draw_imports
from ..codeflow.import_reader import ImportReader
from ..codeflow.layers import (
    box_of,
    closed_to,
    first_opened,
    opened_to,
    opened_with,
    reached,
    reversed_imports,
)
from ..core.text import counted
from .key_actions import action_binding, effective_keys_of
from .layers_view import STYLES, LayersView
from .map_step import MapStep, StepStatus, outcome, why

# From this many columns the panel is beside the map, and has this many.
_BESIDE = 120
_PANEL_COLUMNS = 40
# With fewer rows the panel under the map has all but two: the directories' names and
# the selected box.
_ROWS_TO_SHARE = 14


class ImportMapView(MapStep):
    """Move over the layers with the arrows, and open and close directories.

    The imports are read on a thread, and not before the map is first in view.
    ``start`` is the file or directory to select. ``is_first`` says that there is
    nothing to go back to, so that going out closes one directory after another.
    """

    DEFAULT_CSS = f"""
    ImportMapView {{ height: 1fr; }}
    ImportMapView > #import-panes {{ height: 1fr; }}
    ImportMapView LayersView {{ height: 2fr; }}
    ImportMapView #import-list {{
        height: 1fr; border-top: solid $panel; padding: 0 1; display: none;
    }}
    ImportMapView.-listed #import-list {{ display: block; }}
    ImportMapView.-listed.-short LayersView {{ height: 2; }}
    ImportMapView.-short #import-list {{ border-top: none; }}
    ImportMapView.-beside > #import-panes {{ layout: horizontal; }}
    ImportMapView.-beside LayersView {{ width: 1fr; height: 1fr; }}
    ImportMapView.-beside #import-list {{
        width: {_PANEL_COLUMNS}; height: 1fr;
        border-top: none; border-left: solid $panel;
    }}
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("up", "step(-1)", "Move", show=False),
        Binding("down", "step(1)", "Move", show=False),
        Binding("left", "along(-1)", "Move", show=False),
        Binding("right", "along(1)", "Move", show=False),
        action_binding("map.go-in", "go_in", "Go in"),
        action_binding("map.go-back", "go_back", "Out"),
        action_binding("map.open-group", "open_group", "Open"),
        action_binding("map.mark-all-levels", "mark_all_levels", "All levels"),
        action_binding("map.only-marked", "only_marked", "Only marked"),
        action_binding("map.show-tests", "show_tests", "Tests"),
        action_binding("map.list-imports", "list_imports", "List"),
        action_binding("map.read-again", "read_again", "Read again"),
        action_binding("map.open-in-editor", "open_in_editor", "Editor"),
        Binding("pagedown", "scroll_page(1)", "Scroll", show=False),
        Binding("pageup", "scroll_page(-1)", "Scroll", show=False),
    ]

    @dataclass
    class Answered(Message):
        """The imports, read on a thread, or why they could not be."""

        found: ImportMap | Exception

    def __init__(
        self,
        reader: ImportReader,
        root: Path,
        start: Path | None = None,
        *,
        is_first: bool = True,
    ) -> None:
        super().__init__()
        self._reader = reader
        self._root = root
        self._start = start
        self._is_first = is_first
        self._found: ImportMap | None = None
        self._is_reading = False
        self._opened: frozenset[Path] = frozenset()
        # What was open as this step was come to, which going out leaves so.
        self._arrived: frozenset[Path] = frozenset()
        self._selected: Path | None = None
        self._tests = False
        self._deep = False
        self._only = False
        self._lists = False
        self._kept: tuple[int, bool, tuple[Files, Files]] | None = None
        # Why there is nothing to show, until it is read again.
        self._problem = ""
        # What to say of the last key, until the next.
        self._remark = ""
        self._is_failure = False
        # Held, and not looked up, as an answer can come while this is removed.
        self._view = LayersView()
        self._list = Static(markup=False)
        self._panel = VerticalScroll(self._list, id="import-list", can_focus=False)
        self._status = StepStatus(id="import-status", markup=False)

    @override
    def compose(self) -> ComposeResult:
        """The layers, what the selected box imports, and what is going on."""
        with Container(id="import-panes"):
            yield self._view
            yield self._panel
        yield self._status

    @property
    @override
    def keys(self) -> Widget:
        """The layers."""
        return self._view

    @property
    @override
    def selected_path(self) -> Path | None:
        """The selected file or directory."""
        return self._selected

    def on_show(self) -> None:
        """Read the imports as this first comes into view."""
        if self._found is None and not self._is_reading and not self._is_failure:
            if self._reader.found is not None:
                self._take(self._reader.found)
            else:
                self._read()

    def on_resize(self) -> None:
        """Draw the layers again for their new size, once they are laid out."""
        self._lay_out()

    @override
    def come_back(self) -> None:
        """Show what was read meanwhile, with the same opened and selected."""
        newest = self._reader.found
        if self._found is not None and newest is not None:
            self._take(newest)

    # --- Reading ------------------------------------------------------------

    def _read(self) -> None:
        self._is_reading, self._problem = True, ""
        known = self._found

        def work() -> None:
            found = outcome(lambda: self._reader.newer_than(known))
            self.post_message(self.Answered(found))

        self.run_worker(work, thread=True, exit_on_error=False)
        self._say()

    def on_import_map_view_answered(self, message: Answered) -> None:
        """Show what was read, or say why it was not."""
        message.stop()
        self._is_reading = False
        if not self.children:
            return
        if isinstance(message.found, ImportMap):
            self._take(message.found)
            return
        said = f"could not read the imports: {why(message.found)}"
        if self._found is None:
            said += f"; {self._key('map.go-in')} tries again"
            self._problem = said
        self.say(said, is_failure=True)

    def _take(self, found: ImportMap) -> None:
        is_first, self._found = self._found is None, found
        if is_first:
            self._tests = not found.shown(tests=False)
            self._opened = first_opened(self._files)
            if self._start not in (None, Path()):
                self._go_to(found, self._start)
            self._arrived = self._opened
        elif self._selected is not None and not self._is_known(found, self._selected):
            self._remark = f"{self._selected.as_posix()} is no longer there"
        self._show()

    @staticmethod
    def _is_known(found: ImportMap, path: Path) -> bool:
        files = found.imports.files
        return path in files or any(path in one.parents for one in files)

    def _go_to(self, found: ImportMap, path: Path) -> None:
        """Select a file, opening what holds it, or a directory as one box."""
        if not self._is_known(found, path):
            self._remark = (
                f"{path.as_posix()} is not on this map: Git ignores it, or it holds "
                "nothing the Code Map reads"
            )
            return
        without = found.shown(tests=False)
        if not any(path == one or path in one.parents for one in without):
            self._tests = True
        is_file = path in found.imports.files
        opening = opened_to if is_file else closed_to
        self._opened = opening(path, self._opened)
        self._selected = path

    # --- Showing ------------------------------------------------------------

    @property
    def _files(self) -> Files:
        return self._ways[0]

    @property
    def _ways(self) -> tuple[Files, Files]:
        """What each file shown imports, and what imports it."""
        found = self._found
        if found is None:
            nothing: Files = dict[Path, frozenset[Path]]()
            return nothing, nothing
        # Each key asks for it several times.
        if self._kept is None or self._kept[:2] != (id(found), self._tests):
            files = found.shown(tests=self._tests)
            self._kept = id(found), self._tests, (files, reversed_imports(files))
        return self._kept[2]

    def _lay_out(self) -> None:
        """Give the panel its place, and draw the layers once they have theirs."""
        is_beside = self.size.width >= _BESIDE
        self.set_class(is_beside, "-beside")
        self.set_class(not is_beside and self.size.height < _ROWS_TO_SHARE, "-short")
        self.set_class(self._lists, "-listed")
        self.call_after_refresh(self._show)

    def _drawn(self, found: ImportMap) -> ImportPicture:
        room = self._view.room
        return draw_imports(
            found,
            self._opened,
            self._selected,
            width=room.width,
            height=room.height,
            tests=self._tests,
            deep=self._deep,
            only=self._only,
        )

    def _show(self) -> None:
        found = self._found
        if not self.children or found is None:
            # A drawing that waited for the layout can come after the removal.
            self._say()
            return
        boxes = {box_of(one, self._opened) for one in self._files}
        if self._selected not in boxes:
            self._selected, was, self._only = None, self._selected, False
            self._selected = _nearest(self._drawn(found).boxes, was, self._opened)
        picture = self._drawn(found)
        self._view.show(picture, self._selected)
        self._show_list(found, picture)
        self._say()
        # What is in view is known once it is laid out.
        self.call_after_refresh(self._say)

    def _show_list(self, found: ImportMap, picture: ImportPicture) -> None:
        if not self.has_class("-listed"):
            return
        lines = (
            details(
                found,
                self._opened,
                self._selected,
                order=[one.path for one in picture.boxes],
                tests=self._tests,
            )
            if self._selected is not None
            else []
        )
        self._list.update(_written(lines))
        self._panel.scroll_home(animate=False)

    @on(LayersView.Scrolled)
    def _look_again(self, message: LayersView.Scrolled) -> None:
        """Say what has gone out of view, and no longer what has come into it."""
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
        if problem and not (self.awaited or self._is_reading):
            self._status.tell_failure(problem)
        else:
            self._status.tell(self._said(), self._lacking())

    def _said(self) -> Iterator[str]:
        if self.awaited:
            yield self.awaited
        if self._is_reading:
            yield "reading every import of the checkout…"
        elif self._remark:
            yield self._remark
        selected, (files, importers) = self._selected, self._ways
        if selected is None:
            if self._found is not None:
                yield "there is nothing to draw"
            return
        own = files_in(files, self._opened, selected)
        is_file = selected in files
        held = "" if is_file else f"/ ({counted(len(own), 'file')})"
        yield f"{selected.as_posix()}{held}"
        after = reached(files, own, deep=self._deep).difference(own)
        before = reached(importers, own, deep=self._deep).difference(own)
        if self._deep:
            yield f"leads to {counted(len(after), 'file')}, and {len(before)} to it"
        else:
            yield f"imports {counted(len(after), 'file')}, imported by {len(before)}"

    def _lacking(self) -> Iterator[str]:
        """What a person must know of the map that may not be in view."""
        found, selected = self._found, self._selected
        if found is None:
            return
        if self._only:
            yield f"only marked: {self._key('map.only-marked')} shows all"
        # What tells where to read more comes first, as a narrow pane cuts the rest.
        doubts: list[str] = []
        if selected is not None:
            doubts = doubts_of(found, self._opened, selected, tests=self._tests)
        if doubts and self._lists:
            yield f"{len(doubts)} in doubt: PageDown reads on in the list"
        elif doubts:
            yield f"{len(doubts)} in doubt: {self._key('map.list-imports')} says which"
        if not self._view.is_in_view(self._view.picture.notes):
            yield from self._said_under(found)
        if not self._lists:
            yield from doubts[:1]

    def _said_under(self, found: ImportMap) -> Iterator[str]:
        """That there is more under the layers, and the gist of it."""
        imports, more = found.imports, []
        if imports.unread:
            more.append(f"{counted(len(imports.unread), 'file')} not read in full")
        if imports.unlisted:
            more.append(f"{counted(len(imports.unlisted), 'imported file')} not drawn")
        if found.tests and not self._tests:
            more.append(f"{counted(len(found.tests), 'test file')} left out")
        if more or imports.notes:
            named = ", ".join(more)
            yield "more under the map" + (f": {named}" if named else "")

    def _key(self, action_id: str) -> str:
        return effective_keys_of(self.app).fill(f"{{{action_id}}}")

    # --- Keys ---------------------------------------------------------------

    def _select(self, path: Path | None) -> None:
        self._selected = path
        self._show()

    def action_along(self, by: int) -> None:
        """Select the box before or after this one."""
        self.say("")
        boxes = self._view.picture.boxes
        if (box := self._view.picture.box(self._selected)) is not None:
            at = boxes.index(box) + by
            if 0 <= at < len(boxes):
                self._select(boxes[at].path)

    def action_step(self, by: int) -> None:
        """Select the nearest box of the next row that has any, or read on."""
        self.say("")
        if by < 0 and self._view.return_to_selection():
            return
        if (box := self._view.picture.box(self._selected)) is None:
            return
        rows: dict[int, list[Box]] = defaultdict(list)
        for one in self._view.picture.boxes:
            if (one.row - box.row) * by > 0:
                rows[abs(one.row - box.row)].append(one)
        if rows:
            middle = box.column + box.width / 2
            nearest = min(
                rows[min(rows)],
                key=lambda one: abs(one.column + one.width / 2 - middle),
            )
            self._select(nearest.path)
        else:
            # What is said under the layers may be out of view.
            self._view.read_on(by)

    def action_scroll_page(self, pages: int) -> None:
        """Read on in the panel, or without it in the layers, or back."""
        pane = self._panel if self.has_class("-listed") else self._view
        rows = pages * max(pane.size.height - 2, 1)
        pane.scroll_relative(y=rows, animate=False, force=True)

    def action_go_in(self) -> None:
        """Open a directory where it is, or go into a file."""
        found, selected = self._found, self._selected
        if found is None:
            # The first read failed, or is still going on.
            if not self._is_reading:
                self.say("")
                self._read()
            return
        self.say("")
        if selected is None:
            return
        if selected in self._files:
            self.post_message(self.WentInto(self, selected))
        else:
            self._open(selected)

    def _open(self, directory: Path) -> None:
        self._opened = opened_with(self._files, self._opened, directory)
        # What is left would be what the directory imports, and it is no box now.
        self._only = False
        self._show()

    def _close(self, directory: Path) -> None:
        self._opened = closed_to(directory, self._opened)
        self._only = False
        self._select(directory)

    def action_open_group(self) -> None:
        """Open the selected directory, or close the one that holds the file."""
        self.say("")
        selected = self._selected
        if selected is None:
            return
        if selected not in self._files:
            self._open(selected)
        elif selected.parent in self._opened:
            self._close(selected.parent)
        else:
            self.say("no directory holds this file, so there is none to close")

    @override
    def go_out(self) -> None:
        """Close the directory around the selection, or else leave this map."""
        self.say("")
        if self._selected is not None:
            around = self._selected.parent
            is_own = self._is_first or around not in self._arrived
            if around in self._opened and is_own:
                self._close(around)
                return
        self.post_message(self.Left(self))

    def action_mark_all_levels(self) -> None:
        """Mark all that the selection leads to and from, or only what it touches."""
        self._deep = not self._deep
        self.say(
            "all levels are marked" if self._deep else "only direct imports are marked"
        )
        self._show()

    def action_only_marked(self) -> None:
        """Show only the selection and what is marked, or everything again."""
        self.say("")
        self._only = not self._only
        self._show()

    def action_show_tests(self) -> None:
        """Show the tests, or leave them out."""
        found = self._found
        if found is None:
            return
        if not found.tests:
            self.say("no file here is known as a test")
        elif self._tests and not found.shown(tests=False):
            self.say("there are only tests here")
        else:
            self._tests = not self._tests
            self.say("tests are shown" if self._tests else "tests are left out")
            self._show()

    def action_list_imports(self) -> None:
        """List what the selection imports and what imports it, or hide that."""
        self._lists = not self._lists
        self.say("")
        self._lay_out()

    def action_read_again(self) -> None:
        """Read every import again, keeping what is opened and selected."""
        self.say("")
        if not self._is_reading:
            self._read()

    def action_open_in_editor(self) -> None:
        """Ask for the selected file to be opened."""
        self.say("")
        selected = self._selected
        if selected is None:
            return
        if selected not in self._files:
            self.say("a directory is in no one place: open it and choose a file")
            return
        # It is for the app to say whether it did open.
        self.say(f"asked for {selected.as_posix()} in an editor")
        self.post_message(self.OpenPlace(self._root, selected, 1))


def _nearest(
    boxes: Collection[Box], path: Path | None, opened: Collection[Path]
) -> Path | None:
    """What to select for a path that is no box: what holds it, or is near it."""
    paths = [one.path for one in boxes]
    if path is not None:
        if (held := box_of(path, opened)) in paths:
            return held
        for near in (path, *path.parents):
            for one in paths:
                if near in one.parents:
                    return one
    return next(iter(paths), None)


def _written(lines: list[Line]) -> Text:
    """Lines of the panel, wrapped where they are long."""
    text = Text()
    for number, line in enumerate(lines):
        if number:
            text.append("\n")
        for words, role in line:
            text.append(words, STYLES[role])
    return text

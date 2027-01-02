"""The Import Map to move over: every import of a checkout, in layers.

It is one step of the way to a function. Going into a file is for whatever holds
it, and so is going back to what was shown before.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, override

from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Container
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Input

from ..codeflow.canvas import shown
from ..codeflow.import_details import ImportLines, Row, details
from ..codeflow.import_map import FileImport, Files, ImportMap
from ..codeflow.import_picture import Box, ImportPicture, draw_imports
from ..codeflow.import_reader import ImportReader
from ..codeflow.import_search import ImportSearch, Matches
from ..codeflow.imports import read_import_lines
from ..codeflow.layers import (
    Boxed,
    box_of,
    closed_to,
    first_opened,
    opened_to,
    opened_with,
    reached,
)
from ..codeflow.map_notes import (
    MapNotes,
    doubted,
    left_out_importers,
    notes_of_imports,
)
from ..core.text import counted
from .import_list import ImportList
from .key_actions import action_binding, effective_keys_of
from .layers_view import LayersView
from .map_marks import IMPORT_MARKS
from .map_step import MapStep, outcome, why
from .map_strip import (
    NOT_KNOWN,
    NOT_SOUGHT,
    READING,
    Doubts,
    Fact,
    Pair,
    Whole,
    count_or,
    place,
    told,
)

# From this many columns the panel is beside the map, and has this many.
_BESIDE = 120
_PANEL_COLUMNS = 40
# With fewer rows the panel under the map has all but two: the directories' names and
# the selected box.
_ROWS_TO_SHARE = 14


@dataclass(frozen=True, slots=True)
class _Before:
    """What a search is begun from, and goes back to unless it is kept."""

    opened: frozenset[Path]
    selected: Path | None
    only: bool
    # The row of the picture that is at the top.
    top: int


@dataclass(frozen=True, slots=True)
class _Search:
    """A search while something is typed in it."""

    before: _Before
    finder: ImportSearch
    # Whether Git warned of something, so that there can be files the map does not name.
    is_partial: bool = False
    text: str = ""
    matches: Matches = field(default_factory=Matches)
    # Which of the matches is selected.
    at: int = 0


class _SearchField(Input):
    """Where part of a path is typed."""

    async def on_key(self, event: events.Key) -> None:
        """Keep what is typed by then as Enter comes, whichever key is right after it.

        Textual handles the next key first, which would change what is looked for.
        """
        if event.key == "enter":
            event.stop()
            event.prevent_default()
            await self.action_submit()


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

    marks = IMPORT_MARKS

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("up", "step(-1)", "Move", show=False, tooltip="select another box"),
        Binding("down", "step(1)", "Move", show=False, tooltip="select another box"),
        Binding("left", "along(-1)", "Move", show=False, tooltip="select another box"),
        Binding("right", "along(1)", "Move", show=False, tooltip="select another box"),
        # The most used first, as a narrow terminal cuts off the last.
        action_binding(
            "map.go-in",
            "go_in",
            "In",
            explained="open the directory, or go into the file",
        ),
        action_binding(
            "map.go-back", "go_back", "Out", explained="close the directory, or go back"
        ),
        action_binding(
            "map.search",
            "search",
            "Search",
            explained="find a file or directory by a part of its path",
        ),
        action_binding(
            "map.list-imports",
            "list_imports",
            "List",
            explained="list each import of the selection, or no more; Tab goes there",
        ),
        action_binding(
            "map.open-in-editor",
            "open_in_editor",
            "Edit",
            explained="open the selection in your editor",
        ),
        action_binding(
            "map.open-group",
            "open_group",
            "Open",
            explained="open the directory, or close the one that holds the file",
        ),
        action_binding(
            "map.only-marked",
            "only_marked",
            "Only",
            explained="only what imports the selection or is imported by it, or all again",
        ),
        action_binding(
            "map.mark-all-levels",
            "mark_all_levels",
            "Deep",
            explained="mark what is linked through other files too, or no more",
        ),
        action_binding(
            "map.show-tests",
            "show_tests",
            "Tests",
            explained="put the tests on the map, or leave them out",
        ),
        action_binding(
            "map.read-again", "read_again", "Read", explained="read every import again"
        ),
        Binding(
            "escape",
            "drop_search",
            "Cancel",
            tooltip="drop the search, and go back to where it began",
        ),
        Binding("pagedown", "scroll_page(1)", "Scroll", show=False, tooltip="scroll"),
        Binding("pageup", "scroll_page(-1)", "Scroll", show=False, tooltip="scroll"),
    ]

    @dataclass
    class Answered(Message):
        """The imports, read on a thread, or why they could not be."""

        found: ImportMap | Exception

    @dataclass
    class LinesRead(Message):
        """The lines of some imports, read on a thread, or why they could not be."""

        number: int
        file_imports: frozenset[FileImport]
        lines: Mapping[FileImport, tuple[int, ...]] | Exception

    def __init__(
        self,
        reader: ImportReader,
        root: Path,
        start: Path | None = None,
        *,
        is_first: bool = True,
    ) -> None:
        self._field = _SearchField(
            id="import-search",
            placeholder="part of a file's path",
            compact=True,
            # What was typed before the focus came is not to be replaced.
            select_on_focus=False,
        )
        super().__init__(root, self._field)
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
        # What is drawn, in its boxes, and the map that it is of.
        self._kept: tuple[ImportMap, Boxed] | None = None
        self._search: _Search | None = None
        # The lines of the imports that were listed, as they were last read. An answer
        # to anything but the last that was asked is late.
        self._lines = ImportLines({})
        self._lines_asked = 0
        self._listed_box: Path | None = None
        # Whether the keys were the list's as this was last left.
        self._was_in_list = False
        # Held, and not looked up, as an answer can come while this is removed.
        self._view = LayersView()
        self._list = ImportList()

    @override
    def compose(self) -> ComposeResult:
        """The layers, the list of what the selected box imports, and the strip."""
        yield self.title
        yield self._no_map
        with Container(id="import-panes"):
            yield self._view
            yield self._list
        yield self._strip

    @property
    @override
    def keys(self) -> Widget:
        """The layers, or the list where that had the keys as this was left."""
        return self._list if self._was_in_list and self._lists else self._view

    @property
    @override
    def selected_path(self) -> Path | None:
        """The selected file or directory."""
        return self._selected

    def on_show(self) -> None:
        """Read the imports as this first comes into view."""
        if self._found is None and not self._is_reading and not self._problem:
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
            self._problem = f"{said}; {self._key('map.go-in')} tries again"
            said = ""
        self.say(said, is_failure=bool(said))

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
        self._lines = ImportLines({})
        if self._search is not None:
            self._look_for(self._search.text, self._search.at)
            return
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
        nothing: Files = dict[Path, frozenset[Path]]()
        return nothing if self._found is None else self._boxed(self._found).files

    def _boxed(self, found: ImportMap) -> Boxed:
        """The files that are shown, in their boxes, which most keys change nothing of."""
        of, boxed = self._kept or (None, None)
        if boxed is None or of is not found or boxed.tests != self._tests:
            boxed = Boxed.put(found, self._opened, tests=self._tests)
        elif boxed.opened != self._opened:
            boxed = boxed.with_opened(self._opened)
        self._kept = found, boxed
        return boxed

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
            self._boxed(found),
            self._selected,
            width=room.width,
            height=room.height,
            deep=self._deep,
            only=self._only,
            is_explained=False,
        )

    def _show(self) -> None:
        found = self._found
        if not self.children or found is None:
            # A drawing that waited for the layout can come after the removal.
            self._say()
            return
        if self._selected not in self._boxed(found).held:
            self._selected, was, self._only = None, self._selected, False
            self._selected = _nearest(self._drawn(found).boxes, was, self._opened)
        picture = self._drawn(found)
        self._view.show(picture, self._selected)
        self._show_list(found, picture)
        self._read_lines(found)
        self._say()

    def _show_list(self, found: ImportMap, picture: ImportPicture) -> None:
        if not self.has_class("-listed"):
            return
        rows: list[Row] = []
        if self._selected is not None:
            order = [one.path for one in picture.boxes]
            boxed = self._boxed(found)
            rows = details(found, boxed, self._selected, self._lines, order=order)
        is_same, self._listed_box = (
            self._listed_box == self._selected,
            self._selected,
        )
        self._list.show(rows, is_same=is_same)

    def _read_lines(self, found: ImportMap) -> None:
        """Read the lines of the imports that are listed, as their files now are."""
        self._lines_asked += 1
        number = self._lines_asked
        file_imports = frozenset(
            one.file_import for one in self._list.rows if one.file_import is not None
        )
        if not self.has_class("-listed") or not file_imports:
            return

        def is_wanted() -> bool:
            return number == self._lines_asked

        def work() -> None:
            # Another key may have come before this thread did.
            if is_wanted():
                lines = outcome(
                    lambda: read_import_lines(
                        self._root, found, file_imports, is_wanted
                    )
                )
                self.post_message(self.LinesRead(number, file_imports, lines))

        self.run_worker(work, thread=True, exit_on_error=False)

    def on_import_map_view_lines_read(self, message: LinesRead) -> None:
        """Name the lines in the list, unless another is there by now."""
        message.stop()
        found = self._found
        if message.number != self._lines_asked or found is None or not self.children:
            return
        lines: Mapping[FileImport, tuple[int, ...]] = dict[
            FileImport, tuple[int, ...]
        ]()
        if isinstance(message.lines, Exception):
            self.say(f"could not read the lines: {why(message.lines)}")
        else:
            lines = message.lines
        self._lines = ImportLines(lines, message.file_imports)
        self._show_list(found, self._view.picture)
        self._say()

    @property
    @override
    def notes(self) -> MapNotes | None:
        """What the map leaves out or is in doubt of, the selection first."""
        found = self._found
        if found is None:
            return None
        unmarked = self._view.picture.unmarked
        boxed = self._boxed(found)
        return notes_of_imports(found, boxed, self._selected, unmarked=unmarked)

    @override
    def _under_way(self) -> Iterator[str]:
        if self._is_reading:
            yield "reading every import of the checkout…"

    @override
    def _say(self) -> None:
        if self._search is not None and self.children:
            self.title.show_field(" · ".join(self._count_of(self._search)))
        super()._say()

    @override
    def _pairs(self) -> tuple[Pair, Pair, Pair]:
        found, selected = self._found, self._selected
        if found is None or selected is None:
            path = "" if self._start in (None, Path()) else self._start.as_posix()
            unknown = NOT_KNOWN if self._problem else READING
            if found is not None:
                path, unknown = "nothing to draw", NOT_SOUGHT
            return (
                place("Path", path),
                told("Imported by", unknown),
                told("Imports", unknown),
            )
        if (file_import := self._list.selected) is not None:
            lines = self._lines.of.get(file_import)
            at = f":{lines[0]}" if lines else ""
            return (
                place("Path", f"{file_import.importer.as_posix()}{at}"),
                told("Imported by", NOT_SOUGHT),
                place("Imports", file_import.imported.as_posix()),
            )
        boxed = self._boxed(found)
        own, deep = boxed.held[selected], self._deep
        after = len(reached(boxed.files, own, deep=deep).difference(own))
        before = len(reached(boxed.importers, own, deep=deep).difference(own))
        tests = 0
        if not before and found.tests and not self._tests:
            tests = left_out_importers(found, own, deep=deep)
        levels = "all levels" if deep else ""
        # Of a file that was not read in full, finding none does not mean none.
        is_read = found.imports.unread.isdisjoint(own)
        return (
            place(
                "Path", selected.as_posix() + ("" if selected in boxed.files else "/")
            ),
            told(
                "Imported by",
                count_or(before, "file"),
                f"{counted(tests, 'test')} left out" if tests else "",
                levels,
            ),
            told(
                "Imports",
                count_or(after, "file", none="none" if is_read else NOT_KNOWN),
                levels,
            ),
        )

    @override
    def _whole(self) -> Whole | None:
        found = self._found
        if found is None:
            return None
        boxed, notes = self._boxed(found), self.notes
        left_out = list[Fact]()
        if hidden := self._view.picture.hidden:
            key = self._key("map.only-marked")
            left_out.append(Fact(counted(hidden, "file"), key))
        if found.tests and not self._tests:
            key = self._key("map.show-tests")
            left_out.append(Fact(counted(len(found.tests), "test file"), key))
        if unlisted := len(found.imports.unlisted):
            left_out.append(Fact(f"{unlisted} not drawn"))
        # Also those of files that are not drawn, which a person is to know of too.
        number = doubted(found, {*found.imports.unread, *found.imports.doubts})
        is_drawn = not hidden and number == doubted(found, boxed.files)
        file_import = self._list.selected
        is_supposed = file_import in found.imports.supposed
        if file_import is not None:
            here = "supposed" if is_supposed else "none here"
        else:
            box = self._selected
            own = 0 if box is None else doubted(found, boxed.held.get(box, ()))
            here = f"{own or 'none'} here"
        facts = (
            (Fact(here), Fact(f"{number} {'on the map' if is_drawn else 'in all'}"))
            if number
            else ()
        )
        if is_supposed and not number:
            number, facts = 1, (Fact(here),)
        return Whole(
            tuple(left_out),
            Doubts(number, facts),
            len(notes.notes) if notes is not None else 0,
        )

    @property
    @override
    def about_selection(self) -> tuple[str, ...]:
        """Of an import that is selected in the list, all its lines and any doubt."""
        found, file_import = self._found, self._list.selected
        if found is None or file_import is None:
            return ()
        one, to = file_import.importer, file_import.imported
        said = [f"{one.as_posix()} imports {to.as_posix()}"]
        if lines := self._lines.of.get(file_import):
            named = ", ".join(map(str, lines))
            said.append(f"on line{'' if len(lines) == 1 else 's'} {named}")
        if (supposed := found.imports.supposed.get(file_import)) is not None:
            said.append(f"only supposed: {supposed}")
        return tuple(map(shown, said))

    @staticmethod
    def _count_of(search: _Search) -> Iterator[str]:
        """Which of how many is selected, and what matches that has no box."""
        found = search.matches
        if not search.text:
            return
        if found.paths:
            yield f"{search.at + 1} of {len(found.paths)}"
        else:
            yield "none on the map" if found.tests or found.undrawn else "none"
            if search.is_partial:
                # Some directory may not have been looked in.
                yield "Git gave a warning"
        # These have the text and no box, so that the map alone would hide them.
        for count, what in ((found.tests, "test"), (found.undrawn, "undrawn file")):
            if count:
                yield f"{counted(count, what)} match{'es' if count == 1 else ''}"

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
        """Select the nearest box of the next row that has any, or read on.

        In a search it is the match before or after.
        """
        if self._search is not None:
            self._look_for(self._search.text, self._search.at + by)
            return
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
            # What is said of the boxes under them may be out of view.
            self._view.read_on(by)

    def action_scroll_page(self, pages: int) -> None:
        """Read on in the panel, or without it in the layers, or back."""
        if self._search is None:
            self.say("")
        pane = self._list if self.has_class("-listed") else self._view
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
        file_import = self._list.selected
        if file_import is not None and selected is not None:
            # The file at the other end, as the one at this end is selected.
            one, to = file_import.importer, file_import.imported
            own = self._boxed(found).held[selected]
            selected = to if one in own else one
        self._was_in_list = file_import is not None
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
        """Close the directory around the selection, or else leave this map.

        From the list it is only back to the map.
        """
        self.say("")
        if self._list.has_focus:
            self.give_keys_to(self._view)
            return
        self._was_in_list = False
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
        self.say("")
        found = self._found
        if found is None:
            return
        if not found.tests:
            self.say("no file here is known as a test")
        elif self._tests and not found.shown(tests=False):
            self.say("there are only tests here")
        else:
            self._tests = not self._tests
            self._remark = "tests are shown" if self._tests else "tests are left out"
            self._show()

    def action_list_imports(self) -> None:
        """List what the selection imports and what imports it, or hide that."""
        self._lists = not self._lists
        if self._list.has_focus:
            self.give_keys_to(self._view)
        self.say("")
        self._lay_out()

    def action_read_again(self) -> None:
        """Read every import again, keeping what is opened and selected."""
        self.post_message(self.ReadAgain())
        self.say("")
        if not self._is_reading:
            self._read()

    def action_open_in_editor(self) -> None:
        """Ask for the selected file to be opened, or the line of a listed import."""
        self.say("")
        selected, line = self._selected, 1
        if selected is None:
            return
        if (file_import := self._list.selected) is not None:
            selected = file_import.importer
            lines = self._lines.of.get(file_import)
            if not lines:
                self.say("no line is known for this import")
                return
            line = lines[0]
        if selected not in self._files:
            self.say("a directory is in no one place: open it and choose a file")
            return
        # It is for the app to say whether it did open.
        place = selected.as_posix() + (f":{line}" if file_import is not None else "")
        self.say(f"asked for {place} in an editor")
        self.post_message(self.OpenPlace(self._root, selected, line))

    @on(ImportList.Moved)
    def _say_import(self, message: ImportList.Moved) -> None:
        """Say which import is selected in the list."""
        message.stop()
        self.say("")

    def on_descendant_blur(self) -> None:
        """Say no more of an import once the list does not have the keys."""
        self._say()

    @on(ImportList.Left)
    def _leave_list(self, message: ImportList.Left) -> None:
        message.stop()
        self.give_keys_to(self._view)

    # --- Searching ----------------------------------------------------------

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Leave a search the keys that are typed in it, and Escape to what is around."""
        if action == "drop_search":
            return self._search is not None
        if self._search is not None and action not in ("step", "scroll_page"):
            return False
        return super().check_action(action, parameters)

    async def on_key(self, event: events.Key) -> None:
        """Have what is typed right after the key of the search be typed in it.

        The app looks up a key's action only once the key has come up to it, and the
        keys after it are on their way to the map by then. They would act on it.
        """
        if self._search is None:
            keys = effective_keys_of(self.app)
            if self._found is not None and event.key == keys.key("map.search"):
                event.stop()
                self.action_search()
            return
        if event.is_printable and event.character is not None:
            event.stop()
            self._field.insert_text_at_cursor(event.character)
        elif event.key == "enter":
            event.stop()
            await self._field.action_submit()
        elif event.key == "backspace":
            event.stop()
            self._field.action_delete_left()

    def action_search(self) -> None:
        """Ask for part of a path, to select what has it."""
        if not self.display:
            # The key was on its way here as another step took the place of this one.
            return
        self.say("")
        found = self._found
        if found is None:
            self.say("there is nothing to search before the imports are read")
            return
        before = _Before(
            self._opened, self._selected, self._only, self._view.scroll_offset.y
        )
        finder = ImportSearch(found, tests=self._tests)
        self._search = _Search(before, finder, found.imports.is_partial)
        self._field.value = ""
        self.title.show_field()
        self.give_keys_to(self._field)
        self.refresh_bindings()
        self._say()

    @on(Input.Changed, "#import-search")
    def _search_as_typed(self, message: Input.Changed) -> None:
        message.stop()
        text = message.value.strip()
        if self._search is not None and text != self._search.text:
            self._look_for(text, 0)

    def _look_for(self, text: str, at: int) -> None:
        """Select one of what has a text in its path, or what was selected before."""
        search, found = self._search, self._found
        if search is None or found is None:
            return
        # Why the last read failed is said until the next key.
        self._remark, self._is_failure = "", False
        finder = search.finder
        if self._kept is not None and self._kept[0] is not found:
            finder = ImportSearch(found, tests=self._tests)
        matches = finder.matches(text)
        at = min(max(at, 0), max(len(matches.paths) - 1, 0))
        is_partial = found.imports.is_partial
        self._search = _Search(search.before, finder, is_partial, text, matches, at)
        # Each opens what holds it and no more, whichever was looked at before.
        self._opened = search.before.opened
        self._selected, self._only = search.before.selected, search.before.only
        if matches.paths:
            chosen = matches.paths[at]
            opening = opened_to if chosen in found.imports.files else closed_to
            self._opened = opening(chosen, self._opened)
            self._selected = chosen
        self._show()

    @on(Input.Submitted, "#import-search")
    def _keep_found(self, message: Input.Submitted) -> None:
        """Stay at what was found, and give the keys back to the map."""
        message.stop()
        self.give_keys_to(self._view)
        self._end_search()

    @on(Input.Blurred, "#import-search")
    def _search_was_left(self, message: Input.Blurred) -> None:
        """Keep what was found as another widget takes the keys, but not the app."""
        message.stop()
        if self.app.app_focus and not self._field.has_focus:
            self._end_search()

    def action_drop_search(self) -> None:
        """Go back to what was opened and selected before the search."""
        if (search := self._search) is None:
            return
        before = search.before
        self._opened, self._selected = before.opened, before.selected
        self._only = before.only
        self.give_keys_to(self._view)
        self._end_search()
        self._show()
        self._view.return_to(before.top)

    def _end_search(self) -> None:
        if self._search is not None:
            self._search = None
            self.title.hide_field()
            self.refresh_bindings()
            self._say()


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

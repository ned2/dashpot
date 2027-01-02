"""The list beside an Import Map, in which each import can be selected."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import ClassVar, override

from rich.segment import Segment
from rich.style import Style
from textual import events
from textual.binding import Binding, BindingType
from textual.geometry import Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip

from ..codeflow.canvas import wrapped
from ..codeflow.import_details import Row
from ..codeflow.import_map import FileImport
from ..codeflow.import_picture import BoxRole
from .map_colors import MapColors, colors_of

# What is before the selected import, so that no colour has to say it.
MARK = "▸"
_BOLD = Style(bold=True)
_SELECTED = Style(reverse=True, bold=True)


@dataclass(frozen=True, slots=True)
class _Line:
    """One line of the screen: some of a row, each character with its look."""

    row: int
    text: str
    roles: tuple[BoxRole, ...]


class ImportList(ScrollView, can_focus=True, inherit_bindings=False):
    """Rows of text over as many lines as they need, moved over from import to import.

    An import is selected only while this has the keyboard focus. Otherwise the keys
    are the map's.
    """

    DEFAULT_CSS = """
    ImportList { overflow-x: hidden; scrollbar-size-vertical: 1; }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("up", "move(-1)", "Move", show=False, tooltip="select another import"),
        Binding("down", "move(1)", "Move", show=False, tooltip="select another import"),
        Binding("escape", "leave", "To the map", show=False, tooltip="back to the map"),
    ]

    @dataclass
    class Moved(Message):
        """Another import is selected, or none."""

    @dataclass
    class Left(Message):
        """The keys are to be the map's again."""

    def __init__(self) -> None:
        super().__init__(id="import-list")
        self.rows: Sequence[Row] = ()
        self._selected: FileImport | None = None
        self._lines: list[_Line] = []

    @property
    def selected(self) -> FileImport | None:
        """The selected import, while this has the keys."""
        return self._selected if self.has_focus else None

    def show(self, rows: Sequence[Row], *, is_same: bool) -> None:
        """Show other rows, from the top unless they are of the same box as before."""
        self.rows = rows
        file_imports = self._file_imports
        if self._selected not in file_imports:
            self._selected = None
        if self.has_focus and self._selected is None:
            self._selected = next(iter(file_imports), None)
        self._lay_out()
        if not is_same:
            self.scroll_home(animate=False, force=True)

    @property
    def _file_imports(self) -> list[FileImport]:
        return [one.file_import for one in self.rows if one.file_import is not None]

    def on_resize(self) -> None:
        """Wrap the rows to a new width."""
        self._lay_out()

    def _lay_out(self) -> None:
        width = self.scrollable_content_region.width
        self._lines = [
            line
            for number, row in enumerate(self.rows)
            for line in _laid_out(number, row, max(width, 10))
        ]
        self.virtual_size = Size(width, len(self._lines))
        self.refresh()

    def on_focus(self) -> None:
        """Select an import as the keys come here."""
        if self._selected is None:
            self._selected = next(iter(self._file_imports), None)
        self._follow()

    def on_blur(self) -> None:
        """Mark no import once the keys are the map's."""
        self.refresh()

    def _follow(self) -> None:
        """Scroll to the selected import, and tell who says more of it."""
        rows = [
            number
            for number, one in enumerate(self._lines)
            if self._selected is not None
            and self.rows[one.row].file_import == self._selected
        ]
        if rows:
            top, height = self.scroll_offset.y, self.scrollable_content_region.height
            top = max(min(top, rows[0]), rows[-1] + 1 - height)
            self.scroll_to(y=top, animate=False, force=True)
        self.refresh()
        self.post_message(self.Moved())

    def action_move(self, by: int) -> None:
        """Select the import after or before, or read on where there is none."""
        file_imports, selected = self._file_imports, self._selected
        at = 0 if selected is None else file_imports.index(selected) + by
        if 0 <= at < len(file_imports):
            self._selected = file_imports[at]
            self._follow()
        else:
            self.scroll_relative(y=by, animate=False, force=True)

    def on_click(self, event: events.Click) -> None:
        """Select the import that is clicked on, as the keys come here."""
        inside = event.get_content_offset(self)
        at = len(self._lines) if inside is None else self.scroll_offset.y + inside.y
        file_import = (
            self.rows[self._lines[at].row].file_import
            if at < len(self._lines)
            else None
        )
        if file_import is not None:
            self._selected = file_import
            self._follow()

    def action_leave(self) -> None:
        """Give the keys back to the map."""
        self.post_message(self.Left())

    @override
    def render_line(self, y: int) -> Strip:
        """One line, marked where it is of the selected import."""
        at = self.scroll_offset.y + y
        segments: list[Segment] = []
        if at < len(self._lines):
            line = self._lines[at]
            styles = _styles(colors_of(self))
            file_import = self.rows[line.row].file_import
            text = line.text
            if file_import is not None and file_import == self.selected:
                is_first = at == 0 or self._lines[at - 1].row != line.row
                segments = [
                    Segment(f"{MARK if is_first else ' '}{text[1:]}", _SELECTED)
                ]
            else:
                runs = groupby(zip(line.roles, text, strict=True), lambda one: one[0])
                segments = [
                    Segment("".join(letter for _, letter in run), styles[role])
                    for role, run in runs
                ]
        strip = Strip(segments).crop_extend(0, self.size.width, self.rich_style)
        return strip.apply_style(self.rich_style)


def _styles(colors: MapColors) -> Mapping[BoxRole, Style]:
    inks = colors.inks
    plain = ("box", "selected", "importer", "imported", "both", "aside")
    return {
        **dict.fromkeys(plain, inks.plain),
        "note": inks.muted,
        "loop": inks.muted,
        "heading": inks.plain + _BOLD,
        "importer line": inks.good,
        "imported line": inks.attention,
        "both lines": inks.both,
    }


def _laid_out(number: int, row: Row, width: int) -> Iterator[_Line]:
    """A row over as many lines as it needs, each as far in as its first."""
    roles = [role for text, role in row.words for _ in text]
    blank: BoxRole = "note"
    start = 0
    if not row.words:
        yield _Line(number, "", ())
    for whole in row.text.split("\n") if row.words else ():
        inner = whole.lstrip(" ")
        indent = len(whole) - len(inner)
        at = start + indent
        for part in wrapped(inner, width - indent):
            # Only a blank can be left out, where a line is broken.
            at += inner.index(part, at - start - indent) - (at - start - indent)
            look = roles[at : at + len(part)]
            yield _Line(number, " " * indent + part, (*[blank] * indent, *look))
            at += len(part)
        start += len(whole) + 1

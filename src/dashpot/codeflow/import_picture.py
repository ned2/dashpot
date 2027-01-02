"""Draws an Import Map: layers of directories and files, each above all it imports.

A pure function, from a map to a picture of it as data. Boxes that import each
other in a loop share a frame. Across, a box is in the column of the directory
that holds it, where there is room for a column for each. How to read it, and what
could not be read or was left out, is drawn with it unless whoever shows it says
that elsewhere.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from itertools import groupby
from pathlib import Path
from typing import Literal

from rich.cells import cell_len

from ..core.text import counted
from .canvas import shown, wrapped
from .import_map import ImportMap
from .layers import Boxed, layers, loops, reached

BoxRole = Literal[
    "note",
    "heading",
    "loop",
    "box",
    "selected",
    "importer",
    "imported",
    "both",
    "aside",
    "importer line",
    "imported line",
    "both lines",
]

_TOP = Path()
# Said of a box that nothing imports, as a place to start reading.
_START = "◆"
# Said of a box that may import more than is known.
_UNREAD = "!"
_LEGEND = (
    "imports point down, loops aside · side by side, neither imports the other · "
    f"{_START} nothing here imports it"
)
_LEGEND_UNREAD = (
    f"{_UNREAD} not all it imports could be read: it may belong higher, and import "
    f"what is marked {_START}"
)
_MARKS: Mapping[BoxRole, str] = {"importer": "←", "imported": "→", "both": "↔"}
# What is at either side of the selected name, so that no colour has to say it.
_BRACKETS = ("[", "]")


@dataclass(frozen=True, slots=True)
class Piece:
    """Some text of one look, and the terminal cell it starts at."""

    column: int
    text: str
    role: BoxRole

    @property
    def end(self) -> int:
        """The column after its last one."""
        return self.column + cell_len(self.text)


@dataclass(frozen=True, slots=True)
class Box:
    """Where a directory or file is drawn: the row of its name, and its cells."""

    path: Path
    row: int
    column: int
    width: int


@dataclass(frozen=True, slots=True)
class ImportPicture:
    """A drawn map: the text of each row, and where each box is."""

    rows: tuple[tuple[Piece, ...], ...]
    boxes: tuple[Box, ...]
    # The row that says which directory each column is of.
    heading: int | None = None
    # How many files are not drawn as only what is marked is wanted, and in words.
    hidden: int = 0
    unmarked: str = ""

    def box(self, path: Path | None) -> Box | None:
        """The box of a directory or file, if it is drawn."""
        return next((one for one in self.boxes if one.path == path), None)

    def lines(self) -> list[str]:
        """The rows as plain text."""
        found: list[str] = []
        for row in self.rows:
            line = ""
            for one in row:
                line += " " * (one.column - cell_len(line)) + one.text
            found.append(line.rstrip())
        return found


def draw_imports(
    found: ImportMap,
    boxed: Boxed,
    selected: Path | None = None,
    *,
    width: int,
    height: int,
    deep: bool = False,
    only: bool = False,
    is_explained: bool = True,
) -> ImportPicture:
    """Draw the layers, with lines from the selected box to all it imports and is imported by.

    ``boxed`` is the files of the same map in the boxes to draw.
    ``deep`` marks all that the selected box leads to and from in turn, by file,
    since a box between two others need not join them. ``only`` leaves out every
    box that is not marked, and the picture has how many files that is.
    Unless it ``is_explained`` there are only the boxes, and what is said of some of
    them: not how to read them, nor what they do not show.

    The boxes are as roomy as the height allows, whichever of them is selected.
    A picture can be taller than that, and never wider than ``width`` unless that
    is under 20 cells.
    """
    width = max(width, 20)
    plan = _Plan.of(found, boxed, selected, deep=deep, only=only)
    notes = list(_notes(found, tests=boxed.tests)) if is_explained else []
    unmarked = ""
    if plan.left_out and selected is not None:
        link = "way along imports" if deep else "import"
        others = counted(plan.left_out, "other file")
        named = shown(selected.as_posix())
        unmarked = f"{others}, with no {link} to or from {named}"
    drawn = _Canvas(plan, width, _SIZES[0])
    for size in _SIZES:
        drawn = _Canvas(plan, width, size)
        drawn.fill(notes, is_explained=is_explained)
        if len(drawn.rows) <= height:
            break
    if selected is not None and selected in plan.linked:
        drawn.join(selected)
    return replace(drawn.picture(), hidden=plan.left_out, unmarked=unmarked)


def _notes(found: ImportMap, *, tests: bool) -> Iterator[str]:
    """What the boxes do not show."""
    if found.tests and not tests:
        yield f"left out: {tests_left_out(found)}"
    for path in sorted(found.imports.unread):
        yield f"not all it imports could be read: {path.as_posix()}"
    if found.imports.unlisted:
        yield not_drawn(found)
    yield from found.imports.notes


def tests_left_out(found: ImportMap) -> str:
    """How many tests a map without them leaves out."""
    return f"{counted(len(found.tests), 'test file')}, and what they import"


def not_drawn(found: ImportMap) -> str:
    """Which files are imported and have no box, and why."""
    named = ", ".join(one.as_posix() for one in sorted(found.imports.unlisted))
    return (
        "imported and not drawn, since Git ignores them or the Code Map does not "
        f"read them: {named}"
    )


@dataclass(frozen=True, slots=True)
class _Plan:
    """What there is to draw, before any of it has a place."""

    # The boxes drawn together, from the top, and whether each such block is a loop.
    blocks: tuple[tuple[list[Path], bool], ...]
    # The boxes with no link to another: those read, and those not read in full.
    apart: list[Path]
    unknown: list[Path]
    labels: Mapping[Path, str]
    roles: Mapping[Path, BoxRole]
    # What each box that has a link imports.
    linked: Mapping[Path, Collection[Path]]
    # Whether a box of the lowest layer may import more.
    is_bottom_unsure: bool
    # How many files there are besides, in boxes with no link to the selected one.
    left_out: int = 0

    @classmethod
    def of(
        cls,
        found: ImportMap,
        boxed: Boxed,
        selected: Path | None,
        *,
        deep: bool,
        only: bool,
    ) -> _Plan:
        """Put the boxes in layers."""
        files, imports = boxed.files, boxed.imports
        unread = {boxed.of[one] for one in found.imports.unread if one in files}
        imported = {one for others in imports.values() for one in others}
        linked = {
            one: others for one, others in imports.items() if others or one in imported
        }
        roles = _roles(boxed, selected, deep=deep)
        aside = {one for one, role in roles.items() if only and role == "aside"}
        labels: dict[Path, str] = {}
        for one, others in imports.items():
            name = shown(one.name)
            label = name if one in files else f"{name}/ {len(boxed.held[one])}"
            label += f" {_UNREAD}" if one in unread else ""
            is_start = others and one not in imported
            labels[one] = label + (f" {_START}" if is_start else "")
        # Where a box stands for reading is said as it is among all of them.
        linked = {
            one: set(others) - aside
            for one, others in linked.items()
            if one not in aside
        }
        together = loops(linked)
        ordered = layers(linked)
        alone = _by_place(one for one in imports if one not in linked.keys() | aside)
        return cls(
            blocks=tuple(
                block for layer in ordered for block in _blocks(layer, together)
            ),
            apart=[one for one in alone if one not in unread],
            unknown=[one for one in alone if one in unread],
            labels=labels,
            roles=roles,
            linked=linked,
            is_bottom_unsure=bool(ordered) and not unread.isdisjoint(ordered[-1]),
            left_out=sum(len(boxed.held[one]) for one in aside),
        )


def _by_place(boxes: Iterable[Path]) -> list[Path]:
    return sorted(boxes, key=lambda one: (one.parent.as_posix(), one.name))


def _blocks(
    layer: Collection[Path], together: Mapping[Path, frozenset[Path]]
) -> list[tuple[list[Path], bool]]:
    """What is drawn together in a layer, and whether that is a loop."""
    single = [one for one in layer if len(together[one]) == 1]
    found = [(_by_place(single), False)] if single else []
    looped = dict.fromkeys(together[one] for one in _by_place(layer))
    return found + [(_by_place(one), True) for one in looped if len(one) > 1]


def _roles(boxed: Boxed, selected: Path | None, *, deep: bool) -> dict[Path, BoxRole]:
    own = boxed.held.get(selected) if selected is not None else None
    if own is None:
        return dict.fromkeys(boxed.held, "box")
    after = {boxed.of[one] for one in reached(boxed.files, own, deep=deep)}
    before = {boxed.of[one] for one in reached(boxed.importers, own, deep=deep)}
    found: dict[Path, BoxRole] = {}
    for box in boxed.held:
        if box == selected:
            found[box] = "selected"
        elif box in after:
            found[box] = "both" if box in before else "imported"
        else:
            found[box] = "importer" if box in before else "aside"
    return found


def _heading(directory: Path) -> str:
    return "./" if directory == _TOP else f"{shown(directory.as_posix())}/"


def _ending(text: str, width: int) -> str:
    """The end of a text too long for its room, which says most of a path."""
    if cell_len(text) <= width:
        return text
    while text and cell_len(text) >= width:
        text = text[1:]
    return f"…{text}"


@dataclass(frozen=True, slots=True)
class _Size:
    """How much room each box and each gap between their rows has."""

    is_boxed: bool
    gap: int


_SIZES = (_Size(True, 2), _Size(False, 2), _Size(False, 1))
# Beside the boxes, for the lines to and from other rows and for a loop's frame.
_SIDE = 4
# Between the columns of two directories.
_BETWEEN = 3
# How much of a directory's name is said with its boxes.
_MARGIN = 26
_UP, _DOWN, _LEFT, _RIGHT = 1, 2, 4, 8
# Each joint of a line by the sum of the ways it goes.
_JOINTS = " ╵╷│╴┘┐┤╶└┌├─┴┬┼"
# What a line may be drawn over: nothing, or a loop's frame.
_UNDER_LINES = frozenset(" ╌┊╭╮╰╯")


@dataclass(frozen=True, slots=True)
class _Column:
    """Where the boxes of one directory go."""

    start: int
    width: int


@dataclass(frozen=True, slots=True)
class _Placed:
    """A box in its row of boxes: its column, and the directory said with it."""

    path: Path
    column: int
    parent: str


@dataclass(frozen=True, slots=True)
class _Drawn:
    """A box on the canvas: its row of boxes, and the cells around it."""

    row: int
    left: int
    right: int
    top: int
    bottom: int
    name_row: int

    @property
    def middle(self) -> int:
        return (self.left + self.right) // 2


class _Canvas:
    """Boxes in rows, with the lines between them kept to the gaps and the sides."""

    def __init__(self, plan: _Plan, width: int, size: _Size) -> None:
        # Of each cell, its character. The second of a wide one's has none.
        self.rows: list[dict[int, tuple[str, BoxRole]]] = []
        self._plan = plan
        self._width = width
        self._size = size
        self._drawn: dict[Path, _Drawn] = {}
        # For each directory with boxes, unless there is no room for them all.
        self._columns = self._planned()
        self._heading: int | None = None
        # The last column of any box or frame.
        self._edge = 0
        # The first line of the gap above each row of boxes, and of the last gap.
        self._gaps: list[int] = []
        # The ways that lines go from each cell, by what they join.
        self._ways: dict[tuple[int, int], dict[BoxRole, int]] = defaultdict(dict)

    def fill(self, notes: Iterable[str], *, is_explained: bool) -> None:
        """Draw every box and note, under how to read them if that is to be there."""
        plan = self._plan
        if is_explained and plan.blocks:
            self._note(_LEGEND)
        if is_explained and any(
            _UNREAD in label.split(" ")[1:] for label in plan.labels.values()
        ):
            self._note(_LEGEND_UNREAD)
        if self._columns:
            if is_explained:
                self.rows.append({})
            self._heading = len(self.rows)
            for directory, column in self._columns.items():
                said = _ending(_heading(directory), column.width)
                self._put(self._heading, column.start, said, "heading")
        for held, is_loop in plan.blocks:
            start = 0
            for number, row in enumerate(self._in_rows(held)):
                self._gaps.append(len(self.rows))
                self.rows += [{} for _ in range(self._size.gap)]
                if is_loop and number == 0:
                    start = len(self.rows)
                    self.rows.append({})
                self._row(row)
            if is_loop:
                self._frame(start, held)
        if plan.blocks:
            self._gaps.append(len(self.rows))
            self.rows += [{} for _ in range(self._size.gap)]
            unsure = ", as far as they could be read" if plan.is_bottom_unsure else ""
            # What is left out may be imported too.
            shown_here = "that is shown" if plan.left_out else "here"
            self._note(f"these import nothing else {shown_here}{unsure}")
        self._apart("no imports to or from the rest", plan.apart)
        self._apart("not read in full, so what they import is not known", plan.unknown)
        for number, note in enumerate(notes):
            if number == 0 and self.rows:
                self.rows.append({})
            self._note(note)

    def join(self, selected: Path) -> None:
        """Draw a line to each box the selected one imports, and from each importer.

        Each kind has its own line of a gap where there are two, and its own side
        for what is further than the next row.
        """
        own = self._drawn[selected]
        last = self._size.gap - 1
        side = min(self._edge + 3, self._width - 1)
        for one in self._plan.linked[selected]:
            other = self._drawn[one]
            leaving, coming = (
                self._gaps[own.row + 1] + last,
                self._gaps[other.row] + last,
            )
            self._across(own, leaving, other, coming, side, "imported line")
        for one, others in self._plan.linked.items():
            if selected in others:
                other = self._drawn[one]
                leaving, coming = self._gaps[other.row + 1], self._gaps[own.row]
                self._across(other, leaving, own, coming, 0, "importer line")

    def picture(self) -> ImportPicture:
        """The canvas as rows of text, with its lines drawn in."""
        for (row, column), held in self._ways.items():
            ways = 0
            for one in held.values():
                ways |= one
            under, _ = self.rows[row].get(column, (" ", "note"))
            # A line goes behind words.
            if under in _UNDER_LINES:
                role = next(iter(held)) if len(held) == 1 else "both lines"
                self.rows[row][column] = _JOINTS[ways], role
        boxes = (
            Box(path, one.name_row, one.left, one.right - one.left + 1)
            for path, one in self._drawn.items()
        )
        rows = tuple(tuple(_pieces(one)) for one in self.rows)
        return ImportPicture(rows, tuple(boxes), self._heading)

    def _put(self, row: int, column: int, text: str, role: BoxRole) -> None:
        while len(self.rows) <= row:
            self.rows.append({})
        cells = self.rows[row]
        at = column
        for letter in text:
            width = cell_len(letter)
            if width == 0 and at > column:
                # It is part of the character before it.
                before = at - 1 if cells[at - 1][0] else at - 2
                cells[before] = cells[before][0] + letter, role
            for cell in range(width):
                cells[at + cell] = "" if cell else letter, role
            at += width

    def _note(self, text: str) -> None:
        for line in wrapped(shown(text), self._width):
            self._put(len(self.rows), 0, line, "note")

    def _apart(self, title: str, boxes: list[Path]) -> None:
        if not boxes:
            return
        if self.rows:
            self.rows.append({})
        self._note(title)
        for row in self._in_rows(boxes):
            self._row(row)

    def _planned(self) -> dict[Path, _Column]:
        """A column for each directory, or none where they do not fit side by side.

        Each is as wide as its longest row, but where that is too much for all of
        them the widest give way, down to their widest box.
        """
        least: dict[Path, int] = {}
        most: dict[Path, int] = {}
        plan = self._plan
        alone = [[one] for one in (*plan.apart, *plan.unknown)]
        for held in [*(held for held, _ in plan.blocks), *alone]:
            for directory, boxes in groupby(held, key=lambda one: one.parent):
                widths = [self._box_width(one, "") for one in boxes]
                whole = sum(widths) + self._space * (len(widths) - 1)
                least[directory] = max(least.get(directory, 0), *widths)
                most[directory] = max(most.get(directory, 0), whole)
        for one in least:
            said = min(cell_len(_heading(one)), _MARGIN)
            least[one] = max(least[one], said)
            most[one] = max(most[one], said)
        room = self._width - 2 * _SIDE - _BETWEEN * (len(least) - 1)
        if sum(least.values()) > room:
            return {}
        cap = min(max(most.values(), default=0), room)
        while sum(max(least[one], min(most[one], cap)) for one in least) > room:
            cap -= 1
        found: dict[Path, _Column] = {}
        start = _SIDE
        for one in sorted(least, key=Path.as_posix):
            found[one] = _Column(start, max(least[one], min(most[one], cap)))
            start += found[one].width + _BETWEEN
        return found

    @property
    def _space(self) -> int:
        """How far apart two boxes of a row are."""
        return 1 if self._size.is_boxed else 2

    def _in_rows(self, boxes: list[Path]) -> list[list[_Placed]]:
        """Boxes in as many rows as they need, in columns if there are any."""
        if self._columns:
            return self._in_columns(boxes)
        rows: list[list[_Placed]] = [[]]
        column = _SIDE
        end = self._width - _SIDE
        for box in boxes:
            room = self._width - 2 * _SIDE - 4
            if not self._size.is_boxed:
                room -= self._box_width(box, "") - 3
            where = "" if box.parent == _TOP else _heading(box.parent)
            parent = _ending(where, min(_MARGIN, room)) if room > 1 else ""
            # Beside another box of the same directory, that need not be said.
            is_beside = bool(rows[-1]) and rows[-1][-1].path.parent == box.parent
            said = "" if is_beside and not self._size.is_boxed else parent
            if rows[-1] and column + self._box_width(box, said) > end:
                rows.append([])
                column, said = _SIDE, parent
            rows[-1].append(_Placed(box, column, said))
            column += self._box_width(box, said) + self._space
        return rows

    def _in_columns(self, boxes: list[Path]) -> list[list[_Placed]]:
        """Boxes in the columns of their directories."""
        rows: dict[int, list[_Placed]] = defaultdict(list)
        for directory, held in groupby(boxes, key=lambda one: one.parent):
            column = self._columns[directory]
            at, row = column.start, 0
            for box in held:
                width = self._box_width(box, "")
                if at > column.start and at + width > column.start + column.width:
                    at, row = column.start, row + 1
                rows[row].append(_Placed(box, at, ""))
                at += width + self._space
        return [rows[row] for row in range(len(rows))]

    def _label(self, box: Path) -> str:
        return _ending(self._plan.labels[box], self._width - 2 * _SIDE - 6)

    def _box_width(self, box: Path, parent: str) -> int:
        """How wide a box is with the directory it says, in it or before it."""
        # The name has a space around it, and its mark one too.
        own = cell_len(self._label(box)) + 4
        if self._size.is_boxed:
            return max(own + 2, cell_len(parent) + 4)
        return own + (cell_len(parent) + 1 if parent else 0)

    def _row(self, row: list[_Placed]) -> None:
        top = len(self.rows)
        number = len(self._gaps) - 1
        for one in row:
            role = self._plan.roles[one.path]
            left, width = one.column, self._box_width(one.path, one.parent)
            before, after = _BRACKETS if role == "selected" else (" ", " ")
            mark = _MARKS.get(role, " ")
            text = f" {mark}{before}{self._label(one.path)}{after}"
            right = left + width - 1
            if self._size.is_boxed:
                inner = width - 2
                self._put(top, left, f"┌{'─' * inner}┐", role)
                if one.parent:
                    self._put(top, left + 1, f" {one.parent} ", role)
                filled = text + " " * (inner - cell_len(text))
                self._put(top + 1, left, f"│{filled}│", role)
                self._put(top + 2, left, f"└{'─' * inner}┘", role)
                drawn = _Drawn(number, left, right, top, top + 2, top + 1)
            else:
                if one.parent:
                    self._put(top, left, one.parent, "note")
                    left += cell_len(one.parent) + 1
                self._put(top, left, text, role)
                drawn = _Drawn(number, left, right, top, top, top)
            self._drawn[one.path] = drawn
            self._edge = max(self._edge, right)

    def _frame(self, top: int, held: list[Path]) -> None:
        """Draw a line around the boxes of a loop."""
        bottom = len(self.rows)
        said = " a loop: these import each other "
        # Left of its boxes, or further where its words need the room.
        left = min(self._drawn[one].left for one in held) - 2 if self._columns else 2
        left = max(min(left, self._width - len(said) - 5), 2)
        right = max(self._drawn[one].right for one in held) + 2
        right = min(max(right, left + len(said) + 3), self._width - 2)
        self._edge = max(self._edge, right)
        across = "╌" * (right - left - 1)
        self._put(top, left, f"╭{across}╮", "loop")
        self._put(top, left + 2, said[: right - left - 2], "loop")
        self._put(bottom, left, f"╰{across}╯", "loop")
        for row in range(top + 1, bottom):
            for column in (left, right):
                self._put(row, column, "┊", "loop")

    def _across(
        self,
        start: _Drawn,
        leaving: int,
        end: _Drawn,
        coming: int,
        side: int,
        role: BoxRole,
    ) -> None:
        """Out of the bottom of one box, along the gaps, and into the top of another."""
        self._down(start.middle, start.bottom, leaving, role, box_row=start.bottom)
        if leaving == coming:
            self._along(leaving, start.middle, end.middle, role)
        else:
            self._along(leaving, start.middle, side, role)
            self._down(side, min(leaving, coming), max(leaving, coming), role)
            self._along(coming, side, end.middle, role)
        self._down(end.middle, coming, end.top, role, box_row=end.top)

    def _down(
        self,
        column: int,
        top: int,
        bottom: int,
        role: BoxRole,
        *,
        box_row: int | None = None,
    ) -> None:
        """Down a column, from or to a box where ``box_row`` is a row of it."""
        for row in range(top, bottom + 1):
            if row == box_row:
                continue
            ways = (_UP if row > top else 0) | (_DOWN if row < bottom else 0)
            self._way(row, column, ways, role)

    def _along(self, row: int, one: int, other: int, role: BoxRole) -> None:
        left, right = sorted((one, other))
        for column in range(left, right + 1):
            ways = (_LEFT if column > left else 0) | (_RIGHT if column < right else 0)
            self._way(row, column, ways, role)

    def _way(self, row: int, column: int, ways: int, role: BoxRole) -> None:
        held = self._ways[row, column]
        held[role] = held.get(role, 0) | ways


def _pieces(cells: Mapping[int, tuple[str, BoxRole]]) -> Iterator[Piece]:
    """The cells of a row as runs of one look."""
    run: list[str] = []
    start = end = 0
    look: BoxRole = "note"
    for column in sorted(cells):
        letter, role = cells[column]
        if run and (column != end or role != look):
            yield Piece(start, "".join(run), look)
            run = []
        if not run:
            start, look = column, role
        run.append(letter)
        end = column + 1
    if run:
        yield Piece(start, "".join(run), look)

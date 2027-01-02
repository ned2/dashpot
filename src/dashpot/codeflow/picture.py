"""Draws a Function Map: callers on the left, the Focus, what it uses on the right.

A pure function, from a map to a picture of it as data. A name is never cut, so
a map too wide for its space is wider than it, and one too tall ends in "N more".
What was not checked or read is always drawn, whatever the space.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from rich.cells import cell_len

from ..core.text import counted
from .canvas import Span, in_rows, joined, shortened, shown, wrapped
from .entries import (
    Entry,
    Listing,
    Paths,
    Side,
    entries_beside,
    focus_text,
    leads_on,
    notes_below,
    notes_beside,
    notes_further,
    symbols_in,
    titles,
)
from .model import FunctionMap, Symbol

Way = Literal["up", "down", "left", "right"]

# The key of the node that is the Focus.
FOCUS = "focus"
# The cells between a name and the names it is linked to, for the lines.
_GUTTER = 5
# The rows over every entry: the titles, and a blank one.
_HEADING = 2
# The fewest cells a decorator is cut to.
_DECORATOR = 24
# The fewest cells that what is said under the picture is given.
_NOTE = 20
# What marks an entry that leads further, pointing the way it does.
_MORE: Mapping[Side, str] = {
    "incoming": "\N{SINGLE LEFT-POINTING ANGLE QUOTATION MARK}",
    "outgoing": "\N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK}",
}
# What marks an entry its own path came through already: it opens no further.
_REPEAT = "↺"


@dataclass(frozen=True, slots=True)
class Node:
    """Where the Focus or one entry is drawn, and what it hangs from."""

    key: str
    # None for the Focus.
    entry: Entry | None
    side: Side | None
    # The key of the node it is linked to, in the column nearer the Focus.
    owner: str
    # How many links it is from the Focus.
    distance: int
    row: int
    column: int
    width: int


@dataclass(frozen=True, slots=True)
class Picture:
    """A drawn map: the text of each row, and where each node is."""

    width: int
    rows: tuple[tuple[Span, ...], ...]
    # The Focus, then every entry at any distance from it.
    nodes: tuple[Node, ...]
    # The rows that say what the map itself does not show or could not read.
    notes: range = range(0)

    @property
    def height(self) -> int:
        """How many rows it has."""
        return len(self.rows)

    def node(self, key: str) -> Node | None:
        """The node with a key, if it is drawn."""
        return next((one for one in self.nodes if one.key == key), None)

    def holder(self, key: str) -> Node | None:
        """The innermost group drawn that has an entry with a key inside it."""
        holding = [
            (node.entry.indent, node)
            for node in self.nodes
            if node.entry is not None
            and key in _keys_in(node.entry, _prefix(node.owner))
        ]
        return max(holding, key=lambda one: one[0])[1] if holding else None

    def column_of(self, node: Node) -> tuple[Node, ...]:
        """The nodes as far from the Focus as one is, on its side, from the top."""
        where = (node.side, node.distance)
        level = [one for one in self.nodes if (one.side, one.distance) == where]
        return tuple(sorted(level, key=lambda one: one.row))

    def neighbour(self, node: Node, way: Way) -> Node | None:
        """The node next to one: in its column, nearer the Focus, or further out."""
        if way in ("up", "down"):
            column = self.column_of(node)
            at = column.index(node) + (1 if way == "down" else -1)
            return column[at] if 0 <= at < len(column) else None
        outward: Side = "incoming" if way == "left" else "outgoing"
        if node.side not in (None, outward):
            return self.node(node.owner)
        linked = [
            one for one in self.nodes if one.owner == node.key and one.side == outward
        ]
        return min(linked, key=lambda one: abs(one.row - node.row), default=None)


def _prefix(owner: str) -> str:
    """What the key of everything that an entry was gone on to starts with."""
    return "" if owner == FOCUS else f"{owner}>"


def _keys_in(group: Entry, prefix: str) -> Iterator[str]:
    for one in group.members:
        yield prefix + one.key
        yield from _keys_in(one, prefix)


def draw(
    found: FunctionMap,
    *,
    width: int,
    height: int,
    opened: Collection[str] | None = (),
    beyond: Mapping[str, FunctionMap] | None = None,
    ahead: Mapping[str, FunctionMap] | None = None,
    matching: str = "",
    folded: Collection[str] = (),
    by_file: bool = False,
    scrolls: bool = False,
) -> Picture:
    """The picture of one Function Map, in ``width`` by ``height`` where it fits.

    A map too wide with its paths gives each file by its name alone. ``opened`` holds
    the keys of the groups to open, or is None to open every one, and ``beyond`` the map
    of each entry to go on from, by its key. ``ahead`` holds those that were read but
    not gone on to: an entry they lead on from is marked, and any other has the room for
    a mark, so that nothing moves as they are read. ``matching`` leaves out what has it
    in neither its name nor its path, in any case, says how many that are, and opens
    every group but those ``folded``. What the Focus uses is in the order it is used, or
    ``by_file`` with the nearest first. One that ``scrolls`` leaves nothing out for its
    height, which then only chooses how airy it is. Going on from an entry is for one
    that scrolls: what it opens can be taller than asked.
    """
    listing = Listing(opened, matching.lower(), folded, by_file)
    asked = _Asked(found, width, height, listing, beyond or {}, ahead, scrolls)
    paths = Paths.around(found, asked.beyond.values())
    drawn = _drawn(asked, paths)
    return drawn if drawn.width <= width else _drawn(asked, replace(paths, bare=True))


@dataclass(frozen=True, slots=True)
class _Asked:
    found: FunctionMap
    width: int
    height: int
    listing: Listing
    beyond: Mapping[str, FunctionMap]
    ahead: Mapping[str, FunctionMap] | None
    scrolls: bool


@dataclass(slots=True)
class _Branch:
    """An entry on its way to being placed, with the column it opens onto."""

    entry: Entry
    beyond: _Column | None = None
    # The map it was gone on to, which may have nothing on this side.
    further: FunctionMap | None = None
    row: int = 0
    # What marks whether there is more past it: a chevron, or its blank.
    mark: str = ""


@dataclass(slots=True)
class _Column:
    """The entries one node is linked to on one side, and those they lead to."""

    branches: list[_Branch]
    # What is said under them.
    notes: list[str] = field(default_factory=list)
    # Whether a place goes under its name, rather than beside it.
    stacked: bool = True
    # Whether a blank row parts the entries.
    spaced: bool = False

    @property
    def folded_height(self) -> int:
        """The rows it needs with every group folded and nothing opened."""
        rows = [
            self.rows_of(one.entry) for one in self.branches if not one.entry.indent
        ]
        return sum(rows) + (len(rows) - 1 if self.spaced and rows else 0)

    @property
    def height(self) -> int:
        """The rows from its first entry's to its last one's, whatever is opened."""
        gaps = sum(self.gap_before(index) for index in range(len(self.branches)))
        return gaps + sum(self.span_of(one) for one in self.branches)

    def gap_before(self, index: int) -> int:
        """The blank rows above an entry; an opened group's own stay together."""
        return int(self.spaced and index > 0 and not self.branches[index].entry.indent)

    def rows_of(self, entry: Entry) -> int:
        """Two where an entry's place goes under its name, else one.

        In an opened file's group a place is only a line, and stays beside.
        """
        return 2 if self.stacked and entry.place[:1] not in ("", ":") else 1

    def span_of(self, branch: _Branch) -> int:
        """The rows an entry takes, with the column it opens onto."""
        beyond = branch.beyond.height if branch.beyond else 0
        return max(self.rows_of(branch.entry), beyond)

    def reach_of(self, entry: Entry) -> int:
        """How many cells an entry's text takes on the row its name is on."""
        width = 2 * entry.indent + entry.label_width
        if entry.place and self.rows_of(entry) == 1:
            width += 2 + entry.place_width
        return width

    @property
    def reach(self) -> int:
        """How many cells its widest entry takes."""
        return max(
            max(self.reach_of(one.entry), 2 * one.entry.indent + one.entry.place_width)
            for one in self.branches
        )

    def place(self, top: int) -> None:
        """Give every entry its row, each level with the middle of what it opens."""
        row = top
        for index, one in enumerate(self.branches):
            row += self.gap_before(index)
            one.row = row
            if one.beyond is not None:
                one.beyond.place(row)
                if one.beyond.height > self.rows_of(one.entry):
                    one.row += (one.beyond.height - 1) // 2
            row += self.span_of(one)

    def columns(self) -> Iterator[_Column]:
        """This column, then every one its entries open onto."""
        yield self
        for one in self.branches:
            if one.beyond is not None:
                yield from one.beyond.columns()

    def further(self) -> Iterator[FunctionMap]:
        """Every map that its entries, and those they lead to, were gone on to."""
        for column in self.columns():
            yield from (one.further for one in column.branches if one.further)


def _drawn(asked: _Asked, paths: Paths) -> Picture:
    found = asked.found
    below = list(notes_below(found))
    under = _in_width(below, asked.width)
    # Those rows, with a blank one over them.
    room = max(asked.height - _HEADING - len(under) - bool(under), 1)
    left = _side(asked, "incoming", room, paths)
    right = _side(asked, "outgoing", room, paths)
    _spaced(left, right, room, scrolls=asked.scrolls)
    # These take no room from the rest, or going on would move everything.
    own = len(under)
    further: list[tuple[Side, FunctionMap]] = [
        *(("incoming", one) for one in left.further()),
        *(("outgoing", one) for one in right.further()),
    ]
    below += notes_further(found, further, paths, asked.listing)
    under = _in_width(below, asked.width)
    name, place, tint = focus_text(found, paths)
    limit = max(_DECORATOR, cell_len(name), cell_len(place))
    # The Focus's name and its place take two rows of the room.
    most = None if asked.scrolls else max(room - 2, 1)
    above = [
        Span(0, 0, shortened(shown(one), limit), "note")
        for one in _decorators(found.decorators, most)
    ]
    middle = [
        *above,
        Span(0, 0, name, "focus", FOCUS, tint),
        Span(0, 0, place, "place", FOCUS),
    ]
    middle_width = max(one.width for one in middle)
    drawn = max(left.height, right.height, len(middle))
    # Decorators sit over the Focus, so they can push it down.
    centre = _HEADING + max((drawn - 1) // 2, len(above))
    # Columns are counted from the Focus's own, and moved into view at the end.
    spans = [
        replace(one, row=centre - len(above) + index)
        for index, one in enumerate(middle)
    ]
    focus = next(one for one in spans if one.role == "focus")
    nodes = [Node(FOCUS, None, None, "", 0, centre, 0, focus.width)]
    right_at = middle_width + _GUTTER
    for column, side, at, near in (
        (left, "incoming", -_GUTTER, -2),
        (right, "outgoing", right_at, focus.width + 1),
    ):
        top = centre - (column.height - 1) // 2
        if not asked.scrolls:
            # What is said under a side stays within the height if it can.
            last = _HEADING + room - column.height - len(column.notes)
            top = min(top, last)
        top = max(top, _HEADING)
        column.place(top)
        if column.branches:
            for text, node in _placed(column, FOCUS, 1, centre, near, at, side):
                spans += text
                nodes += node
        row = top + column.height if column.branches else min(top, centre)
        for index, note in enumerate(column.notes):
            said = Span(row + index, at, note, "note")
            if side == "incoming":
                said = replace(said, column=at - said.width)
            spans.append(said)
    moved = -min(one.column for one in spans)
    before, after = titles(found)
    # A narrow side leaves the Focus little room for the title before it.
    focus_at = max(0, len(before) + 2 - moved)
    spans += [
        Span(0, -moved, before, "title"),
        Span(0, focus_at, "FOCUS", "title"),
        Span(0, max(right_at, focus_at + len("FOCUS") + 2), after, "title"),
    ]
    last_row = max(one.row for one in spans)
    spans += [
        Span(last_row + 2 + index, -moved, row, "note")
        for index, row in enumerate(under)
    ]
    spans = [replace(one, column=one.column + moved) for one in spans]
    return Picture(
        width=max(one.end for one in spans),
        rows=in_rows(spans, max(one.row for one in spans) + 1),
        nodes=tuple(replace(one, column=one.column + moved) for one in nodes),
        notes=range(last_row + 2, last_row + 2 + own) if own else range(0),
    )


def _in_width(notes: Iterable[str], width: int) -> list[str]:
    return [row for note in notes for row in wrapped(note, max(width, _NOTE))]


def _decorators(written: Sequence[str], rows: int | None) -> Sequence[str]:
    """What decorates the Focus, and how many more do where not all have a row."""
    if rows is None or len(written) <= rows:
        return written
    left_out = counted(len(written) - rows + 1, "decorator")
    return [*written[: rows - 1], f"+ {left_out}"]


def _side(asked: _Asked, side: Side, room: int, paths: Paths) -> _Column:
    notes = notes_beside(asked.found, side, asked.listing)
    fits = None if asked.scrolls else max(room - len(notes), 1)
    column = _column(asked, asked.found, side, "", fits, paths)
    column.notes = notes
    return column


def _column(
    asked: _Asked,
    found: FunctionMap,
    side: Side,
    prefix: str,
    fits: int | None,
    paths: Paths,
    path: tuple[Symbol, ...] = (),
) -> _Column:
    """One side of a map, going on wherever an entry was gone on from."""
    entries = entries_beside(found, side, paths, asked.listing, prefix)
    if fits is not None:
        entries = _fitted(entries, fits, f"{prefix}{side}:more")
    path = (*path, found.focus)
    column = _Column(
        [_Branch(replace(one, is_repeat=one.symbol in path)) for one in entries]
    )
    for one in column.branches:
        if one.entry.is_repeat:
            one.mark = _REPEAT
            continue
        further = asked.beyond.get(one.entry.key)
        if further is not None:
            onward = _prefix(one.entry.key)
            on = _column(asked, further, side, onward, fits, paths, path)
            one.further, one.beyond = further, on if on.branches else None
        if asked.ahead is not None and one.entry.symbol and one.beyond is None:
            one.mark = " "
            # Gone on to, it still leads on where the filter hides all of that.
            read = further or asked.ahead.get(one.entry.key)
            if read and leads_on(read, side):
                one.mark = _MORE[side]
    return column


def _fitted(entries: list[Entry], rows: int, key: str) -> list[Entry]:
    """Entries in so many rows, saying how many Symbols are left out.

    What is only possible is kept, as one folded group: leaving it out would say
    that less was in doubt.
    """
    if len(entries) <= rows:
        return entries
    kept = [
        replace(one, is_open=False)
        for one in entries
        if one.is_unsure and not one.indent
    ]
    others = [one for one in entries if not one.is_unsure]
    if len(others) + len(kept) <= rows:
        return [*others, *kept]
    room = max(rows - len(kept) - 1, 0)
    # What an opened group holds is listed after it, and so counted there.
    left_out = symbols_in(one for one in others[room:] if not one.is_open)
    return [*others[:room], Entry(key=key, label=f"{left_out} more"), *kept]


def _spaced(left: _Column, right: _Column, room: int, *, scrolls: bool) -> None:
    """Make both sides as airy as the height allows.

    Places go under names everywhere, or beside them everywhere when either side
    is too tall. A column that still has room parts its entries with blank rows.
    Where the picture scrolls, what is opened does not count, or opening would
    move everything else.
    """

    def rows(column: _Column) -> int:
        return column.folded_height if scrolls else column.height

    stacked = all(rows(one) + len(one.notes) <= room for one in (left, right))
    for side in (left, right):
        # Two rows are kept for what is said under a side, so that one more
        # note seldom changes how the whole is spaced.
        said = max(len(side.notes), 2)
        for column in side.columns():
            column.stacked = column.spaced = stacked
            column.spaced = stacked and rows(column) + said <= room


def _placed(
    column: _Column,
    owner: str,
    distance: int,
    owner_row: int,
    near: int,
    at: int,
    side: Side,
) -> Iterable[tuple[list[Span], list[Node]]]:
    """A column's entries and lines, then those of each column opened from it.

    Lines leave its owner at column ``near``. Its entries meet their lines at
    ``at``: the left edge of a column on the right, and the right edge of one on
    the left. So a name is always nearest the Focus.
    """
    mirrored = side == "incoming"
    spans: list[Span] = []
    nodes: list[Node] = []

    def leaves(entry: Entry) -> int:
        """Where the line to what an entry opens onto leaves it."""
        out = column.reach_of(entry)
        return at - out - 2 if mirrored else at + out + 1

    for one in column.branches:
        entry, row = one.entry, one.row
        indent, width = 2 * entry.indent, entry.label_width
        start = at - indent - width if mirrored else at + indent
        role = "group" if entry.is_group else "name" if entry.symbol else "note"
        spans.append(Span(row, start, entry.spelled, role, entry.key, entry.tint))
        nodes.append(Node(entry.key, entry, side, owner, distance, row, start, width))
        if entry.place:
            below = column.rows_of(entry) == 2
            beside = 0 if below else width + 2
            place = start + beside
            if mirrored:
                place = at - indent - beside - entry.place_width
            spans.append(Span(row + below, place, entry.place, "place", entry.key))
        if one.mark:
            spans.append(Span(row, leaves(entry), one.mark, "more", entry.key))
    # An entry in an opened group hangs from its group, not from the owner.
    ends = {
        one.row: one.entry.is_dashed for one in column.branches if not one.entry.indent
    }
    first, last = (at + 1, near) if mirrored else (near, at - 2)
    spans += joined(owner_row, ends, first, last, mirrored=mirrored)
    yield spans, nodes
    away = column.reach + _GUTTER
    further = at - away if mirrored else at + away
    for one in column.branches:
        if one.beyond is not None:
            leave = leaves(one.entry)
            yield from _placed(
                one.beyond, one.entry.key, distance + 1, one.row, leave, further, side
            )

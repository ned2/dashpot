"""Text at its places in rows of terminal cells, and the lines that join it.

A picture is plain data. What prints it or paints it chooses how each ``Role``
and ``Tint`` looks.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Literal

from rich.cells import cell_len, chop_cells

Role = Literal["title", "focus", "name", "group", "place", "note", "line", "more"]
# The kinds of name told apart by colour. The rest, which run, are left plain.
Tint = Literal["class", "value", "module"]

# What stands in for a character that no terminal shows as itself.
_UNSHOWN = "\N{REPLACEMENT CHARACTER}"


def shown(text: str) -> str:
    """Text safe to draw: a file's name can hold a line break or an escape."""
    if text.isprintable():
        return text
    return "".join(one if one.isprintable() else _UNSHOWN for one in text)


def shortened(text: str, width: int) -> str:
    """Text cut to ``width`` cells, ending in ``…`` where it was cut."""
    if cell_len(text) <= width:
        return text
    return next(iter(chop_cells(text, max(width - 1, 1))), "") + "…"


def wrapped(text: str, width: int) -> Iterator[str]:
    """Text over as many rows as ``width`` cells need, broken at spaces if it can be."""
    row = ""
    for word in text.split(" "):
        joined = f"{row} {word}" if row else word
        if cell_len(joined) <= width:
            row = joined
            continue
        if row:
            yield row
        *whole, row = chop_cells(word, max(width, 2))
        yield from whole
    if row:
        yield row


@dataclass(frozen=True, slots=True)
class Span:
    """Characters at one place in a picture, and what they are.

    ``column`` and ``width`` count terminal cells, of which a wide character
    takes two.
    """

    row: int
    column: int
    text: str
    role: Role
    # The node it is part of, if it is part of one.
    key: str = ""
    tint: Tint | None = None
    width: int = field(init=False)

    def __post_init__(self) -> None:
        """Measure the text once, as placing and painting both ask for it."""
        object.__setattr__(self, "width", cell_len(self.text))

    @property
    def end(self) -> int:
        """The column after its last one."""
        return self.column + self.width


def in_rows(spans: Iterable[Span], height: int) -> tuple[tuple[Span, ...], ...]:
    """The spans of each row, from left to right."""
    rows: list[list[Span]] = [[] for _ in range(height)]
    for one in spans:
        rows[one.row].append(one)
    return tuple(tuple(sorted(row, key=lambda one: one.column)) for row in rows)


_UP, _DOWN, _LEFT, _RIGHT = 1, 2, 4, 8
_JOINTS: Mapping[int, str] = {
    _LEFT | _RIGHT: "─",
    _UP | _DOWN: "│",
    _DOWN | _RIGHT: "┌",
    _DOWN | _LEFT: "┐",
    _UP | _RIGHT: "└",
    _UP | _LEFT: "┘",
    _UP | _DOWN | _RIGHT: "├",
    _UP | _DOWN | _LEFT: "┤",
    _LEFT | _RIGHT | _DOWN: "┬",
    _LEFT | _RIGHT | _UP: "┴",
    _UP | _DOWN | _LEFT | _RIGHT: "┼",
}


def joined(
    owner_row: int,
    ends: Mapping[int, bool],
    start: int,
    stop: int,
    *,
    mirrored: bool,
) -> Iterator[Span]:
    """The lines from one row to others, between columns ``start`` and ``stop``.

    ``ends`` has the row of each thing joined, and whether its line is dashed.
    They are to the right of what they are joined to, or to its left when
    ``mirrored``. Both columns are drawn in.
    """
    trunk = start + 1 if mirrored else stop - 1
    to_end, to_owner = (_LEFT, _RIGHT) if mirrored else (_RIGHT, _LEFT)
    rows: Collection[int] = (owner_row, *ends)
    top, bottom = min(rows), max(rows)
    for row in range(top, bottom + 1):
        arms = (_UP if row > top else 0) | (_DOWN if row < bottom else 0)
        arms |= to_end if row in ends else 0
        arms |= to_owner if row == owner_row else 0
        yield Span(row, trunk, _JOINTS[arms], "line")
        if row in ends:
            stroke = "┄" if ends[row] else "─"
            if mirrored:
                yield Span(row, start, stroke * (trunk - start), "line")
            else:
                yield Span(row, trunk + 1, stroke * (stop - trunk), "line")
    if mirrored:
        yield Span(owner_row, trunk + 1, "─" * (stop - trunk), "line")
    else:
        yield Span(owner_row, start, "─" * (trunk - start), "line")

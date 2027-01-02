"""Lists what one file defines: its functions, classes and values, in their order.

It is a picture as a Function Map's is, so that one widget can show both. Reading
the file needs no language server.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from rich.cells import cell_len

from .canvas import Span, in_rows, shown, wrapped
from .entries import tint_of
from .languages import language_of
from .model import Symbol
from .picture import Node, Picture

# The most cells that names take before what they are, unless one name is longer.
_NAMES = 40
# The cells between a name and what it is.
_BETWEEN = 2
# The fewest cells that what is said under the list is given.
_NOTE = 20
LEFT_OUT = (
    "what the file imports, values local to a function, what sets or "
    "deletes a property, and what is set other than by a plain assignment"
)
NO_MAP = "code in no function or class has no map of its own"


@dataclass(frozen=True, slots=True)
class Outline:
    """What one file of a checkout defines, by where each name is."""

    path: Path
    symbols: tuple[Symbol, ...]

    def symbol(self, key: str) -> Symbol | None:
        """The one with a key of the drawn list."""
        return self.symbols[int(key)] if key else None

    def key_of(self, symbol: Symbol | None) -> str:
        """The key of a symbol as it was before an edit, or of the nearest to it.

        It is empty where the file defines nothing.
        """
        if symbol is None or not self.symbols:
            return "0" if self.symbols else ""
        alike = [one for one in self.symbols if one.name == symbol.name]
        return str(
            self.symbols.index(
                min(
                    alike or self.symbols,
                    key=lambda one: abs(one.name_line - symbol.name_line),
                )
            )
        )


def read_outline(root: Path, path: Path) -> Outline:
    """What a file defines, where ``path`` is relative to ``root``, the checkout's."""
    return Outline(path, language_of(path).read(root, path).symbols)


def draw_outline(outline: Outline, *, width: int) -> Picture:
    """The names a file defines, each under the class or function that has it."""
    spans: list[Span] = []

    def say(texts: Sequence[str]) -> None:
        for text in texts:
            for line in wrapped(shown(text), max(width, _NOTE)):
                row = spans[-1].row + 1 if spans else 0
                spans.append(Span(row, 0, line, "note"))

    spans.append(Span(0, 0, shown(outline.path.as_posix()), "title"))
    nodes: list[Node] = []
    named = [(2 * _depth(one), shown(one.own_name)) for one in outline.symbols]
    reach = [indent + cell_len(name) for indent, name in named]
    place = max((one for one in reach if one <= _NAMES), default=0) + _BETWEEN
    for number, (symbol, (indent, name)) in enumerate(
        zip(outline.symbols, named, strict=True)
    ):
        key, row = str(number), number + 2
        told = f"{symbol.kind} :{symbol.name_line}"
        beside = max(place, reach[number] + _BETWEEN)
        spans.append(Span(row, indent, name, "name", key, tint_of(symbol)))
        spans.append(Span(row, beside, told, "place", key))
        nodes.append(Node(key, None, None, "", 0, row, indent, cell_len(name)))
    # A blank row, which the notes come after.
    spans.append(Span(spans[-1].row + 1, 0, "", "note"))
    start = spans[-1].row + 1
    if not nodes:
        say(["this file defines no function, class or value"])
    say([f"not listed: {LEFT_OUT}", NO_MAP])
    height = spans[-1].row + 1
    return Picture(
        max(one.end for one in spans),
        in_rows(spans, height),
        tuple(nodes),
        range(start, height),
    )


def _depth(symbol: Symbol) -> int:
    """How many classes and functions a symbol is in."""
    return symbol.name.count(".")

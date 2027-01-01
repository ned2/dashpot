"""What the Code Map needs to know of a programming language, in no one language's terms.

A ``Language`` says which files are its own, which language server answers for
them and how that is set up. It reads a file into a ``Source``: plain facts
about places in the text, and never the syntax tree they came from
([ADR 0271](../../../docs/adr/0271-keep-what-is-particular-to-a-language-behind-one-seam.md)).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .model import Symbol

# A name's place: its 1-based line and 0-based character offset.
type Place = tuple[int, int]


@dataclass(frozen=True, slots=True)
class Source:
    """What one file's syntax says."""

    lines: tuple[str, ...]
    # The file itself, which holds the code that is in no function or class.
    module: Symbol
    symbols: tuple[Symbol, ...]
    # Each name that is called, where the last part of ``a.b.c()`` starts, with
    # the innermost symbol whose code runs the call.
    called: Mapping[Place, Symbol]
    # The same for each call of something that has no name, as in ``a()()``, by
    # where what is called ends.
    nameless: Mapping[Place, Symbol]
    # The functions that together are one symbol, as a property's or the
    # overloads of one function are, by where the first one's name is.
    joined: Mapping[Place, tuple[Symbol, ...]] = field(default_factory=dict)

    def parts(self, symbol: Symbol) -> tuple[Symbol, ...]:
        """The functions that are one symbol, or any other symbol by itself."""
        return self.joined.get((symbol.name_line, symbol.column), (symbol,))

    def enclosing(self, line: int) -> Symbol:
        """The innermost function or class around a line, else the file itself.

        What decorates a symbol is part of it.
        """
        around = [
            (part.first_line, symbol)
            for symbol in self.symbols
            for part in self.parts(symbol)
            if part.first_line <= line <= part.last_line
        ]
        return max(around, key=lambda one: one[0])[1] if around else self.module

    def defined_at(self, place: Place) -> Symbol | None:
        """The symbol whose name is at a place."""
        for symbol in self.symbols:
            for part in self.parts(symbol):
                if (part.name_line, part.column) == place:
                    return symbol
        return None

    def holds(self, symbol: Symbol, other: Symbol) -> bool:
        """Whether a symbol of this file is another one, or is defined inside it."""
        # The file itself is in none of its symbols, though one can start where
        # it does.
        return other.kind != "module" and any(
            part.first_line <= other.name_line <= part.last_line
            for part in self.parts(symbol)
        )

    def calls_of(self, symbol: Symbol) -> frozenset[Place]:
        """Each name called by the code of a symbol, and of those inside it."""
        return frozenset(
            place for place, by in self.called.items() if self.holds(symbol, by)
        )

    def nameless_calls_of(self, symbol: Symbol) -> int:
        """How many calls that code makes of something that has no name."""
        return sum(self.holds(symbol, by) for by in self.nameless.values())


@dataclass(frozen=True, slots=True)
class ServerProgram:
    """A language server, by the name of its program and how a person installs it."""

    name: str
    arguments: tuple[str, ...]
    install: str


class Language(ABC):
    """One programming language the Code Map can read."""

    name: str
    suffixes: tuple[str, ...]
    server: ServerProgram
    # What the server protocol calls a file of the language.
    document_kind: str

    @abstractmethod
    def read(self, root: Path, path: Path) -> Source:
        """Read one file of the checkout; ``path`` is relative to its root."""

    def settings(self, directories: Collection[Path]) -> Mapping[str, object]:
        """What to tell the server when it asks how it is set up, by section.

        ``directories`` are all of the checkout that hold files of the
        language, relative to its root.
        """
        return {}

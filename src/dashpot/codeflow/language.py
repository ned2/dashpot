"""What the Code Map needs to know of a programming language, in no one language's terms.

A ``Language`` says which files are its own, which language server answers for
them and how that is set up. It reads a file into a ``Source``: plain facts
about places in the text, and never the syntax tree they came from
([ADR 0271](../../../docs/adr/0271-keep-what-is-particular-to-a-language-behind-one-seam.md)).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from .import_map import FileImport, Imports
from .model import Symbol

# A name's place: its 1-based line and 0-based character offset.
type Place = tuple[int, int]
# From one place up to, and not with, another.
type Span = tuple[Place, Place]

_NO_PLACES: frozenset[Place] = frozenset()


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
    # Where each call of a name ends. What is called inside another call ends
    # first, as it runs first.
    call_ends: Mapping[Place, Place] = field(default_factory=dict)
    # The functions that together are one symbol, as a property's or the
    # overloads of one function are, by where the first one's name is.
    joined: Mapping[Place, tuple[Symbol, ...]] = field(default_factory=dict)
    # Each name that is read or set and not called, with the innermost symbol it
    # is written in. A name that is only ever a function's own is left out.
    named: Mapping[Place, Symbol] = field(default_factory=dict)
    # Names of types in an annotation, and those that are only there to reach
    # something of what they name, as ``a`` is in ``a.b``.
    in_passing: frozenset[Place] = _NO_PLACES
    # Where a name is given a value or deleted, one in ``Point(x=1)`` included.
    stored: frozenset[Place] = _NO_PLACES
    # Every place of each name, called ones included: bare, and after a dot.
    bare: Mapping[str, frozenset[Place]] = field(default_factory=dict)
    dotted: Mapping[str, frozenset[Place]] = field(default_factory=dict)
    # Each thing the file imports by another name than its own: where its own
    # name is in the import, and the other.
    renamed: Mapping[str, tuple[tuple[Place, str], ...]] = field(default_factory=dict)
    # Code that only says where names come from or are given out, which is no use
    # of them, and in it each name that an import gives.
    declaring: tuple[Span, ...] = ()
    imported: tuple[Span, ...] = ()
    # Each place that sets a field through the object, by where the field's name
    # is and by where the object's is, since a server may give either.
    set_on_self: Mapping[Place, Symbol] = field(default_factory=dict)
    # The statement that sets each constant and field, by where its name is.
    statements: Mapping[Place, Span] = field(default_factory=dict)
    # What decorates a symbol as written, by where the name of each part is.
    decorated: Mapping[Place, tuple[str, ...]] = field(default_factory=dict)
    # Where a class names each of its bases, in order, by where its name is.
    bases: Mapping[Place, tuple[Place, ...]] = field(default_factory=dict)
    # Classes that also build on what has no name there, as what a call gives.
    nameless_bases: frozenset[Place] = _NO_PLACES
    # Names that their class keeps to itself, so that nothing replaces them.
    private: frozenset[Place] = _NO_PLACES
    # Those the code itself says replace a base class's.
    claims_override: frozenset[Place] = _NO_PLACES
    # How the language itself uses a name, where it may with no use to be found.
    used_unseen: Mapping[Place, str] = field(default_factory=dict)

    def parts(self, symbol: Symbol) -> tuple[Symbol, ...]:
        """The functions that are one symbol, or any other symbol by itself."""
        return self.joined.get(name_place(symbol), (symbol,))

    def enclosing(self, line: int) -> Symbol:
        """The innermost function or class around a line, else the file itself.

        What decorates a symbol is part of it.
        """
        around = [
            (part.first_line, symbol)
            for symbol in self.symbols
            if symbol.kind not in ("constant", "field")
            for part in self.parts(symbol)
            if part.first_line <= line <= part.last_line
        ]
        return max(around, key=lambda one: one[0])[1] if around else self.module

    def symbol_at(self, line: int) -> Symbol:
        """The constant or field whose statement is on a line, else ``enclosing``.

        A field that a method sets is not what its line is of: the method is.
        """
        around = self.enclosing(line)
        if around.kind in ("module", "class"):
            for symbol in self.symbols:
                if (
                    symbol.kind in ("constant", "field")
                    and symbol.first_line <= line <= symbol.last_line
                ):
                    return symbol
        return around

    def defined_at(self, place: Place) -> Symbol | None:
        """The symbol whose name is at a place, or a field that is set there."""
        for symbol in self.symbols:
            for part in self.parts(symbol):
                if name_place(part) == place:
                    return symbol
        return self.set_on_self.get(place)

    def user_at(self, place: Place) -> Symbol:
        """The symbol a use belongs to: what runs a call, or is around a name."""
        return self.called.get(place) or self.enclosing(place[0])

    def holds(self, symbol: Symbol, other: Symbol) -> bool:
        """Whether a symbol of this file is another one, or is defined inside it.

        A field is inside its class, wherever a method sets it.
        """
        if other.kind == "field":
            owner = self.class_of(other)
            return other == symbol or (owner is not None and self.holds(symbol, owner))
        if symbol.kind in ("constant", "field"):
            return other == symbol
        # The file itself is in none of its symbols, though one can start where
        # it does.
        return other.kind != "module" and any(
            part.first_line <= other.name_line <= part.last_line
            for part in self.parts(symbol)
        )

    def class_of(self, symbol: Symbol) -> Symbol | None:
        """The class a method or field is of, or None for any other symbol."""
        owner = symbol.name.rpartition(".")[0]
        around = [
            one
            for one in self.symbols
            if one.kind == "class"
            and one.name == owner
            and one.first_line <= symbol.name_line <= one.last_line
        ]
        return around[-1] if around else None

    def member(self, owner: Symbol, name: str) -> Symbol | None:
        """What a class itself has by a name: the last, where it has several."""
        found = [
            one
            for one in self.symbols
            if one.own_name == name and self.class_of(one) == owner
        ]
        return found[-1] if found else None

    def calls_of(self, symbol: Symbol) -> frozenset[Place]:
        """Each name called by the code of a symbol, and of those inside it."""
        return self._of(symbol, self.called)

    def names_of(self, symbol: Symbol) -> frozenset[Place]:
        """Each name that code reads or sets and does not call."""
        return self._of(symbol, self.named)

    def nameless_calls_of(self, symbol: Symbol) -> int:
        """How many calls that code makes of something that has no name."""
        return len(self._of(symbol, self.nameless))

    def _of(self, symbol: Symbol, uses: Mapping[Place, Symbol]) -> frozenset[Place]:
        statement = self.statements.get(name_place(symbol))
        return frozenset(
            place
            for place, by in uses.items()
            if (
                self.holds(symbol, by)
                if statement is None
                else statement[0] <= place < statement[1]
            )
        )


def name_place(symbol: Symbol) -> Place:
    """Where the name of a symbol is."""
    return symbol.name_line, symbol.column


def is_in(spans: Collection[Span], place: Place) -> bool:
    """Whether a place is in any of some spans."""
    return any(start <= place < end for start, end in spans)


@dataclass(frozen=True, slots=True)
class ServerProgram:
    """A language server: its program, how a person installs it, and how it starts."""

    name: str
    # The program, as found on ``PATH``, and its arguments.
    command: tuple[str, ...]
    install: str
    # What keeps it from running a program that the project names, as its settings
    # may have it do: what is set in its environment, and what it is told as it
    # starts.
    environment: Mapping[str, str] = field(default_factory=dict)
    options: Mapping[str, object] = field(default_factory=dict)
    # Whether it runs the project's own code all the same, wherever it is installed.
    runs_the_project: bool = False
    # Whether it answers only about files that the project's settings take in, or
    # that it has been shown.
    needs_showing: bool = False
    # Whether it knows a parameter that a framework fills by its name, as pytest
    # does with a fixture, for a use of the function that gives the value.
    knows_filled_parameters: bool = True


@dataclass(frozen=True, slots=True)
class ImportReader:
    """The program that reads a language's imports, and how a person installs it.

    It runs nothing of the project's, whatever the project's settings say.
    """

    # The program, as found on ``PATH``, and its arguments.
    command: tuple[str, ...]
    install: str


class Language(ABC):
    """One programming language the Code Map can read."""

    name: str
    suffixes: tuple[str, ...]
    # Those that can answer, best first.
    servers: tuple[ServerProgram, ...]
    import_reader: ImportReader
    # Where a project keeps programs of its own, relative to its checkout's root.
    own_programs: Path
    # The names of directories that hold what others wrote, wherever they are.
    library_directories: frozenset[str] = frozenset()
    # What the server protocol calls a file of the language.
    document_kind: str
    # The name of the Pygments lexer that colours its code, or none.
    highlighter: str = ""

    @abstractmethod
    def read(self, root: Path, path: Path, *, in_tests: bool = False) -> Source:
        """Read one file of the checkout; ``path`` is relative to its root."""

    @abstractmethod
    def parse(self, path: Path, text: str, *, in_tests: bool = False) -> Source:
        """Read the text that a file has or had, its lines ended by newlines alone."""

    @abstractmethod
    def tests(self, root: Path, files: Collection[Path]) -> frozenset[Path]:
        """Which files are tests, by their names or by the project's settings."""

    @abstractmethod
    def imports(
        self,
        root: Path,
        files: Collection[Path],
        *,
        command: Sequence[str],
        search_path: str,
        timeout: float,
    ) -> Imports:
        """What each of some files of a checkout imports.

        ``command`` starts the import reader, with ``search_path`` for its ``PATH``.
        """

    @abstractmethod
    def import_lines(
        self,
        root: Path,
        files: Collection[Path],
        tests: frozenset[Path],
        file_imports: Collection[FileImport],
        is_wanted: Callable[[], bool],
    ) -> Mapping[FileImport, tuple[int, ...]]:
        """The lines that the statements of some imports start on, as the files now are.

        ``files`` are all the files that ``imports`` was asked about, and ``file_imports``
        some that it found. One without a statement to be found has no lines, and one
        of a file that cannot be read is left out. It ends early once not wanted.
        """

    def owner_of(
        self, program: Path, root: Path, checkouts: Collection[Path]
    ) -> Path | None:
        """The checkout that a program outside all of them belongs to, if that shows.

        A project can keep the environment its programs are in anywhere.
        """
        return None

    def settings(
        self, server: str, directories: Collection[Path]
    ) -> Mapping[str, object]:
        """What to tell a server when it asks how it is set up, by section.

        ``directories`` are all of the checkout that hold files of the
        language, relative to its root.
        """
        return {}

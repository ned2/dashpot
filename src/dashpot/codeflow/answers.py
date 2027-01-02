"""Ask a language server about the names of a checkout, and read its answers as symbols."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from .checkout import Checkout
from .language import Place, Source, is_in, name_place
from .lsp import LanguageServer, from_server, path_of, to_server
from .model import Symbol
from .protocol import CallHierarchyItem, Location, Position, Range


@dataclass(frozen=True, slots=True)
class Meaning:
    """What a name stands for, as far as the server can say."""

    # Those of the checkout's symbols that it may be.
    symbols: tuple[Symbol, ...] = ()
    # Whether it is code that is not read: a library's, or a file left out.
    is_outside: bool = False
    # Whether it may also be something that no answer tells of.
    is_missing: bool = False
    # Whether the server could say anything. What a parameter or a local name
    # stands for is known to be no symbol, though not what it holds.
    is_known: bool = True


class Answers:
    """What a server says while the links of one Focus are read.

    Each name is asked about once. ``unread`` gathers every file that an answer
    led to, or that was looked in, and that could not be read.
    """

    def __init__(self, checkout: Checkout, server: LanguageServer) -> None:
        self._checkout = checkout
        self._server = server
        self._meanings: dict[tuple[Path, Place], Meaning] = {}
        self.unread: set[Path] = set()

    @property
    def knows_subclasses(self) -> bool:
        """Whether this server can say which classes build on one."""
        return self._server.knows_subclasses

    def source(self, path: Path) -> Source | None:
        """A file's syntax; one that cannot be read is told of, and not fatal."""
        found = self._checkout.source(path)
        if found is None:
            self.unread.add(path)
        return found

    def source_of(self, symbol: Symbol) -> Source:
        """The syntax of the file that a symbol was read from."""
        # It can have been deleted since, which is then an error that says so.
        return self.source(symbol.path) or self._checkout.read(symbol.path)

    def naming(self, name: str) -> Iterator[Source]:
        """Each file that can be read and has a name in its text."""
        for path in self._checkout.naming(name):
            if (source := self.source(path)) is not None:
                yield source

    def show(self, source: Source) -> None:
        """Show the server a file, before it is asked about what is in it."""
        path = self._checkout.root / source.module.path
        kind = self._checkout.language.document_kind
        self._server.open(path, kind, "\n".join(source.lines))

    def show_users(self, symbol: Symbol) -> None:
        """Show a server that needs it every file that may use a symbol."""
        if self._server.needs_showing:
            for source in self.naming(symbol.own_name):
                self.show(source)

    def call_items(self, symbol: Symbol) -> list[CallHierarchyItem]:
        """The server's own word for each function of a symbol."""
        return [
            item
            for path, place in self._parts(symbol)
            for item in self._server.call_items(path, place)[:1]
        ]

    def uses(
        self, symbol: Symbol, items: Iterable[CallHierarchyItem]
    ) -> Iterator[tuple[Source, Place]]:
        """Each place the server knows to use a symbol.

        Its call hierarchy can leave out a call that it lists among the
        references, so both are read.
        """
        for path, place in self._parts(symbol):
            # A server takes each place that sets a value for a declaration of it.
            for one in self._server.references(path, place, declared=symbol.is_value):
                yield from self._places(one.uri, [one.range])
        for item in items:
            for call in self._server.incoming_calls(item):
                yield from self._places(call.caller.uri, call.from_ranges)

    def calls_out(
        self, source: Source, items: Iterable[CallHierarchyItem]
    ) -> dict[Place, Meaning]:
        """What the server says each call of a symbol in a file leads to."""
        leads: dict[Place, list[Location]] = {}
        for item in items:
            for call in self._server.outgoing_calls(item):
                to = Location(uri=call.to.uri, range=call.to.selection_range)
                for span in call.from_ranges:
                    place = from_server(source.lines, span.start)
                    leads.setdefault(place, []).append(to)
        return {place: self._meaning(found) for place, found in leads.items()}

    def meaning(self, source: Source, place: Place) -> Meaning:
        """What the name at a place stands for."""
        key = source.module.path, place
        if key not in self._meanings:
            if self._server.needs_showing:
                self.show(source)
            path = self._checkout.root / source.module.path
            found = self._server.definitions(path, _position(source, place))
            self._meanings[key] = self._meaning(found)
        return self._meanings[key]

    def subclasses(self, owner: Symbol) -> list[Symbol]:
        """The checkout's classes that build on a class directly."""
        ((path, place),) = self._parts(owner)
        found = (
            self._defined(item.uri, item.selection_range)
            for item in self._server.subclasses(path, place)
        )
        return [one for one in found if one is not None and one.kind == "class"]

    def _parts(self, symbol: Symbol) -> list[tuple[Path, Position]]:
        source = self.source_of(symbol)
        path = self._checkout.root / symbol.path
        return [
            (path, _position(source, name_place(one))) for one in source.parts(symbol)
        ]

    def _meaning(self, leads: Collection[Location]) -> Meaning:
        defined = [self._defined(one.uri, one.range) for one in leads]
        symbols = tuple(dict.fromkeys(one for one in defined if one is not None))
        return Meaning(
            symbols,
            is_outside=bool(leads)
            and all(self._inside(one.uri) is None for one in leads),
            is_missing=not leads
            or any(
                lead is None and not self._is_library(one.uri)
                for lead, one in zip(defined, leads, strict=True)
            ),
            # An import that leads nowhere is all there is to answer with where
            # what it is from cannot be found.
            is_known=bool(symbols)
            or (bool(leads) and not any(self._is_import(one) for one in leads)),
        )

    def _defined(self, uri: str, span: Range) -> Symbol | None:
        """The checkout's symbol whose name a range starts at."""
        for source, place in self._places(uri, [span]):
            return source.defined_at(place)
        return None

    def _is_import(self, lead: Location) -> bool:
        return any(
            is_in(source.imported, place)
            for source, place in self._places(lead.uri, [lead.range])
        )

    def _places(
        self, uri: str, spans: Iterable[Range]
    ) -> Iterator[tuple[Source, Place]]:
        """Where some ranges start, if in a file of the checkout that can be read."""
        file = self._inside(uri)
        if file is not None and (source := self.source(file)) is not None:
            for span in spans:
                yield source, from_server(source.lines, span.start)

    def _is_library(self, uri: str) -> bool:
        """Whether a file is none of the checkout's, rather than one left unread."""
        path, checkout = path_of(uri), self._checkout
        return not path.is_relative_to(checkout.root) or not (
            checkout.language.library_directories.isdisjoint(path.parts)
        )

    def _inside(self, uri: str) -> Path | None:
        """A file of the checkout by its relative path; None for any other."""
        path = path_of(uri)
        if not path.is_relative_to(self._checkout.root):
            return None
        relative = path.relative_to(self._checkout.root)
        return relative if relative in self._checkout.files else None


def _position(source: Source, place: Place) -> Position:
    line, column = place
    return to_server(source.lines[line - 1], line, column)

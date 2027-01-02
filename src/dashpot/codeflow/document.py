"""The published shape of a Function Map: the ``dashpot map --json`` document."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Literal, Self

from ..core.pydantic import ObservationModel
from .languages import language_of
from .model import FunctionMap, Link, LinkKind, NotSought, Symbol, SymbolKind

# What outgoing Links leave out: a class that the Focus only names as a type or to
# reach something in it, and a field that it gives a value by keyword.
type OutgoingNotSought = Literal["types", "keywords"]


class SymbolDocument(ObservationModel):
    """One Symbol. Its path is relative to the checkout, and its lines are 1-based."""

    name: str
    kind: SymbolKind
    path: str
    first_line: int
    last_line: int
    # The line its name is on, which decorators can come before.
    name_line: int
    in_tests: bool

    @classmethod
    def of(cls, symbol: Symbol) -> Self:
        """Publish one Symbol."""
        return cls(
            name=symbol.name,
            kind=symbol.kind,
            path=symbol.path.as_posix(),
            first_line=symbol.first_line,
            last_line=symbol.last_line,
            name_line=symbol.name_line,
            in_tests=symbol.in_tests,
        )


class LinkDocument(ObservationModel):
    """One Link, by the Symbol at its other end."""

    kind: LinkKind
    symbol: SymbolDocument
    # Lines of the file of the Symbol that uses the other.
    lines: tuple[int, ...]
    other_lines: tuple[int, ...]
    possible_lines: tuple[int, ...]

    @classmethod
    def of(cls, link: Link, end: Symbol) -> Self:
        """Publish one Link by the end that is not the Focus."""
        return cls(
            kind=link.kind,
            symbol=SymbolDocument.of(end),
            lines=link.lines,
            other_lines=link.other_lines,
            possible_lines=link.possible_lines,
        )


class PassedOverDocument(ObservationModel):
    """The project's own language servers that were not asked, and why not."""

    programs: tuple[str, ...]
    reason: str


class CheckedDocument(ObservationModel):
    """What was looked for, what was not, and what got in the way."""

    server: str
    link_kinds: tuple[LinkKind, ...]
    # What ``incoming`` leaves out, and what ``outgoing`` does.
    not_sought: tuple[NotSought, ...]
    outgoing_not_sought: tuple[OutgoingNotSought, ...]
    # The endings of the files that were searched.
    suffixes: tuple[str, ...]
    server_complaints: tuple[str, ...]
    listing_warnings: tuple[str, ...]
    unread_files: tuple[str, ...]
    server_passed_over: PassedOverDocument | None


class NotListedDocument(ObservationModel):
    """How many uses the Focus makes that no outgoing Link tells of."""

    # Calls of libraries, or of files that are not read.
    outside_calls: int
    # Uses of its own code.
    within: int
    # Calls, and other names, that the server could not say the meaning of.
    unresolved_calls: int
    unresolved_names: int


class FunctionMapDocument(ObservationModel):
    """One Function Map."""

    focus: SymbolDocument
    decorators: tuple[str, ...]
    incoming: tuple[LinkDocument, ...]
    outgoing: tuple[LinkDocument, ...]
    overrides: tuple[SymbolDocument, ...]
    overrides_outside: bool
    overridden_by: tuple[SymbolDocument, ...]
    # Those of classes that build on something the server cannot tell.
    possibly_overridden_by: tuple[SymbolDocument, ...]
    run_unseen: str | None
    not_listed: NotListedDocument
    checked: CheckedDocument

    @classmethod
    def of(cls, found: FunctionMap) -> Self:
        """Publish one Function Map."""
        return cls(
            focus=SymbolDocument.of(found.focus),
            decorators=found.decorators,
            incoming=tuple(LinkDocument.of(one, one.source) for one in found.incoming),
            outgoing=tuple(LinkDocument.of(one, one.target) for one in found.outgoing),
            overrides=_symbols(found.overrides),
            overrides_outside=found.overrides_outside,
            overridden_by=_symbols(found.overridden_by),
            possibly_overridden_by=_symbols(found.possibly_overridden_by),
            run_unseen=found.run_unseen,
            not_listed=NotListedDocument(
                outside_calls=found.outside,
                within=found.within,
                unresolved_calls=found.unresolved,
                unresolved_names=found.unresolved_names,
            ),
            checked=CheckedDocument(
                server=found.checked.server,
                link_kinds=("calls", "writes", "reads", "mentions", "possible"),
                not_sought=found.checked.not_sought,
                outgoing_not_sought=("types", "keywords"),
                suffixes=language_of(found.focus.path).suffixes,
                server_complaints=found.checked.complaints,
                listing_warnings=found.listing_warnings,
                unread_files=_paths(found.unread),
                server_passed_over=PassedOverDocument(
                    programs=passed_over.programs, reason=passed_over.reason
                )
                if (passed_over := found.checked.passed_over)
                else None,
            ),
        )


def _symbols(found: Iterable[Symbol]) -> tuple[SymbolDocument, ...]:
    return tuple(SymbolDocument.of(one) for one in found)


def _paths(found: Iterable[Path]) -> tuple[str, ...]:
    return tuple(one.as_posix() for one in found)

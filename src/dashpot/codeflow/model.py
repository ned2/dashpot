"""The symbols of a checkout's code and the calls between them, in no one language's terms."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ..core.errors import DashpotError

# The name of the code at the top level of a file.
MODULE = "<module>"

SymbolKind = Literal["function", "method", "property", "class", "module"]


class CodeMapError(DashpotError):
    """The Code Map could not be read."""


@dataclass(frozen=True, slots=True)
class Symbol:
    """One named piece of code: where it is defined, and where its name is.

    Lines are 1-based. ``path`` is relative to the checkout's root.
    ``column`` is the 0-based offset of the name in ``name_line``.
    """

    name: str
    kind: SymbolKind
    path: Path
    first_line: int
    last_line: int
    name_line: int
    column: int

    @property
    def place(self) -> str:
        """The file and line of its name, as an editor or a person reads it."""
        return f"{self.path.as_posix()}:{self.name_line}"


@dataclass(frozen=True, slots=True)
class Call:
    """One symbol calling another, with every line of the caller's file where it does."""

    caller: Symbol
    callee: Symbol
    lines: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class FunctionMap:
    """The Focus with the calls in and out of it, and what could not be followed."""

    focus: Symbol
    callers: tuple[Call, ...]
    # In the order the Focus first calls them.
    callees: tuple[Call, ...]
    # The language server that was asked.
    server: str
    # How many calls the Focus makes of libraries, or of files that are not read.
    outside: int = 0
    # How many calls its code makes of itself or of what is defined inside it,
    # other than a function's own call of itself.
    within: int = 0
    # How many calls it makes whose target the server could not say.
    unresolved: int = 0
    # Files that could not be opened, and any that names the Focus, or that it
    # calls into, and could not be parsed.
    unread: tuple[Path, ...] = ()
    # What Git said beside its list of files, which may then lack some.
    listing_warnings: tuple[str, ...] = ()

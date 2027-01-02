"""The symbols of a checkout's code and the links between them, in no one language's terms."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ..core.errors import DashpotError

# The name of the code at the top level of a file.
MODULE = "<module>"

# A ``constant`` is a value at the top level of a file, and a ``field`` one of a
# class or of its objects.
SymbolKind = Literal[
    "function", "method", "property", "class", "constant", "field", "module"
]
# A link has one kind, the first of these that any of its places has. ``mentions``
# names a function or class without calling it, and ``possible`` names what may
# be the target, where the language server cannot tell.
LinkKind = Literal["calls", "writes", "reads", "mentions", "possible"]

# What a Function Map does not show, and so cannot say there is none of:
# - ``unnamed``: a use that does not write the name in code, as by a framework or
#   by a string that holds it.
# - ``declarations``: an import, a list of exported names, or a statement that
#   only says which variable a name is. Each names the Focus and uses it nowhere. So
#   does one that gives a function's or class's name another value.
# - ``by-shape``: a use through a class that the Focus's own class fits without
#   naming it as one it builds on. It is a use of that class's own.
# - ``keywords``: a field given or matched by name, as in ``make(size=1)``, that
#   the server does not list.
# - ``outside-bases``: a use through a class outside the checkout that the Focus's
#   own class builds on, which may have one of the same name.
# - ``parameters``: a parameter with the name of a decorated function, which a
#   framework may fill with what that one gives, where the server knows of none.
NotSought = Literal[
    "unnamed", "declarations", "by-shape", "keywords", "outside-bases", "parameters"
]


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
    # Whether its file is a test's.
    in_tests: bool = False

    @property
    def place(self) -> str:
        """The file and line of its name, as an editor or a person reads it."""
        return f"{self.path.as_posix()}:{self.name_line}"

    @property
    def own_name(self) -> str:
        """Its name without that of the class or function it is in."""
        return self.name.rpartition(".")[2]

    @property
    def is_value(self) -> bool:
        """Whether it is read and set rather than called, as a property is too."""
        return self.kind in ("constant", "field", "property")


@dataclass(frozen=True, slots=True)
class Link:
    """One symbol using another, with the lines of the source's file where it does.

    Two symbols have one link each way at most. A link that ``calls`` may also
    name its target without calling it, and one that ``writes`` may also read it.
    """

    kind: LinkKind
    source: Symbol
    target: Symbol
    # Those of its own kind: where it calls the target, or sets it.
    lines: tuple[int, ...]
    # Where it uses the target in another way, and on no line of ``lines``.
    other_lines: tuple[int, ...] = ()
    # Where it names what may be the target, which the server cannot tell. A
    # ``possible`` link has its places in ``lines`` instead.
    possible_lines: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class PassedOver:
    """The project's own language servers that were not asked, and why not."""

    # Those in the checkout by their paths from its root.
    programs: tuple[str, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class Checked:
    """How the links were looked for, so that finding none is not read as more."""

    # The language server that was asked.
    server: str
    not_sought: tuple[NotSought, ...] = ()
    # What the server said is wrong with the project, which it may know less of.
    complaints: tuple[str, ...] = ()
    passed_over: PassedOver | None = None


@dataclass(frozen=True, slots=True)
class FunctionMap:
    """The Focus with every link in and out of it, and what could not be told."""

    focus: Symbol
    checked: Checked
    # Those outside tests first, then by file and line.
    incoming: tuple[Link, ...] = ()
    # In the order the Focus first does what each says, where a call counts as where
    # it ends, and all else as where it is written. None is ``possible``.
    outgoing: tuple[Link, ...] = ()
    # What decorates the Focus, as written, on one line each.
    decorators: tuple[str, ...] = ()
    # The nearest method or field of each base class that the Focus replaces. A
    # use through a base class is a link of that one, and not of the Focus.
    overrides: tuple[Symbol, ...] = ()
    # Whether the code says that the Focus replaces a method that was not found.
    overrides_outside: bool = False
    # The nearest method or field down each line of subclasses that replaces it.
    overridden_by: tuple[Symbol, ...] = ()
    # Those of classes that build on something the server cannot tell, and so may
    # replace it too.
    possibly_overridden_by: tuple[Symbol, ...] = ()
    # How the language itself may use the Focus, which no search can find.
    run_unseen: str | None = None
    # How many calls the Focus makes of libraries, or of files that are not read.
    outside: int = 0
    # How many uses its code makes of itself or of what is defined inside it,
    # other than a function's own use of itself.
    within: int = 0
    # How many calls it makes whose target the server could not say.
    unresolved: int = 0
    # How many names it reads or sets that the server could not say the meaning of.
    unresolved_names: int = 0
    # Files that could not be opened, and any that has the Focus's name in its
    # text, or that the Focus uses, and could not be parsed.
    unread: tuple[Path, ...] = ()
    # What Git said beside its list of files, which may then lack some.
    listing_warnings: tuple[str, ...] = ()

    @property
    def is_found_used(self) -> bool:
        """Whether anything is known to use the Focus, rather than possibly to."""
        return any(link.kind != "possible" for link in self.incoming)

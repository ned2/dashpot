"""``dashpot map``: which functions call one, and which it calls."""

from __future__ import annotations

import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

from cyclopts import Parameter, validators

from ..codeflow.calls import map_function
from ..codeflow.model import CodeMapError, FunctionMap
from ..core.errors import failure_text
from ..core.git import Git
from ..core.text import counted
from ..core.working_directory import current_directory
from ..core.worktree_paths import enclosing_worktree, repository_worktrees
from .shared import print_lines

# The most digits a line number may have. Python refuses to read one of
# thousands of digits, and no file has a line beyond this.
MAX_LINE_DIGITS = 18


def map_code(
    place: Annotated[
        str, Parameter(help="FILE:LINE, for any line in a function or class")
    ],
    /,
    *,
    print_: Annotated[
        bool,
        Parameter(
            name="--print",
            show_default=False,
            help="print the calls as text, the only way there is so far",
        ),
    ] = False,
    timeout: Annotated[
        float,
        Parameter(
            validator=validators.Number(gt=0, lte=3600),
            help="seconds allowed for each answer of the language server, and for git",
        ),
    ] = 30,
) -> int:
    """Show which functions of a checkout call one, and which it calls.

    Experimental: it may change in any release. It reads Python, with a ty that
    is installed outside the checkout.
    """
    if not print_:
        raise CodeMapError("the Code Map can only be printed so far; add --print")
    file, line = split_place(place)
    root = enclosing_worktree(file.parent, Git(file.parent, timeout))
    if root is None:
        raise CodeMapError(f"{file} is not in a Git checkout")
    if not file.is_relative_to(root):
        # Git's ``core.worktree`` can name a directory anywhere.
        raise CodeMapError(f"git gives {root} as the checkout, and {file} is not in it")
    found = map_function(
        root,
        file.relative_to(root),
        line,
        checkouts=own_checkouts(root, timeout),
        timeout=timeout,
    )
    print_lines(function_map_lines(found))
    return 0


def own_checkouts(root: Path, timeout: float) -> list[Path]:
    """Every Worktree of a Repository, and of each it is a submodule of."""
    git = Git(root, timeout)
    found: list[Path] = []
    at: Path | None = root
    while at is not None:
        found += repository_worktrees(at, git)
        above = git.at(at).text("rev-parse", "--show-superproject-working-tree")
        at = Path(above) if above else None
    return found


def split_place(place: str) -> tuple[Path, int]:
    """The file and line of ``FILE:LINE``."""
    name, _, number = place.rpartition(":")
    if not (name and number.isascii() and number.isdecimal()):
        raise CodeMapError(f"{place} names no line; give it as FILE:LINE")
    number = number.lstrip("0") or "0"
    if len(number) > MAX_LINE_DIGITS:
        raise CodeMapError(f"no file has a line of {len(number)} digits")
    file = Path(name)
    if not file.is_absolute():
        file = current_directory() / file
    try:
        file = file.resolve()
        found = stat.S_ISREG(file.stat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        found = False
    except OSError as exc:
        raise CodeMapError(f"cannot read {name}: {failure_text(exc)}") from exc
    if not found:
        raise CodeMapError(f"no such file: {name}")
    return file, int(number)


def function_map_lines(found: FunctionMap) -> Iterator[str]:
    """A function's calls as the lines ``--print`` shows.

    Finding none is said as what the server found, never as there being none:
    a function can be used in ways that are not looked for yet.
    """
    focus = found.focus
    yield f"{focus.name}  {focus.place}"
    yield ""
    yield (
        f"called by ({len(found.callers)})"
        if found.callers
        else f"{found.server} found no calls of it"
    )
    for call in found.callers:
        lines = ", ".join(str(line) for line in call.lines)
        yield f"  {call.caller.name}  {call.caller.path.as_posix()}:{lines}"
    yield ""
    yield (
        f"calls ({len(found.callees)})"
        if found.callees
        else f"{found.server} found no calls from it to the rest of this checkout"
    )
    for call in found.callees:
        yield f"  {call.callee.name}  {call.callee.place}"
    if (
        found.within
        or found.outside
        or found.unresolved
        or found.unread
        or found.listing_warning
    ):
        yield ""
    if found.within:
        yield f"{counted(found.within, 'call')} of its own code, not listed"
    if found.outside:
        yield (
            f"{counted(found.outside, 'call')} of libraries, or of files that "
            "the Code Map does not read"
        )
    if found.unresolved:
        yield f"{counted(found.unresolved, 'call')} that could not be followed"
    for path in found.unread:
        yield f"could not be read: {path.as_posix()}"
    if found.listing_warning:
        yield f"git may not have listed every file: {found.listing_warning}"
    yield ""
    yield f"Only calls were checked, and only those that {found.server} can tell."
    if focus.kind == "property":
        yield "This is a property: what reads or sets it was not looked for."
    yield (
        "Not looked for: uses as a value or a decorator, calls where the type is "
        "unknown, and calls that the language itself makes."
    )

"""``dashpot map``: what uses one function, class or value, and what it uses."""

from __future__ import annotations

import stat
import sys
from pathlib import Path
from typing import Annotated

from cyclopts import Parameter, validators

from ..codeflow.languages import language_of
from ..codeflow.links import map_function
from ..codeflow.model import CodeMapError
from ..core.git import Git
from ..core.working_directory import current_directory
from ..core.worktree_paths import enclosing_worktree, repository_worktrees
from .map_lines import function_map_lines
from .shared import JsonOutput, print_lines

# The most digits a line number may have. Python refuses to read one of
# thousands of digits, and no file has a line beyond this.
MAX_LINE_DIGITS = 18
# What ``--goto`` exits with where no map is open, so that an editor can tell it
# from a failure.
NO_MAP_EXIT_CODE = 3


def map_code(
    place: Annotated[
        str, Parameter(help="FILE:LINE, for any line of a function, class or value")
    ],
    /,
    *,
    print_: Annotated[
        bool,
        Parameter(
            name="--print",
            show_default=False,
            help="print the links as text",
        ),
    ] = False,
    draw_: Annotated[
        bool,
        Parameter(
            name="--draw",
            show_default=False,
            help="print the map as a picture, callers left and callees right",
        ),
    ] = False,
    json_output: JsonOutput = False,
    goto_: Annotated[
        bool,
        Parameter(
            name="--goto",
            show_default=False,
            help="show it in the map already open on its checkout, as an editor asks "
            "for; exits 3 where none is open",
        ),
    ] = False,
    size: Annotated[
        tuple[int, int] | None,
        Parameter(
            validator=validators.Number(gte=1),
            help="WIDTH HEIGHT that --draw fits its picture to, where it can; "
            "by default the terminal's, or 120 40 without one",
        ),
    ] = None,
    timeout: Annotated[
        float,
        Parameter(
            validator=validators.Number(gt=0, lte=3600),
            help="seconds allowed for each answer of the language server, and for git",
        ),
    ] = 30,
) -> int:
    """Show what in a checkout uses a function, class or value, and what it uses.

    Without an option it opens a map to move over, from one to the next.
    Experimental: it may change in any release. It reads Python, with a ty that
    is installed outside the checkout.
    """
    ways = {
        "--print": print_,
        "--draw": draw_,
        "--json": json_output,
        "--goto": goto_,
    }
    given = [name for name, is_given in ways.items() if is_given]
    if not given and not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise CodeMapError(
            "the map opens in a terminal; without one, add --print, --draw or --json"
        )
    if len(given) > 1:
        raise CodeMapError(f"{' and '.join(given)} cannot be given together")
    if size is not None and not draw_:
        raise CodeMapError("--size is for --draw")
    file, line = split_place(place)
    root = enclosing_worktree(file.parent, Git(file.parent, timeout))
    if root is None:
        raise CodeMapError(f"{file} is not in a Git checkout")
    if not file.is_relative_to(root):
        # Git's ``core.worktree`` can name a directory anywhere.
        raise CodeMapError(f"git gives {root} as the checkout, and {file} is not in it")
    path = file.relative_to(root)
    if goto_:
        return go_to(root, path, line)
    checkouts = own_checkouts(root, timeout)
    if not given:
        # Only an opened map needs Textual (ADR 0190).
        from ..ui.map_app import run_map

        return run_map(root, path, line, checkouts=checkouts, timeout=timeout)
    found = map_function(root, path, line, checkouts=checkouts, timeout=timeout)
    if json_output:
        # Printing text needs none of it (ADR 0190).
        from ..serialization import function_map_document, render_json

        print(render_json(function_map_document(found)))
    elif draw_:
        from .map_picture import drawn_lines

        print_lines(drawn_lines(found, size))
    else:
        print_lines(function_map_lines(found))
    return 0


def go_to(root: Path, path: Path, line: int) -> int:
    """Have the map open on a checkout show a place, and say whether one is open.

    What no map can be of is refused here, where whoever asked is told.
    """
    from ..codeflow.canvas import shown
    from ..codeflow.channel import send_place
    from ..codeflow.reader import symbol_at

    symbol_at(language_of(path).read(root, path), line)
    if send_place(root, path, line):
        return 0
    print(f"dashpot: no map is open on {shown(str(root))}", file=sys.stderr)
    return NO_MAP_EXIT_CODE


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
        raise CodeMapError(f"cannot read {name}: {exc.strerror}") from exc
    if not found:
        raise CodeMapError(f"no such file: {name}")
    return file, int(number)

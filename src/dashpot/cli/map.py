"""``dashpot map``: the links of one Symbol, or every import of a checkout."""

from __future__ import annotations

import stat
import sys
from pathlib import Path
from typing import Annotated

from cyclopts import Parameter, validators

from ..codeflow.git import checkout_git
from ..codeflow.language import Language
from ..codeflow.languages import language_of
from ..codeflow.links import map_function
from ..codeflow.model import CodeMapError
from ..codeflow.programs import Choice, server_for, trust_question
from ..codeflow.trust import keep_answer
from ..core.working_directory import current_directory
from ..core.worktree_paths import enclosing_worktree
from .map_lines import function_map_lines
from .shared import JsonOutput, command_outcome, print_lines
from .trust import ask_at_terminal

# The most digits a line number may have. Python refuses to read one of
# thousands of digits, and no file has a line beyond this.
MAX_LINE_DIGITS = 18
# What ``--goto`` exits with where no map is open, so that an editor can tell it
# from a failure.
NO_MAP_EXIT_CODE = 3


def map_code(
    place: Annotated[
        str | None,
        Parameter(
            help="FILE:LINE, for any line of a function, class or value; a directory, "
            "or nothing, for every import of the checkout; or a file, to open what it "
            "defines"
        ),
    ] = None,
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
            help="print a picture: of the map, callers left and callees right, or of "
            "every import",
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
            help="seconds allowed for each answer of the language server, and for "
            "each run of ruff or git",
        ),
    ] = 30,
) -> int:
    """Show what in a checkout uses a function, class or value, and what it uses.

    Without an option it opens a map to move over, from one to the next. With a
    directory or nothing it starts at how the files of the checkout import each
    other, which needs a ruff of yours, and with a file alone at what that defines.
    Experimental: it may change in any release. It reads Python, with a ty of
    yours. The project's own ty or basedpyright is used once you have said that
    you trust the Repository; `dashpot trust` does so and takes it back.
    """
    ways = {
        "--print": print_,
        "--draw": draw_,
        "--json": json_output,
        "--goto": goto_,
    }
    given = [name for name, is_given in ways.items() if is_given]
    if len(given) > 1:
        raise CodeMapError(f"{' and '.join(given)} cannot be given together")
    if size is not None and not draw_:
        raise CodeMapError("--size is for --draw")

    def choose(language: Language) -> Choice:
        return chosen_server(root, language, timeout)

    directory = named_directory(place)
    if directory is not None:
        if goto_:
            raise CodeMapError("--goto needs a place, as FILE:LINE")
        if given and not draw_:
            raise CodeMapError(
                f"{given[0]} is for a place, as FILE:LINE; imports can be drawn, "
                "with --draw"
            )
        if not given:
            require_terminal("--draw")
        root = checkout_of(directory, timeout)
        if not given:
            # Only an opened map needs Textual (ADR 0190).
            from ..ui.map_app import run_map

            start = directory.relative_to(root)
            return run_map(root, start, None, choose, timeout=timeout)
        # Only a picture needs it (ADR 0190).
        from .map_imports import draw_import_map

        lines = draw_import_map(
            root,
            None if place is None else directory.relative_to(root),
            timeout=timeout,
            size=size,
        )
        print_lines(lines)
        return 0
    assert place is not None
    name, line = split_place(place)
    if line is None:
        refuse_bad_line(place)
    if not given:
        ways_out = "--print, --draw or --json"
        # None of them is for a whole file.
        has_line = line is not None
        require_terminal(
            ways_out if has_line else f"a line, as FILE:LINE, and {ways_out}"
        )
    if line is None and given:
        raise CodeMapError(f"{place} names no line; give it as FILE:LINE")
    file = file_named(name)
    root = checkout_of(file, timeout)
    path = file.relative_to(root)
    if not given:
        # Only an opened map needs Textual (ADR 0190).
        from ..ui.map_app import run_map

        return run_map(root, path, line, choose, timeout=timeout)
    assert line is not None
    if goto_:
        return go_to(root, path, line)
    found = map_function(root, path, line, choose, timeout=timeout)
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


def require_terminal(others: str) -> None:
    """Refuse to open a map where there is no terminal to show it in."""
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise CodeMapError(f"the map opens in a terminal; without one, add {others}")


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


def chosen_server(root: Path, language: Language, timeout: float) -> Choice:
    """The language server for a checkout, asking about trust if none may run without.

    Nothing is asked where no one is at a terminal to answer.
    """
    choice = server_for(root, language, timeout)
    # A program can need the trust of more than one Repository.
    while choice.can_ask and choice.untrusted is not None:
        answer = ask_at_terminal(trust_question(choice))
        if answer is None:
            break
        with command_outcome("map") as outcome:
            git = checkout_git(choice.untrusted, timeout)
            outcome.target_path = keep_answer(choice.untrusted, git, is_trusted=answer)
            outcome.action = "trusted" if answer else "not-trusted"
        choice = server_for(root, language, timeout)
    return choice


def named_directory(place: str | None) -> Path | None:
    """The directory a place names, the working one for none; ``None`` for a file."""
    directory = current_directory()
    if place is not None:
        directory /= place
    try:
        return directory.resolve() if directory.is_dir() else None
    except OSError:
        return None


def checkout_of(path: Path, timeout: float) -> Path:
    """The root of the checkout that holds a file or directory."""
    start = path if path.is_dir() else path.parent
    root = enclosing_worktree(start, checkout_git(start, timeout))
    if root is None:
        raise CodeMapError(f"{path} is not in a Git checkout")
    if not path.is_relative_to(root):
        # Git's ``core.worktree`` can name a directory anywhere.
        raise CodeMapError(f"git gives {root} as the checkout, and {path} is not in it")
    return root


def split_place(place: str) -> tuple[str, int | None]:
    """The file and line of ``FILE:LINE``, or what names a file alone and no line."""
    name, _, number = place.rpartition(":")
    if not (name and number.isascii() and number.isdecimal()):
        return place, None
    number = number.lstrip("0") or "0"
    if len(number) > MAX_LINE_DIGITS:
        raise CodeMapError(f"no file has a line of {len(number)} digits")
    return name, int(number)


def refuse_bad_line(place: str) -> None:
    """Say that what follows a file's name is no line, unless a file has that name too."""
    name, _, number = place.rpartition(":")
    if not (name and number) or is_file(place) or not is_file(name):
        return
    raise CodeMapError(f"{number} is not a line number; give it as FILE:LINE")


def is_file(name: str) -> bool:
    """Whether a name is that of a file that can be looked at."""
    try:
        file_named(name)
    except CodeMapError:
        return False
    return True


def file_named(name: str) -> Path:
    """The file of a name, wherever links lead, or an error that there is none."""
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
    return file

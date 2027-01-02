"""Find a program a person installed, and never one a checkout brought with it."""

from __future__ import annotations

import os
import shutil
from collections.abc import Collection, Iterator
from pathlib import Path

from .language import ServerProgram
from .model import CodeMapError


def find_program(
    name: str, checkouts: Collection[Path]
) -> tuple[str | None, str | None]:
    """A program on ``PATH`` from outside some checkouts, and one passed over for it.

    A program in a checkout is whatever the checkout makes it, so running one
    would let a Repository that was only to be looked at run its own code. An
    activated ``.venv`` puts just such a program on ``PATH``. A link inside a
    checkout is the checkout's too, wherever it leads.
    """
    passed_over = None
    for entry in os.get_exec_path():
        directory = Path(entry or ".").absolute()
        found = shutil.which(name, path=str(directory))
        if found is None:
            continue
        if any(one.is_relative_to(own) for one in _trail(found) for own in checkouts):
            passed_over = passed_over or found
            continue
        return found, passed_over
    return None, passed_over


def find_server(wanted: ServerProgram, checkouts: Collection[Path]) -> tuple[str, ...]:
    """The command of a language server on ``PATH``, from outside some checkouts."""
    found, passed_over = find_program(wanted.name, checkouts)
    if found is not None:
        return found, *wanted.arguments
    advice = f"install it with `{wanted.install}`"
    if passed_over is None:
        raise CodeMapError(f"{wanted.name} is not on PATH; {advice}")
    raise CodeMapError(
        f"the only {wanted.name} on PATH is the project's own, {passed_over}, which "
        f"the Code Map does not run yet; {advice}"
    )


def _trail(path: str) -> Iterator[Path]:
    """Every place passed on the way to a file that exists, each link's included."""
    here = Path("/")
    ahead = list(reversed(Path(path).parts[1:]))
    while ahead:
        part = ahead.pop()
        if part == "..":
            here = here.parent
            continue
        step = here / part
        yield step
        if step.is_symlink():
            target = step.readlink()
            here = Path("/") if target.is_absolute() else here
            ahead += reversed(
                target.parts[1:] if target.is_absolute() else target.parts
            )
        else:
            here = step

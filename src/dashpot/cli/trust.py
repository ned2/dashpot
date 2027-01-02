"""``dashpot trust``: which Repositories' own code the Code Map may run."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

from cyclopts import App, Parameter

from ..codeflow.git import checkout_git
from ..codeflow.places import shown_path
from ..codeflow.trust import (
    KeptAnswer,
    TrustError,
    keep_answer,
    kept_answers,
    take_back,
)
from ..core.working_directory import current_directory
from ..core.worktree_paths import enclosing_worktree
from .shared import command_outcome, print_lines

trust = App(
    name="trust",
    help="Say which Repositories' own code the Code Map may run.",
)


@trust.command(name="add")
def trust_add(
    checkout: Annotated[
        Path | None,
        Parameter(help="a checkout of the Repository; by default the one you are in"),
    ] = None,
    /,
) -> int:
    """Trust a Repository, so that the Code Map may run its own programs.

    That covers every Worktree of it and every Branch, a stranger's that you
    check out included. The answer is kept in your own state directory, and
    nothing in the Repository changes.
    """
    with command_outcome("trust add") as outcome:
        path = _given(checkout)
        root = enclosing_worktree(path, checkout_git(path)) if path.is_dir() else None
        if root is None:
            raise TrustError(f"{path} is not in a Git checkout")
        outcome.target_path = keep_answer(root, checkout_git(root), is_trusted=True)
        outcome.action = "trusted"
    print_lines(
        [
            f"Trusted the Repository at {shown_path(root)}.",
            "The Code Map may now run the language servers that the project has, or "
            "has later, and any of yours that runs the project's code. That covers "
            "all its Worktrees and every Branch, a stranger's that you check out "
            "included. `dashpot trust remove` takes it back.",
        ]
    )
    return 0


@trust.command(name="remove")
def trust_remove(
    checkout: Annotated[
        Path | None,
        Parameter(
            help=(
                "a checkout of the Repository, or where the one the answer was given "
                "in was; by default the one you are in"
            )
        ),
    ] = None,
    /,
) -> int:
    """Take back the answer given for a Repository, whether yes or no.

    The Code Map then asks again when it needs to.
    """
    with command_outcome("trust remove") as outcome:
        path = _given(checkout)
        forgotten = take_back(path, checkout_git(path))
        outcome.action = "no-answer" if forgotten is None else "forgotten"
        outcome.target_path = forgotten
    if forgotten is None:
        print(f"There is no answer on trusting the Repository at {shown_path(path)}.")
    else:
        print(f"Forgot the answer on trusting {shown_path(forgotten)}.")
    return 0


@trust.command(name="list")
def trust_list() -> int:
    """List each Repository you have said to trust, or not to."""
    answers = list(kept_answers())
    print_lines(map(_answer_line, answers) if answers else ["No answers on trust."])
    return 0


def _given(path: Path | None) -> Path:
    return (current_directory() / (path or ".")).resolve()


def _answer_line(kept: KeptAnswer) -> str:
    if kept.record is None:
        return f"no trust     {kept.path}: it {kept.problem}"
    word = "trusted    " if kept.record.is_trusted else "not trusted"
    day = kept.record.answered_at[:10]
    directory, checkout = map(
        shown_path, (kept.record.git_directory, kept.record.checkout)
    )
    return f"{word}  {directory}  said on {day} in {checkout}"


def ask_at_terminal(question: str) -> bool | None:
    """Put a question to whoever is at the terminal; ``None`` if there is no answer.

    Only a yes or a no that is typed is one. What is asked goes to standard
    error, so that it is seen where the output goes elsewhere.
    """
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        return None
    print(f"{question} [y/n] ", end="", file=sys.stderr, flush=True)
    typed = sys.stdin.readline().strip().lower()
    return {"y": True, "yes": True, "n": False, "no": False}.get(typed)

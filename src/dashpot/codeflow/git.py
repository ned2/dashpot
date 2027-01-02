"""Git for a checkout that may not be trusted, running no program of the checkout's."""

from __future__ import annotations

import os
import shutil
from collections.abc import Sequence
from pathlib import Path

from ..core.commands import CommandResult
from ..core.git import LOCAL_GIT_TIMEOUT, Git, git_runner
from ..core.working_directory import current_directory
from ..core.worktree_paths import enclosing_worktree, repository_worktrees
from .languages import LANGUAGES
from .model import CodeMapError
from .places import (
    checkouts_around,
    owners_of,
    search_path,
    shown_path,
    without_home,
)


def checkout_git(place: Path, timeout: float = LOCAL_GIT_TIMEOUT) -> Git:
    """Git for what is at a place, which is asked before anything there is trusted.

    It is never one that a checkout around the place holds. A Repository's own
    configuration can name a program that tells Git which files have changed, and
    Git would run it to list them. To say which Repository a submodule is in, it
    would run that one's.
    """
    checkouts = checkouts_around(place)
    root = next(iter(checkouts), place)
    path = search_path(root, checkouts, LANGUAGES)
    if shutil.which("git", path=path) is None and (own := shutil.which("git")):
        found = current_directory() / own
        why = (
            "is the project's own"
            if owners_of(found, root, checkouts, LANGUAGES)
            else f"is in a directory with {os.pathsep!r} in its name"
        )
        raise CodeMapError(
            f"no git on PATH can be run here: "
            f"{shown_path(found)} {why}; put another on PATH"
        )
    run = git_runner({"PATH": path})

    def unwatched(args: Sequence[str], cwd: Path, limit: float) -> CommandResult:
        git, *asked = args
        return run([git, "-c", "core.fsmonitor=false", *asked], cwd, limit)

    return Git(place, timeout, unwatched)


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


def project_checkouts(root: Path, git: Git) -> list[Path]:
    """Every checkout whose programs are a project's own rather than the person's.

    They are each Worktree of the Repository and of those it is a submodule of,
    and any checkout that it is inside.
    """
    found = [root]
    at: Path | None = root
    while at is not None:
        found += repository_worktrees(at, git)
        above = git.at(at).text("rev-parse", "--show-superproject-working-tree")
        at = Path(above) if above else None
    return without_home(dict.fromkeys(found + checkouts_around(root)))

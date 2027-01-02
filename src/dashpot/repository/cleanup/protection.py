"""Name the checkouts a Cleanup never removes, and block a Worktree that holds one.

A Worktree holds a checkout that is the Worktree or lies inside it, and one
whose Repository does.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable, Sequence
from pathlib import Path

from ...core.git import Git, GitError, git_directory
from ...core.working_directory import current_directory
from ...core.worktree_paths import is_within, worktree_root
from .obstacles import PROTECTED_DETAIL, LocatedWorktree
from .targets import CleanupBlocker


def protected_checkouts(anchors: Iterable[Path], *, timeout: float) -> list[Path]:
    """The checkout Dashpot runs from, its Worktree root, and each Repository Anchor.

    ``anchors`` are the Repository Anchors the caller knows of: the
    dashboard's observed Project's, or for a Cleanup command every anchor
    of the Workspace inventory. Each is taken at its Worktree root; one
    that is gone or not a Repository still names a path no Cleanup should
    touch. Removing any of them takes the observer's own ground away, so
    the preview blocks it, and a Worktree that it or its Repository lies
    inside, as ``protected`` (``assess_protected_checkouts``). Every call asks
    Git, so the dashboard calls it off the event loop; ``timeout`` bounds each
    command, a read also where a Cleanup is performed.
    """
    current = current_directory()
    git = Git(current, timeout)
    protected = [current]
    with contextlib.suppress(GitError):
        protected.append(worktree_root(current, git))
    for anchor in anchors:
        try:
            protected.append(worktree_root(anchor, git))
        except (OSError, GitError):
            protected.append(anchor.resolve())
    return list(dict.fromkeys(protected))


def assess_protected_checkouts(
    located: LocatedWorktree, protected: Sequence[Path]
) -> list[CleanupBlocker]:
    """The ``protected`` blockers of a Worktree that is, or holds, a protected checkout.

    Removing a Worktree deletes its directory recursively, and an independent
    clone inside it shows at most as an ignored path, which no check of the
    Worktree looks into (ADR 0283). Paths are compared where they really are,
    by whole components. Only the outermost is named, since whatever lies
    inside it goes wherever it goes: a working directory beneath a checkout is
    that checkout's. One inside whose directory is gone loses nothing. The
    main Worktree is never removable, and may hold others by design, so it
    answers only for itself.

    A checkout outside is blocked for too where its Repository lies inside, as
    a linked Worktree's or a Git directory kept apart may (ADR 0309).
    """
    checkouts = {candidate.expanduser().resolve() for candidate in protected}
    inside = {path for path in checkouts if is_within(path, located.path)}
    if located.path in inside:
        return [CleanupBlocker(kind="protected", detail=PROTECTED_DETAIL)]
    if located.role == "main":
        return []
    return [
        CleanupBlocker(
            kind="protected",
            detail=f"{path} is inside this Worktree, and removing this Worktree "
            f"would delete it: it is the checkout Dashpot runs from or a "
            f"configured Repository Anchor, so move it out first",
        )
        for path in sorted(inside)
        if inside.isdisjoint(path.parents) and not _gone(path)
    ] + _assess_protected_repositories(located.path, checkouts - inside)


def _assess_protected_repositories(
    worktree: Path, outside: Iterable[Path]
) -> list[CleanupBlocker]:
    """The blockers of a Worktree that holds the Repository of a checkout outside it.

    Removing it would take every commit that only that Repository has, and
    leave the checkout no Git checkout. Where the files cannot say which
    Repository is a checkout's, that blocks too. A checkout beneath another
    one of the same Repository is not named again.
    """
    blockers: list[CleanupBlocker] = []
    named: dict[Path, Path | None] = {}
    for path in sorted(outside):
        reason = ""
        try:
            repository = _shared_git_directory(path)
            if repository is None or not is_within(repository, worktree):
                continue
        except (OSError, ValueError) as exc:
            repository, reason = None, str(exc)
        if any(named.get(parent, path) == repository for parent in path.parents):
            continue
        named[path] = repository
        role = "the checkout Dashpot runs from or a configured Repository Anchor"
        if repository is None:
            detail = (
                f"cannot tell whether the Repository of {path} is inside this "
                f"Worktree, where removing this Worktree would delete it: "
                f"{reason}. {path} is {role}, so make its Git directory "
                f"readable first"
            )
        else:
            detail = (
                f"the Repository of {path} is inside this Worktree, at "
                f"{repository}, and removing this Worktree would delete it: "
                f"{path} is {role}, so move its Repository out first"
            )
        blockers.append(CleanupBlocker(kind="protected", detail=detail))
    return blockers


def _shared_git_directory(checkout: Path) -> Path | None:
    """The Git directory all Worktrees of a checkout's Repository share, by its files.

    The files answer where Git refuses, such as in a checkout another user
    owns. ``None`` is a checkout that leads to no Repository: it or its Git
    directory is gone, or it is in none. What cannot be read raises
    ``OSError`` or ``ValueError``.
    """
    if _gone(checkout):
        return None
    for directory in (checkout, *checkout.parents):
        dot_git = directory / ".git"
        try:
            dot_git.stat()
        except (FileNotFoundError, NotADirectoryError):
            continue
        # Git passes over a directory that is no Git directory, and looks on.
        if dot_git.is_dir() and _gone(dot_git / "HEAD"):
            continue
        own = git_directory(directory)
        if own is None:
            raise ValueError(f"{dot_git} names no Git directory")
        own = own.resolve()
        try:
            shared = (own / (own / "commondir").read_text().strip()).resolve()
        except (FileNotFoundError, NotADirectoryError):
            # Only a linked Worktree's has one. Git may have pruned that
            # directory while the Repository around it is still there.
            around = own.parent.parent
            pruned = own.parent.name == "worktrees" and _gone(own)
            shared = around if pruned and not _gone(around / "HEAD") else own
        return None if _gone(shared) else shared
    return None


def _gone(path: Path) -> bool:
    """Whether nothing is at ``path``; what cannot be told is taken to be there."""
    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        pass
    return False

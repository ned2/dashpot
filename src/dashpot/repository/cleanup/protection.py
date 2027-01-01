"""Name the checkouts a Cleanup never removes, and block a Worktree that is or holds one."""

from __future__ import annotations

import contextlib
from collections.abc import Iterable, Sequence
from pathlib import Path

from ...core.git import Git, GitError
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
    the preview blocks it, and a Worktree it lies inside, as ``protected``
    (``assess_protected_checkouts``). Every call asks Git, so the
    dashboard calls it off the event loop; ``timeout`` bounds each command, a
    read also where a Cleanup is performed.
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
    """
    inside = {
        path
        for path in (candidate.expanduser().resolve() for candidate in protected)
        if is_within(path, located.path)
    }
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
    ]


def _gone(path: Path) -> bool:
    """Whether nothing is at ``path``; what cannot be told is taken to be there."""
    try:
        path.lstat()
    except (FileNotFoundError, NotADirectoryError):
        return True
    except OSError:
        pass
    return False

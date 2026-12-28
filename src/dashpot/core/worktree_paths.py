"""Locate paths within the Worktree topology of a Git Repository."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .git import Git, GitError


@dataclass(frozen=True, slots=True)
class LinkedWorktree:
    """A linked Worktree, and the main working tree of its Repository."""

    worktree: Path
    # None when the Repository is bare: every checkout is then a linked
    # Worktree and there is no main working tree.
    main_worktree: Path | None


def worktree_root(path: Path, git: Git | None = None) -> Path:
    """Return the current Git Worktree root containing a path."""
    adapter = git if git is not None else Git(path)
    return Path(adapter.at(path).text("rev-parse", "--show-toplevel")).resolve()


def repository_worktrees(
    root: Path, *, timeout: float = 5, git: Git | None = None
) -> list[Path]:
    """List every Worktree of the Git Repository one Worktree belongs to.

    Git reports the main working tree first and every linked one after it;
    a bare entry is not a Worktree. Independent clones are not reached
    ([ADR 0003](../../../docs/adr/0003-prefer-project-local-dashpot-state.md)).
    """
    return worktree_paths(worktree_records(root, timeout=timeout, git=git))


def worktree_paths(records: Iterable[Mapping[str, str]]) -> list[Path]:
    """Resolve every Worktree among Git's records; a bare entry is none."""
    return [
        Path(record["worktree"]).resolve()
        for record in records
        if record.get("worktree") and "bare" not in record
    ]


def worktree_records(
    root: Path, *, timeout: float = 5, git: Git | None = None
) -> list[dict[str, str]]:
    """Every record of ``git worktree list`` at ``root``, main working tree first.

    ``timeout`` applies only when no adapter is given; a supplied ``git``
    keeps its own.
    """
    adapter = git if git is not None else Git(root, timeout)
    return adapter.at(root).worktree_records()


def main_worktree(records: Sequence[Mapping[str, str]], git: Git) -> Path:
    """Return the Repository's main working tree, from Git's listing of its Worktrees.

    What belongs to the Repository rather than to one checkout — the default
    Worktree Root, the environment a hook binding may live in — anchors here,
    never on the linked Worktree a command happens to run in. Git lists the
    main working tree first, but for a submodule it lists the Git directory
    there, inside the outer Repository's own, so it is asked which checkout
    that belongs to; raises ``GitError`` when it cannot be asked. A bare
    Repository has no main working tree; its first record is the bare
    directory, and a caller that must tell the two apart reads its ``bare``
    key.
    """
    # The first record always exists: it stands for the Repository itself,
    # whatever its linked Worktrees.
    first = Path(records[0]["worktree"]).resolve()
    if "bare" in records[0] or not first.is_dir():
        return first
    checkout = git.at(first).maybe("rev-parse", "--show-toplevel")
    # Git answers no in a Git directory kept apart by ``--separate-git-dir``,
    # which does not record its checkout: what Git lists is all there is.
    return first if checkout is None else Path(checkout).resolve()


def linked_worktree(path: Path) -> LinkedWorktree | None:
    """The linked Worktree containing a path, or ``None`` when none is known to.

    A path in the main working tree, or outside any Git working tree, is in
    none. When Git cannot answer, ``None`` too: a caller says something more
    about a linked Worktree, and never waits on Git to prove a negative.
    """
    try:
        root = worktree_root(path)
        records = worktree_records(root)
        # Every record after the first is a linked Worktree. Differing from
        # the first does not make a checkout one: a submodule's first record
        # is its Git directory, and its checkout is listed nowhere.
        if root not in worktree_paths(records[1:]):
            return None
        main = None if "bare" in records[0] else main_worktree(records, Git(root))
    except GitError:
        return None
    return LinkedWorktree(worktree=root, main_worktree=main)


def is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False


def same_path(candidate: Path, expected: Path) -> bool:
    """Tell whether two paths name one place; a persisted path may not resolve."""
    try:
        return candidate.resolve() == expected.resolve()
    except (OSError, ValueError):
        return False

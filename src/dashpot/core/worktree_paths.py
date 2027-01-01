"""Locate paths within the Worktree topology of a Git Repository."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .git import Git, GitError, git_directory, is_git_directory
from .state_paths import may_hold_repository


@dataclass(frozen=True, slots=True)
class LinkedWorktree:
    """A linked Worktree, and the main working tree of its Repository."""

    worktree: Path
    # None when the Repository is bare: every checkout is then a linked
    # Worktree and there is no main working tree.
    main_worktree: Path | None


def worktree_root(path: Path, git: Git) -> Path:
    """Return the current Git Worktree root containing a path.

    ``git`` has no default here or below, so that each caller chooses its
    limit: the command's ``--timeout``, or
    :data:`~dashpot.core.git.LOCAL_GIT_TIMEOUT` where the command takes none.
    """
    return Path(git.at(path).text("rev-parse", "--show-toplevel")).resolve()


def enclosing_worktree(path: Path, git: Git) -> Path | None:
    """The Git Worktree root containing a path, or ``None`` where there is none.

    There is none outside every Repository, in a bare one, and inside a Git
    directory. A Git that could not be run, did not answer in time, or refuses
    the checkout is a :class:`GitError`. Git exits alike for a refusal and for
    no Repository, and its words can be translated, so the files it searched
    tell the two apart
    ([ADR 0286](../../../docs/adr/0286-tell-a-git-failure-from-no-repository-by-the-files-git-searched.md)).
    """
    try:
        return worktree_root(path, git)
    except GitError as exc:
        # Without an exit status Git never answered, so nothing is known.
        if exc.returncode is None:
            raise
        if not may_hold_repository(path):
            return None
        if git.at(path).maybe("rev-parse", "--is-inside-work-tree") == "false":
            return None
        raise


def repository_worktrees(root: Path, git: Git) -> list[Path]:
    """List every Worktree of the Git Repository one Worktree belongs to.

    The main working tree comes first and every linked one after it; a bare
    entry is not a Worktree. Independent clones are not reached
    ([ADR 0003](../../../docs/adr/0003-prefer-project-local-dashpot-state.md)).
    A Git directory kept apart by ``--separate-git-dir`` does not record its
    checkout unless a person sets ``core.worktree``, so that is listed only
    when ``root`` is it; from a linked Worktree the Git directory stands in
    its place.
    """
    return worktree_paths(git.at(root).worktree_records(root))


def worktree_paths(records: Iterable[Mapping[str, str]]) -> list[Path]:
    """Resolve every Worktree among Git's records; a bare entry is none."""
    return [
        Path(record["worktree"]).resolve()
        for record in records
        if record.get("worktree") and "bare" not in record
    ]


def worktree_records(root: Path, git: Git) -> list[dict[str, str]]:
    """Every record of ``git worktree list`` at ``root``, main working tree first.

    It does not say that ``root`` may be the checkout of a Git directory kept
    apart, so that :func:`main_worktree` gives every checkout one answer.
    """
    return git.at(root).worktree_records()


def main_worktree(records: Sequence[Mapping[str, str]]) -> Path:
    """Return the Repository's main working tree, from Git's listing of its Worktrees.

    What belongs to the Repository rather than to one checkout — the default
    Worktree Root, the environment a hook binding may live in — anchors here,
    never on the linked Worktree a command happens to run in. A Git directory
    kept apart by ``--separate-git-dir`` stands for the checkout it does not
    record, so that every checkout gets one answer. A bare Repository has no
    main working tree; its first record is the bare directory, and a caller
    that must tell the two apart reads its ``bare`` key. Where only a checkout
    will do, :func:`main_working_tree` finds it.
    """
    # The first record always exists: it stands for the Repository itself,
    # whatever its linked Worktrees.
    return Path(records[0]["worktree"]).resolve()


def main_working_tree(root: Path, git: Git) -> Path | None:
    """The main working tree of the Repository that has ``root`` as a Worktree.

    ``None`` where Git can name none: a bare Repository has none, and a Git
    directory apart from its checkout may not record it, as
    ``--separate-git-dir`` leaves it. A checkout that is recorded and gone is a
    :class:`GitError`, as is a failure to ask. A main working tree answers for
    itself with no Git command: only a linked Worktree's own Git directory
    holds a ``commondir``.
    """
    own = git_directory(root)
    if own is None or (own.is_dir() and not (own / "commondir").is_file()):
        return root
    first = git.at(root).worktree_records()[0]
    listed = Path(first["worktree"])
    if "bare" in first:
        return None
    if not is_git_directory(listed):
        return listed.resolve()
    question = ("config", "--get", "core.worktree")
    recorded = git.at(listed).run(*question)
    # Exit 1 alone means unset.
    if recorded.returncode == 1:
        return None
    # A submodule's is relative to its Git directory, where Git does not run
    # once the checkout is gone, so the linked Worktree is asked for the path.
    path = git.at(root).maybe(*question)
    raise GitError(
        question,
        listed,
        returncode=recorded.returncode,
        stderr=recorded.stderr,
        detail=f"the main checkout that {listed} records is gone, or is no "
        f"longer its checkout: "
        f"{(listed / path).resolve() if path else recorded.stderr.strip()}",
    )


def linked_worktree(path: Path, git: Git) -> LinkedWorktree | None:
    """The linked Worktree containing a path, or ``None`` when none is known to.

    A path in the main working tree, or outside any Git working tree, is in
    none. When Git cannot answer, ``None`` too: a caller says something more
    about a linked Worktree, and never waits on Git to prove a negative.
    """
    try:
        root = worktree_root(path, git)
        records = worktree_records(root, git)
        # Every record after the first is a linked Worktree. Differing from
        # the first does not make a checkout one: where the Git directory is
        # kept apart, the first record is it, and the checkout is listed nowhere.
        if root not in worktree_paths(records[1:]):
            return None
        main = None if "bare" in records[0] else main_worktree(records)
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

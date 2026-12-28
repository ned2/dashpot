"""Which linked Worktree holds a path, over real Repositories."""

from __future__ import annotations

from pathlib import Path

import pytest

from dashpot.core.commands import CommandError
from dashpot.core.git import Git, GitError
from dashpot.core.worktree_paths import (
    LinkedWorktree,
    linked_worktree,
    main_worktree,
    worktree_records,
)
from factories import add_submodule, git, init_repository


def committed_repository(root: Path) -> Path:
    init_repository(root)
    git(root, "commit", "-q", "--allow-empty", "-m", "first")
    return root.resolve()


def main_of(checkout: Path) -> Path:
    """The main working tree a command run in ``checkout`` finds."""
    return main_worktree(worktree_records(checkout), Git(checkout))


def test_a_path_inside_a_linked_worktree_names_it_and_the_main_one(tmp_path):
    main = committed_repository(tmp_path / "repo")
    linked = tmp_path / "linked"
    git(main, "worktree", "add", "-q", "-b", "topic", str(linked))
    (linked / "nested").mkdir()

    assert linked_worktree(linked / "nested") == LinkedWorktree(linked.resolve(), main)
    assert linked_worktree(main) is None
    assert main_of(main) == main_of(linked) == main


def test_a_bare_repository_has_no_main_working_tree_to_name(tmp_path):
    source = committed_repository(tmp_path / "source")
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(source), str(bare))
    linked = tmp_path / "linked"
    git(bare, "worktree", "add", "-q", "-b", "topic", str(linked))

    assert linked_worktree(linked) == LinkedWorktree(linked.resolve(), None)
    # The bare directory stands in for the main working tree there is not.
    assert main_of(linked) == bare.resolve()


def test_a_submodules_checkout_is_its_main_working_tree(tmp_path):
    source = committed_repository(tmp_path / "source")
    outer = committed_repository(tmp_path / "outer")
    nested = add_submodule(outer, source, "nested")
    linked = tmp_path / "linked"
    git(nested, "worktree", "add", "-q", "-b", "topic", str(linked))
    # What makes a submodule different: Git lists its Git directory first.
    assert worktree_records(nested)[0]["worktree"] == str(
        outer / ".git" / "modules" / "nested"
    )

    assert linked_worktree(nested) is None
    assert linked_worktree(linked) == LinkedWorktree(linked.resolve(), nested)
    assert main_of(nested) == main_of(linked) == nested


def test_a_checkout_with_a_separate_git_directory_is_not_a_linked_worktree(tmp_path):
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    apart = tmp_path / "apart.git"
    git(checkout, "init", "-q", "--separate-git-dir", str(apart))

    assert linked_worktree(checkout) is None
    # Git records nowhere which checkout this Git directory belongs to.
    assert main_of(checkout) == apart.resolve()


def test_a_git_that_cannot_be_asked_is_not_taken_for_an_answer(tmp_path):
    source = committed_repository(tmp_path / "source")
    nested = add_submodule(committed_repository(tmp_path / "outer"), source, "nested")

    def timing_out(args, _root, timeout):
        raise CommandError(f"{args[0]} timed out after {timeout}s")

    with pytest.raises(GitError, match="timed out"):
        main_worktree(worktree_records(nested), Git(nested, runner=timing_out))


def test_a_missing_main_working_tree_is_still_the_one_git_lists(tmp_path):
    missing = tmp_path / "missing"

    assert main_worktree([{"worktree": str(missing)}], Git(tmp_path)) == missing


@pytest.mark.parametrize("name", ["outside", "missing"])
def test_a_path_git_cannot_place_is_in_no_linked_worktree(tmp_path, name):
    (tmp_path / "outside").mkdir()

    assert linked_worktree(tmp_path / name) is None

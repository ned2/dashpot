"""Which linked Worktree holds a path, over real Repositories."""

from __future__ import annotations

from pathlib import Path

import pytest

from dashpot.core.worktree_paths import LinkedWorktree, linked_worktree
from factories import git, init_repository


def committed_repository(root: Path) -> Path:
    init_repository(root)
    git(root, "commit", "-q", "--allow-empty", "-m", "first")
    return root.resolve()


def test_a_path_inside_a_linked_worktree_names_it_and_the_main_one(tmp_path):
    main = committed_repository(tmp_path / "repo")
    linked = tmp_path / "linked"
    git(main, "worktree", "add", "-q", "-b", "topic", str(linked))
    (linked / "nested").mkdir()

    assert linked_worktree(linked / "nested") == LinkedWorktree(
        linked.resolve(), main, listed=True
    )
    assert linked_worktree(main) is None


def test_a_bare_repository_has_no_main_working_tree_to_name(tmp_path):
    source = committed_repository(tmp_path / "source")
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(source), str(bare))
    linked = tmp_path / "linked"
    git(bare, "worktree", "add", "-q", "-b", "topic", str(linked))

    assert linked_worktree(linked) == LinkedWorktree(
        linked.resolve(), None, listed=True
    )


@pytest.mark.parametrize("name", ["outside", "missing"])
def test_a_path_git_cannot_place_is_in_no_linked_worktree(tmp_path, name):
    (tmp_path / "outside").mkdir()

    assert linked_worktree(tmp_path / name) is None

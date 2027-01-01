"""Which linked Worktree holds a path, over real Repositories."""

from __future__ import annotations

from pathlib import Path

import pytest

from dashpot.core.commands import CommandError, run_command
from dashpot.core.git import Git, GitError
from dashpot.core.worktree_paths import (
    LinkedWorktree,
    linked_worktree,
    main_working_tree,
    main_worktree,
    repository_worktrees,
    worktree_records,
    worktree_root,
)
from factories import add_submodule, git, init_repository, keep_git_directory_apart


def committed_repository(root: Path) -> Path:
    init_repository(root)
    git(root, "commit", "-q", "--allow-empty", "-m", "first")
    return root.resolve()


def main_of(checkout: Path) -> Path:
    """The main working tree a command run in ``checkout`` finds."""
    return main_worktree(worktree_records(checkout, Git(checkout)))


def test_a_path_inside_a_linked_worktree_names_it_and_the_main_one(tmp_path):
    main = committed_repository(tmp_path / "repo")
    linked = tmp_path / "linked"
    git(main, "worktree", "add", "-q", "-b", "topic", str(linked))
    (linked / "nested").mkdir()

    assert linked_worktree(linked / "nested", Git(tmp_path)) == LinkedWorktree(
        linked.resolve(), main
    )
    assert linked_worktree(main, Git(tmp_path)) is None
    assert main_of(main) == main_of(linked) == main


def test_a_bare_repository_has_no_main_working_tree_to_name(tmp_path):
    source = committed_repository(tmp_path / "source")
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(source), str(bare))
    linked = tmp_path / "linked"
    git(bare, "worktree", "add", "-q", "-b", "topic", str(linked))

    assert linked_worktree(linked, Git(tmp_path)) == LinkedWorktree(
        linked.resolve(), None
    )
    # The bare directory stands in for the main working tree there is not.
    assert main_of(linked) == bare.resolve()


def test_a_submodules_checkout_is_its_main_working_tree(tmp_path):
    source = committed_repository(tmp_path / "source")
    outer = committed_repository(tmp_path / "outer")
    nested = add_submodule(outer, source, "nested")
    linked = tmp_path / "linked"
    git(nested, "worktree", "add", "-q", "-b", "topic", str(linked))
    # What makes a submodule different: Git lists its Git directory first.
    assert git(nested, "worktree", "list").startswith(
        str(outer / ".git" / "modules" / "nested")
    )

    assert linked_worktree(nested, Git(tmp_path)) is None
    assert linked_worktree(linked, Git(tmp_path)) == LinkedWorktree(
        linked.resolve(), nested
    )
    assert main_of(nested) == main_of(linked) == nested


def test_a_checkout_with_a_separate_git_directory_is_not_a_linked_worktree(tmp_path):
    checkout = committed_repository(tmp_path / "checkout")
    apart = keep_git_directory_apart(checkout, tmp_path / "apart.git")
    linked = tmp_path / "linked"
    git(checkout, "worktree", "add", "-q", "-b", "topic", str(linked))

    assert linked_worktree(checkout, Git(tmp_path)) is None
    # Git records nowhere which checkout this Git directory belongs to, and
    # what belongs to the Repository must not depend on where a command runs.
    assert main_of(checkout) == main_of(linked) == apart


def test_a_git_that_cannot_be_asked_is_not_taken_for_an_answer(tmp_path):
    source = committed_repository(tmp_path / "source")
    nested = add_submodule(committed_repository(tmp_path / "outer"), source, "nested")

    def timing_out(args, root, timeout):
        if args[1] == "rev-parse":
            raise CommandError(f"{args[0]} timed out after {timeout}s")
        return run_command(args, root, timeout)

    with pytest.raises(GitError, match="timed out"):
        repository_worktrees(nested, Git(nested, runner=timing_out))


def test_a_missing_main_working_tree_is_still_the_one_git_lists(tmp_path):
    missing = tmp_path / "missing"

    assert main_worktree([{"worktree": str(missing)}]) == missing


@pytest.mark.parametrize("name", ["outside", "missing"])
def test_a_path_git_cannot_place_is_in_no_linked_worktree(tmp_path, name):
    (tmp_path / "outside").mkdir()

    assert linked_worktree(tmp_path / name, Git(tmp_path)) is None


def listed_from(checkout: Path) -> tuple[list[Path], int]:
    """The Worktrees listed from ``checkout``, and how many Git commands it took."""
    commands: list[list[str]] = []

    def counting(args, root, timeout):
        commands.append(list(args))
        return run_command(args, root, timeout)

    worktrees = repository_worktrees(checkout, Git(checkout, runner=counting))
    return worktrees, len(commands)


def test_an_ordinary_repository_is_listed_with_one_git_command(tmp_path):
    main = committed_repository(tmp_path / "repo")
    # A tracked file of this name does not make a checkout a Git directory.
    (main / "HEAD").write_text("tracked\n")
    linked = (tmp_path / "linked").resolve()
    git(main, "worktree", "add", "-q", "-b", "topic", str(linked))

    assert listed_from(main) == listed_from(linked) == ([main, linked], 1)


def test_a_bare_repository_lists_only_its_linked_worktrees(tmp_path):
    source = committed_repository(tmp_path / "source")
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(source), str(bare))
    linked = (tmp_path / "linked").resolve()
    git(bare, "worktree", "add", "-q", "-b", "topic", str(linked))

    assert listed_from(linked) == listed_from(bare) == ([linked], 1)


def test_a_submodule_lists_its_checkout_and_each_linked_worktree_once(tmp_path):
    source = committed_repository(tmp_path / "source")
    outer = committed_repository(tmp_path / "outer")
    nested = add_submodule(outer, source, "nested")
    linked = (tmp_path / "linked").resolve()
    git(nested, "worktree", "add", "-q", "-b", "topic", str(linked))

    assert repository_worktrees(nested, Git(nested)) == [nested, linked]
    assert repository_worktrees(linked, Git(linked)) == [nested, linked]
    # The outer Repository is another one, and lists no Worktree of these.
    assert repository_worktrees(outer, Git(outer)) == [outer]


def test_a_submodule_inside_a_submodule_lists_its_own_checkout(tmp_path):
    source = committed_repository(tmp_path / "source")
    nested = add_submodule(committed_repository(tmp_path / "outer"), source, "nested")
    inner = add_submodule(nested, source, "inner")

    assert repository_worktrees(inner, Git(inner)) == [inner]
    assert repository_worktrees(nested, Git(nested)) == [nested]


def test_a_submodule_whose_checkout_is_gone_still_lists_its_linked_worktrees(tmp_path):
    source = committed_repository(tmp_path / "source")
    outer = committed_repository(tmp_path / "outer")
    nested = add_submodule(outer, source, "nested")
    linked = (tmp_path / "linked").resolve()
    git(nested, "worktree", "add", "-q", "-b", "topic", str(linked))
    git(outer, "rm", "-q", "-f", "nested")

    # Git has no checkout to name, so its Git directory stays as listed.
    assert repository_worktrees(linked, Git(linked)) == [
        outer / ".git" / "modules" / "nested",
        linked,
    ]


@pytest.mark.parametrize("replacement", ["a plain directory", "another clone"])
def test_what_replaced_a_submodules_checkout_is_not_its_worktree(tmp_path, replacement):
    source = committed_repository(tmp_path / "source")
    outer = committed_repository(tmp_path / "outer")
    nested = add_submodule(outer, source, "nested")
    linked = (tmp_path / "linked").resolve()
    git(nested, "worktree", "add", "-q", "-b", "topic", str(linked))
    git(outer, "rm", "-q", "-f", "nested")
    if replacement == "another clone":
        git(outer, "clone", "-q", str(source), "nested")
    else:
        nested.mkdir()

    # Git still names the path, which its Git directory records.
    apart = outer / ".git" / "modules" / "nested"
    assert git(apart, "rev-parse", "--show-toplevel") == str(nested)
    assert repository_worktrees(linked, Git(linked)) == [apart, linked]


def test_a_submodule_whose_git_file_cannot_be_resolved_stays_as_listed(tmp_path):
    source = committed_repository(tmp_path / "source")
    outer = committed_repository(tmp_path / "outer")
    nested = add_submodule(outer, source, "nested")
    linked = (tmp_path / "linked").resolve()
    git(nested, "worktree", "add", "-q", "-b", "topic", str(linked))
    (nested / ".git").write_bytes(b"gitdir: \0\n")

    apart = outer / ".git" / "modules" / "nested"
    assert repository_worktrees(linked, Git(linked)) == [apart, linked]


def test_a_checkout_with_a_separate_git_directory_lists_itself(tmp_path):
    checkout = committed_repository(tmp_path / "checkout")
    apart = keep_git_directory_apart(checkout, tmp_path / "apart.git")
    linked = (tmp_path / "linked").resolve()
    git(checkout, "worktree", "add", "-q", "-b", "topic", str(linked))

    assert repository_worktrees(checkout, Git(checkout)) == [checkout, linked]
    # From anywhere else there is no telling which checkout it belongs to.
    assert repository_worktrees(linked, Git(linked)) == [apart, linked]


def test_a_checkout_git_records_elsewhere_is_not_taken_from_the_callers_paths(
    tmp_path,
):
    checkout = committed_repository(tmp_path / "checkout")
    apart = keep_git_directory_apart(checkout, tmp_path / "apart.git")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    git(apart, "config", "core.worktree", str(elsewhere))

    # Git takes ``elsewhere`` for the working tree, even when run in ``checkout``.
    assert git(checkout, "rev-parse", "--show-toplevel") == str(elsewhere.resolve())
    assert Git(checkout).main_checkout(str(apart), checkout) == str(apart)


def test_a_submodule_moved_by_hand_is_not_named_where_git_cannot_run(tmp_path):
    source = committed_repository(tmp_path / "source")
    outer = committed_repository(tmp_path / "outer")
    nested = add_submodule(outer, source, "nested")
    moved = nested.rename(outer / "moved")
    apart = outer / ".git" / "modules" / "nested"

    # Its Git directory records the old path, although ``moved`` points at it.
    assert Git(outer).main_checkout(str(apart), moved) == str(apart)


def test_a_directory_that_points_at_a_bare_repository_is_not_its_checkout(tmp_path):
    source = committed_repository(tmp_path / "source")
    project = tmp_path / "project"
    project.mkdir()
    bare = project / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(source), str(bare))
    (project / ".git").write_text("gitdir: ./bare.git\n")

    assert Git(bare).main_checkout(str(bare), project) == str(bare)


def test_a_separate_git_directory_that_records_its_checkout_is_asked_for_it(tmp_path):
    checkout = committed_repository(tmp_path / "checkout")
    apart = keep_git_directory_apart(checkout, tmp_path / "apart.git")
    linked = (tmp_path / "linked").resolve()
    git(checkout, "worktree", "add", "-q", "-b", "topic", str(linked))
    git(apart, "config", "core.worktree", str(checkout))

    assert repository_worktrees(linked, Git(linked)) == [checkout, linked]


def test_a_linked_worktree_whose_main_checkout_moved_names_where_it_was(tmp_path):
    main = committed_repository(tmp_path / "repo")
    linked = tmp_path / "linked"
    git(main, "worktree", "add", "-q", "-b", "topic", str(linked))
    (linked / "nested").mkdir()
    main.rename(tmp_path / "moved")
    gone = f"names a Git directory that is gone: {main}/.git/worktrees/linked"

    for ask in (
        lambda: worktree_root(linked / "nested", Git(linked)),
        lambda: main_working_tree(linked, Git(linked)),
    ):
        with pytest.raises(GitError) as caught:
            ask()
        assert caught.value.detail == f"{linked / '.git'} {gone}"


@pytest.mark.parametrize("pointer", [None, "not a pointer", "gitdir: \0"])
def test_git_speaks_for_itself_where_no_git_directory_is_known_gone(tmp_path, pointer):
    if pointer is not None:
        (tmp_path / ".git").write_text(pointer)

    with pytest.raises(GitError) as caught:
        worktree_root(tmp_path, Git(tmp_path))

    assert caught.value.detail == caught.value.stderr.strip()


def test_only_a_linked_worktree_asks_git_for_the_main_working_tree(tmp_path):
    commands: list[list[str]] = []

    def counting(args, root, timeout):
        commands.append(list(args))
        return run_command(args, root, timeout)

    def found_from(checkout: Path) -> tuple[Path | None, int]:
        commands.clear()
        return main_working_tree(checkout, Git(checkout, runner=counting)), len(
            commands
        )

    main = committed_repository(tmp_path / "repo")
    linked = (tmp_path / "linked").resolve()
    git(main, "worktree", "add", "-q", "-b", "topic", str(linked))
    assert found_from(main) == (main, 0)
    assert found_from(linked) == (main, 1)

    apart = keep_git_directory_apart(main, tmp_path / "apart.git")
    assert found_from(main) == (main, 0)
    assert found_from(linked) == (None, 3)
    git(apart, "config", "core.worktree", str(main))
    assert found_from(linked) == (main, 2)


def test_a_worktree_of_a_bare_repository_has_no_main_working_tree(tmp_path):
    source = committed_repository(tmp_path / "source")
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(source), str(bare))
    linked = tmp_path / "linked"
    git(bare, "worktree", "add", "-q", "-b", "topic", str(linked))

    assert main_working_tree(linked, Git(linked)) is None


def test_a_git_that_cannot_list_the_worktrees_names_no_main_working_tree(tmp_path):
    main = committed_repository(tmp_path / "repo")
    linked = tmp_path / "linked"
    git(main, "worktree", "add", "-q", "-b", "topic", str(linked))

    def failing(args, root, timeout):
        raise CommandError("timed out", code="command-timed-out")

    with pytest.raises(GitError):
        main_working_tree(linked, Git(linked, runner=failing))

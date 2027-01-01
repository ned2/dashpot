"""What Dashpot does where Git fails rather than finding no Repository (#1036)."""

from __future__ import annotations

import json
import os
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from dashpot import cli
from dashpot.core import git as git_module
from dashpot.core.commands import CommandError, CommandResult, run_command
from dashpot.core.git import Git, GitError
from dashpot.core.state_paths import may_hold_repository
from dashpot.core.worktree_paths import enclosing_worktree
from factories import dashpot_project, git, init_repository

OUTSIDE = "dashpot init must run inside a Git repository"


def found(path: Path) -> Path | None:
    return enclosing_worktree(path, Git(path))


@contextmanager
def without_permission(path: Path) -> Generator[None]:
    """Take every permission on ``path`` away, and give it back."""
    if os.geteuid() == 0:
        pytest.skip("root can read anything")
    mode = path.stat().st_mode
    path.chmod(0)
    try:
        yield
    finally:
        path.chmod(mode)


@pytest.fixture
def other_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have Git take every checkout for another user's."""
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")


@pytest.fixture
def elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Another Project, which the user's own inventory names."""
    other = dashpot_project(tmp_path / "other", project_id="project:elsewhere")
    inventory = tmp_path / "config" / "dashpot" / "workspaces.json"
    inventory.parent.mkdir(parents=True)
    inventory.write_text(
        json.dumps({"workspaces": [{"name": "Elsewhere", "anchors": [str(other)]}]})
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    return other


def failing(
    monkeypatch: pytest.MonkeyPatch, error: CommandError, *commands: str
) -> None:
    """Have Git, or only the named subcommands of it, end in ``error``."""

    def run(args: Sequence[str], *given: Any, **options: Any) -> CommandResult:
        if not commands or args[1] in commands:
            raise error
        return run_command(args, *given, **options)

    monkeypatch.setattr(git_module, "run_command", run)


TIMED_OUT = CommandError("git timed out after 10s", code="command-timed-out")
NO_GIT = CommandError("git was not found", code="command-not-found")


def test_a_worktree_is_found_from_below_it(tmp_path: Path) -> None:
    root = init_repository(tmp_path / "repo").resolve()
    (root / "nested").mkdir()

    assert found(root / "nested") == found(root) == root


def test_outside_every_repository_there_is_none(tmp_path: Path) -> None:
    assert found(tmp_path) is None


def test_a_bare_repository_and_a_git_directory_hold_no_worktree(
    tmp_path: Path,
) -> None:
    checkout = init_repository(tmp_path / "repo")
    bare = tmp_path / "bare.git"
    bare.mkdir()
    git(bare, "init", "-q", "--bare")
    pointing = tmp_path / "pointing"
    pointing.mkdir()
    (pointing / ".git").write_text(f"gitdir: {bare}\n")

    assert found(bare) is None
    assert found(checkout / ".git") is None
    assert found(pointing) is None


def test_git_passes_over_what_is_no_git_directory(tmp_path: Path) -> None:
    for name in ("empty", "head-alone", "dangling"):
        (tmp_path / name).mkdir()
    (tmp_path / "empty" / ".git").mkdir()
    (tmp_path / "head-alone" / ".git").mkdir()
    (tmp_path / "head-alone" / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (tmp_path / "dangling" / ".git").symlink_to("gone")

    for name in ("empty", "head-alone", "dangling"):
        assert found(tmp_path / name) is None, name


def test_a_damaged_head_is_gits_to_explain(tmp_path: Path) -> None:
    root = init_repository(tmp_path / "repo")
    (root / ".git" / "HEAD").write_text("damaged")

    with pytest.raises(GitError):
        found(root)


@pytest.mark.parametrize("content", ["", "not a pointer", "gitdir: gone"])
def test_a_git_file_that_leads_nowhere_is_gits_to_explain(
    tmp_path: Path, content: str
) -> None:
    (tmp_path / ".git").write_text(content)
    (tmp_path / "nested").mkdir()

    with pytest.raises(GitError):
        found(tmp_path / "nested")


def test_a_refused_checkout_is_not_taken_for_no_repository(
    tmp_path: Path, other_owner: None
) -> None:
    root = init_repository(tmp_path / "repo")
    (root / "nested").mkdir()

    with pytest.raises(GitError) as refused:
        found(root / "nested")

    assert refused.value.returncode is not None
    assert found(tmp_path) is None


@pytest.mark.parametrize("error", [TIMED_OUT, NO_GIT])
def test_a_git_that_gave_no_answer_says_nothing_about_the_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: CommandError
) -> None:
    failing(monkeypatch, error)

    with pytest.raises(GitError, match=str(error)):
        found(tmp_path)


def test_a_git_directory_that_cannot_be_read_is_gits_to_explain(tmp_path: Path) -> None:
    root = init_repository(tmp_path / "repo")

    with without_permission(root / ".git"):
        assert may_hold_repository(root)
        with pytest.raises(GitError):
            found(root)


def test_the_search_for_a_repository_ends_at_a_ceiling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = init_repository(tmp_path / "repo").resolve()
    below = root / "ceiling" / "below"
    below.mkdir(parents=True)
    assert may_hold_repository(below)

    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(root / "ceiling"))

    assert not may_hold_repository(below)
    assert found(below) is None


@pytest.mark.parametrize("command", [["--json"], [], ["init", "--markdown", "issues"]])
@pytest.mark.parametrize("error", [TIMED_OUT, NO_GIT, None])
def test_a_command_below_a_checkout_reports_gits_failure_and_looks_nowhere_else(
    command: list[str],
    error: CommandError | None,
    tmp_path: Path,
    elsewhere: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    nested = dashpot_project(tmp_path / "project") / "nested"
    nested.mkdir()
    monkeypatch.chdir(nested)
    if error is None:
        monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    else:
        failing(monkeypatch, error)

    assert cli.main(command) == 2

    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.startswith("dashpot: ")
    assert OUTSIDE not in output.err
    if error is not None:
        assert str(error) in output.err


def test_a_configured_root_is_observed_though_git_fails_there(
    tmp_path: Path,
    elsewhere: Path,
    other_owner: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(dashpot_project(tmp_path / "project"))

    cli.main(["--json"])

    snapshot = json.loads(capsys.readouterr().out)
    assert "project:elsewhere" not in json.dumps(snapshot)
    assert snapshot["diagnostics"] or any(
        one["diagnostics"] for one in snapshot["projects"]
    )


def test_outside_a_repository_the_inventory_is_observed_and_init_refuses(
    tmp_path: Path,
    elsewhere: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.chdir(outside)

    assert cli.main(["--json"]) == 0
    assert "project:elsewhere" in capsys.readouterr().out

    assert cli.main(["init", "--markdown", "issues"]) == 2
    assert capsys.readouterr().err == f"dashpot: {OUTSIDE}\n"

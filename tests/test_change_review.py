"""Reviewing a Worktree's changes since it left the Integration Branch."""

from __future__ import annotations

import os
import shutil
import time
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import Mock

import pytest

from dashpot.core.commands import CommandResult
from dashpot.core.git import Git, GitError
from dashpot.core.tmux import TmuxError, literal_text
from dashpot.repository.change_review import (
    ChangeReviewError,
    ReviewBase,
    ReviewLauncher,
    configure_change_reviewer,
    review_base,
)
from dashpot.repository.worktree_launcher import WorktreeLaunchError
from factories import completed, fake_git, git
from private_tmux import PrivateTmux

HUNK = "/opt/bin/hunk"
TMUX = {"TMUX": "socket", "TMUX_PANE": "%0"}


def commit(root: Path, name: str) -> str:
    """Commit one new file at ``root`` and answer the commit's id."""
    (root / name).write_text(f"{name}\n")
    git(root, "add", name)
    git(root, "commit", "-qm", name)
    return git(root, "rev-parse", "HEAD").strip()


@pytest.fixture
def left(git_repository: Path) -> str:
    """The commit where Branch ``feat``, checked out, left local ``main``."""
    left = commit(git_repository, "first")
    git(git_repository, "switch", "-qc", "feat")
    commit(git_repository, "work")
    git(git_repository, "switch", "-q", "main")
    commit(git_repository, "later")
    git(git_repository, "switch", "-q", "feat")
    return left


def set_origin_head(root: Path, commit_id: str) -> None:
    """Give ``root`` an ``origin`` whose ``main`` was last fetched at ``commit_id``."""
    git(root, "remote", "add", "origin", "https://example.invalid/repo.git")
    git(root, "update-ref", "refs/remotes/origin/main", commit_id)
    git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")


# --- The base ----------------------------------------------------------------


def test_the_base_is_where_head_left_the_integration_branch(
    git_repository: Path, left: str
) -> None:
    assert review_base(Git(git_repository)) == ReviewBase(left, "feat since main")


def test_the_base_is_worked_out_in_the_worktree_itself(
    git_repository: Path, left: str, tmp_path: Path
) -> None:
    # The main Worktree is on another Branch, which left ``main`` elsewhere.
    linked = tmp_path / "linked"
    git(git_repository, "worktree", "add", "-q", "-b", "other", str(linked), "main")
    tip = git(git_repository, "rev-parse", "main").strip()
    commit(linked, "linked-work")

    assert tip != left
    assert review_base(Git(linked)) == ReviewBase(tip, "other since main")


def test_a_detached_head_is_named_by_its_commit(
    git_repository: Path, left: str
) -> None:
    git(git_repository, "switch", "-q", "--detach")
    head = git(git_repository, "rev-parse", "HEAD").strip()
    assert review_base(Git(git_repository)) == ReviewBase(
        left, f"detached {head[:7]} since main"
    )


def test_the_integration_branch_shows_what_origin_does_not_have(
    git_repository: Path, left: str
) -> None:
    git(git_repository, "switch", "-q", "main")
    head = git(git_repository, "rev-parse", "HEAD").strip()
    # Without origin/HEAD it is its own Integration Branch.
    assert review_base(Git(git_repository)) == ReviewBase(
        head, "main, uncommitted only"
    )

    set_origin_head(git_repository, left)
    assert review_base(Git(git_repository)) == ReviewBase(
        left, "main since origin/main"
    )


def test_without_an_integration_branch_only_uncommitted_changes_show(
    git_repository: Path, left: str
) -> None:
    git(git_repository, "branch", "-qm", "main", "trunk")
    head = git(git_repository, "rev-parse", "HEAD").strip()
    assert left != head
    assert review_base(Git(git_repository)) == ReviewBase(
        head, "feat, uncommitted only"
    )


def test_without_a_common_commit_only_uncommitted_changes_show(
    git_repository: Path, left: str
) -> None:
    git(git_repository, "switch", "-q", "--orphan", "pages")
    head = commit(git_repository, "page")
    assert review_base(Git(git_repository)) == ReviewBase(
        head, "pages, uncommitted only"
    )


def test_a_worktree_without_commits_is_refused(git_repository: Path) -> None:
    with pytest.raises(ChangeReviewError, match="has no commits yet"):
        review_base(Git(git_repository))


def test_a_removed_worktrees_leftover_directory_is_refused(
    git_repository: Path, left: str, tmp_path: Path
) -> None:
    # Inside another Worktree, Git would answer for that one instead.
    leftover = git_repository / "leftover"
    leftover.mkdir()
    with pytest.raises(ChangeReviewError, match=r"No Worktree is checked out at .*r$"):
        review_base(Git(leftover))
    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(ChangeReviewError, match="not a git repository"):
        review_base(Git(outside))


def test_a_git_that_cannot_answer_is_never_read_as_no_base() -> None:
    root = completed("true\n\n")
    head = completed("a" * 40)
    with pytest.raises(GitError):
        review_base(fake_git(root, head, OSError("no git")))
    refs = completed("refs/heads/main\0" + "b" * 40 + "\0" + "\0\0\n")
    broken = completed(stderr="fatal: bad object", returncode=128)
    with pytest.raises(GitError, match="bad object"):
        review_base(fake_git(root, head, completed("refs/heads/feat"), refs, broken))


# --- What opens the review ---------------------------------------------------


class FakeTmux:
    """A tmux server with one client showing the dashboard, and what it was asked."""

    def __init__(self, clients: str = "%0 100 $4 /dev/pts/1") -> None:
        self.clients = clients
        self.windows: list[list[str]] = []

    def __call__(self, args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        assert args[0] == "tmux" and timeout == 3
        if args[1] == "list-clients":
            return completed(self.clients)
        self.windows.append(list(args))
        return completed()


def reviewer(
    *,
    command: tuple[str, ...] | None = None,
    pane: str | None = "%0",
    launcher: Mock | None = None,
    tmux: FakeTmux | None = None,
    hunk: str | None = HUNK,
) -> ReviewLauncher:
    return ReviewLauncher(
        command,
        pane,
        Path("/etc/dashpot/config.toml"),
        3,
        launcher or Mock(side_effect=AssertionError("no command was configured")),
        tmux or Mock(side_effect=AssertionError("tmux was not to be asked")),
        lambda name: hunk if name == "hunk" else None,
    )


def test_hunk_opens_in_a_window_of_the_dashboards_own_tmux_session(
    git_repository: Path, left: str
) -> None:
    tmux = FakeTmux()
    assert reviewer(tmux=tmux)(git_repository) == "feat since main"
    assert tmux.windows == [
        [
            *("tmux", "new-window", "-t", "$4:", "-c", str(git_repository)),
            *("-n", "review: feat since main", HUNK, "diff", left, "--watch"),
            *(";", "set-option", "-p", "remain-on-exit", "failed"),
            *(";", "set-option", "-pq", "remain-on-exit-format", ""),
        ]
    ]


def test_a_path_and_a_branch_reach_tmux_literally(
    git_repository: Path, left: str, tmp_path: Path
) -> None:
    path = tmp_path / "#{pane_id} #(printf unsafe);"
    git(git_repository, "worktree", "add", "-q", "-b", "a#{pane_id}", str(path))
    tmux = FakeTmux()
    assert reviewer(tmux=tmux)(path) == "a#{pane_id} since main"
    (window,) = tmux.windows
    assert window[5] == str(path).replace("#", "##")[:-1] + r"\;"
    assert window[7] == "review: a##{pane_id} since main"


@pytest.mark.parametrize(
    ("text", "literal"),
    [
        ("plain é", "plain é"),
        ("#S #{x} #(y)", "##S ##{x} ##(y)"),
        ("a;b;", r"a;b\;"),
        ("a#[b c##[d #{e}#[f", "a#[b c##[d ##{e}#[f"),
        ("", ""),
    ],
)
def test_text_is_escaped_for_tmux(text: str, literal: str) -> None:
    assert literal_text(text) == literal


@pytest.mark.parametrize("pane", ["%0", None])
def test_a_configured_command_replaces_hunk_inside_and_outside_tmux(
    git_repository: Path, left: str, pane: str | None
) -> None:
    launcher = Mock(return_value=completed())
    command = ("tool", "{path}", "{base}", "", "--since={base}", "{base}")
    review = reviewer(command=command, pane=pane, launcher=launcher, hunk=None)
    assert review(git_repository) == "feat since main"
    launcher.assert_called_once_with(
        ["tool", str(git_repository), left, "", "--since={base}", left],
        git_repository,
        3,
    )


def test_a_failing_command_says_so_and_hunk_is_not_tried(
    git_repository: Path, left: str
) -> None:
    launcher = Mock(return_value=completed(stderr="no\ndisplay", returncode=2))
    # The reviewer's tmux fails the test if it is asked anything.
    with pytest.raises(WorktreeLaunchError, match="tool exited 2: no display"):
        reviewer(command=("tool",), launcher=launcher)(git_repository)
    assert launcher.call_count == 1


@pytest.mark.parametrize(
    ("pane", "hunk", "named", "unnamed"),
    [
        (None, HUNK, "not running inside tmux,", "not on PATH"),
        ("%0", None, "hunk (https://hunk.dev) is not on PATH", "not running"),
        (None, None, "not running inside tmux and hunk (https://hunk.dev)", "%"),
    ],
)
def test_what_is_missing_is_named_beside_the_setting(
    git_repository: Path,
    left: str,
    pane: str | None,
    hunk: str | None,
    named: str,
    unnamed: str,
) -> None:
    with pytest.raises(ChangeReviewError) as refused:
        reviewer(pane=pane, hunk=hunk)(git_repository)
    message = str(refused.value)
    assert named in message and unnamed not in message
    assert "review_command in /etc/dashpot/config.toml" in message


def test_a_missing_directory_opens_nothing(tmp_path: Path) -> None:
    with pytest.raises(WorktreeLaunchError, match="directory is unavailable"):
        reviewer(command=("tool",))(tmp_path / "gone")
    assert not (tmp_path / "gone").exists()


def test_a_worktree_without_commits_opens_nothing(git_repository: Path) -> None:
    for command in (None, ("tool",)):
        with pytest.raises(ChangeReviewError, match="has no commits yet"):
            reviewer(command=command)(git_repository)


def test_a_dashboard_no_client_shows_opens_nothing(
    git_repository: Path, left: str
) -> None:
    tmux = FakeTmux(clients="%9 100 $4 /dev/pts/1")
    with pytest.raises(TmuxError, match="No tmux client is showing"):
        reviewer(tmux=tmux)(git_repository)
    assert not tmux.windows


def test_the_reviewer_is_configured_from_the_settings(tmp_path: Path) -> None:
    settings = tmp_path / "config.toml"
    review = configure_change_reviewer(TMUX, 3, path=settings)
    assert review == ReviewLauncher(None, "%0", settings, 3)
    settings.write_text("review_command = ['tool', '{base}']\n")
    review = configure_change_reviewer({}, 3, path=settings)
    assert review == ReviewLauncher(("tool", "{base}"), None, settings, 3)


@pytest.mark.parametrize("text", ["not toml", "review_command = ['{base}']"])
def test_unreadable_settings_refuse_every_review(
    git_repository: Path, left: str, tmp_path: Path, text: str
) -> None:
    settings = tmp_path / "config.toml"
    settings.write_text(text)
    # Inside tmux, where hunk would otherwise be tried.
    review = configure_change_reviewer(TMUX, 3, path=settings)
    with pytest.raises(ChangeReviewError) as refused:
        review(git_repository)
    assert str(settings) in str(refused.value)


# --- Against a private tmux server -------------------------------------------


class Review:
    """A dashboard in a private tmux session grouped with another client's."""

    def __init__(self, tmux: PrivateTmux, monkeypatch: pytest.MonkeyPatch) -> None:
        self.tmux = tmux
        self.dashboard = tmux.run("display-message", "-p", "-t", "dash", "#{pane_id}")
        tmux.run("new-session", "-d", "-t", "dash", "-s", "twin")
        tmux.run("new-session", "-d", "-s", "away", "exec sleep 600")
        self.mine = tmux.attach("twin")
        # The other client of the group looks at another window and was used
        # last, so tmux, left to choose, opens the review in its tmux session.
        # ``client_activity`` counts whole seconds.
        tmux.run("new-window", "-t", "dash:", "exec sleep 600")
        time.sleep(1.1)
        self.others = [tmux.attach("away"), tmux.attach("dash")]
        self.before = tmux.shown()
        server_pid = tmux.run("display-message", "-p", "#{pid}")
        monkeypatch.setenv("TMUX", f"{tmux.socket},{server_pid},0")
        monkeypatch.setenv("TMUX_PANE", self.dashboard)

    def open(self, path: Path) -> str:
        """Open a review of ``path`` and answer the pane it opened in."""
        configure_change_reviewer(os.environ, 10)(path)
        shown = self.tmux.shown()
        assert {name: shown[name] for name in self.others} == {
            name: self.before[name] for name in self.others
        }
        assert shown[self.mine] != self.dashboard
        return shown[self.mine]

    def screen(self, pane: str) -> str:
        return self.tmux.run("capture-pane", "-p", "-t", pane)

    def field(self, pane: str, name: str) -> str:
        return self.tmux.run("display-message", "-p", "-t", pane, f"#{{{name}}}")

    def panes(self) -> list[str]:
        return self.tmux.run("list-panes", "-a", "-F", "#{pane_id}").splitlines()

    def wait_for(self, pane: str, text: str) -> None:
        self.tmux.wait_until(
            lambda: text in self.screen(pane), f"the review never showed {text!r}"
        )


STAND_IN = """#!/bin/sh
printf '%s\\n' "$PWD" "$@" >"$HUNK_ASKED"
test -e fail && { echo 'stand-in failed' >&2; exit 3; }
echo reviewing
read -r _
"""


def test_a_window_opens_for_the_dashboards_client_alone(
    private_tmux: PrivateTmux,
    monkeypatch: pytest.MonkeyPatch,
    git_repository: Path,
    left: str,
    tmp_path: Path,
) -> None:
    commands = tmp_path / "bin"
    commands.mkdir()
    (commands / "hunk").write_text(STAND_IN)
    (commands / "hunk").chmod(0o755)
    monkeypatch.setenv("PATH", f"{commands}{os.pathsep}{os.environ['PATH']}")
    asked = tmp_path / "asked"
    private_tmux.run("set-environment", "-g", "HUNK_ASKED", str(asked))
    path = tmp_path / "#{pane_id} #[é;"
    git(git_repository, "worktree", "add", "-q", "-b", "a#{pane_id}", str(path))
    review = Review(private_tmux, monkeypatch)

    pane = review.open(path)
    review.wait_for(pane, "reviewing")
    assert asked.read_text().splitlines() == [
        *(str(path), "diff", git(path, "merge-base", "HEAD", "main").strip()),
        "--watch",
    ]
    assert review.field(pane, "window_name") == "review: a#{pane_id} since main"

    # Leaving it normally closes its window.
    private_tmux.run("send-keys", "-t", pane, "Enter")
    private_tmux.wait_until(
        lambda: pane not in review.panes(), "the review's window never closed"
    )
    assert private_tmux.shown()[review.mine] == review.dashboard

    # One that fails at once keeps its window, showing why.
    (path / "fail").touch()
    pane = review.open(path)
    review.wait_for(pane, "stand-in failed")
    private_tmux.wait_until(
        lambda: review.field(pane, "pane_dead") == "1", "the review never ended"
    )
    # Only the review's own pane is kept.
    options = private_tmux.run("show-options", "-p", "-t", review.dashboard)
    assert "remain-on-exit" not in options


def test_real_hunk_lists_every_change_and_keeps_its_error(
    private_tmux: PrivateTmux,
    monkeypatch: pytest.MonkeyPatch,
    git_repository: Path,
    left: str,
    tmp_path: Path,
) -> None:
    if shutil.which("hunk") is None:
        pytest.skip("hunk is not installed")
    # No background daemon, which could be shared with the person's own
    # reviews, and nothing sent.
    for name in ("MCP_DISABLE", "DISABLE_ANALYTICS", "DISABLE_UPDATE_NOTICE"):
        private_tmux.run("set-environment", "-g", f"HUNK_{name}", "1")
    # Not the person's own configuration either.
    settings = tmp_path / "config"
    private_tmux.run("set-environment", "-g", "XDG_CONFIG_HOME", str(settings))
    (git_repository / "first").write_text("unstaged\n")
    (git_repository / "staged").write_text("staged\n")
    git(git_repository, "add", "staged")
    (git_repository / "untracked").write_text("untracked\n")
    review = Review(private_tmux, monkeypatch)

    pane = review.open(git_repository)
    for name in ("work", "first", "staged", "untracked"):
        review.wait_for(pane, name)
    assert "later" not in review.screen(pane)
    (git_repository / "added-since").write_text("new\n")
    commit(git_repository, "committed-since")
    for name in ("added-since", "committed-since"):
        review.wait_for(pane, name)

    private_tmux.run("send-keys", "-t", pane, "q")
    private_tmux.wait_until(
        lambda: pane not in review.panes(), "the review's window never closed"
    )

    (settings / "hunk").mkdir(parents=True)
    (settings / "hunk" / "config.toml").write_text("theme = [broken")
    pane = review.open(git_repository)
    review.wait_for(pane, "hunk: TOML Parse error")
    private_tmux.wait_until(
        lambda: review.field(pane, "pane_dead") == "1", "hunk never ended"
    )

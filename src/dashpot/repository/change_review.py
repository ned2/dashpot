"""Review a Worktree's changes since it left the Integration Branch, on explicit request.

The commit to compare with is worked out when a review is asked for, in the
Worktree itself, without fetching. The configured ``review_command`` opens
the review, else hunk does in a new tmux window. A review writes no state and
changes no Repository, Agent Session or Issue Binding
([ADR 0210](../../../docs/adr/0210-review-a-worktrees-changes-on-explicit-key-press.md)).
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from ..core.commands import CommandRunner, run_command
from ..core.errors import DashpotError
from ..core.git import Git, last_stderr_line
from ..core.tmux import Tmux, enclosing_pane, literal_text
from ..project.settings import (
    REVIEW_BASE_ARGUMENT,
    WORKTREE_PATH_ARGUMENT,
    SettingsError,
    default_settings_path,
    load_settings,
)
from .observe import merge_base
from .refs import RefIndex, short_ref
from .worktree_launcher import (
    request_launch,
    require_worktree_directory,
    run_launch_command,
)

HUNK_SITE = "https://hunk.dev"

# Opens a review of the Worktree at a path, and says what it compares.
ChangeReviewer = Callable[[Path], str]


class ChangeReviewError(DashpotError):
    """Why no review was opened, for the dashboard to tell the person."""


@dataclass(frozen=True, slots=True)
class ReviewBase:
    """The commit a review compares with, and what it compares in a person's words."""

    # Always a commit id: ``HEAD`` would move past commits made while the
    # review is open.
    commit: str
    title: str


def review_base(git: Git) -> ReviewBase:
    """The commit where ``HEAD`` left the Integration Branch, for the Worktree at ``git``.

    With no Integration Branch, or no commit in common with it, the base is
    the commit at ``HEAD``, which leaves only the uncommitted changes.
    """
    require_worktree_root(git)
    args = ("rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    head = git.maybe(*args)
    if not head:
        raise ChangeReviewError(f"The Worktree at {git.root} has no commits yet")
    checked_out = git.maybe("symbolic-ref", "--quiet", "HEAD")
    subject = short_ref(checked_out) if checked_out else f"detached {head[:7]}"
    refs = RefIndex.read(git)
    integration_ref = refs.integration_ref()
    if integration_ref is not None:
        base = merge_base(git, refs.commits[integration_ref], head)
        if base is not None and integration_ref != checked_out:
            return ReviewBase(base, f"{subject} since {short_ref(integration_ref)}")
    # A Branch that is itself the Integration Branch has left it nowhere.
    return ReviewBase(head, f"{subject}, uncommitted only")


def require_worktree_root(git: Git) -> None:
    """Refuse a directory that is no longer the root of a Worktree.

    Git answers for a removed Worktree's leftover directory from whatever
    Repository encloses it, which would review another Worktree's changes.
    """
    result = git.run("rev-parse", "--is-inside-work-tree", "--show-prefix")
    if result.returncode == 0 and result.stdout.strip() == "true":
        return
    reason = last_stderr_line(result.stderr)
    raise ChangeReviewError(
        f"No Worktree is checked out at {git.root}" + (f": {reason}" if reason else "")
    )


@dataclass(frozen=True, slots=True)
class ReviewLauncher:
    """Open a review through ``review_command``, else through hunk in a tmux window."""

    command: tuple[str, ...] | None
    # The dashboard's own pane, or ``None`` outside tmux.
    pane: str | None
    settings_path: Path
    timeout: float = 10
    launcher: CommandRunner = run_launch_command
    tmux_runner: CommandRunner = run_command
    find: Callable[[str], str | None] = shutil.which

    def __call__(self, path: Path) -> str:
        """Open a review of the Worktree at ``path``, and say what it compares."""
        require_worktree_directory(path)
        if self.command is not None:
            base = review_base(Git(path, self.timeout))
            replaced = {
                WORKTREE_PATH_ARGUMENT: str(path),
                REVIEW_BASE_ARGUMENT: base.commit,
            }
            args = [replaced.get(arg, arg) for arg in self.command]
            request_launch(args, path, self.timeout, self.launcher)
            return base.title
        hunk = self.find("hunk")
        if self.pane is None or hunk is None:
            raise ChangeReviewError(self.missing(hunk))
        base = review_base(Git(path, self.timeout))
        tmux = Tmux(self.timeout, self.tmux_runner)
        # With no session named, tmux can open the window in another of a
        # group's sessions, and move the client attached to it.
        session = tmux.dashboard_client(self.pane).session
        tmux.lines(
            *("new-window", "-t", f"{session}:", "-c", literal_text(str(path))),
            *("-n", literal_text(f"review: {base.title}")),
            *(os.path.abspath(hunk), "diff", base.commit, "--watch"),
            # In the same call, so that a hunk that fails at once cannot take
            # its window and its error away first.
            *(";", "set-option", "-p", "remain-on-exit", "failed"),
            # tmux's own line about the dead pane scrolls the first line of a
            # short error, hunk's reason, out of sight. ``-q``: tmux 3.2 has no
            # such option.
            *(";", "set-option", "-pq", "remain-on-exit-format", ""),
        )
        return base.title

    def missing(self, hunk: str | None) -> str:
        """Name what the default review lacks, and the setting that replaces it."""
        lacks = [
            *(["Dashpot is not running inside tmux"] if self.pane is None else []),
            *([f"hunk ({HUNK_SITE}) is not on PATH"] if hunk is None else []),
        ]
        return (
            f"{' and '.join(lacks)}, so no review can be opened. Reviewing needs both, "
            f"or a review_command in {self.settings_path}"
        )


def configure_change_reviewer(
    environ: Mapping[str, str], timeout: float, *, path: Path | None = None
) -> ChangeReviewer:
    """The reviewer for a dashboard started with ``environ``.

    Settings that cannot be read may hold a ``review_command``, so every
    review is then refused with the reason rather than opened in hunk.
    """
    try:
        source = path if path is not None else default_settings_path()
        command = load_settings(source).review_command
    except SettingsError as exc:
        return refusing_reviewer(str(exc))
    return ReviewLauncher(command, enclosing_pane(environ), source, timeout)


def refusing_reviewer(reason: str) -> ChangeReviewer:
    """A reviewer that opens nothing and answers with ``reason``."""

    def refuse(_path: Path) -> str:
        raise ChangeReviewError(reason)

    return refuse

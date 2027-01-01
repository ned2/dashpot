"""Open a selected Worktree through one explicit, bounded launcher request."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..core.commands import (
    CommandRecord,
    CommandResult,
    CommandRunner,
    inherited_environment,
    nonzero_exit_fails,
    recording_command,
)
from ..core.diagnostics import Diagnostic
from ..core.errors import DashpotError
from ..core.tmux import PANE_ID, literal_text
from ..project.settings import (
    WORKTREE_PATH_ARGUMENT,
    SettingsError,
    default_settings_path,
    load_settings,
)

WorktreeOpener = Callable[[Path], None]


class WorktreeLaunchError(DashpotError):
    """A launch request at a Worktree that failed, for the dashboard to show."""


def run_launch_command(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
    """Bound a launch request even when a descendant retains its output pipes.

    The request is timed as a command span, like every command Dashpot runs,
    and like them gets no inherited variable that would point Git in it at
    another Repository.
    """
    with recording_command(args) as record:
        result = _run_launch_command(args, cwd, timeout, record)
        record.exited(result.returncode)
    return result


def _run_launch_command(
    args: Sequence[str], cwd: Path, timeout: float, record: CommandRecord
) -> CommandResult:
    try:
        process = subprocess.Popen(
            list(args),
            cwd=cwd,
            env=inherited_environment(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
    except OSError as exc:
        record.could_not_run(exc)
        raise WorktreeLaunchError(f"cannot launch {args[0]}: {exc}") from exc
    try:
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            # A persistent terminal may own these pipes after the request parent
            # exits. Reap only the request; never kill its descendant process group.
            if process.poll() is None:
                process.kill()
            process.wait()
            record.could_not_run(exc)
            raise WorktreeLaunchError(
                f"launch request timed out after {timeout:g}s; it may have opened a "
                "terminal already. Wrappers must detach children and redirect their streams"
            ) from exc
        return CommandResult(list(args), process.returncode, stdout, stderr)
    finally:
        if process.stdout is not None:
            process.stdout.close()
        if process.stderr is not None:
            process.stderr.close()


def require_worktree_directory(path: Path) -> None:
    """Refuse a launch at a Worktree whose directory is gone or cannot be entered."""
    if not path.is_absolute() or not path.is_dir() or not os.access(path, os.X_OK):
        raise WorktreeLaunchError(f"Worktree directory is unavailable: {path}")


def request_launch(
    args: Sequence[str], cwd: Path, timeout: float, runner: CommandRunner
) -> None:
    """Run one launch command at ``cwd``; a non-zero exit is a failed launch."""
    with nonzero_exit_fails(WorktreeLaunchError):
        result = runner(args, cwd, timeout)
    if result.returncode:
        detail = " ".join((result.stderr or result.stdout).split())[:500]
        raise WorktreeLaunchError(f"{args[0]} exited {result.returncode}: {detail}")


@dataclass(frozen=True, slots=True)
class WorktreeLauncher:
    command: tuple[str, ...] | None
    tmux_pane: str | None
    inside_tmux: bool
    settings_path: Path
    timeout: float = 10
    runner: CommandRunner = run_launch_command

    def __call__(self, path: Path) -> None:
        """Request a terminal at the captured Worktree path."""
        require_worktree_directory(path)
        if self.command is not None:
            args = [
                str(path) if arg == WORKTREE_PATH_ARGUMENT else arg
                for arg in self.command
            ]
        elif self.inside_tmux:
            if self.tmux_pane is None or PANE_ID.fullmatch(self.tmux_pane) is None:
                raise WorktreeLaunchError(
                    "Cannot identify the originating tmux pane (TMUX_PANE)"
                )
            args = [
                *("tmux", "split-window", "-v", "-t", self.tmux_pane),
                *("-c", literal_text(str(path))),
            ]
        else:
            raise WorktreeLaunchError(
                f"Configure worktree_open_command in {self.settings_path} or run "
                "Dashpot inside tmux; the Worktrees pane can also copy the path"
            )
        request_launch(args, path, self.timeout, self.runner)


@dataclass(frozen=True, slots=True)
class LauncherConfiguration:
    opener: WorktreeOpener | None = None
    diagnostics: tuple[Diagnostic, ...] = ()


def configure_worktree_launcher(
    timeout: float = 10,
    *,
    path: Path | None = None,
    environment: Mapping[str, str] | None = None,
) -> LauncherConfiguration:
    """Load launcher preferences once, retaining settings failures as Diagnostics."""
    # Without a path, the settings file cannot be named.
    source = path
    try:
        source = path if path is not None else default_settings_path()
        settings = load_settings(source)
    except SettingsError as exc:
        return LauncherConfiguration(
            diagnostics=(
                Diagnostic(
                    source="settings" if source is None else f"settings:{source}",
                    code="settings-read",
                    severity="error",
                    message=str(exc),
                ),
            )
        )
    env = environment if environment is not None else os.environ
    return LauncherConfiguration(
        WorktreeLauncher(
            tuple(settings.worktree_open_command)
            if settings.worktree_open_command is not None
            else None,
            env.get("TMUX_PANE"),
            bool(env.get("TMUX")),
            source,
            timeout,
        ),
        settings.diagnostics,
    )

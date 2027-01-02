"""Every Git command of a ``dashpot`` command that takes ``--timeout`` has that limit."""

from __future__ import annotations

import inspect
import sys
from collections.abc import Iterator, Sequence
from functools import partial
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from cyclopts import App
from textual.widgets import Button

from app_harness import (
    SequenceCollector,
    dashboard_app,
)
from conftest import SUITE_CHECKOUT
from dashpot import cli
from dashpot.cli import root as cli_root
from dashpot.cli import work as cli_work
from dashpot.core import git as git_module
from dashpot.core.commands import CommandResult, run_command
from dashpot.core.git import LOCAL_GIT_TIMEOUT, MUTATION_TIMEOUT
from dashpot.sessions.work import start_issue_work
from dashpot.sessions.worker_assignments import assign_worker
from dashpot.ui import launch
from factories import git, init_repository, write_project_config
from helpers import present, wait_until
from test_authentication_cli import MISSING, stub_gh
from test_cleanup_fetch import open_preview
from test_dashboard_cleanup import (
    AFTER,
    BEFORE,
    BRANCH_PREVIEW,
    LOCAL,
    FakeCleaner,
    deleted,
    report,
)
from test_dashboard_fetch import RecordingFetcher
from test_deferred_session_end import DAEMON
from test_event_files import files_app, files_shown
from test_finished_cleanup import SNAPSHOT, FakeFinishedCleaner, confirm, open_list
from test_finished_cleanup import found as finished_list
from test_retained_subagents import WORKER
from test_worker_assignments import LEAD, arc, leading

# Either side of what a command that names no limit gets, so that one shows.
LIMITS = (1.5, 30.0)
assert LIMITS[0] < LOCAL_GIT_TIMEOUT < LIMITS[1]

# A command line for each command that takes ``--timeout``, run from a
# subdirectory of a Project's main checkout.
COMMANDS: dict[str, list[str]] = {
    "": ["--json"],
    "init": ["init", "--markdown", "issues"],
    "map": ["map", "../app.py:1", "--print"],
    "work start": ["work", "start", "arc"],
    "work assign": ["work", "assign", "2", "--worker", WORKER, "--worktree", "{first}"],
    "events": ["events"],
    "issue show": ["issue", "show", "1"],
    "issue list": ["issue", "list"],
    "pr list": ["pr", "list"],
    "worktree create": ["worktree", "create", "3", "--branch", "new"],
    "worktree check": ["worktree", "check", "{first}"],
    "worktree remove": ["worktree", "remove", "../../spare"],
    "branch delete": ["branch", "delete", "merged", "--local", "--remote", "origin"],
    "preflight codex": ["preflight", "codex", "--profile", "absent"],
}
# The commands that change something, whose own Git commands have a floor.
MUTATING = {"worktree create", "worktree remove", "branch delete"}
# Git commands each of these runs only for part of its work, so that the
# Project these tests set up has to lead it there.
REACHED = {
    "": "merge-tree",
    "branch delete": "push",
    "map": "-c core.fsmonitor=false ls-files",
    "worktree create": "worktree add",
}


class RecordedGit:
    """Runs each Git command with ample time, and keeps the limit it was given."""

    def __init__(self) -> None:
        self.given: list[tuple[tuple[str, ...], float]] = []

    def __call__(
        self, args: Sequence[str], cwd: Path, timeout: float, **options: Any
    ) -> CommandResult:
        # Whether Dashpot's own source is modified is asked while it starts,
        # before its options are read.
        if cwd != SUITE_CHECKOUT:
            self.given.append((tuple(args[1:]), timeout))
        return run_command(args, cwd, 60, **options)

    def limits(self) -> set[float]:
        return {limit for _args, limit in self.given}

    def taken(self) -> set[float]:
        """The limits given since this was last asked."""
        limits = self.limits()
        self.given.clear()
        return limits


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> RecordedGit:
    recorder = RecordedGit()
    monkeypatch.setattr(git_module, "run_command", recorder)
    return recorder


@pytest.fixture
def first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A linked Worktree of a Project, run from a directory of its main checkout."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    main, first, _second = arc(tmp_path)
    git(main, "branch", "merged")
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(main, "remote", "add", "origin", str(origin))
    git(main, "push", "-q", "origin", "HEAD", "merged")
    # Neither holds the other's commits, so their content is compared.
    git(first, "commit", "-q", "--allow-empty", "-m", "on the Branch")
    git(main, "commit", "-q", "--allow-empty", "-m", "on the main one")
    git(main, "worktree", "add", "-q", "-b", "spare", str(tmp_path / "spare"))
    (main / "nested").mkdir()
    monkeypatch.chdir(main / "nested")
    return first


def commands_with_a_timeout(app: App, *names: str) -> Iterator[str]:
    """The name of every command under ``app`` whose function takes ``timeout``."""
    if app.default_command is not None:
        taken = inspect.signature(app.default_command).parameters
        if "timeout" in taken:
            yield " ".join(names)
    for name in app:
        if not name.startswith("-"):
            yield from commands_with_a_timeout(app[name], *names, name)


def test_every_command_that_takes_a_timeout_is_checked() -> None:
    assert set(commands_with_a_timeout(cli_root.app)) == set(COMMANDS)


def lead_an_arc(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the ``work`` commands as a Lead at ``main`` that launched a Worker.

    Only they are told that its made-up process is running. Any other command
    would look for it on the host, which a container does not let it do, and a
    Cleanup then refuses.
    """
    leading(main, WORKER)
    for name, value in LEAD.items():
        monkeypatch.setenv(name, value)
    for command in (start_issue_work, assign_worker):
        monkeypatch.setattr(
            cli_work, command.__name__, partial(command, lookup=present(DAEMON))
        )


@pytest.mark.parametrize("limit", LIMITS)
@pytest.mark.parametrize("name", COMMANDS)
def test_a_command_gives_git_its_own_limit_from_the_first_command_on(
    name: str,
    limit: float,
    first: Path,
    monkeypatch: pytest.MonkeyPatch,
    recorded: RecordedGit,
    capsys: pytest.CaptureFixture[str],
) -> None:
    arguments = [one.format(first=first) for one in COMMANDS[name]]
    if name.startswith("work "):
        lead_an_arc(first.parent / "repo", monkeypatch)
        recorded.given.clear()
    if name == "init":
        (first.parent / "repo" / ".dashpot" / "config.json").unlink()
    if name == "map":
        (first.parent / "repo" / "app.py").write_text("def run():\n    pass\n")
        # The dev group's ty.
        monkeypatch.setenv("PATH", str(Path(sys.executable).parent), prepend=":")

    code = cli.main([*arguments, "--timeout", str(limit)])

    # A Codex profile is not set up here: its check gets as far as it can.
    assert code == (2 if name == "preflight codex" else 0), capsys.readouterr()
    assert recorded.given[0][1] == limit
    assert recorded.limits() == (
        {limit, MUTATION_TIMEOUT} if name in MUTATING else {limit}
    )
    if name in REACHED:
        assert any(
            " ".join(args).startswith(REACHED[name]) for args, _ in recorded.given
        )


@pytest.mark.parametrize("limit", LIMITS)
def test_explaining_a_missing_credential_asks_git_within_the_commands_limit(
    limit: float,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    recorded: RecordedGit,
    capsys: pytest.CaptureFixture[str],
) -> None:
    main = init_repository(
        tmp_path / "repo", origin="git@github.com:ned2/dashpot.git"
    ).resolve()
    write_project_config(main, issue_source={"kind": "github"})
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "first")
    linked = tmp_path / "linked"
    git(main, "worktree", "add", "-q", "-b", "topic", str(linked))
    monkeypatch.chdir(linked)
    stub_gh(tmp_path, monkeypatch, MISSING)

    assert cli.main(["issue", "show", "1", f"--timeout={limit}"]) == 2

    assert "runs in the linked Worktree" in capsys.readouterr().err
    assert recorded.limits() == {limit}


@pytest.mark.parametrize("limit", LIMITS)
def test_the_dashboard_is_given_the_limit_it_was_started_with(
    limit: float, first: Path, recorded: RecordedGit
) -> None:
    with mock.patch.object(launch, "DashpotApp") as app:
        app.return_value.return_code = None
        assert cli.main(["--timeout", str(limit)]) == 0

    assert app.call_args.kwargs["git_timeout"] == limit
    assert recorded.limits() == {limit}


@pytest.mark.asyncio
async def test_each_step_of_a_dashboard_cleanup_has_the_dashboards_limit(
    first: Path, recorded: RecordedGit
) -> None:
    limit = LIMITS[1]
    cleaner = FakeCleaner(
        BRANCH_PREVIEW, BRANCH_PREVIEW, reports=[report(BRANCH_PREVIEW, deleted(LOCAL))]
    )
    app = dashboard_app(
        SequenceCollector(BEFORE, BEFORE, AFTER),
        cleaner=cleaner,
        fetcher=RecordingFetcher(),
        git_timeout=limit,
    )
    async with app.run_test(size=(140, 50)) as pilot:
        screen = await open_preview(app, pilot, "branch")
        assert recorded.taken() == {limit}

        await pilot.press("f")
        await wait_until(lambda: len(cleaner.requests) == 2 and not screen.busy)
        assert recorded.taken() == {limit}

        screen.query_one("#cleanup-confirm", Button).press()
        await wait_until(lambda: app.cleanups.cleaning == {})
        assert cleaner.confirmations
        assert recorded.taken() == {limit}


@pytest.mark.asyncio
async def test_removing_finished_worktrees_has_the_dashboards_limit(
    first: Path, recorded: RecordedGit
) -> None:
    limit = LIMITS[1]
    cleaner = FakeFinishedCleaner(finished_list("one"))
    app = dashboard_app(
        SequenceCollector(SNAPSHOT, SNAPSHOT),
        finished_cleaner=cleaner,
        git_timeout=limit,
    )
    async with app.run_test(size=(120, 50)) as pilot:
        await open_list(app, pilot)
        assert recorded.taken() == {limit}

        await confirm(app, pilot)
        await wait_until(lambda: app.cleanups.cleaning == {})
        assert cleaner.confirmed
        assert recorded.taken() == {limit}


@pytest.mark.asyncio
async def test_the_events_tab_finds_worktrees_within_the_dashboards_limit(
    tmp_path: Path, first: Path, recorded: RecordedGit
) -> None:
    limit = LIMITS[1]
    app = files_app(tmp_path, first)
    app.git_timeout = limit
    async with app.run_test(size=(140, 50)) as pilot:
        await files_shown(app, pilot)

    assert recorded.limits() == {limit}

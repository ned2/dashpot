"""What an empty Sessions pane says of the harnesses' integrations, and the check behind it."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from threading import Event, get_ident

import pytest
from textual.widgets import Static

import factories
from app_harness import (
    RELEASE_TIMEOUT,
    SequenceCollector,
    dashboard_app,
    first_load_landed,
    issue,
    settle_screen,
    workspace_snapshot,
)
from dashpot.core.harness_names import Harness
from dashpot.sessions.integrate import (
    INTEGRATION_ORDER,
    IntegrationEnvironment,
    any_harness_integrated,
    configuration_directory,
    install_integration,
    integration,
    remove_integration,
)
from dashpot.ui.app import DashpotApp
from dashpot.ui.launch import harness_check
from helpers import accepted_version, wait_until

NO_INTEGRATED_HARNESS = (
    "no integrated harness found: run dashpot integrate <harness> to see sessions"
)
NO_SESSIONS = "no active sessions"


@pytest.fixture(autouse=True)
def user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A home directory in which no harness has run, for the real check to read."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    return home


def hooks_file(harness: Harness) -> Path:
    """Where a harness's hooks or plugin go, in a configuration directory that exists."""
    spec = integration(harness)
    path = configuration_directory(spec, os.environ).path / spec.hooks_file
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def integrate(harness: Harness, tmp_path: Path) -> None:
    hooks_file(harness)
    command = tmp_path / "bin" / integration(harness).command_name
    command.parent.mkdir(exist_ok=True)
    command.write_text("#!/bin/sh\n")
    command.chmod(0o755)
    install_integration(
        harness,
        command_path=command,
        environment=IntegrationEnvironment(version_probe=accepted_version),
    )


def dashboard(check: Callable[[], bool | None] = harness_check) -> DashpotApp:
    """The dashboard over a Project in which no session is observed."""
    return dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First"))),
        harness_check=check,
    )


def checked(app: DashpotApp) -> bool:
    return first_load_landed(app) and not app.checking_harnesses


def empty_line(app: DashpotApp) -> Static:
    return app.dashboard.sessions_pane().query_one(".list-pane-empty", Static)


async def shown_once_checked() -> str:
    """What the empty Sessions pane says once the real check has landed."""
    app = dashboard()
    async with app.run_test(size=(80, 24)):
        await wait_until(lambda: checked(app))
        assert empty_line(app).display
        return str(empty_line(app).render())


@pytest.mark.asyncio
async def test_with_no_harness_integrated_the_empty_pane_names_the_command() -> None:
    app = dashboard()

    async with app.run_test(size=(80, 24)) as pilot:
        await wait_until(lambda: checked(app))
        await settle_screen(app, pilot, "the Dashboard")

        line = empty_line(app)
        assert str(line.render()) == NO_INTEGRATED_HARNESS
        assert line.content_region.width >= len(NO_INTEGRATED_HARNESS)
        assert line.region.height == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("harness", INTEGRATION_ORDER)
async def test_with_one_harness_integrated_the_empty_pane_says_no_active_sessions(
    harness: Harness, tmp_path: Path
) -> None:
    integrate(harness, tmp_path)

    assert any_harness_integrated() is True
    assert await shown_once_checked() == NO_SESSIONS


@pytest.mark.asyncio
@pytest.mark.parametrize("harness", INTEGRATION_ORDER)
@pytest.mark.parametrize("fault", ["not text", "a directory", "a dangling link"])
async def test_hooks_that_cannot_be_read_are_not_reported_as_absent(
    fault: str, harness: Harness
) -> None:
    path = hooks_file(harness)
    if fault == "not text":
        path.write_bytes(b"\xff\xfe{")
    elif fault == "a dangling link":
        path.symlink_to("moved")
    else:
        path.mkdir()

    assert any_harness_integrated() is None
    assert await shown_once_checked() == NO_SESSIONS


@pytest.mark.parametrize("harness", INTEGRATION_ORDER)
def test_a_dangling_link_to_the_configuration_directory_is_not_reported_as_absent(
    harness: Harness,
) -> None:
    home = configuration_directory(integration(harness), os.environ).path
    home.parent.mkdir(exist_ok=True)
    home.symlink_to("moved")

    assert any_harness_integrated() is None


@pytest.mark.asyncio
@pytest.mark.skipif(os.geteuid() == 0, reason="root searches any directory")
@pytest.mark.parametrize("harness", INTEGRATION_ORDER)
async def test_hooks_in_a_directory_that_cannot_be_searched_are_not_reported_as_absent(
    harness: Harness,
) -> None:
    directory = hooks_file(harness).parent
    directory.chmod(0)
    try:
        assert any_harness_integrated() is None
        assert await shown_once_checked() == NO_SESSIONS
    finally:
        directory.chmod(0o755)


@pytest.mark.asyncio
async def test_an_unusable_configuration_directory_is_not_reported_as_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPENCODE_CONFIG_DIR", "relative")

    assert any_harness_integrated() is None
    assert await shown_once_checked() == NO_SESSIONS


@pytest.mark.asyncio
async def test_a_partial_integration_is_not_reported_as_absent(tmp_path: Path) -> None:
    integrate("claude-code", tmp_path)
    hooks_file("claude-code").unlink()

    assert any_harness_integrated() is None
    assert await shown_once_checked() == NO_SESSIONS


def test_an_integrated_harness_is_found_beside_one_that_cannot_be_read(
    tmp_path: Path,
) -> None:
    hooks_file("claude-code").write_text("{")
    integrate("codex", tmp_path)

    assert any_harness_integrated() is True


def test_hooks_of_other_tools_alone_are_no_integration() -> None:
    hooks_file("claude-code").write_text('{"hooks": {}}')
    hooks_file("opencode").write_text("// someone else's plugin\n")

    assert any_harness_integrated() is False


def test_the_check_starts_no_harness_and_writes_nothing(
    tmp_path: Path, user_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    programs = tmp_path / "programs"
    programs.mkdir()
    started = tmp_path / "started"
    for name in ("claude", "codex", "opencode"):
        (programs / name).write_text(f"#!/bin/sh\necho {name} >> '{started}'\n")
        (programs / name).chmod(0o755)
    integrate("codex", tmp_path)
    # Partial, so that the check goes on to read every harness.
    hooks_file("codex").unlink()
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")

    def tree() -> dict[Path, tuple[int, bytes | None]]:
        return {
            path: (
                path.stat().st_mtime_ns,
                path.read_bytes() if path.is_file() else None,
            )
            for path in (user_home, *user_home.rglob("*"))
        }

    before = tree()

    assert harness_check() is None

    assert tree() == before
    assert not started.exists()


@pytest.mark.asyncio
async def test_an_observed_session_is_listed_with_no_harness_integrated() -> None:
    first = issue("test/repo#1", "First")
    run = factories.agent_run("run", "project:test-repo", target_path="/repo")
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(first, runs=[run])),
        harness_check=harness_check,
    )

    async with app.run_test(size=(80, 24)):
        await wait_until(lambda: checked(app))

        assert app.any_harness_integrated is False
        assert app.dashboard.sessions_pane().count == 1
        assert app.dashboard.sessions_pane().table.row_count == 1
        assert not empty_line(app).display


@pytest.mark.asyncio
async def test_the_pane_follows_an_integration_installed_then_removed(
    tmp_path: Path,
) -> None:
    app = dashboard()

    async with app.run_test(size=(80, 24)) as pilot:
        await wait_until(lambda: checked(app))
        assert str(empty_line(app).render()) == NO_INTEGRATED_HARNESS

        # The next automatic refresh notices, with no key pressed.
        integrate("codex", tmp_path)
        app.timer_refresh()
        await wait_until(lambda: str(empty_line(app).render()) == NO_SESSIONS)

        # An integrated harness is checked again only when a person asks.
        remove_integration("codex")
        app.timer_refresh()
        assert not app.checking_harnesses
        await pilot.press("r")
        await wait_until(lambda: str(empty_line(app).render()) == NO_INTEGRATED_HARNESS)


@pytest.mark.asyncio
async def test_the_dashboard_loads_while_the_check_still_runs() -> None:
    release = Event()
    threads: list[int] = []

    def slow() -> bool | None:
        threads.append(get_ident())
        release.wait(RELEASE_TIMEOUT)
        return False

    app = dashboard(slow)

    async with app.run_test(size=(80, 24)):
        try:
            await wait_until(lambda: first_load_landed(app))
            assert app.checking_harnesses
            assert str(empty_line(app).render()) == NO_SESSIONS
        finally:
            release.set()
        await wait_until(lambda: str(empty_line(app).render()) == NO_INTEGRATED_HARNESS)
        assert threads
        assert get_ident() not in threads


@pytest.mark.asyncio
async def test_a_check_that_fails_leaves_the_pane_saying_no_active_sessions() -> None:
    asked: list[bool] = []

    def fail() -> bool | None:
        asked.append(True)
        raise RuntimeError("no home directory")

    app = dashboard(fail)

    async with app.run_test(size=(80, 24)):
        await wait_until(lambda: checked(app))

        assert asked == [True]
        assert str(empty_line(app).render()) == NO_SESSIONS

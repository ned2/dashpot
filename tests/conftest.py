"""Shared pytest fixtures over the factories in ``factories.py``."""

from __future__ import annotations

import asyncio
import gc
import os
import tempfile
import time
from collections.abc import AsyncGenerator, Generator, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any

import pytest
from textual.app import App
from textual.css import stylesheet
from textual.pilot import Pilot

from dashpot.sessions.harnesses import HARNESS_SHELL_VARIABLES
from dashpot.sessions.working_directories import WorkingDirectories
from factories import init_repository
from parsed_css import ParsedCss
from private_tmux import PrivateTmux, private_tmux_server

SUITE_CHECKOUT = Path(__file__).resolve().parents[1]

# How many more containers Python makes than it frees before it looks for
# reference cycles: 2,000 by default. More than this did not reliably save more
# time, and would report later what a test left open (docs/ci-performance.md).
GARBAGE_THRESHOLD = 10_000

# Settings Git takes from the environment over every configuration file.
INHERITED_GIT_SETTINGS = (
    "GIT_CONFIG_PARAMETERS",
    "GIT_CONFIG_COUNT",
    "GIT_AUTHOR_NAME",
    "GIT_AUTHOR_EMAIL",
    "GIT_COMMITTER_NAME",
    "GIT_COMMITTER_EMAIL",
)


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add a switch for each of the suite's own speedups, for diagnosing a test."""
    group = parser.getgroup("dashpot", "Dashpot's test suite")
    group.addoption(
        "--python-gc",
        action="store_true",
        help="leave garbage collection as Python sets it, not frozen and rarer",
    )
    group.addoption(
        "--parse-css-per-app",
        action="store_true",
        help="have each Textual app parse its own CSS, as the dashpot command does",
    )


def pytest_xdist_auto_num_workers(config: pytest.Config) -> int | None:
    """Bound automatic local workers while reserving CPU capacity."""
    if config.option.numprocesses != "auto":
        return None
    return max(1, min(8, (os.process_cpu_count() or 1) // 2))


def freeze_heap() -> None:
    """Leave everything now alive out of later garbage collections.

    Garbage goes first, so what it left open is reported now rather than when
    the worker's last test ends.
    """
    gc.collect()
    gc.freeze()


@pytest.fixture(scope="session", autouse=True)
def rarer_garbage_collection(request: pytest.FixtureRequest) -> Iterator[None]:
    """Collect garbage less often, and once more as each worker's last test ends.

    What collecting the tests loaded mostly lives as long as the process, so
    it is frozen until then. The last collection is a check, whatever the
    settings: under xdist, pytest's own comes too late for an unclosed
    resource or an unawaited coroutine it finds to fail the run.
    """
    if not request.config.getoption("--python-gc"):
        freeze_heap()
        gc.set_threshold(GARBAGE_THRESHOLD)
    yield
    # A frozen object that has become garbage since is found only once thawed.
    gc.unfreeze()
    gc.collect()


@pytest.fixture(scope="session", autouse=True)
def css_parsed_once(request: pytest.FixtureRequest) -> Iterator[None]:
    """Parse each stylesheet once per worker, giving every app rules of its own.

    A process a test starts, such as the real ``dashpot`` command, parses for
    itself.
    """
    with pytest.MonkeyPatch.context() as monkeypatch:
        if not request.config.getoption("--parse-css-per-app"):
            monkeypatch.setattr(stylesheet, "parse", ParsedCss(stylesheet.parse))
        yield


@pytest.fixture(autouse=True)
def isolated_settings(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep every test from reading the machine-local settings of whoever runs it.

    That includes the harnesses' own configuration directories, which their
    variables would otherwise point ``integrate`` at, whatever ``HOME`` a
    test sets.
    """
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("xdg-config")))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.delenv("OPENCODE_CONFIG_DIR", raising=False)


@pytest.fixture(autouse=True)
def no_enclosing_harness_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start every test outside any harness's shell, as far as variables tell.

    An agent that runs the suite passes it the variables that identify its own
    Agent Session, which Dashpot would read in place of what a test sets up.
    The environment reaches every process a test starts too. A test that
    needs one of them sets it.
    """
    for name in HARNESS_SHELL_VARIABLES:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def no_shared_hook_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep every test out of the hook store of whoever runs the suite.

    An exported ``DASHPOT_STATE_DIR`` takes precedence over the
    ``XDG_STATE_HOME`` each test gets, so all of them would share the one
    store it names. The environment reaches every process a test starts too.
    A test that needs the variable sets it.
    """
    monkeypatch.delenv("DASHPOT_STATE_DIR", raising=False)


@pytest.fixture(autouse=True)
def quiet_event_log(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Record no Runtime Event from any test, in this checkout or the user's state.

    The environment reaches every process a test starts too. An Event Log
    test opts in with a directory of its own; one that sets a level without
    naming a directory still writes only to a temporary directory.
    """
    monkeypatch.setenv("DASHPOT_EVENT_LEVEL", "off")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("xdg-state")))


@pytest.fixture(autouse=True)
def bounded_checkout_search(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep every search for an enclosing checkout inside the suite's temporary tree.

    Whatever holds the host's temporary directory — a stray ``.git`` there
    once made ``/tmp`` a checkout (#359) — a test's directory is outside every
    checkout it did not make, to Git and to Dashpot alike.
    """
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path_factory.getbasetemp()))


@pytest.fixture(scope="session")
def suite_git_config(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The suite's own global Git configuration, in place of whoever runs it.

    It trusts this checkout, which a test's Git reads (``maintain_docs.py``
    lists its documents): CI's minimum-Git job runs as root over a checkout
    another user owns, and trusts it only through a global
    ``safe.directory`` this configuration replaces. Git's automatic
    maintenance is off, since no test repository lives long enough to need it.
    """
    root = tmp_path_factory.mktemp("git-config")
    hooks = root / "hooks"
    hooks.mkdir()
    config = root / "gitconfig"
    config.write_text(
        "[user]\n"
        "\tname = Dashpot Tests\n"
        "\temail = tests@example.invalid\n"
        "[commit]\n"
        "\tgpgsign = false\n"
        "[tag]\n"
        "\tgpgsign = false\n"
        "[maintenance]\n"
        "\tauto = false\n"
        "[gc]\n"
        "\tauto = 0\n"
        "[init]\n"
        "\tdefaultBranch = main\n"
        "[core]\n"
        f"\thooksPath = {hooks}\n"
        "[safe]\n"
        f"\tdirectory = {SUITE_CHECKOUT}\n"
    )
    return config


@pytest.fixture(autouse=True)
def isolated_git_config(
    suite_git_config: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run every Git command a test starts under the suite's configuration.

    A developer's global or system configuration would otherwise reach each
    test repository: ``commit.gpgsign`` makes every commit need a reachable
    signing agent, and ``core.hooksPath`` runs that developer's own hooks.
    The hooks path names an empty directory, so no hook runs in a test
    repository either. Configuration and identity the developer's
    environment passes to Git are dropped too. The environment reaches
    every process a test starts, the CLI's included.
    """
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(suite_git_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in INHERITED_GIT_SETTINGS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(scope="session")
def harness_stubs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A directory whose ``codex``, ``claude`` and ``opencode`` answer nothing and fail."""
    directory = tmp_path_factory.mktemp("harness-stubs")
    for program in ("codex", "claude", "opencode"):
        stub = directory / program
        stub.write_text(
            f"#!/bin/sh\necho 'Error: the suite runs no {program}' >&2\nexit 1\n"
        )
        stub.chmod(0o755)
    return directory


@pytest.fixture(autouse=True)
def no_real_harness(harness_stubs: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the harnesses of whoever runs the suite from starting in any test.

    ``integrate`` and its ``--status`` ask the harness on PATH for its
    version, and Codex which hooks it runs (ADR 0175), which writes to its
    configuration directory. The stubs are first on PATH, so they stand in for
    every process a test starts too; a test of a probe puts its own program
    ahead of them.
    """
    monkeypatch.setenv(
        "PATH", f"{harness_stubs}{os.pathsep}{os.environ.get('PATH', os.defpath)}"
    )


@pytest.fixture(autouse=True)
def eager_app_tasks(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run every Textual app a test starts with eager tasks, as ``App.run`` does.

    ``App.run_test`` alone leaves the event loop's own task factory, which
    starts an app in an order the ``dashpot`` command never has: a crash on
    every real start once passed the whole suite (#964).
    """
    run_test = App.run_test

    @asynccontextmanager
    async def run_test_eagerly(
        app: App[Any], **options: Any
    ) -> AsyncGenerator[Pilot[Any]]:
        loop = asyncio.get_running_loop()
        before = loop.get_task_factory()
        loop.set_task_factory(asyncio.eager_task_factory)
        try:
            async with run_test(app, **options) as pilot:
                yield pilot
        finally:
            loop.set_task_factory(before)

    monkeypatch.setattr(App, "run_test", run_test_eagerly)


@pytest.fixture
def git_repository(tmp_path: Path) -> Path:
    """An empty Git repository at ``tmp_path / "repo"``."""
    return init_repository(tmp_path / "repo")


@pytest.fixture
def runtime_directory(monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Where open maps listen, apart from those of the person running the suite.

    The path of a socket has a short limit, which pytest's own directories can pass.
    """
    with tempfile.TemporaryDirectory(prefix="dpr", dir="/tmp") as directory:
        monkeypatch.setenv("XDG_RUNTIME_DIR", directory)
        yield Path(directory)


@pytest.fixture
def private_tmux() -> Iterator[PrivateTmux]:
    """A tmux server of the test's own, holding one tmux session, ``dash``."""
    with private_tmux_server() as server:
        yield server


@pytest.fixture(autouse=True)
def no_host_processes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Read no working directory of this host's processes unless a test passes a scan.

    Every Worktree preview and check scans the host for processes inside the
    Worktree (ADR 0104). Read for real, the scan depends on what else runs:
    inside a sandbox's PID namespace it reports itself incomplete, which
    adds a line to every removable report, and on macOS it runs ``lsof``.
    A test that means to find a process passes its own scan, and the host
    reader's own tests call it directly, which this replacement never reaches.
    """
    monkeypatch.setattr(
        "dashpot.sessions.working_directories.host_working_directories",
        lambda: WorkingDirectories(),
    )


@pytest.fixture
def local_clock_ten_hours_ahead() -> Iterator[None]:
    """Set the local clock ten hours ahead of UTC, so a time shown in UTC stands out."""
    with _local_clock("<+10>-10"):
        yield


@pytest.fixture(params=["-08:00", "+10:00"])
def local_clock_either_side_of_utc(request: pytest.FixtureRequest) -> Iterator[str]:
    """Set the local clock west of UTC, then east of it, and name its offset.

    An instant at either end of what ``datetime`` holds overflows on one side
    only, so a test of one side alone can miss it.
    """
    offset = request.param
    assert isinstance(offset, str)
    with _local_clock({"-08:00": "<-08>8", "+10:00": "<+10>-10"}[offset]):
        yield offset


@contextmanager
def _local_clock(zone: str) -> Generator[None]:
    """Run with the local clock in one POSIX ``TZ`` zone, then restore it."""
    before = os.environ.get("TZ")
    os.environ["TZ"] = zone
    time.tzset()
    try:
        yield
    finally:
        if before is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = before
        time.tzset()

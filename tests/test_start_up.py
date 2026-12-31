from __future__ import annotations

import gc
import io
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import pytest

import dashpot
from conftest import freeze_heap
from dashpot import entry
from dashpot.cli.root import app, main
from dashpot.core.pydantic import DashpotModel, PublishedModel, build_deferred_models
from dashpot.github.github import LatestRateLimit
from dashpot.observation.collect import ObservationScheduler
from dashpot.sessions.processes import ProcessObservation, local_process_lookup
from dashpot.sessions.session_identity import IssueWorkError, identify_agent_session
from dashpot.ui import launch


@pytest.fixture
def collector_restored() -> Iterator[None]:
    collecting = gc.isenabled()
    # The suite freezes its own heap, which would answer for the freeze a test
    # checks and is frozen again after it.
    frozen = gc.get_freeze_count() > 0
    gc.unfreeze()
    yield
    gc.unfreeze()
    (gc.enable if collecting else gc.disable)()
    if frozen:
        freeze_heap()


@pytest.mark.parametrize("name", dashpot.__all__)
def test_the_package_exports_each_model_from_the_module_that_owns_it(name: str) -> None:
    # Read once, an export is kept in the package; drop it to load it again.
    vars(dashpot).pop(name, None)

    exported = getattr(dashpot, name)

    assert exported.__name__ == name
    assert vars(sys.modules[exported.__module__])[name] is exported
    assert vars(dashpot)[name] is exported


def test_the_package_lists_its_exports_before_they_load() -> None:
    probe = (
        "import dashpot, sys; print(set(dashpot.__all__) <= set(dir(dashpot)), "
        "'pydantic' in sys.modules); "
        "from dashpot import *; print(WorkspaceSnapshot.__name__)"
    )

    printed = subprocess.check_output([sys.executable, "-c", probe], text=True)

    assert printed.splitlines() == ["True False", "WorkspaceSnapshot"]


def test_the_package_has_no_other_attribute() -> None:
    with pytest.raises(AttributeError, match="has no attribute 'Snapshot'"):
        getattr(dashpot, "Snapshot")  # ruff: ignore[getattr-with-constant] - ty knows it has none


def test_a_model_builds_its_validator_when_it_is_first_used() -> None:
    class Waiting(PublishedModel):
        count: int

    assert not Waiting.__pydantic_complete__
    assert Waiting.model_validate({"count": 2}).count == 2
    assert Waiting.__pydantic_complete__


def test_every_deferred_model_can_be_built_before_threads_share_it() -> None:
    class Base(DashpotModel):
        name: str

    class Derived(Base):
        count: int

    build_deferred_models(Base)

    assert Derived.__pydantic_complete__
    assert not Base.__pydantic_complete__
    build_deferred_models()
    assert Base.__pydantic_complete__


def test_a_snapshots_threads_neither_define_nor_build_a_model(checkout: Path) -> None:
    probe = """
import json
from pathlib import Path
from dashpot.composition import ObservationOptions, create_collector
from dashpot.core.pydantic import DashpotModel
from dashpot.project.init import initialize_project

def models(base):
    for model in base.__subclasses__():
        yield model
        yield from models(model)

initialize_project(Path.cwd(), markdown_path="issues")
collector = create_collector(ObservationOptions(), recurring=False)
shared = set(models(DashpotModel))
waiting = [model.__name__ for model in shared if not model.__pydantic_complete__]
collector.refresh()
defined = [model.__name__ for model in set(models(DashpotModel)) - shared]
print(json.dumps([len(shared) > 50, waiting, defined]))
"""
    (checkout / "issues").mkdir()

    printed = subprocess.check_output(
        [sys.executable, "-c", probe], cwd=checkout, text=True
    )

    assert json.loads(printed) == [True, [], []]


def test_the_dashboards_models_are_built_before_its_app_starts_threads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Waiting(PublishedModel):
        count: int

    built: list[bool] = []

    class Stopped(Exception):
        pass

    def start(*_arguments: object, **_options: object) -> None:
        built.append(Waiting.__pydantic_complete__)
        raise Stopped

    monkeypatch.setattr(launch, "DashpotApp", start)
    collector = mock.create_autospec(ObservationScheduler, instance=True)

    with pytest.raises(Stopped):
        launch.run_dashboard(
            collector,
            {},
            rate_limit=LatestRateLimit(),
            refresh_seconds=0,
            query_refresh_seconds=0,
            unattended_seconds=None,
            timeout=1,
            event_log=None,
        )

    assert built == [True]


def observe_twice(pid: int) -> ProcessObservation:
    """Observe a process, failing unless a second observation is the first again."""
    observed = local_process_lookup(pid)
    assert local_process_lookup(pid) is observed
    return observed


def test_identifying_the_session_observes_each_process_once(tmp_path: Path) -> None:
    asked: list[int] = []

    def lookup(pid: int) -> ProcessObservation:
        asked.append(pid)
        return observe_twice(pid)

    with pytest.raises(IssueWorkError, match="no supported agent session"):
        identify_agent_session(lookup, environ={}, worktree=tmp_path, stores=[])

    assert asked


def test_work_show_observes_each_process_once(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    observed: list[ProcessObservation] = []

    def show(_current: Path) -> list[str]:
        observed.append(observe_twice(os.getpid()))
        return []

    monkeypatch.chdir(checkout)
    monkeypatch.setattr("dashpot.cli.work.show_issue_work", show)
    monkeypatch.setattr("dashpot.cli.work.show_session_events", show)

    assert main(["work", "show"]) == 0
    assert observed[0] is observed[1]


@pytest.mark.usefixtures("collector_restored")
@pytest.mark.parametrize("collecting", [True, False])
def test_loading_pauses_garbage_collection_and_leaves_it_as_it_was(
    collecting: bool,
) -> None:
    (gc.enable if collecting else gc.disable)()

    with entry.loading():
        paused = not gc.isenabled()

    assert paused
    assert gc.isenabled() is collecting
    assert gc.get_freeze_count() > 0


@pytest.mark.usefixtures("collector_restored")
def test_a_module_that_fails_to_load_leaves_garbage_collection_on() -> None:
    gc.enable()

    with pytest.raises(ImportError), entry.loading():
        raise ImportError

    assert gc.isenabled()


@pytest.mark.usefixtures("collector_restored")
@pytest.mark.parametrize(
    ("command", "runs"),
    [
        (entry.dashpot, "dashpot.cli.main"),
        (entry.codex_hook, "dashpot.hook.main"),
        (entry.claude_code_hook, "dashpot.hook.claude_code_main"),
        (entry.opencode_hook, "dashpot.hook.opencode_main"),
    ],
)
def test_an_installed_command_exits_with_the_status_of_what_it_runs(
    command: object, runs: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert callable(command)
    collecting: list[bool] = []

    def run(stream: object = None) -> int:
        collecting.append(gc.isenabled())
        return 7

    monkeypatch.setattr(runs, run)
    # Two of the hooks read their input before the publisher loads (ADR 0226,
    # ADR 0253).
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(b"{}")))

    assert command() == 7
    assert collecting == [True]


def loaded_by(code: str, checkout: Path, stdin: str = "") -> set[str]:
    """The ``dashpot`` modules a fresh interpreter holds once ``code`` has run."""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            f"import sys, json\n{code}\nprint(json.dumps(sorted(sys.modules)))",
        ],
        cwd=checkout,
        input=stdin,
        capture_output=True,
        text=True,
        check=True,
    )
    return set(json.loads(result.stdout.splitlines()[-1]))


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    return tmp_path


def test_work_show_loads_no_other_command_group(checkout: Path) -> None:
    loaded = loaded_by(
        "from dashpot.cli import main; assert main(['work', 'show']) == 0", checkout
    )

    groups = {name for name in loaded if name.startswith("dashpot.cli.")}
    assert groups == {
        "dashpot.cli.observe",
        "dashpot.cli.root",
        "dashpot.cli.shared",
        "dashpot.cli.work",
    }
    assert not {"textual", "dashpot.core.model", "dashpot.github.github"} & loaded


def test_a_claude_code_hook_event_loads_no_other_harness_publisher(
    checkout: Path,
) -> None:
    event = {
        "session_id": "s1",
        "hook_event_name": "UserPromptSubmit",
        "cwd": str(checkout),
    }

    loaded = loaded_by(
        "from dashpot.hook import claude_code_main; claude_code_main()",
        checkout,
        json.dumps(event),
    )

    assert "dashpot.sessions.hook_publish" in loaded
    assert (
        not {
            "cyclopts",
            "dashpot.core.model",
            "dashpot.sessions.opencode_publish",
        }
        & loaded
    )


def test_the_help_describes_every_command_group(checkout: Path) -> None:
    # A fresh process, since a group another test loaded would be described
    # whether or not the help loads it.
    listed = subprocess.check_output(
        [sys.executable, "-m", "dashpot", "--help"],
        cwd=checkout,
        env={**os.environ, "COLUMNS": "200"},
        text=True,
    )

    rows = [line.strip("│ ") for line in listed.splitlines()]
    for name, group in app.resolved_commands().items():
        if name.startswith("-"):
            continue
        assert group.help is not None
        summary = group.help.splitlines()[0]
        assert any(
            row.startswith(f"{name} ") and row.endswith(summary) for row in rows
        ), name

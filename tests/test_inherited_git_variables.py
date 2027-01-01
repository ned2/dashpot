"""The directory decides which Repository Git uses, whatever Dashpot inherits."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from dashpot import cli, composition
from dashpot.core.commands import REPOSITORY_VARIABLES, run_command
from dashpot.core.git import Git, git_runner
from dashpot.repository.worktree_launcher import run_launch_command
from dashpot.sessions.hook_records import build_hook_record
from factories import WORKTREE_PROTOCOL_ISSUES, dashpot_project, git

# What a person sets for every Repository, which has to go on reaching Git.
PERSONAL = {
    "GIT_ASKPASS": "askpass",
    "GIT_CEILING_DIRECTORIES": "/ceiling",
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_GLOBAL": "/global",
    "GIT_CONFIG_KEY_0": "dashpot.counted",
    "GIT_CONFIG_PARAMETERS": "'dashpot.given'='yes'",
    "GIT_CONFIG_VALUE_0": "yes",
    "GIT_SSH_COMMAND": "ssh -F own",
}


@dataclass(frozen=True, slots=True)
class Checkouts:
    """A Project with four linked Worktrees, and a Repository apart from it."""

    project: Path
    # Has a commit of its own, so its files and index differ from the others'.
    ahead: Path
    # Holds one untracked file.
    untracked: Path
    # Holds a change in its index alone: the file itself is as committed.
    staged: Path
    # Clean, and at the commit ``staged`` is at.
    level: Path
    other: Path


@pytest.fixture
def checkouts(tmp_path: Path) -> Checkouts:
    root = tmp_path.resolve()
    project = dashpot_project(root / "project", issues=WORKTREE_PROTOCOL_ISSUES)
    other = dashpot_project(root / "other", project_id="project:other")
    for repository in (project, other):
        (repository / "tracked").write_text("committed\n")
        git(repository, "add", "-A")
        git(repository, "commit", "-qm", f"Start {repository.name}")
        git(repository, "branch", "-M", "main")
        git(repository, "branch", "done")
    linked = {name: root / name for name in ("ahead", "untracked", "staged", "level")}
    for name, path in linked.items():
        git(project, "worktree", "add", "-q", str(path), "-b", name)
    (linked["ahead"] / "added").write_text("new\n")
    git(linked["ahead"], "add", "added")
    git(linked["ahead"], "commit", "-qm", "Add a file")
    (linked["untracked"] / "notes").write_text("only here\n")
    (linked["staged"] / "tracked").write_text("only in the index\n")
    git(linked["staged"], "add", "tracked")
    (linked["staged"] / "tracked").write_text("committed\n")
    return Checkouts(project=project, other=other, **linked)


Inherited = Callable[[Checkouts], Mapping[str, str]]


def from_an_alias(at: Checkouts) -> Mapping[str, str]:
    """What Git exports to a shell alias in a linked Worktree."""
    return {"GIT_DIR": str(at.project / ".git/worktrees/ahead"), "GIT_PREFIX": ""}


def from_a_commit_hook(at: Checkouts) -> Mapping[str, str]:
    """What Git exports to a commit hook in a linked Worktree."""
    directory = at.project / ".git/worktrees/ahead"
    return {"GIT_DIR": str(directory), "GIT_INDEX_FILE": str(directory / "index")}


def from_a_commit_hook_at_the_same_commit(at: Checkouts) -> Mapping[str, str]:
    """The same, where the hook's index hides a change held only in another's."""
    directory = at.project / ".git/worktrees/level"
    return {"GIT_DIR": str(directory), "GIT_INDEX_FILE": str(directory / "index")}


def from_a_hook_in_the_main_checkout(_at: Checkouts) -> Mapping[str, str]:
    """What Git exports to a commit hook in the main checkout."""
    return {"GIT_INDEX_FILE": ".git/index"}


def naming_the_clean_main_checkout(at: Checkouts) -> Mapping[str, str]:
    """Both variables, as a wrapper or ``git --git-dir --work-tree`` sets them."""
    return {"GIT_DIR": str(at.project / ".git"), "GIT_WORK_TREE": str(at.project)}


def naming_another_repository(at: Checkouts) -> Mapping[str, str]:
    """Each variable the Issue lists, naming a Repository nobody asked about."""
    directory = at.other / ".git"
    return {
        "GIT_ALTERNATE_OBJECT_DIRECTORIES": str(directory / "objects"),
        "GIT_COMMON_DIR": str(directory),
        "GIT_DIR": str(directory),
        "GIT_INDEX_FILE": str(directory / "index"),
        "GIT_OBJECT_DIRECTORY": str(directory / "objects"),
        "GIT_WORK_TREE": str(at.other),
    }


every_start = pytest.mark.parametrize(
    "inherited",
    [
        from_an_alias,
        from_a_commit_hook,
        from_a_commit_hook_at_the_same_commit,
        from_a_hook_in_the_main_checkout,
        naming_the_clean_main_checkout,
        naming_another_repository,
    ],
)


class Dashpot:
    """Runs ``dashpot`` in a directory, with or without inherited variables."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        self._monkeypatch = monkeypatch
        self._capsys = capsys

    def __call__(
        self, cwd: Path, *args: str, inherited: Mapping[str, str] | None = None
    ) -> tuple[int, str]:
        with self._monkeypatch.context() as patch:
            patch.chdir(cwd)
            for name, value in (inherited or {}).items():
                patch.setenv(name, value)
            code = cli.main([*args])
        shown = self._capsys.readouterr()
        return code, shown.out + shown.err


@pytest.fixture
def dashpot(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> Dashpot:
    return Dashpot(monkeypatch, capsys)


def observed(document: str) -> dict[str, Any]:
    """The paths, Branches and dirty states of a ``dashpot --json`` answer."""
    (project,) = json.loads(document)["projects"]
    snapshot = project["snapshot"]
    return {
        "anchor": project["primaryAnchor"],
        "targets": {
            target["path"]: (target["branch"], target["head"], target["dirty"])
            for target in snapshot["observationTargets"]
        },
        "branches": {
            branch["refname"]: (branch["head"], branch["checkedOutAt"])
            for branch in snapshot["branches"]
        },
    }


# --- The runner ---------------------------------------------------------------


def environment_of(output: str) -> dict[str, str]:
    """What ``env`` printed of Git's variables."""
    pairs = (line.partition("=") for line in output.splitlines())
    return {name: value for name, _, value in pairs if name.startswith("GIT_")}


def test_a_command_inherits_a_persons_settings_but_no_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in REPOSITORY_VARIABLES:
        monkeypatch.setenv(name, "inherited")
    for name, value in PERSONAL.items():
        monkeypatch.setenv(name, value)

    ran = environment_of(run_command(["env"], tmp_path, 10).stdout)
    launched = environment_of(run_launch_command(["env"], tmp_path, 10).stdout)

    for found in (ran, launched):
        assert not REPOSITORY_VARIABLES & found.keys()
        assert PERSONAL.items() <= found.items()


def test_a_value_given_for_one_command_replaces_the_inherited_one(
    checkouts: Checkouts, monkeypatch: pytest.MonkeyPatch
) -> None:
    others_objects = str(checkouts.other / ".git/objects")
    only_in_other = git(checkouts.other, "rev-parse", "HEAD")
    question = ("cat-file", "-e", only_in_other)
    monkeypatch.setenv("GIT_ALTERNATE_OBJECT_DIRECTORIES", others_objects)
    monkeypatch.setenv("GIT_OBJECT_DIRECTORY", "/inherited")

    given = git_runner({"GIT_ALTERNATE_OBJECT_DIRECTORIES": others_objects})

    assert Git(checkouts.project).run(*question).returncode != 0
    assert Git(checkouts.project, runner=given).run(*question).returncode == 0


def test_configuration_from_the_environment_still_reaches_git(
    checkouts: Checkouts, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("COUNT", "KEY_0", "VALUE_0", "PARAMETERS"):
        monkeypatch.setenv(f"GIT_CONFIG_{name}", PERSONAL[f"GIT_CONFIG_{name}"])
    asked = Git(checkouts.project)

    assert asked.text("config", "--get", "dashpot.counted") == "yes"
    assert asked.text("config", "--get", "dashpot.given") == "yes"


# --- Observation --------------------------------------------------------------


@every_start
@pytest.mark.parametrize("start", ["project", "ahead"])
def test_an_observation_is_the_same_with_the_variables(
    checkouts: Checkouts, dashpot: Dashpot, inherited: Inherited, start: str
) -> None:
    cwd = getattr(checkouts, start)
    _, plain = dashpot(cwd, "--json")

    _, answered = dashpot(cwd, "--json", inherited=inherited(checkouts))

    expected = observed(plain)
    assert observed(answered) == expected
    assert {
        Path(path): dirty for path, (_, _, dirty) in expected["targets"].items()
    } == {
        checkouts.project: False,
        checkouts.ahead: False,
        checkouts.untracked: True,
        checkouts.staged: True,
        checkouts.level: False,
    }


@pytest.mark.parametrize("start", ["project", "ahead"])
def test_a_git_alias_observes_what_the_command_does(
    checkouts: Checkouts, dashpot: Dashpot, start: str
) -> None:
    cwd = getattr(checkouts, start)
    _, plain = dashpot(cwd, "--json")
    command = shlex.join([sys.executable, "-m", "dashpot", "--json"])

    answered = subprocess.run(
        ["git", "-c", f"alias.dash=!{command}", "dash"],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )

    assert observed(answered.stdout) == observed(plain)


@every_start
def test_a_hook_record_names_the_sessions_own_checkout(
    checkouts: Checkouts, monkeypatch: pytest.MonkeyPatch, inherited: Inherited
) -> None:
    inside = checkouts.staged / "directory"
    inside.mkdir()
    for name, value in inherited(checkouts).items():
        monkeypatch.setenv(name, value)

    record = build_hook_record(
        {
            "session_id": "one",
            "cwd": str(inside),
            "hook_event_name": "UserPromptSubmit",
        },
        harness="claude-code",
        process_unobservable="sandboxed",
    )

    assert record.repository_root == str(checkouts.staged)
    assert record.branch == "staged"


# --- Management commands ------------------------------------------------------


@every_start
def test_a_branch_is_deleted_in_the_repository_of_the_directory(
    checkouts: Checkouts, dashpot: Dashpot, inherited: Inherited
) -> None:
    # The Issue's reproduction: both Repositories have a Branch of that name.
    variables = inherited(checkouts)
    both = (checkouts.project, checkouts.other)
    for there, elsewhere in (both, both[::-1]):
        code, shown = dashpot(
            there, "branch", "delete", "done", "--local", inherited=variables
        )

        assert code == 0, shown
        assert git(there, "branch", "--list", "done") == ""
        assert git(elsewhere, "branch", "--list", "done") == "done"
        git(there, "branch", "done")


@every_start
def test_a_worktree_with_work_in_it_is_neither_removable_nor_removed(
    checkouts: Checkouts, dashpot: Dashpot, inherited: Inherited
) -> None:
    variables = inherited(checkouts)
    for holding in (checkouts.untracked, checkouts.staged):
        code, checked = dashpot(
            checkouts.project,
            *("worktree", "check", str(holding), "--json"),
            inherited=variables,
        )
        report = json.loads(checked)
        assert (code, report["removable"]) == (0, False)
        assert report["branch"] == holding.name
        assert "dirty" in {obstacle["kind"] for obstacle in report["obstacles"]}

        code, shown = dashpot(
            checkouts.project,
            *("worktree", "remove", str(holding)),
            inherited=variables,
        )
        assert code == 2, shown
        assert holding.is_dir()


@every_start
def test_a_clean_worktree_is_still_removed(
    checkouts: Checkouts, dashpot: Dashpot, inherited: Inherited
) -> None:
    (checkouts.untracked / "notes").unlink()

    code, shown = dashpot(
        checkouts.project,
        *("worktree", "remove", str(checkouts.untracked)),
        inherited=inherited(checkouts),
    )

    assert code == 0, shown
    assert not checkouts.untracked.exists()


@every_start
def test_a_configured_repository_anchor_stays_protected(
    checkouts: Checkouts,
    dashpot: Dashpot,
    inherited: Inherited,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The anchor is given below its root, which only Git can then find.
    (checkouts.untracked / "notes").unlink()
    anchor = checkouts.untracked / "issues"
    inventory = tmp_path / "workspaces.json"
    inventory.write_text(
        json.dumps({"workspaces": [{"name": "one", "anchors": [str(anchor)]}]})
    )
    monkeypatch.setattr(composition, "default_workspace_config", lambda: inventory)

    code, shown = dashpot(
        checkouts.project,
        *("worktree", "remove", str(checkouts.untracked)),
        inherited=inherited(checkouts),
    )

    assert code == 2
    assert "configured Repository Anchor" in shown
    assert checkouts.untracked.is_dir()


@every_start
def test_a_worktree_is_created_in_the_repository_of_the_directory(
    checkouts: Checkouts, dashpot: Dashpot, inherited: Inherited, tmp_path: Path
) -> None:
    code, shown = dashpot(
        checkouts.ahead,
        *("worktree", "create", "35", "--json"),
        *("--worktree-root", str(tmp_path / "created")),
        inherited=inherited(checkouts),
    )

    assert code == 0, shown
    created = Path(json.loads(shown)["path"])
    common = git(created, "rev-parse", "--path-format=absolute", "--git-common-dir")
    assert Path(common) == checkouts.project / ".git"
    assert git(created, "status", "--porcelain") == ""
    assert git(checkouts.other, "worktree", "list").count("\n") == 0


@every_start
def test_init_configures_the_repository_of_the_directory(
    checkouts: Checkouts, dashpot: Dashpot, inherited: Inherited, tmp_path: Path
) -> None:
    fresh = tmp_path.resolve() / "fresh"
    (fresh / "inside").mkdir(parents=True)
    git(fresh, "init", "-q")
    for configured in (checkouts.project, checkouts.ahead, checkouts.other):
        (configured / ".dashpot/config.json").unlink()

    code, shown = dashpot(
        fresh / "inside",
        *("init", "--markdown", "issues"),
        inherited=inherited(checkouts),
    )

    assert code == 0, shown
    assert (fresh / ".dashpot/config.json").is_file()
    for configured in (checkouts.project, checkouts.ahead, checkouts.other):
        assert not (configured / ".dashpot/config.json").exists()


def test_a_repository_named_only_by_git_dir_is_not_found(
    checkouts: Checkouts, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare_directory = tmp_path / "without-git"
    bare_directory.mkdir()
    for name, value in naming_the_clean_main_checkout(checkouts).items():
        monkeypatch.setenv(name, value)

    assert Git(bare_directory).maybe("rev-parse", "--show-toplevel") is None

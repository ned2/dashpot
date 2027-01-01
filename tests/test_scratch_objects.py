"""A comparison merge answers without writing to the Repository (ADR 0285)."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable, Sequence
from pathlib import Path
from stat import S_IMODE

import pytest

from app_harness import dashboard_app, first_load_landed
from dashpot import cli
from dashpot.composition import ObservationOptions, create_collector
from dashpot.core.commands import (
    CommandResult,
    CommandRunner,
    RunningCommands,
    run_command,
)
from dashpot.core.git import Git, git_runner
from dashpot.project.workspace import RepositoryAnchor, Workspace
from dashpot.repository import scratch_objects
from dashpot.repository.cleanup import (
    BranchCleanupRequest,
    WorktreeCleanupRequest,
    inspect_cleanup,
)
from dashpot.repository.observe import BranchObservation, observe_branches
from dashpot.repository.worktrees.removability import check_worktree
from factories import dashpot_project, git, keep_git_directory_apart
from helpers import wait_until

# Each merge ``main`` is compared by: one that is clean and lands nothing, one
# that conflicts, and a squash merge found only by searching for its commit.
ANSWERS = {"clean": False, "clash": False, "squashed": True}


def commit(root: Path, name: str, text: str) -> None:
    (root / name).write_text(text)
    git(root, "add", name)
    git(root, "commit", "-q", "-m", f"{name}: {text.splitlines()[-1]}")


def diverged(root: Path) -> Path:
    """A Project at ``root`` whose ``main`` left each Branch of ``ANSWERS`` behind."""
    dashpot_project(root)
    git(root, "add", "-A")
    commit(root, "text", "one\n")
    git(root, "branch", "-M", "main")
    for name, path, text in (
        ("clean", "clean", "clean\n"),
        ("clash", "text", "clash\n"),
        ("squashed", "text", "one\ntwo\n"),
    ):
        git(root, "switch", "-q", "-c", name, "main")
        commit(root, path, text)
    git(root, "switch", "-q", "main")
    git(root, "merge", "-q", "--squash", "squashed")
    git(root, "commit", "-q", "-m", "squashed (#1)")
    commit(root, "text", "one\ntwo changed\n")
    return root


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return diverged(tmp_path / "repo")


@pytest.fixture
def scratch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The temporary location, holding nothing but what Dashpot puts there."""
    location = tmp_path / "scratch"
    location.mkdir()
    monkeypatch.setenv("TMPDIR", str(location))
    return location


Inventory = dict[str, tuple[int, bytes]]


def inventory(directory: Path) -> Inventory:
    """Every file under ``directory``, with its mode and what it holds."""
    return {
        str(path.relative_to(directory)): (S_IMODE(path.stat().st_mode), content)
        for path in sorted(directory.rglob("*"))
        for content in [path.read_bytes() if path.is_file() else b""]
    }


def answers(observation: BranchObservation) -> dict[str, bool | None]:
    return {
        branch.name: branch.content_integrated
        for branch in observation.branches
        if branch.name in ANSWERS
    }


# --- Nothing is written to the Repository ------------------------------------


@pytest.mark.parametrize("name", ANSWERS)
def test_comparing_a_branch_leaves_the_object_database_as_it_was(
    root: Path, scratch: Path, name: str
) -> None:
    for other in ANSWERS.keys() - {name}:
        git(root, "branch", "-q", "-D", other)
    before = inventory(root / ".git/objects")

    observation = observe_branches([root])

    assert observation.diagnostics == []
    assert answers(observation) == {name: ANSWERS[name]}
    assert inventory(root / ".git/objects") == before
    assert list(scratch.iterdir()) == []


def test_the_merges_do_write_objects(root: Path) -> None:
    """Without this, an unchanged object database would show nothing."""
    before = inventory(root / ".git/objects")

    observe_branches([root], git=Git(root, runner=run_command))

    assert inventory(root / ".git/objects") != before


def test_the_json_snapshot_writes_nothing_to_the_repository(
    root: Path,
    scratch: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    before = inventory(root / ".git/objects")
    monkeypatch.chdir(root)

    assert cli.main(["--json"]) == 0

    (project,) = json.loads(capsys.readouterr().out)["projects"]
    found = {b["name"]: b["contentIntegrated"] for b in project["snapshot"]["branches"]}
    assert found == {"main": None, **ANSWERS}
    assert inventory(root / ".git/objects") == before
    assert list(scratch.iterdir()) == []


@pytest.mark.asyncio
async def test_a_dashboard_refresh_writes_nothing_to_the_repository(
    root: Path, scratch: Path
) -> None:
    workspace = Workspace("repo", (RepositoryAnchor(str(root)),))
    options = ObservationOptions(workspaces=(workspace,))
    before = inventory(root / ".git/objects")
    snapshot = create_collector(options).refresh()

    app = dashboard_app(create_collector(options), snapshot=snapshot)

    def shown() -> dict[str, bool | None]:
        # Each part of the observation lands on its own, the Branches among them.
        if not app.store.has_observations:
            return {}
        (project,) = app.store.checkpoint().projects
        assert project.snapshot is not None
        return {b.name: b.content_integrated for b in project.snapshot.branches}

    async with app.run_test(size=(120, 40)):
        await wait_until(lambda: first_load_landed(app) and bool(shown()))

    assert shown() == {"main": None, **ANSWERS}
    assert inventory(root / ".git/objects") == before
    assert list(scratch.iterdir()) == []


@pytest.mark.parametrize("name", ANSWERS)
def test_the_cleanup_previews_write_nothing_to_the_repository(
    root: Path, scratch: Path, tmp_path: Path, name: str
) -> None:
    linked = tmp_path / "linked"
    git(root, "worktree", "add", "-q", str(linked), name)
    before = inventory(root / ".git/objects")

    for request in (
        BranchCleanupRequest(root, name),
        WorktreeCleanupRequest(root, linked),
    ):
        preview = inspect_cleanup(request)
        (local,) = [t for t in preview.targets if t.kind == "local-branch"]
        assert local.integration is not None
        assert local.integration.content_integrated is ANSWERS[name]
    assert check_worktree(root, linked).removable is ANSWERS[name]

    assert inventory(root / ".git/objects") == before
    assert list(scratch.iterdir()) == []


# --- The Repository's objects are found wherever they are --------------------


def linked_worktree(root: Path) -> Path:
    git(root, "worktree", "add", "-q", "--detach", str(root.parent / "linked"))
    return root.parent / "linked"


def borrowing_clone(root: Path) -> Path:
    """A clone that holds no object of its own, only ``objects/info/alternates``."""
    clone = root.parent / "clone"
    git(root.parent, "clone", "-q", "--shared", str(root), str(clone))
    assert (clone / ".git/objects/info/alternates").is_file()
    assert git(clone, "count-objects").startswith("0 objects")
    return clone


def relative_alternates(root: Path) -> Path:
    clone = borrowing_clone(root)
    relative = os.path.relpath(root / ".git/objects", clone / ".git/objects")
    (clone / ".git/objects/info/alternates").write_text(f"{relative}\n")
    return clone


def separate_git_directory(root: Path) -> Path:
    keep_git_directory_apart(root, root.parent / "apart")
    return root


@pytest.mark.parametrize(
    "arranged",
    [
        linked_worktree,
        borrowing_clone,
        relative_alternates,
        separate_git_directory,
        lambda root: linked_worktree(borrowing_clone(root)),
    ],
    ids=["linked", "alternates", "relative-alternates", "separate", "linked-clone"],
)
def test_the_answers_are_the_same_wherever_the_objects_are(
    root: Path, arranged: Callable[[Path], Path]
) -> None:
    observation = observe_branches([arranged(root)])

    assert observation.diagnostics == []
    assert answers(observation) == ANSWERS


@pytest.mark.parametrize("linked", [False, True], ids=["main", "linked"])
@pytest.mark.parametrize(
    "name",
    ["a:b", 'a"b', '"ab"', "a\\b", "a\\nb", "a\nb", "a b", "#ab", 'a\\":"b\n:c'],
)
def test_a_path_is_quoted_as_git_reads_it(
    tmp_path: Path, name: str, linked: bool
) -> None:
    root = diverged(tmp_path / name / "repo")

    observation = observe_branches([linked_worktree(root) if linked else root])

    assert observation.diagnostics == []
    assert answers(observation) == ANSWERS


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes any directory")
def test_an_object_database_that_cannot_be_written_still_gets_answers(
    root: Path,
) -> None:
    objects = root / ".git/objects"
    directories = [objects, *(path for path in objects.rglob("*") if path.is_dir())]
    for directory in directories:
        directory.chmod(0o555)
    try:
        observation = observe_branches([root])
    finally:
        for directory in directories:
            directory.chmod(0o755)

    assert observation.diagnostics == []
    assert answers(observation) == ANSWERS


# --- Exit 1 is a conflict only when Git gives the tree it got to -------------


def test_git_exits_1_without_a_tree_where_it_cannot_read_a_commit(
    root: Path, scratch: Path
) -> None:
    merge = ("merge-tree", "--write-tree", "--no-messages", "main")

    conflict = Git(root).run(*merge, "clash")
    unreadable = Git(root).run(
        *merge, "clash", environment={"GIT_OBJECT_DIRECTORY": str(scratch)}
    )

    assert conflict.returncode == unreadable.returncode == 1
    assert conflict.stdout.strip()
    assert not unreadable.stdout.strip()


def test_a_merge_that_read_no_commit_is_diagnosed_not_a_conflict(root: Path) -> None:
    def unreadable(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if args[1] == "merge-tree":
            reason = "merge-tree: main - not something we can merge\n"
            return CommandResult(list(args), 1, "", reason)
        return run_command(args, cwd, timeout)

    observation = observe_branches([root], git=Git(root, runner=unreadable))

    assert answers(observation) == dict.fromkeys(ANSWERS)
    assert len(observation.diagnostics) == len(ANSWERS)
    assert all("not something we can" in d.message for d in observation.diagnostics)


def test_a_root_commit_is_no_squash_commit(tmp_path: Path) -> None:
    """``main`` starts on its own and takes in the history ``feat`` left."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "other")
    commit(root, "text", "other\n")
    git(root, "switch", "-q", "-c", "feat")
    commit(root, "text", "feat\n")
    git(root, "switch", "-q", "--orphan", "main")
    commit(root, "text", "main\n")
    git(
        root, "merge", "-q", "--no-edit", "--allow-unrelated-histories",
        "-X", "ours", "other",
    )  # fmt: skip

    observation = observe_branches([root])

    assert observation.diagnostics == []
    (feat,) = [branch for branch in observation.branches if branch.name == "feat"]
    assert feat.content_integrated is False


# --- The temporary directory is gone afterwards ------------------------------


@pytest.fixture
def stuck_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A Git whose merge writes part of an object and then hangs."""
    real = shutil.which("git")
    programs = tmp_path / "programs"
    programs.mkdir()
    stand_in = programs / "git"
    stand_in.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = merge-tree ]; then\n'
        '  echo part > "$GIT_OBJECT_DIRECTORY/part"\n'
        "  exec sleep 30\n"
        "fi\n"
        f'exec "{real}" "$@"\n'
    )
    stand_in.chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}{os.pathsep}{os.environ['PATH']}")


def at_each_merge(act: Callable[[list[str], Path, float], CommandResult]) -> Git:
    """An adapter that runs Git, and does ``act`` in place of each merge."""
    observing = git_runner()

    def run(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        runner: CommandRunner = (
            (lambda a, c, t: act(list(a), c, t))
            if args[1] == "merge-tree"
            else observing
        )
        return runner(args, cwd, timeout)

    return Git(Path("/unused"), runner=run)


def test_a_failed_merge_leaves_no_temporary_directory(
    root: Path, scratch: Path
) -> None:
    during: list[int] = []

    def fail(args: list[str], _cwd: Path, _timeout: float) -> CommandResult:
        during.append(len(list(scratch.iterdir())))
        return CommandResult(args, 128, "", "fatal: broken")

    observation = observe_branches([root], git=at_each_merge(fail))

    assert answers(observation) == dict.fromkeys(ANSWERS)
    # Each merge had one of its own, gone before the next began.
    assert during == [1] * len(ANSWERS)
    assert list(scratch.iterdir()) == []


@pytest.mark.usefixtures("stuck_merge")
def test_a_merge_that_times_out_leaves_no_temporary_directory(
    root: Path, scratch: Path
) -> None:
    observing = git_runner()

    observation = observe_branches(
        [root], git=at_each_merge(lambda args, cwd, _timeout: observing(args, cwd, 0.3))
    )

    assert answers(observation) == dict.fromkeys(ANSWERS)
    assert all("timed out after" in d.message for d in observation.diagnostics)
    assert list(scratch.iterdir()) == []


@pytest.mark.usefixtures("stuck_merge")
@pytest.mark.asyncio
async def test_a_merge_the_dashboards_exit_stops_leaves_no_temporary_directory(
    root: Path, scratch: Path
) -> None:
    running = RunningCommands()

    with running.pool(max_workers=1, thread_name_prefix="observe") as pool:
        observing = pool.submit(observe_branches, [root], timeout=30)
        await wait_until(lambda: any(scratch.glob("*/part")))
        assert running.interrupt() == 1
        observation = observing.result(timeout=10)

    assert answers(observation) == dict.fromkeys(ANSWERS)
    assert all("interrupted" in d.message for d in observation.diagnostics)
    assert list(scratch.iterdir()) == []


def test_an_interrupted_command_leaves_no_temporary_directory(
    root: Path, scratch: Path
) -> None:
    def interrupt(_args: list[str], _cwd: Path, _timeout: float) -> CommandResult:
        assert list(scratch.iterdir())
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        observe_branches([root], git=at_each_merge(interrupt))

    assert list(scratch.iterdir()) == []


# --- Where the temporary directory may be ------------------------------------


@pytest.fixture
def no_system_location(monkeypatch: pytest.MonkeyPatch) -> None:
    """A machine with no usable temporary location but those the environment names."""
    monkeypatch.setattr(scratch_objects, "_LOCATIONS", ("/nonexistent",))
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.usefixtures("no_system_location")
@pytest.mark.parametrize("place", ["checkout", "linked", "git-directory", "link"])
def test_without_a_temporary_directory_the_answer_is_unknown(
    root: Path, place: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    linked = linked_worktree(root)
    inside = {"linked": linked, "git-directory": root / ".git"}.get(place, root)
    location = inside / "tmp"
    location.mkdir()
    if place == "link":
        location = root.parent / "link"
        location.symlink_to(root / "tmp")
    monkeypatch.setenv("TMPDIR", str(location))
    # ``tempfile`` would fall back to the current directory.
    monkeypatch.chdir(root)
    written = location.stat().st_mtime_ns, root.stat().st_mtime_ns
    before = inventory(root / ".git/objects")

    observation = observe_branches([root])

    assert answers(observation) == dict.fromkeys(ANSWERS)
    assert observation.diagnostics[0].message == (
        "Cannot compare the content of refs/heads/clash with refs/heads/main: "
        "no temporary directory for a comparison merge: "
        f"{location} is inside the Repository; "
        "/nonexistent: No such file or directory"
    )
    assert (location.stat().st_mtime_ns, root.stat().st_mtime_ns) == written
    assert inventory(root / ".git/objects") == before


@pytest.mark.usefixtures("no_system_location")
def test_the_next_location_is_used_where_one_cannot_be(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Another Repository's checkout is no part of this one.
    other = tmp_path / "other"
    other.mkdir()
    git(other, "init", "-q")
    relative = tmp_path / "relative"
    relative.mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TMPDIR", "relative")
    monkeypatch.setenv("TEMP", str(root))
    monkeypatch.setenv("TMP", str(other))
    unused = relative.stat().st_mtime_ns

    observation = observe_branches([root])

    assert observation.diagnostics == []
    assert answers(observation) == ANSWERS
    assert relative.stat().st_mtime_ns == unused


@pytest.mark.usefixtures("no_system_location")
def test_a_bare_repositorys_own_directory_is_no_temporary_location(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bare = root.parent / "bare"
    git(root.parent, "clone", "-q", "--bare", str(root), str(bare))
    monkeypatch.setenv("TMPDIR", str(bare))

    observation = observe_branches([bare])

    assert answers(observation) == dict.fromkeys(ANSWERS)
    assert f"{bare} is inside the Repository" in observation.diagnostics[0].message


def test_the_system_locations_serve_where_the_environment_names_none(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.delenv(name, raising=False)

    observation = observe_branches([root])

    assert observation.diagnostics == []
    assert answers(observation) == ANSWERS

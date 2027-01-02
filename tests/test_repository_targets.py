from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import cast
from unittest import mock

import pytest

from dashpot.core.commands import CommandError, CommandResult, run_command
from dashpot.core.diagnostics import Diagnostic
from dashpot.core.git import Git
from dashpot.core.worktree_paths import same_path
from dashpot.repository.observe import observe_observation_targets
from dashpot.sessions.processes import ProcessLiveness, lock_holder_probe
from factories import (
    SequenceRunner,
    add_submodule,
    completed,
    git,
    init_repository,
    keep_git_directory_apart,
)


def over(runner: SequenceRunner) -> Git:
    """A Git adapter over ``runner``; the observer retargets it per anchor."""
    return Git(Path("/unused"), runner=runner)


def test_observes_main_and_linked_targets_from_nul_porcelain(
    tmp_path: Path,
) -> None:
    main = tmp_path / "main"
    linked = tmp_path / "linked"
    main.mkdir()
    linked.mkdir()
    porcelain = (
        f"worktree {main}\0"
        "HEAD abc123\0"
        "branch refs/heads/main\0\0"
        f"worktree {linked}\0"
        "HEAD def456\0"
        "detached\0\0"
    )
    runner = SequenceRunner(
        completed(porcelain),
        completed(),
        completed(" M changed.py\n"),
    )
    times = iter([1.0, 1.004, 2.0, 2.009])

    inventory = observe_observation_targets(
        [main], git=over(runner), clock=lambda: next(times)
    )

    assert inventory.diagnostics == ()
    assert [target.path for target in inventory.targets] == [str(main), str(linked)]
    assert inventory.targets[0].branch == "main"
    assert inventory.targets[0].detached is False
    assert inventory.targets[0].head == "abc123"
    assert inventory.targets[0].dirty is False
    assert inventory.targets[0].availability == "available"
    assert inventory.targets[0].elapsed_ms == 4
    assert inventory.targets[0].role == "main"
    assert inventory.targets[1].role == "linked"
    assert inventory.targets[1].branch is None
    assert inventory.targets[1].detached is True
    assert inventory.targets[1].dirty is True
    assert inventory.targets[1].elapsed_ms == 9
    # The adapter owns the exact argv; the seam asserts the verbs and where
    # each one ran: one listing at the anchor, one status per target.
    assert [(call[0][1], call[1]) for call in runner.calls] == [
        ("worktree", main),
        ("status", main),
        ("status", linked),
    ]
    # Untracked files count toward dirtiness, so that flag stays pinned.
    assert all("--untracked-files=normal" in call[0] for call in runner.calls[1:])


def test_a_lock_is_reported_only_once_its_holder_is_gone(tmp_path: Path) -> None:
    worktree = tmp_path / "held"
    worktree.mkdir()
    porcelain = (
        f"worktree {worktree}\0HEAD aaa111\0branch refs/heads/main\0"
        "locked claude session cyclopts-cli (pid 1699806 start 8792235)\0\0"
    )

    def observe(holder: str) -> Sequence[Diagnostic]:
        runner = SequenceRunner(completed(porcelain), completed())
        times = iter([1.0, 1.001])
        inventory = observe_observation_targets(
            [worktree],
            git=over(runner),
            clock=lambda: next(times),
            process_lookup=lambda pid: (
                cast("ProcessLiveness", holder) if pid == 1699806 else "gone"
            ),
        )
        return inventory.targets[0].diagnostics

    # A session holding its own Worktree is the steady state, not a report.
    assert observe("live") == ()

    # A lock that outlived its session keeps the Worktree from being pruned.
    stale = observe("gone")
    assert [item.code for item in stale] == ["target-locked-stale"]
    assert stale[0].severity == "warning"

    # Dashpot never claims a lock is stale on a process it could not observe.
    unobservable = observe("unknown")
    assert [item.code for item in unobservable] == ["target-locked"]
    assert unobservable[0].severity == "info"


def test_an_unattributed_lock_stays_an_observation(tmp_path: Path) -> None:
    worktree = tmp_path / "held"
    worktree.mkdir()
    porcelain = (
        f"worktree {worktree}\0HEAD aaa111\0branch refs/heads/main\0"
        "locked maintenance\0\0"
    )
    times = iter([1.0, 1.001])

    inventory = observe_observation_targets(
        [worktree],
        git=over(SequenceRunner(completed(porcelain), completed())),
        clock=lambda: next(times),
        process_lookup=lambda _pid: "gone",
    )

    # No process is named, so there is no holder to have exited.
    assert [item.code for item in inventory.targets[0].diagnostics] == ["target-locked"]


@pytest.mark.parametrize(
    "digits",
    [
        # The first number beyond ``pid_t``, which ``kill`` cannot be asked about.
        pytest.param(str(2**31), id="beyond-pid_t"),
        # Either side of the longest number Python converts by default.
        pytest.param("9" * 4300, id="longest-converted"),
        pytest.param("9" * 4301, id="too-long-to-convert"),
    ],
)
def test_a_lock_naming_a_number_too_large_to_be_a_pid_has_an_unknown_holder(
    tmp_path: Path, digits: str
) -> None:
    worktree = tmp_path / "held"
    worktree.mkdir()
    porcelain = (
        f"worktree {worktree}\0HEAD aaa111\0branch refs/heads/main\0"
        f"locked pid {digits}\0\0"
    )
    times = iter([1.0, 1.001])

    inventory = observe_observation_targets(
        [worktree],
        git=over(SequenceRunner(completed(porcelain), completed())),
        clock=lambda: next(times),
        process_lookup=lock_holder_probe,
    )

    (diagnostic,) = inventory.targets[0].diagnostics
    assert diagnostic.code == "target-locked"
    assert diagnostic.message == f"Observation Target is locked: pid {digits}"


def test_preserves_locked_prunable_and_missing_targets_but_excludes_bare(
    tmp_path: Path,
) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    prunable = tmp_path / "prunable"
    missing = tmp_path / "missing"
    bare = tmp_path / "bare.git"
    bare.mkdir()
    porcelain = (
        f"worktree {locked}\0HEAD aaa111\0branch refs/heads/main\0"
        "locked maintenance\0\0"
        f"worktree {prunable}\0HEAD bbb222\0branch refs/heads/old\0"
        "prunable gitdir file points to non-existent location\0\0"
        f"worktree {missing}\0HEAD ccc333\0detached\0\0"
        f"worktree {bare}\0HEAD ddd444\0bare\0\0"
    )
    runner = SequenceRunner(completed(porcelain), completed())
    times = iter([1.0, 1.001])

    inventory = observe_observation_targets(
        [locked], git=over(runner), clock=lambda: next(times)
    )

    assert [target.path for target in inventory.targets] == [
        str(locked),
        str(prunable),
        str(missing),
    ]
    by_path = {target.path: target for target in inventory.targets}
    assert by_path[str(locked)].availability == "available"
    assert [item.code for item in by_path[str(locked)].diagnostics] == ["target-locked"]
    assert by_path[str(prunable)].availability == "unavailable"
    assert [item.code for item in by_path[str(prunable)].diagnostics] == [
        "target-prunable"
    ]
    assert by_path[str(missing)].availability == "unavailable"
    assert [item.code for item in by_path[str(missing)].diagnostics] == [
        "target-missing"
    ]
    # Retained unavailable targets keep the role Git reported for them.
    assert by_path[str(locked)].role == "main"
    assert by_path[str(prunable)].role == "linked"
    assert by_path[str(missing)].role == "linked"
    assert [item.code for item in inventory.diagnostics] == ["target-bare"]
    assert len(runner.calls) == 2


def test_a_submodules_checkout_is_observed_as_its_main_worktree(
    tmp_path: Path,
) -> None:
    source = init_repository(tmp_path / "source")
    git(source, "commit", "-q", "--allow-empty", "-m", "first")
    nested = add_submodule(init_repository(tmp_path / "outer"), source, "nested")
    linked = (tmp_path / "linked").resolve()
    git(nested, "worktree", "add", "-q", "-b", "topic", str(linked))

    inventory = observe_observation_targets([nested, linked])

    assert inventory.diagnostics == ()
    assert [
        (target.path, target.role, target.availability) for target in inventory.targets
    ] == [(str(nested), "main", "available"), (str(linked), "linked", "available")]


def separate_repository(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A checkout, the Git directory kept apart from it, and a linked Worktree."""
    checkout = init_repository(tmp_path / "checkout").resolve()
    git(checkout, "commit", "-q", "--allow-empty", "-m", "first")
    apart = keep_git_directory_apart(checkout, tmp_path / "apart.git")
    linked = (tmp_path / "linked").resolve()
    git(checkout, "worktree", "add", "-q", "-b", "topic", str(linked))
    return checkout, apart, linked


@pytest.mark.parametrize("order", [("checkout",), ("linked", "checkout")])
def test_an_anchor_names_the_checkout_of_a_separate_git_directory(
    tmp_path: Path, order: Sequence[str]
) -> None:
    checkout, _apart, linked = separate_repository(tmp_path)

    inventory = observe_observation_targets([tmp_path / name for name in order])

    assert inventory.diagnostics == ()
    assert [
        (target.path, target.role, target.availability, target.dirty)
        for target in inventory.targets
    ] == [
        (str(checkout), "main", "available", False),
        (str(linked), "linked", "available", False),
    ]


def test_a_separate_git_directory_no_anchor_explains_stays_listed_unavailable(
    tmp_path: Path,
) -> None:
    _checkout, apart, linked = separate_repository(tmp_path)

    inventory = observe_observation_targets([linked])

    main, other = inventory.targets
    assert (main.path, main.role, main.availability) == (
        str(apart),
        "main",
        "unavailable",
    )
    (diagnostic,) = main.diagnostics
    assert diagnostic.code == "target-checkout-unknown"
    assert "does not record where its checkout is" in diagnostic.message
    assert "list it as a Repository Anchor" in diagnostic.message
    assert (other.path, other.role, other.availability) == (
        str(linked),
        "linked",
        "available",
    )


def test_a_submodule_whose_checkout_is_gone_keeps_gits_own_reason(
    tmp_path: Path,
) -> None:
    source = init_repository(tmp_path / "source")
    git(source, "commit", "-q", "--allow-empty", "-m", "first")
    nested = add_submodule(init_repository(tmp_path / "outer"), source, "nested")
    linked = (tmp_path / "linked").resolve()
    git(nested, "worktree", "add", "-q", "-b", "topic", str(linked))
    shutil.rmtree(nested)

    main, _other = observe_observation_targets([linked]).targets

    # Its Git directory records where the checkout was, so nothing is unknown.
    (diagnostic,) = main.diagnostics
    assert diagnostic.code == "target-inaccessible"
    assert "nested" in diagnostic.message


def test_a_separate_git_directory_that_records_another_place_is_read_as_git_does(
    tmp_path: Path,
) -> None:
    checkout, apart, _linked = separate_repository(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    git(apart, "config", "core.worktree", str(elsewhere))

    main, _other = observe_observation_targets([checkout]).targets

    # Nothing at ``elsewhere`` names the directory, so no checkout is confirmed.
    assert (main.path, main.availability) == (str(apart), "available")
    assert main.diagnostics == ()


def test_a_git_that_stops_answering_leaves_its_first_failure_as_the_reason(
    tmp_path: Path,
) -> None:
    _checkout, _apart, linked = separate_repository(tmp_path)

    def timing_out(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if args[1] == "config":
            raise CommandError("git timed out")
        return run_command(args, cwd, timeout)

    main, _other = observe_observation_targets(
        [linked], git=Git(linked, runner=timing_out)
    ).targets

    (diagnostic,) = main.diagnostics
    assert diagnostic.code == "target-inaccessible"
    assert "must be run in a work tree" in diagnostic.message


def test_an_ordinary_checkout_git_cannot_read_keeps_gits_own_reason(
    tmp_path: Path,
) -> None:
    root = init_repository(tmp_path / "root").resolve()
    git(root, "commit", "-q", "--allow-empty", "-m", "first")
    (root / ".git" / "index").write_text("not an index", encoding="utf-8")

    (main,) = observe_observation_targets([root]).targets

    # The checkout is where Git lists it, so its place is never in question.
    assert (main.path, main.availability) == (str(root), "unavailable")
    (diagnostic,) = main.diagnostics
    assert diagnostic.code == "target-inaccessible"
    assert "index file" in diagnostic.message


def test_a_checkouts_diagnostic_never_holds_a_credential(tmp_path: Path) -> None:
    root = init_repository(tmp_path / "root").resolve()

    def refusing(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if args[1] == "status":
            return CommandResult(
                list(args), 128, "", "fatal: bad 'https://a:s3cr3t@host/'\n"
            )
        return run_command(args, cwd, timeout)

    (main,) = observe_observation_targets(
        [root], git=Git(root, runner=refusing)
    ).targets

    (diagnostic,) = main.diagnostics
    assert diagnostic.message == (
        "Cannot inspect Observation Target: fatal: bad 'https://host/'"
    )


def test_each_of_two_checkouts_sharing_a_git_directory_is_observed(
    tmp_path: Path,
) -> None:
    checkout, _apart, linked = separate_repository(tmp_path)
    copy = (tmp_path / "copy").resolve()
    shutil.copytree(checkout, copy)

    inventory = observe_observation_targets([checkout, copy])

    assert [(target.path, target.role) for target in inventory.targets] == [
        (str(checkout), "main"),
        (str(linked), "linked"),
        (str(copy), "main"),
    ]


def test_combines_all_anchors_deduplicates_paths_and_isolates_discovery_failure(
    tmp_path: Path,
) -> None:
    first = tmp_path / "first"
    second = tmp_path / "second"
    linked = tmp_path / "linked\nwith-newline"
    failed = tmp_path / "failed"
    first.mkdir()
    second.mkdir()
    linked.mkdir()
    failed.mkdir()
    first_porcelain = (
        f"worktree {first}\0HEAD aaa111\0branch refs/heads/main\0\0"
        f"worktree {linked}\0HEAD bbb222\0detached\0future value\0\0"
    )
    second_porcelain = (
        f"worktree {second}\0HEAD ccc333\0branch refs/heads/main\0\0"
        f"worktree {linked}\0HEAD bbb222\0detached\0\0"
    )
    runner = SequenceRunner(
        completed(first_porcelain),
        completed(second_porcelain),
        CommandError("git timed out"),
        completed(),
        completed(),
        completed(),
    )

    inventory = observe_observation_targets([first, second, failed], git=over(runner))

    assert [target.path for target in inventory.targets] == [
        str(first),
        str(linked),
        str(second),
    ]
    # Each listing names its own main working tree first; the role comes
    # from that ordering, never from the path's name.
    assert [target.role for target in inventory.targets] == [
        "main",
        "linked",
        "main",
    ]
    assert [item.code for item in inventory.diagnostics] == ["target-discovery"]


def test_malformed_records_remain_diagnostic_without_becoming_executable(
    tmp_path: Path,
) -> None:
    malformed = tmp_path / "malformed"
    malformed.mkdir()
    porcelain = f"HEAD no-path\0detached\0\0worktree {malformed}\0HEAD abc123\0\0"
    runner = SequenceRunner(completed(porcelain))

    inventory = observe_observation_targets([tmp_path], git=over(runner))

    assert [item.code for item in inventory.diagnostics] == ["target-malformed"]
    assert inventory.targets[0].availability == "unavailable"
    assert inventory.targets[0].diagnostics[0].code == "target-malformed"
    assert len(runner.calls) == 1


def test_real_git_inventory_tracks_linked_worktree_runtime_lifecycle(
    tmp_path: Path,
) -> None:
    main = tmp_path / "main"
    linked = tmp_path / "linked"
    main.mkdir()
    git(main, "init")
    (main / "tracked.txt").write_text("base\n")
    git(main, "add", "tracked.txt")
    git(main, "commit", "-m", "initial")
    git(main, "worktree", "add", "-b", "feature", str(linked))

    clean = observe_observation_targets([main])
    (linked / "untracked.txt").write_text("change\n")
    dirty = observe_observation_targets([main])
    git(main, "worktree", "remove", "--force", str(linked))
    removed = observe_observation_targets([main])

    assert [target.path for target in clean.targets] == [str(main), str(linked)]
    assert [target.role for target in clean.targets] == ["main", "linked"]
    assert {target.path: target.dirty for target in clean.targets}[str(linked)] is False
    assert {target.path: target.dirty for target in dirty.targets}[str(linked)] is True
    assert [target.path for target in removed.targets] == [str(main)]


def test_unstatable_target_is_inaccessible_not_missing(tmp_path: Path) -> None:
    target = tmp_path / "protected"
    target.mkdir()
    porcelain = f"worktree {target}\0HEAD abc123\0branch refs/heads/main\0\0"
    runner = SequenceRunner(completed(porcelain))

    with mock.patch.object(Path, "stat", side_effect=PermissionError("denied")):
        inventory = observe_observation_targets([tmp_path], git=over(runner))

    assert inventory.targets[0].availability == "unavailable"
    assert inventory.targets[0].diagnostics[0].code == "target-inaccessible"
    assert len(runner.calls) == 1


def test_paths_that_cannot_resolve_never_name_the_same_place(tmp_path: Path) -> None:
    assert same_path(tmp_path / "a" / ".." / "b", tmp_path / "b")
    assert not same_path(tmp_path / "a", tmp_path / "b")
    # A persisted path may carry bytes the host cannot even resolve.
    assert not same_path(Path("bad\0path"), Path("bad\0path"))


def test_a_symlink_loop_is_compared_by_its_unresolved_path(
    tmp_path: Path,
) -> None:
    loop = tmp_path / "loop"
    loop.symlink_to(loop)

    assert same_path(loop, tmp_path / "x" / ".." / "loop")
    assert not same_path(loop, tmp_path)


def test_observing_a_worktree_leaves_its_index_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # An inherited setting does not turn the optional locks back on.
    monkeypatch.setenv("GIT_OPTIONAL_LOCKS", "1")
    root = init_repository(tmp_path / "repo")
    tracked = root / "tracked.txt"
    tracked.write_text("unchanged\n")
    git(root, "add", "tracked.txt")
    git(root, "commit", "-q", "-m", "first")
    # Same content, older stat: a plain ``git status`` would take index.lock
    # to write the refreshed stat cache back.
    os.utime(tracked, (1_000_000_000, 1_000_000_000))
    index = root / ".git" / "index"
    before = index.read_bytes()

    inventory = observe_observation_targets([root])

    assert inventory.targets[0].availability == "available"
    assert inventory.targets[0].dirty is False
    assert index.read_bytes() == before
    # The check above is meaningful: Git's own status, optional locks on,
    # rewrites this index.
    subprocess.run(["git", "status", "--porcelain=v1"], cwd=root, check=True)
    assert index.read_bytes() != before

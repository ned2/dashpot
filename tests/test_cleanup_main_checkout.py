"""Cleanup consults the main checkout wherever Git keeps its Git directory (#873).

A Sub-agent listed at the main Worktree may work in any Worktree of the
Repository, so it blocks each removal (ADR 0066). Git does not list the
checkout of a Git directory kept apart by ``--separate-git-dir``, so there it
counts only where Dashpot is given the checkout's path (ADR 0233). Where it is
not, no linked Worktree is removed (ADR 0235, #886).
"""

from __future__ import annotations

import json
import shlex
import shutil
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from dashpot import cli, composition
from dashpot.core.commands import CommandError, CommandResult, run_command
from dashpot.core.git import Git
from dashpot.repository.cleanup import (
    CleanupConfirmation,
    CleanupPreview,
    CleanupReport,
    FinishedCheck,
    WorktreeCleanupRequest,
    inspect_cleanup,
    listed_in,
    override_offer,
    perform_cleanup,
)
from dashpot.repository.worktrees.removability import (
    check_worktree,
    describe_removability,
)
from dashpot.sessions.hook_records import session_directory
from factories import add_submodule, git, init_repository, keep_git_directory_apart
from helpers import scan_of
from test_cleanup import (
    PARENT_SESSION,
    branch,
    integrate,
    kinds,
    publish_subagent,
    repo,
)
from test_finished_worktree import Landed
from test_sub_agent_blocker import LIVE, assignment, bind_lead
from test_subagent_override import removing


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


def worktrees_of(tmp_path: Path, layout: str) -> tuple[Path, Path, Path]:
    """Where a session is, and two clean linked Worktrees on integrated Branches.

    The session is at the main Worktree, or, in a bare Repository, which has
    none, at the second linked one.
    """
    root = repo(tmp_path)
    for name in ("feat", "other"):
        branch(root, name)
        integrate(root, name)
    target = (tmp_path / "wt").resolve()
    sibling = (tmp_path / "sibling").resolve()
    place = root
    if layout == "submodule":
        place = add_submodule(init_repository(tmp_path / "outer"), root, "nested")
        git(place, "remote", "set-head", "origin", "main")
        for name in ("feat", "other"):
            git(place, "branch", "-q", name, "origin/main")
    elif layout == "separate":
        keep_git_directory_apart(root, tmp_path / "apart.git")
    elif layout == "bare":
        place = tmp_path / "bare.git"
        git(tmp_path, "clone", "-q", "--bare", str(root), str(place))
    git(place, "worktree", "add", "-q", str(target), "feat")
    git(place, "worktree", "add", "-q", str(sibling), "other")
    return (sibling if layout == "bare" else place.resolve()), target, sibling


def subagent(at: Path, agent: str, event: str = "SubagentStart") -> None:
    minute = 41 if event == "SubagentStart" else 43
    publish_subagent(session_directory(at), at, event, agent, minute=minute)


def preview_of(
    current: Path, target: Path, protected: Sequence[Path] = ()
) -> CleanupPreview:
    return inspect_cleanup(
        WorktreeCleanupRequest(current, target),
        lookup=LIVE,
        scan=scan_of(),
        protected=protected,
    )


@pytest.mark.parametrize("layout", ["ordinary", "submodule", "bare"])
def test_where_git_names_every_worktree_the_known_checkouts_change_nothing(
    tmp_path: Path, layout: str
) -> None:
    place, target, sibling = worktrees_of(tmp_path, layout)

    def found() -> list[set[str]]:
        return [
            kinds(preview_of(current, target, protected).targets[0])
            for current in (place, sibling, target)
            for protected in ((), (sibling, place))
        ]

    assert found() == [set()] * 6
    subagent(place, "a686b12")
    assert found() == [{"sub-agent"}] * 6
    subagent(place, "a686b12", "SubagentStop")
    assert found() == [set()] * 6


@pytest.mark.parametrize("run_in", ["the checkout", "a linked Worktree"])
def test_a_sub_agent_at_a_known_separate_checkout_blocks_a_removal(
    tmp_path: Path, run_in: str
) -> None:
    root, target, sibling = worktrees_of(tmp_path, "separate")
    # From a linked Worktree the checkout is known only as an anchor.
    current, protected = (
        (root, ()) if run_in == "the checkout" else (sibling, (sibling, root))
    )
    assert kinds(preview_of(current, target, protected).targets[0]) == set()
    subagent(root, "a686b12")

    assert kinds(preview_of(current, target, protected).targets[0]) == {"sub-agent"}
    report = check_worktree(
        current, target, lookup=LIVE, protected=protected, scan=scan_of()
    )
    assert "sub-agent" in {obstacle.kind for obstacle in report.obstacles}


def test_a_sub_agent_that_starts_at_a_separate_checkout_refuses_the_removal(
    tmp_path: Path,
) -> None:
    root, target, sibling = worktrees_of(tmp_path, "separate")
    protected = (sibling, root)
    preview = preview_of(sibling, target, protected)
    subagent(root, "a686b12")

    report = perform_cleanup(
        removing(preview, sibling, target, frozenset()),
        lookup=LIVE,
        scan=scan_of(),
        protected=protected,
    )

    assert (report.changed, report.performed) == (True, False)
    assert kinds(report.preview.targets[0]) == {"sub-agent"}
    assert target.exists()


def test_the_check_before_a_step_reads_a_separate_checkouts_sub_agents(
    tmp_path: Path,
) -> None:
    root, target, sibling = worktrees_of(tmp_path, "separate")
    protected = (sibling, root)
    subagent(root, "a686b12")
    preview = preview_of(sibling, target, protected)

    report = perform_cleanup(
        removing(preview, sibling, target, override_offer(preview)),
        lookup=LIVE,
        scan=scan_of(),
        protected=protected,
        starting=lambda _now: subagent(root, "a3932"),
    )

    tree, _branch = report.results
    assert tree.outcome == "refused"
    assert (
        f"changed to {PARENT_SESSION}:a3932,a686b12 from the {PARENT_SESSION}:a686b12"
    ) in tree.detail
    assert target.exists()


def test_the_finished_check_before_a_step_reads_a_separate_checkout(
    tmp_path: Path,
) -> None:
    landed = Landed(tmp_path)
    keep_git_directory_apart(landed.root, tmp_path / "apart.git")
    sibling = tmp_path / "sibling"
    git(landed.root, "worktree", "repair", str(landed.path))
    git(landed.root, "worktree", "add", "-q", "--detach", str(sibling))
    request = WorktreeCleanupRequest(sibling, landed.path)
    protected = (sibling, landed.root)
    finished = FinishedCheck(landed.github, lambda: None)
    preview = inspect_cleanup(
        request, lookup=LIVE, scan=scan_of(), protected=protected, finished=finished
    )
    assert preview.sub_agent_warnings
    assert preview.targets[0].available

    report = perform_cleanup(
        CleanupConfirmation(
            request, preview.fingerprint, (preview.targets[0].identity,)
        ),
        lookup=LIVE,
        scan=scan_of(),
        protected=protected,
        finished=finished,
        starting=lambda _now: bind_lead(
            landed.root, assignment("alate", 472, landed.path)
        ),
    )

    (tree,) = report.results
    assert tree.outcome == "refused"
    assert "1 Worker assigned to this Worktree" in tree.detail
    assert landed.path.exists()


# --- The main checkout is unknown (#886) ---------------------------------------


@pytest.mark.parametrize("current", ["the Worktree to remove", "another Worktree"])
@pytest.mark.parametrize("recorded", [False, True])
def test_an_unknown_separate_checkout_refuses_the_removal_and_says_why(
    tmp_path: Path, current: str, recorded: bool
) -> None:
    root, target, sibling = worktrees_of(tmp_path, "separate")
    apart = (tmp_path / "apart.git").resolve()
    if recorded:
        subagent(root, "a686b12")
    run_in = target if current == "the Worktree to remove" else sibling

    preview = preview_of(run_in, target)
    report = check_worktree(run_in, target, lookup=LIVE, scan=scan_of())

    # It cannot tell whether one is recorded there, so both read the same.
    (blocker,) = preview.targets[0].blockers
    assert blocker.kind == "checkout-unknown"
    assert blocker in report.obstacles
    assert not report.removable
    # Git's own command would check nothing.
    assert report.remove_commands == (
        f"dashpot worktree remove {target} --delete-branch",
    )
    assert f"Git lists the Git directory {apart} in its place" in blocker.detail
    assert "An Agent Session, a sub-agent or a Worker Assignment" in blocker.detail
    assert f"dashpot worktree remove {target}" in blocker.detail
    assert "list that checkout as a Repository Anchor" in blocker.detail
    assert f"  - checkout-unknown: {blocker.detail}" in describe_removability(report)
    # Nor is its Branch offered, which goes only with the Worktree.
    assert preview.selectable == ()


def test_confirming_with_an_unknown_checkout_gives_the_previews_answer(
    tmp_path: Path,
) -> None:
    _root, target, sibling = worktrees_of(tmp_path, "separate")
    preview = preview_of(sibling, target)

    for dry_run in (True, False):
        report = perform_cleanup(
            removing(preview, sibling, target, frozenset()),
            lookup=LIVE,
            scan=scan_of(),
            dry_run=dry_run,
        )

        assert (report.performed, report.changed) == (False, False)
        assert report.preview == preview
        assert preview.targets[0].blockers[0].detail in report.refusals[0]
        assert target.exists()


def test_a_checkout_that_moved_since_the_preview_refuses_the_removal(
    tmp_path: Path,
) -> None:
    root, target, sibling = worktrees_of(tmp_path, "separate")
    protected = (sibling, root)
    preview = preview_of(sibling, target, protected)
    assert preview.targets[0].available
    root.rename(tmp_path / "moved")

    report = perform_cleanup(
        removing(preview, sibling, target, frozenset()),
        lookup=LIVE,
        scan=scan_of(),
        protected=protected,
    )

    assert (report.changed, report.performed) == (True, False)
    assert kinds(report.preview.targets[0]) == {"checkout-unknown"}
    assert target.exists()


def test_no_acknowledgement_lifts_an_unknown_checkout(tmp_path: Path) -> None:
    _root, target, sibling = worktrees_of(tmp_path, "separate")
    subagent(sibling, "a686b12")
    preview = preview_of(sibling, target)
    assert kinds(preview.targets[0]) == {"checkout-unknown", "sub-agent"}
    assert override_offer(preview) == frozenset()

    report = perform_cleanup(
        removing(preview, sibling, target, listed_in(preview)),
        lookup=LIVE,
        scan=scan_of(),
    )

    assert not report.performed
    assert any("records at the main checkout" in one for one in report.refusals)
    assert target.exists()


def acknowledged_removal(
    tmp_path: Path, starting: Callable[[Path, Path], None], git_at: Git | None = None
) -> tuple[CleanupReport, Path]:
    """Remove a Worktree despite a sub-agent listed at another linked one.

    ``starting`` is given the main checkout and the Worktree, once the Cleanup
    was inspected again and before its first step.
    """
    root, target, sibling = worktrees_of(tmp_path, "separate")
    protected = (sibling, root)
    subagent(sibling, "a686b12")
    preview = preview_of(sibling, target, protected)
    report = perform_cleanup(
        removing(preview, sibling, target, override_offer(preview)),
        lookup=LIVE,
        scan=scan_of(),
        protected=protected,
        git=git_at,
        starting=lambda _now: starting(root, target),
    )
    return report, target


def test_the_check_before_a_step_refuses_once_the_checkout_is_unknown(
    tmp_path: Path,
) -> None:
    def move(root: Path, _target: Path) -> None:
        root.rename(tmp_path / "moved")

    report, target = acknowledged_removal(tmp_path, move)

    tree, _branch = report.results
    assert tree.outcome == "refused"
    # The acknowledged sub-agent is still the only one listed.
    assert tree.detail.startswith("not attempted: checkout-unknown: the records at")
    assert target.exists()


def test_the_check_before_a_step_refuses_a_worktree_it_cannot_find_again(
    tmp_path: Path,
) -> None:
    def remove(root: Path, target: Path) -> None:
        git(root, "worktree", "remove", str(target))

    report, target = acknowledged_removal(tmp_path, remove)

    assert [one.outcome for one in report.results] == ["refused", "refused"]
    assert (
        f"the Worktree cannot be checked again: {target} is not a Worktree"
    ) in report.results[0].detail


def test_the_check_before_a_step_refuses_when_git_stops_answering(
    tmp_path: Path,
) -> None:
    stopped: list[bool] = []

    def runner(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if stopped:
            raise CommandError("git timed out")
        return run_command(args, cwd, timeout)

    report, target = acknowledged_removal(
        tmp_path, lambda _root, _target: stopped.append(True), Git(tmp_path, 5, runner)
    )

    assert report.results[0].outcome == "refused"
    assert report.results[0].detail == (
        "not attempted: the Worktree cannot be checked again: git timed out"
    )
    assert target.exists()


def test_a_finished_worktree_is_blocked_while_the_checkout_is_unknown(
    tmp_path: Path,
) -> None:
    landed = Landed(tmp_path)
    keep_git_directory_apart(landed.root, tmp_path / "apart.git")
    sibling = tmp_path / "sibling"
    git(landed.root, "worktree", "repair", str(landed.path))
    git(landed.root, "worktree", "add", "-q", "--detach", str(sibling))
    request = WorktreeCleanupRequest(sibling, landed.path)
    finished = FinishedCheck(landed.github, lambda: None, required=True)

    def preview(protected: Sequence[Path]) -> CleanupPreview:
        return inspect_cleanup(
            request, lookup=LIVE, scan=scan_of(), protected=protected, finished=finished
        )

    unknown = preview((sibling,))

    assert kinds(unknown.targets[0]) == {"checkout-unknown"}
    assert unknown.finished is not None
    assert {one.condition for one in unknown.finished.unmet} == {
        "unobstructed",
        "assignments-read",
        "sessions-read",
    }
    # GitHub is not asked about a Worktree this host already rules out.
    assert landed.github.asked == 0

    def move(_now: CleanupPreview) -> None:
        landed.root.rename(tmp_path / "moved")

    known = preview((sibling, landed.root))
    assert known.targets[0].available
    report = perform_cleanup(
        CleanupConfirmation(request, known.fingerprint, (known.targets[0].identity,)),
        lookup=LIVE,
        scan=scan_of(),
        protected=(sibling, landed.root),
        finished=finished,
        starting=move,
    )
    assert report.results[0].outcome == "refused"
    assert "something else blocks it: checkout-unknown" in report.results[0].detail
    assert report.results[0].detail.count("run Dashpot there") == 1
    assert landed.path.exists()


def test_the_command_line_refuses_and_the_step_it_names_works(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, target, sibling = worktrees_of(tmp_path, "separate")
    monkeypatch.setattr(
        composition, "default_workspace_config", lambda: tmp_path / "none.json"
    )
    monkeypatch.chdir(sibling)

    assert cli.main(["worktree", "check", str(target)]) == 0
    assert "checkout-unknown" in capsys.readouterr().out
    for arguments in (["--dry-run"], []):
        assert cli.main(["worktree", "remove", str(target), *arguments]) == 2
        refused = capsys.readouterr().out
        assert "the records at the main checkout could not be read" in refused
        assert target.exists()

    # The command it names, run where it says to.
    named = refused.partition("from the main checkout, with ")[2].partition(" or in ")
    dashpot, *command = shlex.split(named[0])
    assert dashpot == "dashpot"
    monkeypatch.chdir(root)
    assert cli.main([*command, "--dry-run"]) == 0
    assert "would attempt" in capsys.readouterr().out
    assert cli.main(command) == 0
    assert not target.exists()


def test_the_anchor_the_refusal_names_lets_the_removal_be_assessed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root, target, sibling = worktrees_of(tmp_path, "separate")
    config = tmp_path / "workspaces.json"
    config.write_text('{"workspaces": []}')
    monkeypatch.setattr(composition, "default_workspace_config", lambda: config)
    monkeypatch.chdir(sibling)
    assert cli.main(["worktree", "remove", str(target)]) == 2
    assert "list that checkout as a Repository Anchor" in capsys.readouterr().out

    config.write_text(
        json.dumps({"workspaces": [{"name": "one", "anchors": [str(root)]}]})
    )
    assert cli.main(["worktree", "remove", str(target)]) == 0
    assert "deleted" in capsys.readouterr().out
    assert not target.exists()


def test_the_git_directory_itself_is_only_the_main_worktree(tmp_path: Path) -> None:
    _root, _target, sibling = worktrees_of(tmp_path, "separate")

    report = check_worktree(
        sibling, tmp_path / "apart.git", lookup=LIVE, scan=scan_of()
    )

    assert "main-worktree" in {one.kind for one in report.obstacles}
    assert "checkout-unknown" not in {one.kind for one in report.obstacles}


def test_a_submodule_whose_checkout_is_gone_is_assessed_as_before(
    tmp_path: Path,
) -> None:
    nested, target, sibling = worktrees_of(tmp_path, "submodule")
    shutil.rmtree(nested)

    # Its Git directory still records where the checkout was.
    assert kinds(preview_of(sibling, target).targets[0]) == set()


def test_a_deinitialised_submodule_is_refused_until_it_has_a_checkout_again(
    tmp_path: Path,
) -> None:
    nested, target, sibling = worktrees_of(tmp_path, "submodule")
    outer = nested.parent
    git(outer, "submodule", "deinit", "-q", "-f", "nested")

    # Nothing tells its Git directory from one kept apart by hand any more.
    assert kinds(preview_of(sibling, target).targets[0]) == {"checkout-unknown"}

    allowed = ("-c", "protocol.file.allow=always")
    git(outer, *allowed, "submodule", "update", "-q", "--init")
    assert kinds(preview_of(sibling, target).targets[0]) == set()


def test_a_bare_repository_has_no_checkout_to_miss(tmp_path: Path) -> None:
    _place, target, sibling = worktrees_of(tmp_path, "bare")
    bare = tmp_path / "bare.git"
    # Git 2.39 then lists it as no bare one from a linked Worktree.
    git(bare, "config", "extensions.worktreeConfig", "true")
    git(bare, "config", "--unset", "core.bare")
    git(bare, "config", "--worktree", "core.bare", "true")

    assert Git(sibling).records_no_checkout(str(bare)) is False
    for current in (sibling, target):
        assert kinds(preview_of(current, target).targets[0]) == set()

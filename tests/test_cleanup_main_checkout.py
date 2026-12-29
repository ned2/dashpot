"""Cleanup consults the main checkout wherever Git keeps its Git directory (#873).

A Sub-agent listed at the main Worktree may work in any Worktree of the
Repository, so it blocks each removal (ADR 0066). Git does not list the
checkout of a Git directory kept apart by ``--separate-git-dir``, so there it
counts only where Dashpot is given the checkout's path (ADR 0233).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from dashpot.repository.cleanup import (
    CleanupConfirmation,
    CleanupPreview,
    FinishedCheck,
    WorktreeCleanupRequest,
    inspect_cleanup,
    override_offer,
    perform_cleanup,
)
from dashpot.repository.worktrees.removability import check_worktree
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

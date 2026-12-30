"""What Dashpot says in a partial clone, where Git lacks objects the remote holds.

The remote is a real one on disk, reached over ``file://``, which serves a
partial clone as GitHub does. What a clone still lacks after a read shows
whether the read fetched.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dashpot.core.git import Git, GitError
from dashpot.core.model import integration_state
from dashpot.project.settings import Settings
from dashpot.repository.cleanup import (
    BranchCleanupRequest,
    CleanupTarget,
    WorktreeCleanupRequest,
    inspect_cleanup,
)
from dashpot.repository.cleanup.obstacles import ignored_content
from dashpot.repository.fetch import remote_fetcher
from dashpot.repository.observe import assess_content_integration, observe_branches
from dashpot.repository.worktrees.create import (
    WorktreeCreateError,
    create_issue_worktree,
)
from dashpot.repository.worktrees.removability import check_worktree
from factories import WORKTREE_PROTOCOL_ISSUES, add_submodule, git, write_issues

LINES = "".join(f"line {number}\n" for number in range(40))


def commit(root: Path, message: str, **files: str) -> None:
    for name, text in files.items():
        (root / name).write_text(text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    """A Project whose ``landed`` Branch was squashed and whose others were not."""
    root = tmp_path / "origin"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    for setting in ("allowFilter", "allowAnySHA1InWant"):
        git(root, "config", f"uploadpack.{setting}", "true")
    (root / "dir").mkdir()
    (root / "dir" / "file").write_text("file\n")
    # The nested rule takes back what the top one ignores.
    (root / ".gitignore").write_text("*.log\n.dashpot/state/\n")
    (root / "dir" / ".gitignore").write_text("!keep.log\n")
    commit(root, "first", text=LINES)
    for name, line in (("landed", 3), ("clean", 35), ("conflict", 10)):
        git(root, "switch", "-q", "-c", name, "main")
        commit(
            root, name, text=LINES.replace(f"line {line}\n", f"line {line} {name}\n")
        )
    git(root, "switch", "-q", "main")
    git(root, "merge", "-q", "--squash", "landed")
    commit(root, "land it")
    ours = (root / "text").read_text().replace("line 10\n", "line 10 ours\n")
    commit(root, "go on", text=ours)
    return root


def clone(origin: Path, name: str, *options: str) -> Path:
    root = origin.parent / name
    git(origin.parent, "clone", "-q", *options, f"file://{origin}", str(root))
    return root


def partial_clone(origin: Path, filtered: str = "blob:none", *options: str) -> Path:
    return clone(origin, "partial", f"--filter={filtered}", *options)


def missing(root: Path) -> list[str]:
    """The objects this clone knows of and lacks; listing them fetches none."""
    listed = git(root, "rev-list", "--objects", "--all", "--missing=print")
    return sorted(line for line in listed.splitlines() if line.startswith("?"))


def content(root: Path, branch: str) -> bool | None:
    """Whether ``main`` holds the Branch's content; None where Git cannot say."""
    try:
        return assess_content_integration(
            Git(root), "origin/main", f"origin/{branch}", None
        )
    except GitError:
        return None


@pytest.mark.parametrize("filtered", ["blob:none", "tree:0"])
def test_an_observation_fetches_nothing_and_says_what_it_cannot_tell(
    origin: Path, filtered: str
) -> None:
    root = partial_clone(origin, filtered)
    lacked = missing(root)
    assert lacked

    observed = observe_branches([root])

    by_name = {branch.refname: branch for branch in observed.branches}
    landed = by_name["refs/remotes/origin/landed"]
    # Counting needs commits alone, which every partial clone holds.
    assert landed.unintegrated_commits == 1
    assert landed.content_integrated is None
    assert integration_state(1, landed.content_integrated) == "unknown"
    reasons = [d.message for d in observed.diagnostics if "origin/landed" in d.message]
    assert len(reasons) == 1
    assert "Cannot compare the content of" in reasons[0]
    assert "from promisor remote" in reasons[0]
    assert missing(root) == lacked


@pytest.mark.parametrize("filtered", ["blob:none", "tree:0"])
def test_a_partial_clone_answers_as_a_full_one_or_not_at_all(
    origin: Path, filtered: str
) -> None:
    full, partial = clone(origin, "full"), partial_clone(origin, filtered)
    truth = {name: content(full, name) for name in ("landed", "clean", "conflict")}
    assert truth == {"landed": True, "clean": False, "conflict": False}

    for name, answer in truth.items():
        assert content(partial, name) in (answer, None)


def test_only_a_refused_comparison_leaves_the_content_of_counted_commits_unknown(
    origin: Path,
) -> None:
    # A conflict is an answer, and so is a comparison nothing called for.
    root = clone(origin, "full")
    git(root, "branch", "at-main", "origin/main")

    observed = observe_branches([root])

    states = {
        branch.name: integration_state(
            branch.unintegrated_commits, branch.content_integrated
        )
        for branch in observed.branches
    }
    assert states == {
        "main": "integrated",
        "at-main": "integrated",
        "landed": "content-integrated",
        "clean": "unintegrated",
        "conflict": "unintegrated",
    }


def test_a_full_clone_of_a_remote_on_disk_is_observed_as_before(origin: Path) -> None:
    for name, remote in (("by-url", f"file://{origin}"), ("by-path", str(origin))):
        root = origin.parent / name
        git(origin.parent, "clone", "-q", remote, str(root))
        observed = observe_branches([root])
        assert not observed.diagnostics
        integrated = {
            branch.refname.removeprefix(
                "refs/remotes/origin/"
            ): branch.content_integrated
            for branch in observed.branches
            if branch.refname.startswith("refs/remotes/origin/")
        }
        assert integrated["landed"] is True
        assert integrated["clean"] is False


def test_a_submodule_is_observed_as_before(origin: Path) -> None:
    outer = origin.parent / "outer"
    outer.mkdir()
    git(outer, "init", "-q", "-b", "main")
    inner = add_submodule(outer, origin, "inner")
    commit(outer, "add the submodule")
    status = ("status", "--porcelain=v1")

    assert Git(outer).text(*status) == ""
    (inner / "text").write_text("changed\n")
    assert Git(outer).text(*status) == "M inner"


# --- A read that needs an object the clone lacks -----------------------------


def sparse_clone(origin: Path) -> Path:
    """A partial clone that lacks ``dir/.gitignore``, with a file it un-ignores."""
    root = partial_clone(origin, "blob:none", "--sparse")
    (root / "dir").mkdir(exist_ok=True)
    (root / "dir" / "keep.log").write_text("mine\n")
    return root


def test_status_never_takes_an_unreadable_ignore_file_for_a_missing_one(
    origin: Path,
) -> None:
    # Under ``GIT_NO_LAZY_FETCH`` Git 2.45 and later call ``dir/keep.log``
    # ignored here, and a status that lists untracked files leaves it out.
    root = sparse_clone(origin)
    lacked = missing(root)

    done = Git(root).run("status", "--porcelain=v1", "--untracked-files=normal")

    assert done.returncode != 0
    assert "promisor remote" in done.stderr
    assert missing(root) == lacked
    git(root, "status")
    assert missing(root) != lacked
    assert Git(root).text("status", "--porcelain=v1") == "?? dir/keep.log"


def test_ignored_content_git_cannot_tell_is_a_blocker(origin: Path) -> None:
    root = sparse_clone(origin)

    ignored, blockers = ignored_content(Git(root), root)

    assert ignored == []
    assert [blocker.kind for blocker in blockers] == ["ignored-content"]
    assert "promisor remote" in blockers[0].detail


def unreadable_worktree(origin: Path) -> tuple[Path, Path]:
    """A partial clone, and its Worktree whose status needs a file it lacks."""
    root = partial_clone(origin)
    linked = origin.parent / "linked"
    git(root, "worktree", "add", "-q", "-b", "linked", str(linked))
    # Telling a staged rename compares the file with the one in ``HEAD``.
    git(linked, "mv", "text", "renamed")
    git(linked, "reset", "-q", "--soft", "origin/clean")
    return root, linked


def worktree_target(root: Path, linked: Path) -> CleanupTarget:
    preview = inspect_cleanup(WorktreeCleanupRequest(root, linked))
    return next(target for target in preview.targets if target.kind == "worktree")


def test_cleanup_offers_no_removal_of_a_worktree_it_cannot_read(origin: Path) -> None:
    root, linked = unreadable_worktree(origin)
    lacked = missing(root)

    target = worktree_target(root, linked)

    assert not target.available
    assert any("promisor remote" in blocker.detail for blocker in target.blockers)
    assert not check_worktree(root, linked).removable
    assert missing(root) == lacked
    assert linked.is_dir()


@pytest.mark.parametrize("kind", ["local-branch", "worktree-branch"])
def test_cleanup_offers_no_deletion_of_a_branch_it_cannot_compare(
    origin: Path, kind: str
) -> None:
    root = partial_clone(origin)
    linked = origin.parent / "linked"
    if kind == "local-branch":
        git(root, "branch", "landed", "origin/landed")
        preview = inspect_cleanup(BranchCleanupRequest(root, "landed"))
    else:
        git(root, "worktree", "add", "-q", "-b", "landed", str(linked), "origin/landed")
        preview = inspect_cleanup(WorktreeCleanupRequest(root, linked))

    target = next(target for target in preview.targets if target.kind == "local-branch")

    assert not target.available
    assert target.integration is not None
    assert target.integration.state == "unknown"
    blockers = {blocker.kind: blocker.detail for blocker in target.blockers}
    assert blockers["unknown-integration"] == (
        "1 commit not reachable from origin/main, whose content could not be "
        "compared with that of landed"
    )
    assert "unintegrated" not in blockers


# --- The commands that may reach the remote ----------------------------------


def configured(origin: Path) -> None:
    """Add a Dashpot configuration and Issues to the remote's ``main``."""
    (origin / ".dashpot").mkdir()
    config = {
        "projectId": "project:test",
        "displayLabel": "Test",
        "repositoryId": "repository:test",
        "issueSource": {"kind": "markdown", "path": "issues"},
    }
    (origin / ".dashpot" / "config.json").write_text(json.dumps(config, indent=2))
    write_issues(origin, WORKTREE_PROTOCOL_ISSUES)
    commit(origin, "configure")


def test_a_worktree_is_created_with_the_files_a_partial_clone_lacks(
    origin: Path,
) -> None:
    configured(origin)
    root = partial_clone(origin)
    # The base's configuration and text are then ones the clone never held.
    config = origin / ".dashpot" / "config.json"
    config.write_text(json.dumps(json.loads(config.read_text())))
    commit(origin, "later", text="later\n")
    assert remote_fetcher(10)(root) is not None
    lacked = missing(root)

    plan = create_issue_worktree(
        root, "35", base="origin/main", environ={}, settings=Settings()
    )

    assert plan.refusals == ()
    assert plan.created
    assert (Path(plan.path) / "text").read_text() == "later\n"
    assert len(missing(root)) < len(lacked)


def test_a_base_whose_configuration_cannot_be_read_is_not_called_unconfigured(
    origin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configured(origin)
    root = partial_clone(origin)
    config = origin / ".dashpot" / "config.json"
    config.write_text(json.dumps(json.loads(config.read_text())))
    commit(origin, "later")
    assert remote_fetcher(10)(root) is not None
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "https")

    plan = create_issue_worktree(
        root, "35", base="origin/main", environ={}, settings=Settings()
    )

    assert not plan.created
    assert len(plan.refusals) == 1
    assert plan.refusals[0].startswith("cannot read .dashpot/config.json at base")
    assert plan.refusals[0].endswith("from promisor remote")


def test_the_local_issues_a_partial_clone_lacks_are_fetched_together(
    origin: Path,
) -> None:
    configured(origin)
    root = partial_clone(origin)
    for document in (origin / "issues").glob("*.md"):
        document.write_text(f"{document.read_text()}more\n")
    commit(origin, "later")
    assert remote_fetcher(10)(root) is not None
    packs = root / ".git" / "objects" / "pack"
    fetched = len(list(packs.glob("*.promisor")))

    plan = create_issue_worktree(
        root,
        "35",
        base="origin/main",
        dry_run=True,
        environ={},
        settings=Settings(),
    )

    assert plan.refusals == ()
    assert len(list(packs.glob("*.promisor"))) == fetched + 1


def test_a_local_issue_that_cannot_be_read_at_the_base_is_named(
    origin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configured(origin)
    root = partial_clone(origin)
    document = origin / "issues" / "other.md"
    document.write_text(f"{document.read_text()}more\n")
    commit(origin, "later")
    assert remote_fetcher(10)(root) is not None
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "https")

    plan = create_issue_worktree(
        root, "35", base="origin/main", environ={}, settings=Settings()
    )

    assert not plan.created
    (refusal,) = plan.refusals
    assert refusal.startswith("cannot read issues/other.md at base refs/remotes/")
    assert refusal.endswith("from promisor remote")


def test_creating_a_worktree_honours_the_transports_a_person_allows(
    origin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configured(origin)
    root = partial_clone(origin, "blob:none", "--no-checkout")
    git(root, "checkout", "-q", "HEAD", "--", ".dashpot", "issues", ".gitignore")
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "https")

    with pytest.raises(WorktreeCreateError, match="transport 'file' not allowed"):
        create_issue_worktree(root, "35", environ={}, settings=Settings())


@pytest.mark.parametrize(
    "args",
    [
        ("fetch", "origin"),
        ("ls-remote", "origin"),
        ("push", "origin", "HEAD:refs/heads/new"),
    ],
)
def test_a_command_for_the_remote_still_reaches_it(
    origin: Path, args: tuple[str, ...]
) -> None:
    assert Git(partial_clone(origin)).run(*args).returncode == 0

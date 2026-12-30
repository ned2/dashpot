"""Acceptance tests for ``worktree create`` and ``worktree check``.

Every test runs against a disposable Local Issue Markdown repository ("Sim")
with Issues 35 and 36, a ``main`` Branch, and a tag ``pre-config`` that
predates ``.dashpot/config.json``; nothing talks to the network.
"""

from __future__ import annotations

import json
import os
import shlex
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from dashpot.core.commands import CommandError, CommandResult, run_command
from dashpot.core.diagnostics import Diagnostic
from dashpot.core.git import MUTATION_TIMEOUT, Git, GitError
from dashpot.core.issue_profile import IssueProfile
from dashpot.issues.issue_resolution import show_issue
from dashpot.issues.local_markdown_issues import parse_local_markdown_issue
from dashpot.project.settings import Settings, SettingsError
from dashpot.repository.cleanup import SUB_AGENT_SCOPE, CleanupError
from dashpot.repository.worktrees import base_issue
from dashpot.repository.worktrees import create as worktrees
from dashpot.repository.worktrees.create import (
    WorktreeCreateError,
    create_issue_worktree,
    default_branch_name,
    describe_worktree_plan,
    resolve_worktree_root,
    title_slug,
)
from dashpot.repository.worktrees.removability import (
    check_worktree,
    describe_removability,
    linked_worktrees,
)
from dashpot.serialization import removability_document, worktree_plan_document
from dashpot.sessions.hook_records import (
    HookRecord,
    project_session_store,
    session_directory,
)
from dashpot.sessions.processes import ProcessIdentity
from dashpot.sessions.work_store import ActiveWork, SessionProcess, WorkStore
from factories import (
    WORKTREE_PROTOCOL_ISSUES,
    add_submodule,
    git,
    init_repository,
    keep_git_directory_apart,
    write_issues,
)
from helpers import absent, make_issue, table_lookup
from test_cleanup import PARENT, PARENT_SESSION, publish_subagent

CONFIG = {
    "projectId": "project:sim",
    "displayLabel": "Sim",
    "repositoryId": "repository:sim",
    "issueSource": {"kind": "markdown", "path": "issues"},
}


def sim(tmp_path: Path, *, origin_head: bool = True) -> Path:
    """A configured Sim at ``tmp_path/p/sim`` on ``main``, committed."""
    root = tmp_path / "p" / "sim"
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    (root / "README.md").write_text("Sim\n")
    (root / ".gitignore").write_text(".dashpot/state/\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "before configuration")
    git(root, "tag", "pre-config")
    (root / ".dashpot").mkdir()
    (root / ".dashpot" / "config.json").write_text(json.dumps(CONFIG))
    write_issues(root, WORKTREE_PROTOCOL_ISSUES)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "configure")
    if origin_head:
        # A fetched remote default Branch, without any network: the
        # Remote-Tracking Branch and origin/HEAD that a clone would have.
        git(root, "remote", "add", "origin", str(tmp_path / "never-fetched.git"))
        git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(
            root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main"
        )
    return root


def create(
    root: Path,
    hint: str = "35",
    *,
    base: str | None = None,
    branch: str | None = None,
    worktree_root_option: Path | None = None,
    dry_run: bool = False,
    git_adapter: Git | None = None,
) -> worktrees.WorktreePlan:
    return create_issue_worktree(
        root,
        hint,
        base=base,
        branch=branch,
        worktree_root_option=worktree_root_option,
        dry_run=dry_run,
        environ={},
        settings=Settings(),
        git=git_adapter,
    )


def worktree_paths(root: Path) -> list[str]:
    return [
        line.split()[0]
        for line in git(root, "worktree", "list").splitlines()
        if line.strip()
    ]


def local_branches(root: Path) -> set[str]:
    return set(
        git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()
    )


def assert_main_unchanged(root: Path, branches: set[str]) -> None:
    assert git(root, "status", "--porcelain") == ""
    assert local_branches(root) == branches


# --- Default naming and root -------------------------------------------------


def test_default_creates_the_sibling_worktree_on_the_issue_branch(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)

    plan = create(root)

    expected = tmp_path / "p" / "sim.worktrees" / "worktree-protocol"
    assert plan.created is True
    assert plan.path == str(expected)
    assert plan.branch == "worktree-protocol"
    assert plan.base_ref == "refs/remotes/origin/main"
    assert plan.base_source == "origin/HEAD"
    assert plan.base_commit == git(root, "rev-parse", "HEAD")
    assert plan.worktree_root == str(tmp_path / "p" / "sim.worktrees")
    assert plan.worktree_root_source == "default-sibling"
    assert plan.refusals == ()
    assert expected in [Path(item) for item in worktree_paths(root)]
    assert git(expected, "symbolic-ref", "--short", "HEAD") == "worktree-protocol"
    assert git(expected, "rev-parse", "HEAD") == plan.base_commit
    assert git(expected, "status", "--porcelain") == ""
    assert git(root, "status", "--porcelain") == ""
    assert not (root / ".dashpot" / "state").exists()


def test_json_shape_names_every_source(tmp_path: Path) -> None:
    root = sim(tmp_path)

    payload = worktree_plan_document(create(root))

    assert set(payload) == {
        "issueId",
        "issueReference",
        "path",
        "branch",
        "baseRef",
        "baseSource",
        "baseCommit",
        "worktreeRoot",
        "worktreeRootSource",
        "mainWorktree",
        "dryRun",
        "created",
        "refusals",
        "hints",
        "warnings",
    }
    assert payload["issueId"] == "I_35"
    assert payload["created"] is True


def test_github_issue_branch_follows_githubs_convention() -> None:
    issue = make_issue(
        number=35,
        title="Add `dashpot worktree create` & check: for Issue Worktrees!",
        reference="ned2/dashpot#35",
    )

    assert (
        default_branch_name(issue) == "35-add-dashpot-worktree-create-check-for-issue"
    )
    assert default_branch_name(make_issue(number=35, title="***")) == "35"


def test_title_slug_cuts_at_a_word_boundary() -> None:
    assert title_slug("Hello, World") == "hello-world"
    assert len(title_slug("word " * 40)) <= worktrees.SLUG_LIMIT
    assert title_slug("x" * 100) == "x" * worktrees.SLUG_LIMIT


def test_local_main_is_the_reported_guess_without_origin_head(tmp_path: Path) -> None:
    root = sim(tmp_path, origin_head=False)

    plan = create(root)

    assert plan.created is True
    assert plan.base_ref == "refs/heads/main"
    assert plan.base_source == "local-branch"


def test_without_origin_head_or_one_local_default_branch_base_is_required(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path, origin_head=False)
    git(root, "branch", "master")
    branches = local_branches(root)

    plan = create(root)

    assert plan.created is False
    assert plan.base_commit is None
    assert any("pass --base REF" in item for item in plan.refusals)
    assert worktree_paths(root) == [str(root)]
    assert_main_unchanged(root, branches)


def test_explicit_base_is_resolved_to_its_commit(tmp_path: Path) -> None:
    root = sim(tmp_path)
    git(root, "branch", "feature")

    plan = create(root, base="feature")

    assert plan.base_ref == "refs/heads/feature"
    assert plan.base_source == "--base"
    assert plan.base_commit == git(root, "rev-parse", "feature")
    assert plan.created is True


def test_unknown_base_is_refused(tmp_path: Path) -> None:
    root = sim(tmp_path)

    plan = create(root, base="nowhere")

    assert plan.refusals == (
        "--base nowhere does not name a commit in this Repository",
    )


def test_worktree_root_precedence(tmp_path: Path) -> None:
    main = tmp_path / "p" / "sim"
    settings = Settings(worktree_root=tmp_path / "from-settings")
    environment = {"DASHPOT_WORKTREE_ROOT": str(tmp_path / "from-env")}

    assert resolve_worktree_root(
        main, tmp_path / "from-option", environment, settings
    ) == (tmp_path / "from-option", "--worktree-root")
    assert resolve_worktree_root(main, None, environment, settings) == (
        tmp_path / "from-env",
        "DASHPOT_WORKTREE_ROOT",
    )
    assert resolve_worktree_root(main, None, {}, settings) == (
        tmp_path / "from-settings",
        "settings",
    )
    assert resolve_worktree_root(main, None, {}, Settings()) == (
        tmp_path / "p" / "sim.worktrees",
        "default-sibling",
    )


def test_worktree_root_is_real_path_normalised(tmp_path: Path) -> None:
    root = sim(tmp_path)
    real = tmp_path / "real-root"
    real.mkdir()
    link = tmp_path / "link-root"
    link.symlink_to(real)

    plan = create(root, worktree_root_option=link, dry_run=True)

    assert plan.worktree_root == str(real)
    assert plan.path == str(real / "worktree-protocol")


def test_root_inside_a_worktree_of_the_project_is_refused(tmp_path: Path) -> None:
    root = sim(tmp_path)
    branches = local_branches(root)

    plan = create(root, worktree_root_option=root / ".claude" / "worktrees")

    assert plan.created is False
    assert any("inside the Worktree" in item for item in plan.refusals)
    assert not (root / ".claude").exists()
    assert_main_unchanged(root, branches)


def linked(root: Path, path: Path, branch: str) -> Path:
    """A linked Worktree of ``root`` at ``path`` on a new ``branch``."""
    git(root, "worktree", "add", "-q", "-b", branch, str(path))
    return path


@pytest.mark.parametrize(
    "location",
    ["p/sim.worktrees/first", "elsewhere/first", "p/sim/.claude/worktrees/first"],
)
def test_default_root_from_a_linked_worktree_is_the_main_trees_sibling(
    tmp_path: Path, location: str
) -> None:
    """The default pool belongs to the Repository, not to the Worktree run in.

    A linked Worktree inside the pool would previously have started a
    nested ``first.worktrees/`` pool beside itself; one inside the main
    working tree would have needed an explicit root.
    """
    root = sim(tmp_path)
    first = linked(root, tmp_path / location, "first")

    from_linked = create(first, "36", dry_run=True)
    from_main = create(root, "36", dry_run=True)

    assert from_linked.worktree_root == str(tmp_path / "p" / "sim.worktrees")
    assert from_linked.worktree_root_source == "default-sibling"
    assert from_linked.main_worktree == str(root)
    assert from_linked.path == str(tmp_path / "p" / "sim.worktrees" / "other")
    assert from_linked.refusals == ()
    assert (from_linked.worktree_root, from_linked.worktree_root_source) == (
        from_main.worktree_root,
        from_main.worktree_root_source,
    )
    assert not (first.parent / "first.worktrees").exists()


def test_creation_from_a_linked_worktree_lands_in_the_shared_pool(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)
    first = linked(root, tmp_path / "p" / "sim.worktrees" / "first", "first")

    plan = create(first, "36")

    expected = tmp_path / "p" / "sim.worktrees" / "other"
    assert plan.created is True
    assert plan.path == str(expected)
    assert expected in [Path(item) for item in worktree_paths(root)]
    assert sorted(worktree_paths(first)) == sorted(
        [str(root), str(first), str(expected)]
    )
    assert git(root, "status", "--porcelain") == ""


def test_explicit_roots_keep_precedence_from_a_linked_worktree(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)
    first = linked(root, tmp_path / "p" / "sim.worktrees" / "first", "first")
    settings = Settings(worktree_root=tmp_path / "from-settings")
    environment = {"DASHPOT_WORKTREE_ROOT": str(tmp_path / "from-env")}

    def plan_from(
        option: Path | None, environ: dict[str, str], machine: Settings
    ) -> tuple[str, str]:
        plan = create_issue_worktree(
            first,
            "36",
            worktree_root_option=option,
            dry_run=True,
            environ=environ,
            settings=machine,
        )
        return plan.worktree_root, plan.worktree_root_source

    assert plan_from(tmp_path / "from-option", environment, settings) == (
        str(tmp_path / "from-option"),
        "--worktree-root",
    )
    assert plan_from(None, environment, settings) == (
        str(tmp_path / "from-env"),
        "DASHPOT_WORKTREE_ROOT",
    )
    assert plan_from(None, {}, settings) == (
        str(tmp_path / "from-settings"),
        "settings",
    )
    assert plan_from(None, {}, Settings()) == (
        str(tmp_path / "p" / "sim.worktrees"),
        "default-sibling",
    )


def test_the_default_root_of_a_submodule_is_beside_its_checkout(
    tmp_path: Path,
) -> None:
    """Git lists a submodule's Git directory first, where no Worktree belongs."""
    outer = init_repository(tmp_path / "outer")
    nested = add_submodule(outer, sim(tmp_path), "nested")
    git(nested, "remote", "set-head", "origin", "-a")
    first = linked(nested, tmp_path / "first", "first")

    from_nested = create(nested, "36", dry_run=True)
    from_linked = create(first, "36", dry_run=True)

    assert from_nested.refusals == from_linked.refusals == ()
    for plan in (from_nested, from_linked):
        assert plan.main_worktree == str(nested)
        assert plan.worktree_root == str(outer / "nested.worktrees")
        assert plan.worktree_root_source == "default-sibling"


@pytest.mark.parametrize("run_in", ["the submodule", "a linked Worktree of it"])
def test_a_root_inside_a_submodules_checkout_is_refused(
    tmp_path: Path, run_in: str
) -> None:
    nested = add_submodule(init_repository(tmp_path / "outer"), sim(tmp_path), "nested")
    git(nested, "remote", "set-head", "origin", "-a")
    first = linked(nested, tmp_path / "first", "first")

    plan = create(
        nested if run_in == "the submodule" else first,
        "36",
        worktree_root_option=nested / "pool",
        dry_run=True,
    )

    (refusal,) = plan.refusals
    assert refusal.startswith(
        f"Worktree root {nested / 'pool'} is inside the Worktree {nested}; "
    )


def test_a_root_inside_a_checkout_with_a_separate_git_directory_is_refused(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)
    keep_git_directory_apart(root, tmp_path / "apart.git")

    plan = create(root, "36", worktree_root_option=root / "pool", dry_run=True)

    (refusal,) = plan.refusals
    assert f"is inside the Worktree {root}; " in refusal


def test_a_root_inside_a_bare_repositorys_directory_is_allowed(
    tmp_path: Path,
) -> None:
    """A bare Repository's directory is no Worktree, so nothing is inside one."""
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(sim(tmp_path)), str(bare))
    first = linked(bare, tmp_path / "first", "first")

    def refusals(root: Path) -> tuple[str, ...]:
        plan = create(first, "36", base="main", worktree_root_option=root, dry_run=True)
        return tuple(plan.refusals)

    assert refusals(bare / "pool") == ()
    (refusal,) = refusals(first / "pool")
    assert f"is inside the Worktree {first}; " in refusal


def test_default_root_follows_the_main_tree_git_reports(tmp_path: Path) -> None:
    """The main working tree is read from Git's listing, not from the anchor.

    The fake lists a main tree elsewhere and the anchor as a linked tree of
    it, so the anchor's own sibling is never the answer.
    """
    root = sim(tmp_path)
    elsewhere = tmp_path / "reported" / "main"
    head = git(root, "rev-parse", "HEAD")
    listing = (
        f"worktree {elsewhere}\0HEAD {head}\0branch refs/heads/main\0\0"
        f"worktree {root}\0HEAD {head}\0branch refs/heads/linked\0\0"
    )

    def reporting_main(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if list(args[:3]) == ["git", "worktree", "list"]:
            return CommandResult(list(args), 0, listing, "")
        return run_command(args, cwd, timeout)

    plan = create(root, dry_run=True, git_adapter=Git(root, runner=reporting_main))

    assert plan.main_worktree == str(elsewhere)
    assert plan.worktree_root == str(tmp_path / "reported" / "main.worktrees")
    assert plan.worktree_root_source == "default-sibling"
    assert plan.refusals == ()


def test_the_default_root_line_names_the_main_working_tree(tmp_path: Path) -> None:
    root = sim(tmp_path)
    first = linked(root, tmp_path / "p" / "sim.worktrees" / "first", "first")

    lines = describe_worktree_plan(create(first, "36", dry_run=True))

    assert (
        f"worktree root: {tmp_path / 'p' / 'sim.worktrees'} "
        f"(from default-sibling, beside the main working tree {root})"
    ) in lines
    explicit = describe_worktree_plan(
        create(first, "36", dry_run=True, worktree_root_option=tmp_path / "chosen")
    )
    assert f"worktree root: {tmp_path / 'chosen'} (from --worktree-root)" in explicit


# --- Base predating configuration ---------------------------------------------


def test_base_predating_configuration_fails_before_creation(tmp_path: Path) -> None:
    root = sim(tmp_path)
    branches = local_branches(root)

    plan = create(root, base="pre-config")

    assert plan.created is False
    assert len(plan.refusals) == 1
    assert "has no .dashpot/config.json" in plan.refusals[0]
    assert worktree_paths(root) == [str(root)]
    assert not (tmp_path / "p" / "sim.worktrees").exists()
    assert_main_unchanged(root, branches)


def test_base_configuring_another_project_is_refused(tmp_path: Path) -> None:
    root = sim(tmp_path)
    git(root, "checkout", "-q", "-b", "fork")
    (root / ".dashpot" / "config.json").write_text(
        json.dumps({**CONFIG, "projectId": "project:fork"})
    )
    git(root, "commit", "-q", "-am", "re-initialise")
    git(root, "checkout", "-q", "main")

    plan = create(root, base="fork")

    assert plan.created is False
    assert "projectId project:fork" in plan.refusals[0]
    assert "different Project" in plan.refusals[0]


# --- Base without the Local Issue ----------------------------------------------


NEW_ISSUE = {
    "new.md": {"issue_id": "I_40", "number": 40, "reference": "new", "title": "New"}
}


def commit_all(root: Path, message: str = "change") -> str:
    """Commit everything in the checkout and return the commit."""
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD")


def configure_source(root: Path, source: dict[str, str]) -> None:
    (root / ".dashpot" / "config.json").write_text(
        json.dumps({**CONFIG, "issueSource": source})
    )


def assert_nothing_created(tmp_path: Path, root: Path) -> None:
    assert worktree_paths(root) == [str(root)]
    assert local_branches(root) == {"main"}
    assert not (tmp_path / "p" / "sim.worktrees").exists()


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("committed", [False, True])
def test_a_base_without_the_local_issue_is_refused(
    tmp_path: Path, committed: bool, dry_run: bool
) -> None:
    root = sim(tmp_path)
    write_issues(root, NEW_ISSUE)
    if committed:
        commit_all(root)
    refs = git(root, "for-each-ref")

    plan = create(root, "new", dry_run=dry_run)

    commit = git(root, "rev-parse", "origin/main")
    assert plan.created is False
    assert plan.refusals == (
        f"base refs/remotes/origin/main ({commit[:12]}) does not hold Local Issue "
        "new (I_40): no document of issues there has its identity, and a session "
        "there could never opt into its work; commit and push the Issue, or choose "
        "a --base that holds it",
    )
    assert worktree_plan_document(plan)["refusals"] == list(plan.refusals)
    assert git(root, "for-each-ref") == refs
    assert_nothing_created(tmp_path, root)


@pytest.mark.parametrize("form", ["branch", "commit"])
def test_an_unpushed_local_issue_is_held_by_a_base_that_has_it(
    tmp_path: Path, form: str
) -> None:
    root = sim(tmp_path)
    write_issues(root, NEW_ISSUE)
    commit = commit_all(root)

    plan = create(root, "new", base="main" if form == "branch" else commit)

    assert plan.refusals == ()
    assert show_issue(Path(plan.path), "new").id == "I_40"


def test_an_explicit_base_without_the_local_issue_is_refused_by_name(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)
    old = git(root, "rev-parse", "HEAD")
    write_issues(root, NEW_ISSUE)
    commit_all(root)

    plan = create(root, "new", base=old)

    assert len(plan.refusals) == 1
    assert plan.refusals[0].startswith(f"base {old} ({old[:12]}) does not hold")


def test_a_local_issue_is_found_at_the_base_by_identity_alone(tmp_path: Path) -> None:
    root = sim(tmp_path)
    documents = root / "issues"
    (documents / "sub").mkdir()
    (documents / "worktree-protocol.md").rename(documents / "sub" / "renamed.md")
    renumbered = {"issue_id": "I_35", "number": 70, "reference": "moved", "title": "M"}
    successor = {**WORKTREE_PROTOCOL_ISSUES["worktree-protocol.md"], "issue_id": "I_99"}
    # The renamed document is found though its number and Reference changed too.
    assert create(root, dry_run=True).refusals == ()
    write_issues(root, {"sub/renamed.md": renumbered})
    assert create(root, "moved", dry_run=True).refusals == ()

    # Another Issue then takes the path, number and Reference the base gives it.
    write_issues(root, {"worktree-protocol.md": successor})

    for hint in ("35", "worktree-protocol"):
        (refusal,) = create(root, hint, dry_run=True).refusals
        assert "does not hold Local Issue worktree-protocol (I_99)" in refusal


def test_a_base_without_the_issue_directory_is_refused(tmp_path: Path) -> None:
    root = sim(tmp_path)
    git(root, "checkout", "-q", "-b", "bare-config")
    git(root, "rm", "-q", "-r", "issues")
    commit_all(root)
    git(root, "checkout", "-q", "main")

    plan = create(root, base="bare-config")

    assert len(plan.refusals) == 1
    assert "does not hold Local Issue worktree-protocol (I_35)" in plan.refusals[0]


@pytest.mark.parametrize("path", ["docs/issues", "docs/issues/", "ISSUE.md", "."])
def test_the_bases_own_issue_path_is_read(tmp_path: Path, path: str) -> None:
    root = sim(tmp_path)
    git(root, "checkout", "-q", "-b", "elsewhere")
    if path == ".":
        # Every Markdown file is then a document.
        git(root, "rm", "-q", "README.md")
    elif path == "ISSUE.md":
        git(root, "mv", "issues/worktree-protocol.md", path)
    else:
        (root / "docs").mkdir()
        git(root, "mv", "issues", "docs/issues")
    configure_source(root, {"kind": "markdown", "path": path})
    commit_all(root)
    git(root, "checkout", "-q", "main")

    plan = create(root, base="elsewhere")

    assert plan.refusals == ()
    assert show_issue(Path(plan.path), "35").id == "I_35"


def test_a_base_that_takes_its_issues_from_github_is_refused(tmp_path: Path) -> None:
    root = sim(tmp_path)
    git(root, "checkout", "-q", "-b", "hosted")
    configure_source(root, {"kind": "github"})
    commit_all(root)
    git(root, "checkout", "-q", "main")

    (refusal,) = create(root, base="hosted").refusals

    assert "takes its Issues from GitHub" in refusal
    assert "Local Issue worktree-protocol (I_35)" in refusal


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"", "Local Issue must start with JSON front matter"),
        (b"no front matter\n", "Local Issue must start with JSON front matter"),
        (b"---\n{\n---\n# T\n", "front matter is not valid JSON"),
        (b'---\n{"number": ' + b"9" * 5000 + b"}\n---\n# T\n", "integer string"),
        (b"---\n{}\n---\n# caf\xe9\n", "Local Issue is not UTF-8 text"),
    ],
)
def test_a_document_the_base_cannot_give_is_refused_by_name(
    tmp_path: Path, content: bytes, reason: str
) -> None:
    root = sim(tmp_path)
    git(root, "checkout", "-q", "-b", "broken")
    for name in ("a [1].md", "z.md"):
        (root / "issues" / name).write_bytes(content)
    commit_all(root)
    git(root, "checkout", "-q", "main")

    # The base holds the Issue, but no Issue Source reads past the others.
    plan = create(root, base="broken")

    assert len(plan.refusals) == 2
    for refusal, name in zip(plan.refusals, ("a [1].md", "z.md"), strict=True):
        assert refusal.startswith("base refs/heads/broken (")
        assert f": issues/{name}: " in refusal
        assert reason in refusal
    assert not (tmp_path / "p" / "sim.worktrees").exists()


def test_a_document_nested_too_deep_to_decode_is_refused_by_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = sim(tmp_path)

    # How deep is too deep depends on the interpreter and its stack.
    def too_deep(text: str, *, project_id: str, path: str) -> IssueProfile:
        if path == "issues/other.md":
            raise RecursionError("nested too deep")
        return parse_local_markdown_issue(text, project_id=project_id, path=path)

    monkeypatch.setattr(base_issue, "parse_local_markdown_issue", too_deep)

    (refusal,) = create(root).refusals

    assert refusal.endswith(": issues/other.md: nested too deep")


def test_a_document_whose_name_is_not_utf8_is_refused(tmp_path: Path) -> None:
    root = sim(tmp_path)
    blob = git(root, "rev-parse", "HEAD:issues/other.md")
    # Put in the index alone: not every file system takes such a name.
    name = os.fsdecode(b"issues/caf\xe9.md")
    git(root, "rm", "-q", "issues/other.md")
    git(root, "update-index", "--add", "--cacheinfo", f"100644,{blob},{name}")
    git(root, "commit", "-q", "-m", "misname")
    base = git(root, "rev-parse", "HEAD")
    git(root, "reset", "-q", "--hard", "origin/main")

    (refusal,) = create(root, base=base, dry_run=True).refusals

    assert "issues/caf\ufffd.md: Local Issue cannot be read" in refusal


def test_a_base_whose_files_git_cannot_list_is_refused(tmp_path: Path) -> None:
    root = sim(tmp_path)

    def failing(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if args[1] == "ls-tree":
            return CommandResult(list(args), 128, "", "fatal: not a tree object\n")
        return run_command(args, cwd, timeout)

    (refusal,) = create(root, git_adapter=Git(root, runner=failing)).refusals

    assert refusal.startswith("cannot read the Local Issue documents of issues at base")
    assert refusal.endswith(": fatal: not a tree object")


def test_a_file_that_is_no_document_is_not_read_at_the_base(tmp_path: Path) -> None:
    root = sim(tmp_path)
    (root / "issues" / "picture.png").write_bytes(b"\x89PNG\0")
    (root / "issues-notes.md").write_text("notes\n")
    base = commit_all(root)

    assert create(root, base=base, dry_run=True).refusals == ()


def test_the_text_of_a_document_reaches_the_parser_as_committed(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)
    document = root / "issues" / "worktree-protocol.md"
    # Text that looks like Git's own output, the replacement character itself,
    # no final newline, and attributes and settings that change a diff.
    body = (
        "\n++ b/x\n@@ -0,0 +1,2 @@\nindex 000..abc\n\\ No newline at end of file\n"
        "\ufffd\u2028\r\nend"
    )
    document.write_bytes(document.read_bytes() + body.encode())
    (root / ".gitattributes").write_text("*.md diff=own\nissues/other.md -diff\n")
    for setting, value in (
        ("color.ui", "always"),
        ("diff.noprefix", "true"),
        ("diff.own.command", "false"),
        ("diff.own.textconv", "false"),
    ):
        git(root, "config", setting, value)
    base = commit_all(root)

    assert create(root, base=base, dry_run=True).refusals == ()
    assert create(root, "36", base=base, dry_run=True).refusals == ()


def test_a_sha256_repository_is_read_at_the_base(tmp_path: Path) -> None:
    root = tmp_path / "p" / "sim"
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main", "--object-format=sha256")
    (root / ".dashpot").mkdir()
    configure_source(root, {"kind": "markdown", "path": "issues"})
    write_issues(root, WORKTREE_PROTOCOL_ISSUES)
    document = root / "issues" / "worktree-protocol.md"
    document.write_text(f"{document.read_text()}\ufffd\n")
    commit_all(root)
    write_issues(root, NEW_ISSUE)

    assert create(root, dry_run=True).refusals == ()
    assert "does not hold" in create(root, "new", dry_run=True).refusals[0]


def test_links_are_followed_within_the_base(tmp_path: Path) -> None:
    root = sim(tmp_path)
    (root / "tracker").mkdir()
    git(root, "mv", "issues", "tracker/real")
    (root / "issues").symlink_to("tracker/real")
    git(root, "mv", "tracker/real/worktree-protocol.md", "tracker/text")
    (root / "tracker" / "real" / "35.md").symlink_to("../link")
    (root / "tracker" / "link").symlink_to("text")
    base = commit_all(root)

    plan = create(root, base=base)

    assert plan.refusals == ()
    assert show_issue(Path(plan.path), "35").id == "I_35"


@pytest.mark.parametrize("target", ["../../out.md", "/out.md", "gone.md", "link.md"])
def test_a_link_the_base_cannot_follow_is_refused_by_name(
    tmp_path: Path, target: str
) -> None:
    root = sim(tmp_path)
    git(root, "checkout", "-q", "-b", "linked")
    (root / "issues" / "link.md").symlink_to(target)
    commit_all(root)
    git(root, "checkout", "-q", "main")

    (refusal,) = create(root, base="linked").refusals

    assert "issues/link.md: Local Issue is not a file of the Repository" in refusal


def test_an_issue_path_that_links_outside_the_base_is_refused(tmp_path: Path) -> None:
    root = sim(tmp_path)
    git(root, "checkout", "-q", "-b", "linked")
    git(root, "rm", "-q", "-r", "issues")
    (root / "issues").symlink_to("../elsewhere")
    commit_all(root)
    git(root, "checkout", "-q", "main")

    (refusal,) = create(root, base="linked").refusals

    assert "the configured Local Issue path links outside" in refusal


def recording(commands: list[list[str]]) -> Callable[..., CommandResult]:
    def run(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        commands.append(list(args))
        return run_command(args, cwd, timeout)

    return run


def test_many_documents_are_read_with_two_git_commands(tmp_path: Path) -> None:
    root = sim(tmp_path)
    commands: list[list[str]] = []
    write_issues(
        root,
        {
            f"{number}.md": {
                "issue_id": f"I_{number}",
                "number": number,
                "reference": f"issue-{number}",
                "title": "Another",
            }
            for number in range(100, 160)
        },
    )
    base = commit_all(root)

    adapter = Git(root, runner=recording(commands))
    plan = create(root, base=base, dry_run=True, git_adapter=adapter)

    assert plan.refusals == ()
    readers = {"ls-tree", "diff-tree", "cat-file"}
    reads = [command[1] for command in commands if command[1] in readers]
    assert reads == ["ls-tree", "diff-tree"]


def test_a_github_project_reads_no_issue_at_the_base(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = sim(tmp_path)
    configure_source(root, {"kind": "github"})
    base = commit_all(root)
    issue = make_issue(number=35, title="Hosted", reference="ned2/dashpot#35")
    monkeypatch.setattr(worktrees, "resolve_issue", lambda *_: issue)
    commands: list[list[str]] = []

    plan = create(root, base=base, git_adapter=Git(root, runner=recording(commands)))

    assert plan.created is True
    # The base is read for its configuration alone, then given to the Branch.
    given = [item[1] for item in commands if any(base in word for word in item)]
    assert given == ["rev-parse", "rev-parse", "show", "update-ref"]


# --- Path and Branch collisions ------------------------------------------------


def test_two_approaches_to_one_issue(tmp_path: Path) -> None:
    root = sim(tmp_path)
    first = create(root)

    again = create(root)
    alternate = create(root, branch="35-alternate")

    assert again.created is False
    assert again.hints == (f"{first.path} (Branch worktree-protocol)",)
    assert any("looks like Issue #35's already exists" in r for r in again.refusals)
    assert alternate.created is True
    assert alternate.branch == "35-alternate"
    assert alternate.path == str(tmp_path / "p" / "sim.worktrees" / "35-alternate")
    assert git(root, "status", "--porcelain") == ""


def test_existing_worktree_starting_with_the_issue_number_is_a_hint(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    git(root, "worktree", "add", "-q", "-b", "35-earlier-attempt", str(elsewhere))

    plan = create(root)

    assert plan.created is False
    assert plan.hints == (f"{elsewhere} (Branch 35-earlier-attempt)",)
    assert create(root, branch="35-second").created is True


def test_non_empty_path_is_refused(tmp_path: Path) -> None:
    root = sim(tmp_path)
    target = tmp_path / "p" / "sim.worktrees" / "worktree-protocol"
    target.mkdir(parents=True)
    (target / "keep").write_text("")

    plan = create(root)

    assert plan.refusals == (f"{target} exists and is not empty",)
    assert (target / "keep").exists()


def test_empty_directory_dashpot_did_not_create_is_refused(tmp_path: Path) -> None:
    root = sim(tmp_path)
    target = tmp_path / "p" / "sim.worktrees" / "worktree-protocol"
    target.mkdir(parents=True)

    plan = create(root)

    assert plan.created is False
    assert "empty directory Dashpot did not create" in plan.refusals[0]
    assert target.is_dir()


def test_existing_and_checked_out_branches_are_refused(tmp_path: Path) -> None:
    root = sim(tmp_path)
    git(root, "branch", "worktree-protocol")

    existing = create(root)
    assert any(
        item == "Branch worktree-protocol already exists; pass --branch NAME for a "
        "separate approach"
        for item in existing.refusals
    )

    checked_out = create(root, branch="main")
    assert any(
        f"Branch main already exists and is checked out at {root}" in item
        for item in checked_out.refusals
    )


@pytest.mark.parametrize("name", ["main/alt", "bad..name", "-leading", "space name"])
def test_invalid_and_slash_extending_branch_names_are_refused(
    tmp_path: Path, name: str
) -> None:
    root = sim(tmp_path)
    branches = local_branches(root)

    plan = create(root, branch=name)

    assert plan.created is False
    assert plan.refusals
    assert_main_unchanged(root, branches)


def test_a_branch_that_is_a_prefix_of_an_existing_branch_is_refused(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)
    git(root, "branch", "35/alt")

    plan = create(root, branch="35")

    assert any("prefix of the existing Branch 35/alt" in r for r in plan.refusals)


def test_slash_in_the_branch_becomes_a_hyphen_in_the_path(tmp_path: Path) -> None:
    root = sim(tmp_path)

    plan = create(root, branch="feature/35-nested")

    assert plan.created is True
    assert plan.path == str(tmp_path / "p" / "sim.worktrees" / "feature-35-nested")


# --- Dry run --------------------------------------------------------------------


def test_dry_run_reports_the_plan_and_refusals_without_creating(tmp_path: Path) -> None:
    root = sim(tmp_path)
    branches = local_branches(root)

    plan = create(root, dry_run=True)
    refused = create(root, base="pre-config", dry_run=True)

    assert plan.dry_run is True
    assert plan.created is False
    assert plan.refusals == ()
    assert plan.path == str(tmp_path / "p" / "sim.worktrees" / "worktree-protocol")
    assert refused.refusals and "has no .dashpot/config.json" in refused.refusals[0]
    assert worktree_paths(root) == [str(root)]
    assert not (tmp_path / "p" / "sim.worktrees").exists()
    assert_main_unchanged(root, branches)
    assert describe_worktree_plan(plan)[0].startswith("would create Worktree ")
    # Refusals stay on the structured field for the CLI to render on stderr;
    # the report lines carry everything else.
    assert refused.refusals
    assert not any(
        line.startswith("refused: ") for line in describe_worktree_plan(refused)
    )


def test_settings_diagnostics_ride_the_plan_as_warnings(tmp_path: Path) -> None:
    root = sim(tmp_path)
    machine = Settings(
        diagnostics=(
            Diagnostic(
                source="settings:/tmp/config.toml",
                severity="warning",
                message="Ignoring unknown Dashpot settings fields: bogus",
                code="settings-unknown-field",
            ),
        )
    )

    plan = create_issue_worktree(root, "35", dry_run=True, environ={}, settings=machine)

    assert plan.refusals == ()
    assert plan.warnings == ("Ignoring unknown Dashpot settings fields: bogus",)
    assert (
        "warning: Ignoring unknown Dashpot settings fields: bogus"
        in describe_worktree_plan(plan)
    )


# --- Concurrent creators and partial failure -----------------------------------


@pytest.mark.parametrize(
    "interleaving",
    ["during-creation", "before-registration", "before-path-check", "initializing"],
)
def test_a_losing_creator_never_owns_the_winners_branch(
    tmp_path: Path, interleaving: str
) -> None:
    root = sim(tmp_path)
    path = tmp_path / "p" / "sim.worktrees" / "worktree-protocol"
    base = git(root, "rev-parse", "HEAD")
    commands: list[list[str]] = []
    raced = False
    winner_finished = False

    def finish_winner() -> None:
        nonlocal winner_finished
        git(root, "worktree", "add", str(path), "worktree-protocol")
        winner_finished = True
        if interleaving == "initializing":
            git(root, "worktree", "lock", "--reason", "initializing", str(path))

    def racing(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        nonlocal raced
        commands.append(list(args))
        creates_branch = list(args[:3]) == ["git", "worktree", "add"] or list(
            args[:3]
        ) == ["git", "update-ref", "refs/heads/worktree-protocol"]
        if creates_branch and not raced:
            raced = True
            git(root, "branch", "worktree-protocol", base)
            if interleaving in {"during-creation", "initializing"}:
                finish_winner()
        result = run_command(args, cwd, timeout)
        if raced and not winner_finished:
            if interleaving == "before-registration" and list(args[:3]) == [
                "git",
                "worktree",
                "list",
            ]:
                # The loser receives the snapshot taken before registration.
                finish_winner()
            elif interleaving == "before-path-check" and (
                "refs/heads/worktree-protocol^{commit}" in args
            ):
                # Registration follows the rollback's snapshot and Branch read.
                finish_winner()
        return result

    with pytest.raises(WorktreeCreateError) as failure:
        create(root, git_adapter=Git(root, runner=racing))

    assert raced and winner_finished
    message = str(failure.value)
    assert str(path) in message
    assert "was created" not in message
    assert "git branch -D" not in message
    assert not any(command[:3] == ["git", "branch", "-D"] for command in commands)
    assert worktree_paths(root) == [str(root), str(path)]
    assert local_branches(root) == {"main", "worktree-protocol"}
    assert git(root, "rev-parse", "worktree-protocol") == base
    assert git(path, "symbolic-ref", "--short", "HEAD") == "worktree-protocol"
    assert git(root, "status", "--porcelain") == ""
    assert git(path, "status", "--porcelain") == ""


@pytest.mark.parametrize("made_so_far", ["root", "path"])
def test_a_losing_creator_leaves_the_winners_empty_directories(
    tmp_path: Path, made_so_far: str
) -> None:
    """The winner's add is stopped just after it makes a directory, still empty."""
    root = sim(tmp_path)
    worktree_root = tmp_path / "p" / "sim.worktrees"
    path = worktree_root / "worktree-protocol"
    base = git(root, "rev-parse", "HEAD")
    directory = worktree_root if made_so_far == "root" else path

    def racing(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if list(args[:2]) == ["git", "update-ref"]:
            # The loser has made the Worktree Root, and the winner takes the Branch.
            assert worktree_root.is_dir()
            git(root, "branch", "worktree-protocol", base)
            directory.mkdir(exist_ok=True)
        return run_command(args, cwd, timeout)

    with pytest.raises(WorktreeCreateError) as failure:
        create(root, git_adapter=Git(root, runner=racing))

    assert "Branch worktree-protocol was left alone" in str(failure.value)
    assert directory.is_dir()
    assert local_branches(root) == {"main", "worktree-protocol"}


def test_concurrent_creators_yield_one_worktree_one_branch_and_one_error(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)

    def attempt(_index: int) -> worktrees.WorktreePlan | WorktreeCreateError:
        try:
            return create(root)
        except WorktreeCreateError as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(attempt, range(2)))

    plans = [item for item in outcomes if isinstance(item, worktrees.WorktreePlan)]
    errors = [item for item in outcomes if isinstance(item, WorktreeCreateError)]
    created = [plan for plan in plans if plan.created]
    expected = str(tmp_path / "p" / "sim.worktrees" / "worktree-protocol")
    # A failure reports what each creator got back, which names the interleaving.
    assert len(created) == 1, outcomes
    # The loser failed either in Git (an error naming the winner) or on a
    # refusal computed after the winner finished.
    assert len(errors) + len([plan for plan in plans if plan.refusals]) == 1
    for error in errors:
        assert expected in str(error)
    assert worktree_paths(root) == [str(root), expected]
    assert local_branches(root) == {"main", "worktree-protocol"}
    assert git(root, "status", "--porcelain") == ""
    assert git(Path(expected), "status", "--porcelain") == ""


def test_lost_race_rolls_back_only_the_branch_this_invocation_created(
    tmp_path: Path,
) -> None:
    """A failed add rolls back the Branch whose atomic creation succeeded."""
    root = sim(tmp_path)

    def failing_add(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if list(args[:3]) == ["git", "worktree", "add"]:
            assert git(root, "rev-parse", "worktree-protocol") == git(
                root, "rev-parse", "HEAD"
            )
            # An add stopped early can leave the directory it made, still empty.
            (tmp_path / "p" / "sim.worktrees" / "worktree-protocol").mkdir()
            return CommandResult(list(args), 128, "", "fatal: simulated failure")
        return run_command(args, cwd, timeout)

    with pytest.raises(WorktreeCreateError) as failure:
        create(root, git_adapter=Git(root, runner=failing_add))

    message = str(failure.value)
    assert "git worktree add failed: fatal: simulated failure" in message
    assert "removed the Branch worktree-protocol this command created" in message
    assert local_branches(root) == {"main"}
    assert worktree_paths(root) == [str(root)]
    assert not (tmp_path / "p" / "sim.worktrees").exists()
    assert git(root, "status", "--porcelain") == ""


def test_a_branch_left_pointing_elsewhere_is_never_deleted(tmp_path: Path) -> None:
    root = sim(tmp_path)

    def failing_add(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if list(args[:3]) == ["git", "worktree", "add"]:
            git(root, "update-ref", "refs/heads/worktree-protocol", "pre-config")
            return CommandResult(list(args), 128, "", "fatal: simulated failure")
        return run_command(args, cwd, timeout)

    with pytest.raises(WorktreeCreateError, match="not at the base commit"):
        create(root, git_adapter=Git(root, runner=failing_add))

    assert "worktree-protocol" in local_branches(root)


def test_a_timed_out_add_is_rolled_back(tmp_path: Path) -> None:
    """A ``git worktree add`` stopped at its timeout after creating its Branch."""
    root = sim(tmp_path)
    adds: list[float] = []

    def timing_out_add(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if list(args[:3]) == ["git", "worktree", "add"]:
            adds.append(timeout)
            raise CommandError(
                f"command timed out after {timeout:g}s: git", code="command-timed-out"
            )
        return run_command(args, cwd, timeout)

    with pytest.raises(WorktreeCreateError) as failure:
        create(root, git_adapter=Git(root, runner=timing_out_add))

    message = str(failure.value)
    assert message.startswith(
        "git worktree add did not complete: command timed out after 300s: git; "
    )
    assert isinstance(failure.value.__cause__, GitError)
    assert "removed the Branch worktree-protocol this command created" in message
    # The add is a named mutation, bounded apart from the Git timeout.
    assert adds == [MUTATION_TIMEOUT]
    assert local_branches(root) == {"main"}
    assert worktree_paths(root) == [str(root)]
    assert not (tmp_path / "p" / "sim.worktrees").exists()


@pytest.mark.parametrize("ending", ["refused", "timed-out"])
def test_a_branch_made_after_the_plan_is_never_rolled_back(
    tmp_path: Path, ending: str
) -> None:
    """Another creator's Branch, made between the plan and atomic creation.

    A refusal or timeout cannot confirm Branch ownership.
    """
    root = sim(tmp_path)
    base = git(root, "rev-parse", "HEAD")

    def racing(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if list(args[:3]) == ["git", "update-ref", "refs/heads/worktree-protocol"]:
            git(root, "branch", "worktree-protocol", base)
            if ending == "timed-out":
                raise CommandError(
                    f"command timed out after {timeout:g}s: git",
                    code="command-timed-out",
                )
        return run_command(args, cwd, timeout)

    with pytest.raises(WorktreeCreateError) as failure:
        create(root, git_adapter=Git(root, runner=racing))

    message = str(failure.value)
    assert message.startswith("git update-ref at ")
    assert (" failed: " if ending == "refused" else " did not complete: ") in message
    assert "Branch worktree-protocol was left alone" in message
    assert "git branch -D" not in message
    assert "worktree-protocol" in local_branches(root)
    # The Branch's creator may be about to add its Worktree under this root.
    assert list((tmp_path / "p" / "sim.worktrees").iterdir()) == []


@pytest.mark.parametrize("ending", ["refused", "missing", "timed-out", "unconfirmed"])
def test_branch_creation_without_confirmed_success_never_authorizes_deletion(
    tmp_path: Path, ending: str
) -> None:
    root = sim(tmp_path)
    path = tmp_path / "p" / "sim.worktrees" / "worktree-protocol"
    commands: list[list[str]] = []

    def failing_creation(
        args: Sequence[str], cwd: Path, timeout: float
    ) -> CommandResult:
        commands.append(list(args))
        if list(args[:3]) == ["git", "update-ref", "refs/heads/worktree-protocol"]:
            assert args[-1] == ""
            assert timeout == MUTATION_TIMEOUT
            if ending == "refused":
                return CommandResult(list(args), 128, "", "fatal: simulated refusal")
            if ending == "missing":
                raise FileNotFoundError("git disappeared")
            if ending == "unconfirmed":
                # The ref was committed, but the caller never received success.
                result = run_command(args, cwd, timeout)
                assert result.returncode == 0
            raise CommandError("command timed out after 300s: git")
        return run_command(args, cwd, timeout)

    with pytest.raises(WorktreeCreateError) as failure:
        create(root, git_adapter=Git(root, runner=failing_creation))

    message = str(failure.value)
    assert str(path) in message
    assert "was created" not in message
    assert "git branch -D" not in message
    assert not any(command[:3] == ["git", "branch", "-D"] for command in commands)
    assert not any(command[:3] == ["git", "worktree", "add"] for command in commands)
    assert local_branches(root) == (
        {"main", "worktree-protocol"} if ending == "unconfirmed" else {"main"}
    )
    assert worktree_paths(root) == [str(root)]
    assert not path.exists()
    # A Branch nobody confirmed making may be another creator's, still adding.
    assert path.parent.exists() == (ending == "unconfirmed")
    assert git(root, "status", "--porcelain") == ""


# A Worktree Root a pasted recovery command would split at its space.
SPACED_ROOT = "worktree pool"


def recovery_after(message: str, lead: str) -> list[list[str]]:
    """The argv of each command a message gives after ``lead``, as a shell reads it."""
    commands: list[list[str]] = [[]]
    for word in shlex.split(message.split(lead, 1)[1]):
        if word == "&&":
            commands.append([])
        else:
            commands[-1].append(word)
    return commands


def test_a_rollback_git_cannot_inspect_removes_nothing(tmp_path: Path) -> None:
    """Not knowing what a failed add left is not knowing it left nothing.

    The Branch carries a shell metacharacter Git allows, which the check
    command quotes.
    """
    root = sim(tmp_path)
    branch = "fix-$HOME"
    added: list[bool] = []

    def failing_after_add(
        args: Sequence[str], cwd: Path, timeout: float
    ) -> CommandResult:
        if list(args[:3]) == ["git", "worktree", "add"]:
            added.append(True)
            return CommandResult(list(args), 128, "", "fatal: simulated failure")
        if added and list(args[:3]) == ["git", "worktree", "list"]:
            raise CommandError("command timed out after 10s: git")
        return run_command(args, cwd, timeout)

    with pytest.raises(WorktreeCreateError) as failure:
        create(root, branch=branch, git_adapter=Git(root, runner=failing_after_add))

    message = str(failure.value)
    assert message == (
        "git worktree add failed: fatal: simulated failure; what it left could "
        "not be inspected (command timed out after 10s: git); check with: "
        "git worktree list && git branch --list 'fix-$HOME'"
    )
    assert recovery_after(message, "check with: ") == [
        ["git", "worktree", "list"],
        ["git", "branch", "--list", branch],
    ]
    assert branch in local_branches(root)
    assert (tmp_path / "p" / "sim.worktrees").is_dir()


def test_partially_created_worktree_is_reported_with_recovery_and_left_alone(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)
    first = create(root)
    # A killed `git worktree add` leaves exactly this signature: a registered
    # Worktree locked `initializing` and its Branch.
    git(root, "worktree", "lock", "--reason", "initializing", first.path)
    before = git(root, "worktree", "list", "--porcelain")

    plan = create(root)

    assert plan.created is False
    partial = [item for item in plan.refusals if "partially created" in item]
    assert len(partial) == 1
    assert partial[0].endswith(
        f"recover with: git worktree remove -f -f {first.path} "
        "&& git branch -D worktree-protocol"
    )
    assert git(root, "worktree", "list", "--porcelain") == before


def test_a_partial_worktree_refusal_quotes_a_root_with_a_space(
    tmp_path: Path,
) -> None:
    """The plan's refusal, in the text and the ``--json`` rendering alike."""
    root = sim(tmp_path)
    pool = tmp_path / SPACED_ROOT
    first = create(root, worktree_root_option=pool)
    git(root, "worktree", "lock", "--reason", "initializing", first.path)

    plan = create(root, worktree_root_option=pool)

    partial = [item for item in plan.refusals if "partially created" in item]
    assert len(partial) == 1
    assert partial[0].endswith(
        f"recover with: git worktree remove -f -f '{first.path}' "
        "&& git branch -D worktree-protocol"
    )
    assert recovery_after(partial[0], "recover with: ") == [
        ["git", "worktree", "remove", "-f", "-f", first.path],
        ["git", "branch", "-D", "worktree-protocol"],
    ]
    assert partial[0] in worktree_plan_document(plan)["refusals"]


def test_a_rolled_back_add_left_locked_quotes_its_recovery(tmp_path: Path) -> None:
    """A killed add's lock, left after confirmed Branch creation."""
    root = sim(tmp_path)
    pool = tmp_path / SPACED_ROOT
    path = pool / "worktree-protocol"

    def killed_add(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if list(args[:3]) == ["git", "worktree", "add"]:
            git(root, "worktree", "add", str(path), "worktree-protocol")
            git(root, "worktree", "lock", "--reason", "initializing", str(path))
            return CommandResult(list(args), 128, "", "fatal: simulated failure")
        return run_command(args, cwd, timeout)

    with pytest.raises(WorktreeCreateError) as failure:
        create(
            root, worktree_root_option=pool, git_adapter=Git(root, runner=killed_add)
        )

    message = str(failure.value)
    assert message.endswith(
        f"if it stays locked, recover with: git worktree remove -f -f '{path}' "
        "&& git branch -D worktree-protocol"
    )
    assert recovery_after(message, "recover with: ") == [
        ["git", "worktree", "remove", "-f", "-f", str(path)],
        ["git", "branch", "-D", "worktree-protocol"],
    ]
    porcelain = git(root, "worktree", "list", "--porcelain").splitlines()
    assert f"worktree {path}" in porcelain


def test_a_branch_the_rollback_cannot_delete_names_a_quoted_command(
    tmp_path: Path,
) -> None:
    """A Branch name may carry a shell metacharacter Git allows, such as ``$``."""
    root = sim(tmp_path)
    branch = "fix-$HOME"

    def stuck_branch(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if list(args[:3]) == ["git", "worktree", "add"]:
            return CommandResult(list(args), 128, "", "fatal: simulated failure")
        if list(args[:3]) == ["git", "branch", "-D"]:
            return CommandResult(list(args), 1, "", "error: simulated refusal\n")
        return run_command(args, cwd, timeout)

    with pytest.raises(WorktreeCreateError) as failure:
        create(
            root,
            branch=branch,
            git_adapter=Git(root, runner=stuck_branch),
        )

    message = str(failure.value)
    assert message.endswith(
        "Branch fix-$HOME was created but could not be removed: error: simulated "
        "refusal; run: git branch -D 'fix-$HOME'"
    )
    assert recovery_after(message, "run: ") == [["git", "branch", "-D", branch]]
    assert branch in local_branches(root)


def test_an_unplanned_worktree_names_quoted_inspection_and_removal(
    tmp_path: Path,
) -> None:
    """An add that succeeded but left a Worktree other than the one planned."""
    root = sim(tmp_path)
    pool = tmp_path / SPACED_ROOT
    path = pool / "worktree-protocol"

    def littering_add(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        result = run_command(args, cwd, timeout)
        if list(args[:3]) == ["git", "worktree", "add"]:
            (path / "stray.txt").write_text("not planned\n")
        return result

    with pytest.raises(WorktreeCreateError) as failure:
        create(
            root,
            worktree_root_option=pool,
            git_adapter=Git(root, runner=littering_add),
        )

    message = str(failure.value)
    assert message == (
        f"created {path} but it is not the Worktree that was planned: it is not "
        "clean; inspect it with: git worktree list; if it is not wanted, remove "
        f"it with: git worktree remove -f -f '{path}' "
        "&& git branch -D worktree-protocol"
    )
    assert recovery_after(message, "remove it with: ") == [
        ["git", "worktree", "remove", "-f", "-f", str(path)],
        ["git", "branch", "-D", "worktree-protocol"],
    ]


def test_unwritable_root_is_an_actionable_error(tmp_path: Path) -> None:
    root = sim(tmp_path)
    blocked = tmp_path / "blocked"
    blocked.write_text("")

    with pytest.raises(WorktreeCreateError, match="cannot create the Worktree root"):
        create(root, worktree_root_option=blocked / "worktrees")

    assert local_branches(root) == {"main"}


# --- Removability report ---------------------------------------------------------


def test_clean_idle_worktree_is_removable(tmp_path: Path) -> None:
    root = sim(tmp_path)
    plan = create(root)

    report = check_worktree(root, Path(plan.path))

    assert report.removable is True
    assert report.obstacles == ()
    assert report.branch == "worktree-protocol"
    assert report.role == "linked"
    assert report.remove_commands == (
        f"git worktree remove {plan.path}",
        "git branch -d worktree-protocol",
    )
    lines = describe_removability(report)
    assert lines[:3] == [
        f"Worktree   {plan.path}",
        "Branch     worktree-protocol",
        "Removable  yes",
    ]
    assert lines[3:] == [
        f"           {SUB_AGENT_SCOPE}",
        "Remove with",
        f"  $ git worktree remove {plan.path}",
        "  $ git branch -d worktree-protocol",
    ]
    payload = removability_document(report)
    assert payload["removable"] is True
    assert payload["obstacles"] == []
    assert SUB_AGENT_SCOPE not in json.dumps(payload)


def test_check_reports_each_obstacle_with_its_command(tmp_path: Path) -> None:
    root = sim(tmp_path)
    plan = create(root)
    path = Path(plan.path)
    (path / "scratch.txt").write_text("")
    git(path, "commit", "-q", "--allow-empty", "-m", "local work")
    # The lock names a PID the process table does not hold.
    git(root, "worktree", "lock", "--reason", "claude pid 4343", plan.path)
    gone = ProcessIdentity(4242, 1, "codex", "Tue Aug 25 01:00:00 2026")
    WorkStore(path).start(
        ActiveWork(
            session_key="codex-4242-deadbeef",
            harness="codex",
            session_label="codex pid 4242",
            session_process=SessionProcess(pid=gone.pid, started_at=gone.started_at),
            issue_id="I_35",
            issue_reference="worktree-protocol",
            binding_provenance="explicit-reference",
            started_at="2026-08-30T03:34:35.830802Z",
            working_directory=str(path),
            branch="worktree-protocol",
            session_id=None,
        )
    )
    live = ProcessIdentity(7777, 1, "claude", "Tue Aug 25 02:00:00 2026")
    project_session_store(path).write(
        HookRecord.model_validate(
            {
                "version": 2,
                "sessionId": "01c7192b-2990-4f83-ad33-290ac22eb4d1",
                "harness": "claude-code",
                "state": "running",
                "cwd": str(path),
                "repositoryRoot": str(path),
                "branch": "worktree-protocol",
                "event": "UserPromptSubmit",
                "lastActivityAt": "2026-08-30T03:40:00.000000Z",
                "sessionProcess": live.as_record(),
            }
        )
    )
    before = git(root, "worktree", "list", "--porcelain")

    report = check_worktree(
        root,
        path,
        lookup=table_lookup({gone.pid: gone, live.pid: live}),
    )

    assert report.removable is False
    by_kind = {obstacle.kind: obstacle for obstacle in report.obstacles}
    assert set(by_kind) == {
        "dirty",
        "locked",
        "agent-session",
        "agent-run",
        "unpushed",
        "unmerged",
    }
    assert by_kind["dirty"].detail == "1 changed or untracked path"
    assert by_kind["dirty"].command == f"git -C {path} status"
    assert by_kind["locked"].detail == "locked: claude pid 4343 (holding process gone)"
    assert by_kind["locked"].command == f"git worktree unlock {path}"
    assert "Claude Code session 01c7192b" in by_kind["agent-session"].detail
    assert by_kind["agent-run"].command == "dashpot work stop (inside that session)"
    assert (
        by_kind["unpushed"].command == f"git -C {path} push -u origin worktree-protocol"
    )
    assert by_kind["unmerged"].detail == ("1 commit not reachable from origin/main")
    assert git(root, "worktree", "list", "--porcelain") == before
    assert (path / "scratch.txt").exists()
    lines = describe_removability(report)
    assert lines[2] == "Removable  no"
    assert lines[3] == "Obstacles"
    assert [line for line in lines[4:] if line.startswith("  - ")] == [
        f"  - {obstacle.kind}: {obstacle.detail}" for obstacle in report.obstacles
    ]
    assert "Remove with" not in lines


def test_orphaned_run_names_the_stop_command(tmp_path: Path) -> None:
    root = sim(tmp_path)
    plan = create(root)
    path = Path(plan.path)
    WorkStore(path).start(
        ActiveWork(
            session_key="codex-4242-deadbeef",
            harness="codex",
            session_label="codex pid 4242",
            session_process=SessionProcess(
                pid=4242, started_at="Tue Aug 25 01:00:00 2026"
            ),
            issue_id="I_35",
            issue_reference="worktree-protocol",
            binding_provenance="explicit-reference",
            started_at="2026-08-30T03:34:35.830802Z",
            working_directory=str(path),
            branch="worktree-protocol",
        )
    )

    report = check_worktree(root, path, lookup=absent())

    (obstacle,) = report.obstacles
    assert obstacle.kind == "agent-run"
    assert obstacle.detail.startswith("Orphaned Agent Run on worktree-protocol")
    assert obstacle.command == (
        f"cd {path} && dashpot work stop --session codex-4242-deadbeef"
    )


def test_an_unreadable_work_store_record_is_an_obstacle(tmp_path: Path) -> None:
    root = sim(tmp_path)
    plan = create(root)
    path = Path(plan.path)
    work = WorkStore(path).directory
    work.mkdir(parents=True)
    (work / "codex-4242-deadbeef.json").write_text("{not json")

    report = check_worktree(root, path, lookup=absent())

    # The record may describe a live Agent Run; removable is never claimed
    # on evidence that could not be read.
    assert report.removable is False
    (obstacle,) = report.obstacles
    assert obstacle.kind == "work-store"
    assert "Cannot read Work Store record" in obstacle.detail


def test_a_live_sub_agent_elsewhere_is_an_obstacle(tmp_path: Path) -> None:
    root = sim(tmp_path)
    path = Path(create(root).path)
    # The parent session is at the main Worktree, where its sub-agents'
    # hooks place them too, whichever Worktree they work in.
    publish_subagent(session_directory(root), root, "SubagentStart", "a686b12")

    report = check_worktree(root, path, lookup=table_lookup({PARENT.pid: PARENT}))

    assert report.removable is False
    (obstacle,) = report.obstacles
    assert obstacle.kind == "sub-agent"
    assert obstacle.command is None
    lines = describe_removability(report)
    assert lines[4:6] == [
        f"  - sub-agent: Claude Code session {PARENT_SESSION} at {root.resolve()} "
        "(live, bound to no Issue) has 1 sub-agent listed as working:",
        "      - 1 sub-agent assigned to no Issue",
    ]
    assert "Remove with" not in lines


def test_no_integration_branch_is_reported_not_assumed_merged(tmp_path: Path) -> None:
    root = sim(tmp_path)
    plan = create(root)
    path = Path(plan.path)
    git(path, "commit", "-q", "--allow-empty", "-m", "local work")
    git(root, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
    git(root, "branch", "-m", "main", "trunk")

    report = check_worktree(root, path)

    assert report.removable is False
    by_kind = {obstacle.kind: obstacle for obstacle in report.obstacles}
    assert "unmerged" in by_kind
    assert by_kind["unmerged"].detail.startswith(
        "cannot tell whether Branch worktree-protocol is integrated: "
        "no Integration Branch could be chosen"
    )


def test_initializing_lock_names_the_forced_removal(tmp_path: Path) -> None:
    root = sim(tmp_path)
    plan = create(root)
    git(root, "worktree", "lock", "--reason", "initializing", plan.path)

    report = check_worktree(root, Path(plan.path))

    (obstacle,) = report.obstacles
    assert obstacle.kind == "locked"
    assert obstacle.command == f"git worktree remove -f -f {plan.path}"


def test_pushed_branch_with_upstream_is_not_unpushed(tmp_path: Path) -> None:
    root = sim(tmp_path)
    plan = create(root)
    path = Path(plan.path)
    git(path, "commit", "-q", "--allow-empty", "-m", "work")
    git(
        root, "update-ref", "refs/remotes/origin/worktree-protocol", "worktree-protocol"
    )
    git(path, "branch", "--set-upstream-to=origin/worktree-protocol")

    report = check_worktree(root, path)

    assert [obstacle.kind for obstacle in report.obstacles] == ["unmerged"]
    assert report.obstacles[0].command == (
        "git log --oneline refs/remotes/origin/main..worktree-protocol"
    )


def test_main_worktree_is_never_removable(tmp_path: Path) -> None:
    root = sim(tmp_path)

    report = check_worktree(root, root)

    assert report.role == "main"
    assert report.removable is False
    assert report.obstacles[0].kind == "main-worktree"
    assert report.remove_commands == ()


def test_a_submodules_checkout_is_its_repositorys_main_worktree(
    tmp_path: Path,
) -> None:
    nested = add_submodule(init_repository(tmp_path / "outer"), sim(tmp_path), "nested")
    git(nested, "remote", "set-head", "origin", "-a")
    first = linked(nested, tmp_path / "first", "first")

    for current in (nested, first):
        report = check_worktree(current, nested)

        assert (report.path, report.role) == (str(nested), "main")
        assert report.removable is False
        assert report.obstacles[0].kind == "main-worktree"
        assert check_worktree(current, first).role == "linked"


def test_the_default_root_of_a_separate_git_directory_is_one_from_every_checkout(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)
    apart = keep_git_directory_apart(root, tmp_path / "apart.git")
    first = linked(root, tmp_path / "first", "first")

    for plan in (create(root, "36", dry_run=True), create(first, "36", dry_run=True)):
        assert plan.refusals == ()
        assert plan.main_worktree == str(apart)
        assert plan.worktree_root == str(tmp_path / "apart.git.worktrees")


def test_the_checkout_of_a_separate_git_directory_is_the_main_worktree(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)
    keep_git_directory_apart(root, tmp_path / "apart.git")
    first = linked(root, tmp_path / "first", "first")

    # Named as the target, it is confirmed from a linked Worktree too.
    for current in (root, first):
        report = check_worktree(current, root)

        assert (report.path, report.role) == (str(root), "main")
        assert report.removable is False
        assert report.obstacles[0].kind == "main-worktree"
        assert report.remove_commands == ()
        assert check_worktree(current, first).role == "linked"
        assert linked_worktrees(current) == [first]


def test_a_clone_is_not_the_checkout_of_a_separate_git_directory(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)
    keep_git_directory_apart(root, tmp_path / "apart.git")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(root), str(clone))

    with pytest.raises(CleanupError, match="is not a Worktree of the Repository"):
        check_worktree(root, clone)


def test_check_refuses_a_path_that_is_not_a_worktree(tmp_path: Path) -> None:
    root = sim(tmp_path)

    with pytest.raises(CleanupError, match="is not a Worktree of the Repository"):
        check_worktree(root, tmp_path / "nowhere")


def test_squash_merged_worktree_is_removable_with_a_forced_branch_delete(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)
    plan = create(root)
    worktree = Path(plan.path)
    (worktree / "feature.py").write_text("feature\n")
    git(worktree, "add", "feature.py")
    git(worktree, "commit", "-q", "-m", "feature work")
    git(root, "merge", "--squash", "-q", plan.branch)
    git(root, "commit", "-q", "-m", "feature work (#35)")
    # The squash landed on the remote default Branch and was fetched.
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")

    report = check_worktree(root, worktree)

    assert report.obstacles == ()
    assert report.removable is True
    assert report.remove_commands == (
        f"git worktree remove {plan.path}",
        f"git branch -D {plan.branch}",
    )


def test_linked_worktrees_lists_every_linked_worktree_but_the_main(
    tmp_path: Path,
) -> None:
    root = sim(tmp_path)
    assert linked_worktrees(root) == []

    first = create(root)
    second = create(root, "36")

    listed = linked_worktrees(Path(second.path))
    assert listed == sorted([Path(first.path).resolve(), Path(second.path).resolve()])


@pytest.mark.parametrize("override", ["option", "environment"])
def test_malformed_settings_fail_before_root_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, override: str
) -> None:
    root = sim(tmp_path)
    directory = tmp_path / "machine" / "dashpot"
    directory.mkdir(parents=True)
    path = directory / "config.toml"
    path.write_text("worktree_root = [\n")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(directory.parent))
    with pytest.raises(SettingsError, match="cannot read Dashpot settings") as error:
        create_issue_worktree(
            root,
            "35",
            dry_run=True,
            worktree_root_option=tmp_path / "override"
            if override == "option"
            else None,
            environ={"DASHPOT_WORKTREE_ROOT": str(tmp_path / "override")}
            if override == "environment"
            else {},
        )
    assert str(path) in str(error.value)
    assert worktree_paths(root) == [str(root)]

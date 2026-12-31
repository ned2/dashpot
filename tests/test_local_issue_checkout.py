"""Every Worktree reads the Local Issues of the Repository's main working tree."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from dashpot import composition
from dashpot.composition import (
    ObservationOptions,
    command_query_source,
    create_collector,
    create_query_sources,
)
from dashpot.core import git as git_module
from dashpot.core.commands import CommandResult, run_command
from dashpot.core.git import GitError
from dashpot.core.model import ProjectSnapshot
from dashpot.issues.issue_resolution import IssueResolutionError, show_issue
from dashpot.issues.issue_sources import IssueSourceRefreshError
from dashpot.project.anchors import RepositoryAnchor, Workspace
from dashpot.project.project_config import ProjectConfigError
from dashpot.project.settings import Settings
from dashpot.queries.cached_source import configured_query_source
from dashpot.queries.pages import QueryPage, QueryRequest, QuerySource
from dashpot.repository.worktrees.create import create_issue_worktree
from factories import (
    WORKTREE_PROTOCOL_ISSUES,
    add_submodule,
    dashpot_project,
    git,
    init_repository,
    keep_git_directory_apart,
    write_issues,
    write_project_config,
)

ISSUE = WORKTREE_PROTOCOL_ISSUES["worktree-protocol.md"]


def project(root: Path, *, issues: str = "tracked") -> Path:
    """A Local Markdown Project at ``root`` whose Issue files Git holds or not."""
    dashpot_project(root, issues=WORKTREE_PROTOCOL_ISSUES)
    git(root, "add", ".dashpot")
    if issues == "tracked":
        git(root, "add", "issues")
    elif issues == "ignored":
        (root / ".gitignore").write_text("issues/\n")
        git(root, "add", ".gitignore")
    git(root, "commit", "-q", "-m", "configure")
    return root.resolve()


def linked(root: Path, path: Path, branch: str = "topic") -> Path:
    git(root, "worktree", "add", "-q", "-b", branch, str(path))
    return path.resolve()


def retitle(checkout: Path, title: str) -> None:
    write_issues(checkout, {"worktree-protocol.md": {**ISSUE, "title": title}})


def issue_page(source: QuerySource) -> QueryPage:
    return source.query_page(QueryRequest(kind="issues")).page


def titles(source: QuerySource) -> list[str]:
    page = issue_page(source)
    assert page.status == "fresh", page.diagnostics
    return sorted(issue.title for issue in page.issues)


def dashboard_sources(anchor: Path) -> dict[str, QuerySource]:
    workspace = Workspace("test", (RepositoryAnchor(str(anchor)),))
    return create_query_sources(
        create_collector(ObservationOptions(workspaces=(workspace,)))
    )


def exported_project(anchor: Path) -> ProjectSnapshot:
    """The Project ``dashpot --json`` publishes from ``anchor``."""
    workspace = Workspace("test", (RepositoryAnchor(str(anchor)),))
    options = ObservationOptions(workspaces=(workspace,))
    (observed,) = create_collector(options, recurring=False).refresh().projects
    assert observed.snapshot is not None
    return observed.snapshot


@pytest.fixture
def git_commands(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Every Git command Dashpot runs from here on."""
    commands: list[list[str]] = []

    def recording(
        args: Sequence[str], cwd: Path, timeout: float, **options: Any
    ) -> CommandResult:
        commands.append(list(args))
        return run_command(args, cwd, timeout, **options)

    monkeypatch.setattr(git_module, "run_command", recording)
    return commands


@pytest.mark.parametrize("issues", ["tracked", "untracked", "ignored"])
def test_commands_and_dashboard_read_the_main_working_tree_from_every_worktree(
    tmp_path: Path, issues: str
) -> None:
    main = project(tmp_path / "repo", issues=issues)
    worktree = linked(main, tmp_path / "linked")
    # Edited and not committed, so that no other checkout can have it.
    retitle(main, "Edited in the main working tree")
    expected = ["Edited in the main working tree", "Other"]

    for checkout in (main, worktree):
        assert show_issue(checkout, "35").title == expected[0]
        assert titles(command_query_source(checkout, "issues", timeout=10)) == expected
        sources = dashboard_sources(checkout)
        assert titles(sources["issues"]) == expected
        (resolved,) = sources["identities"].resolve_identities(["I_35"])
        assert resolved.issue is not None
        assert resolved.issue.title == expected[0]
        exported = exported_project(checkout)
        assert sorted(issue.title for issue in exported.issues) == expected


def test_an_edit_in_a_linked_worktree_shows_nowhere_until_the_main_one_has_it(
    tmp_path: Path,
) -> None:
    main = project(tmp_path / "repo")
    worktree = linked(main, tmp_path / "linked")
    retitle(worktree, "Edited on a Branch")
    git(worktree, "commit", "-q", "-a", "-m", "edit")

    for checkout in (main, worktree):
        assert show_issue(checkout, "35").title == ISSUE["title"]

    git(main, "merge", "-q", "topic")

    for checkout in (main, worktree):
        assert show_issue(checkout, "35").title == "Edited on a Branch"


@pytest.mark.parametrize("run_in", ["main", "linked"])
@pytest.mark.parametrize("issues", ["untracked", "ignored"])
def test_a_worktree_is_created_for_an_issue_git_does_not_hold(
    tmp_path: Path, issues: str, run_in: str
) -> None:
    main = project(tmp_path / "repo", issues=issues)
    git(main, "branch", "-M", "main")
    checkout = main if run_in == "main" else linked(main, tmp_path / "linked")

    plan = create_issue_worktree(checkout, "35", environ={}, settings=Settings())

    assert plan.created, plan.refusals
    created = Path(plan.path)
    assert not (created / "issues").exists()
    assert show_issue(created, "35").id == "I_35"


def test_the_main_working_trees_configuration_names_the_issue_path(
    tmp_path: Path,
) -> None:
    main = project(tmp_path / "repo")
    worktree = linked(main, tmp_path / "linked")
    (main / "issues").rename(main / "tracker")
    write_project_config(main, issue_source={"kind": "markdown", "path": "tracker"})

    assert show_issue(worktree, "35").location.model_dump()["path"] == (
        "tracker/worktree-protocol.md"
    )
    source = dashboard_sources(worktree)["issues"]
    assert titles(source) == ["Other", "Worktree protocol"]
    assert issue_page(source).context.location == str(main / "tracker")


def without_configuration(main: Path) -> str:
    (main / ".dashpot" / "config.json").unlink()
    return f"Project configuration not found: {main / '.dashpot' / 'config.json'}"


def with_another_project(main: Path) -> str:
    write_project_config(main, project_id="project:other")
    return declares_none(main)


def with_github_issues(main: Path) -> str:
    write_project_config(main, issue_source={"kind": "github"})
    return declares_none(main)


def declares_none(main: Path) -> str:
    return (
        f"Local Issues are read from {main}, whose .dashpot/config.json declares "
        "none for the Project project:test"
    )


@pytest.mark.parametrize(
    "change", [without_configuration, with_another_project, with_github_issues]
)
def test_a_main_working_tree_that_does_not_declare_the_issues_is_named(
    tmp_path: Path, change: Callable[[Path], str]
) -> None:
    main = project(tmp_path / "repo")
    worktree = linked(main, tmp_path / "linked")
    reason = change(main)

    with pytest.raises(ProjectConfigError) as caught:
        show_issue(worktree, "35")
    assert str(caught.value) == reason

    # The dashboard opens, says the same, and recovers by itself.
    source = dashboard_sources(worktree)["issues"]
    page = issue_page(source)
    assert page.status == "unavailable"
    assert [item.message for item in page.diagnostics] == [reason]
    exported = exported_project(worktree)
    assert exported.issue_source_status == "unavailable"
    assert f"Cannot collect Issues: {reason}" in [
        item.message for item in exported.diagnostics
    ]
    assert exported.target_status == "fresh"

    git(main, "checkout", "-q", "--", ".dashpot")

    assert titles(source) == ["Other", "Worktree protocol"]


def test_a_dashboard_asks_to_be_reopened_when_the_main_configuration_comes_back_other(
    tmp_path: Path,
) -> None:
    """It was built with the linked Worktree's, whose Issue path is another."""
    main = project(tmp_path / "repo")
    worktree = linked(main, tmp_path / "linked")
    (main / "issues").rename(main / "tracker")
    without_configuration(main)
    source = dashboard_sources(worktree)["issues"]
    assert issue_page(source).status == "unavailable"

    write_project_config(main, issue_source={"kind": "markdown", "path": "tracker"})

    assert [item.message for item in issue_page(source).diagnostics] == [
        "Project source configuration changed; reopen the dashboard"
    ]
    assert titles(dashboard_sources(worktree)["issues"]) == [
        "Other",
        "Worktree protocol",
    ]


def test_issues_read_before_the_main_working_tree_took_them_from_github_are_dropped(
    tmp_path: Path,
) -> None:
    main = project(tmp_path / "repo")
    source = dashboard_sources(linked(main, tmp_path / "linked"))["issues"]
    assert titles(source) == ["Other", "Worktree protocol"]
    reason = with_github_issues(main)

    page = issue_page(source)

    assert page.status == "unavailable"
    assert [item.message for item in page.diagnostics] == [reason]


def test_a_failure_names_the_file_in_the_main_working_tree(tmp_path: Path) -> None:
    main = project(tmp_path / "repo")
    worktree = linked(main, tmp_path / "linked")
    bad = main / "issues" / "other.md"

    def refusal(hint: str) -> str:
        with pytest.raises(IssueSourceRefreshError) as caught:
            show_issue(worktree, hint)
        return str(caught.value)

    good = bad.read_text()
    bad.write_text("no front matter")
    malformed = f"{bad}: Local Issue must start with JSON front matter"
    assert refusal("other") == malformed
    assert refusal("35").endswith(malformed)
    page = issue_page(command_query_source(worktree, "issues", timeout=10))
    assert [item.message for item in page.diagnostics] == [malformed]

    bad.write_text(good.replace('"number": 36', '"number": 35'))
    assert refusal("35").endswith(
        "seen at issues/other.md:24 and issues/worktree-protocol.md:24 in " + str(main)
    )

    (main / "issues").rename(main / "moved")
    assert refusal("35").endswith(
        f"Configured Local Issue path does not exist: {main / 'issues'}"
    )


def test_a_linked_worktree_whose_main_checkout_moved_reads_no_copy_of_its_own(
    tmp_path: Path,
) -> None:
    main = project(tmp_path / "repo")
    worktree = linked(main, tmp_path / "linked")
    main.rename(tmp_path / "moved")

    for read in (
        lambda: show_issue(worktree, "35"),
        lambda: configured_query_source(worktree, "issues"),
    ):
        with pytest.raises(GitError, match=f"is gone: {main}/.git/worktrees/linked"):
            read()


def test_an_issue_only_a_linked_worktree_has_is_refused_with_where_it_looked(
    tmp_path: Path,
) -> None:
    main = project(tmp_path / "repo")
    worktree = linked(main, tmp_path / "linked")
    write_issues(
        worktree, {"new.md": {**ISSUE, "issue_id": "I_40", "reference": "new"}}
    )

    with pytest.raises(IssueResolutionError) as caught:
        show_issue(worktree, "new")

    assert str(caught.value) == (
        "Issue Reference 'new' did not match an Issue in this Project, whose "
        f"Local Issues are read from {main / 'issues'}"
    )


def test_a_worktree_of_a_bare_repository_reads_its_own_issues(tmp_path: Path) -> None:
    source = project(tmp_path / "source")
    bare = tmp_path / "bare.git"
    git(tmp_path, "clone", "-q", "--bare", str(source), str(bare))
    first = linked(bare, tmp_path / "first", "first")
    second = linked(bare, tmp_path / "second", "second")
    retitle(first, "Edited in the first")

    assert show_issue(first, "35").title == "Edited in the first"
    assert titles(dashboard_sources(first)["issues"])[0] == "Edited in the first"
    assert show_issue(second, "35").title == ISSUE["title"]


@pytest.mark.parametrize("recorded", [False, True])
def test_a_checkout_with_a_separate_git_directory_reads_its_own_issues(
    tmp_path: Path, recorded: bool
) -> None:
    main = project(tmp_path / "repo")
    apart = keep_git_directory_apart(main, tmp_path / "apart.git")
    worktree = linked(main, tmp_path / "linked")
    if recorded:
        git(apart, "config", "core.worktree", str(main))
    retitle(main, "Edited in the checkout")

    assert show_issue(main, "35").title == "Edited in the checkout"
    assert "Edited in the checkout" in titles(dashboard_sources(main)["issues"])
    # Git leads from a linked Worktree to the checkout only where it is recorded.
    assert show_issue(worktree, "35").title == (
        "Edited in the checkout" if recorded else ISSUE["title"]
    )


def test_a_submodules_linked_worktree_reads_the_submodules_checkout(
    tmp_path: Path,
) -> None:
    outer = init_repository(tmp_path / "outer")
    nested = add_submodule(outer, project(tmp_path / "source"), "nested")
    worktree = linked(nested, tmp_path / "linked")
    retitle(nested, "Edited in the submodule")

    for checkout in (nested, worktree):
        assert show_issue(checkout, "35").title == "Edited in the submodule"


@pytest.mark.parametrize("kind", ["submodule", "separate-git-dir"])
def test_a_recorded_main_checkout_that_is_gone_is_named(
    tmp_path: Path, kind: str
) -> None:
    if kind == "submodule":
        outer = init_repository(tmp_path / "outer")
        main = add_submodule(outer, project(tmp_path / "source"), "nested")
    else:
        main = project(tmp_path / "repo")
        apart = keep_git_directory_apart(main, tmp_path / "apart.git")
        git(apart, "config", "core.worktree", str(main))
    worktree = linked(main, tmp_path / "linked")
    main.rename(tmp_path / "moved")

    with pytest.raises(GitError) as caught:
        show_issue(worktree, "35")
    assert caught.value.detail.endswith(
        f"records is gone, or is no longer its checkout: {main}"
    )


def test_a_linked_worktree_of_a_deinitialised_submodule_reads_its_own_issues(
    tmp_path: Path,
) -> None:
    outer = init_repository(tmp_path / "outer")
    nested = add_submodule(outer, project(tmp_path / "source"), "nested")
    worktree = linked(nested, tmp_path / "linked")
    git(outer, "submodule", "deinit", "-f", "nested")

    assert show_issue(worktree, "35").title == ISSUE["title"]


def test_a_refresh_asks_git_nothing_about_where_the_issues_are(
    tmp_path: Path, git_commands: list[list[str]]
) -> None:
    main = project(tmp_path / "repo")
    worktree = linked(main, tmp_path / "linked")

    from_main = composition.configured_query_source(main, "issues")
    assert git_commands == []
    from_linked = composition.configured_query_source(worktree, "issues")
    assert [command[1:3] for command in git_commands] == [["worktree", "list"]]

    git_commands.clear()
    for _ in range(2):
        for source in (from_main, from_linked):
            assert titles(source) == ["Other", "Worktree protocol"]
            source.resolve_identities(["I_35"])
            source.enumerate_source("issues")
    assert git_commands == []


def test_a_github_project_asks_git_nothing_more(
    tmp_path: Path, git_commands: list[list[str]]
) -> None:
    main = project(tmp_path / "repo")
    write_project_config(main, issue_source={"kind": "github"})
    git(main, "commit", "-q", "-a", "-m", "take the Issues from GitHub")
    worktree = linked(main, tmp_path / "linked")

    for checkout in (main, worktree):
        composition.configured_query_source(checkout, "issues")

    assert git_commands == []

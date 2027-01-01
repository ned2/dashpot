from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from dashpot import cli
from dashpot.core.issue_profile import conform_issue
from dashpot.issues.issue_resolution import (
    IssueResolutionError,
    describe_issue,
    resolve_issue,
    show_issue,
)
from dashpot.issues.issue_sources import (
    MAX_ISSUE_NUMBER_DIGITS,
    IssueSourceRefreshError,
)
from dashpot.sessions import work
from factories import (
    WORKTREE_PROTOCOL_ISSUES,
    dashpot_project,
    init_repository,
    write_project_config,
)
from helpers import make_issue
from test_runtime_spans import executable

HINT_FORMS = [
    "{}",
    "#{}",
    "ned2/dashpot#{}",
    "https://github.com/ned2/dashpot/issues/{}",
]


def repository(root: Path, *, issues_path: str = "issues") -> Path:
    return dashpot_project(
        root, issues=WORKTREE_PROTOCOL_ISSUES, issues_path=issues_path
    )


@pytest.mark.parametrize("hint", ["35", "#35", "worktree-protocol", " 35 ", "\t#35\n"])
def test_number_prefixed_number_slug_and_whitespace_resolve_to_one_issue(
    tmp_path: Path, hint: str
) -> None:
    root = repository(tmp_path / "repo")

    issue = resolve_issue(root, hint)

    assert issue.id == "I_35"
    assert issue.reference == "worktree-protocol"


def test_full_github_reference_matches_nothing_in_a_markdown_project(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")

    with pytest.raises(IssueResolutionError, match="did not match an Issue"):
        resolve_issue(root, "ned2/sim#35")


def test_a_pasted_github_url_matches_nothing_in_a_markdown_project(
    tmp_path: Path,
) -> None:
    # The URL parses to the repository-qualified Reference it names, so it
    # cannot fall back to matching a Local Issue by bare number.
    root = repository(tmp_path / "repo")

    with pytest.raises(IssueResolutionError, match="did not match an Issue"):
        resolve_issue(root, "https://github.com/ned2/dashpot/issues/35")


def test_a_slug_resolves_cheaply_past_a_broken_sibling_document(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    (root / "issues" / "broken.md").write_text("not a Local Issue document\n")

    issue = resolve_issue(root, "worktree-protocol")

    assert issue.id == "I_35"
    with pytest.raises(IssueSourceRefreshError, match="Issue Source is unavailable"):
        resolve_issue(root, "35")


def test_a_miss_is_an_actionable_error(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")

    with pytest.raises(IssueResolutionError, match="'99' did not match an Issue"):
        resolve_issue(root, "99")


def test_an_unavailable_source_refuses_resolution(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo", issues_path="missing")

    with pytest.raises(IssueSourceRefreshError, match="Issue Source is unavailable"):
        resolve_issue(root, "35")


@pytest.mark.skipif(os.geteuid() == 0, reason="root lists any directory")
@pytest.mark.parametrize("hint", ["99", "elsewhere"])
def test_show_refuses_an_unlisted_directory_rather_than_matching_nothing(
    tmp_path: Path, hint: str
) -> None:
    root = repository(tmp_path / "repo")
    child = root / "issues" / "child"
    child.mkdir()
    child.chmod(0)
    try:
        with pytest.raises(
            IssueSourceRefreshError,
            match=r"Issue Source is unavailable: .*Permission denied: .*issues/child",
        ):
            show_issue(root, hint)
    finally:
        child.chmod(0o755)


def test_show_resolves_from_a_subdirectory_and_returns_the_profile(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    nested = root / "src" / "deep"
    nested.mkdir(parents=True)

    issue = show_issue(nested, "35")

    assert conform_issue(issue.model_dump(mode="json", by_alias=True)) == issue
    assert issue.location.model_dump(by_alias=True) == {
        "kind": "markdown",
        "path": "issues/worktree-protocol.md",
        "line": 24,
    }


def test_describe_issue_names_reference_title_state_and_location(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")

    lines = describe_issue(resolve_issue(root, "35"))

    assert lines[0] == "worktree-protocol: Worktree protocol"
    assert "number: #35" in lines
    assert "state: open" in lines
    assert "location: issues/worktree-protocol.md:24" in lines
    assert "id: I_35" in lines


def test_describe_issue_renders_a_github_location_as_its_url() -> None:
    issue = make_issue(
        id="I_x",
        number=35,
        reference="ned2/dashpot#35",
        title="T",
        state="closed",
        stateReason="completed",
        location={
            "kind": "github",
            "url": "https://github.com/ned2/dashpot/issues/35",
        },
    )

    lines = describe_issue(issue)

    assert "state: closed (completed)" in lines
    assert "location: https://github.com/ned2/dashpot/issues/35" in lines


@pytest.fixture
def github_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A GitHub Project as the working directory, its recording ``gh`` finding no Issue."""
    root = init_repository(
        tmp_path / "github", origin="git@github.com:ned2/dashpot.git"
    )
    write_project_config(root, issue_source={"kind": "github"})
    answer = {
        "data": {"repository": {"issue": None}},
        "errors": [
            {
                "type": "NOT_FOUND",
                "path": ["repository", "issue"],
                "message": "Could not resolve to an Issue",
            }
        ],
    }
    executable(
        tmp_path / "bin",
        "gh",
        "import pathlib, sys\n"
        "with open(pathlib.Path(__file__).with_name('calls'), 'a') as calls:\n"
        "    calls.write(' '.join(sys.argv[1:]) + '\\n')\n"
        f"print({json.dumps(answer)!r})\n"
        "sys.exit(1)",
    )
    monkeypatch.setenv("PATH", f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.chdir(root)
    return root


@pytest.mark.parametrize("form", HINT_FORMS)
@pytest.mark.parametrize(
    "number",
    ["1" * 4301, str(2**63), "1" * (MAX_ISSUE_NUMBER_DIGITS + 1)],
    ids=["beyond Python's digits", "beyond GitHub's Int", "one digit too many"],
)
@pytest.mark.parametrize(
    "command",
    [["issue", "show"], ["worktree", "create", "--dry-run"], ["work", "start"]],
    ids=" ".join,
)
def test_an_oversized_number_is_a_miss_that_asks_github_nothing(
    tmp_path: Path,
    github_project: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    form: str,
    number: str,
    command: list[str],
) -> None:
    # Only the enclosing Agent Session is left out of ``work start``.
    monkeypatch.setattr(work, "enclosing_session", lambda *_, **__: (None, []))
    hint = form.format(number)

    assert cli.main([*command, hint]) == 2

    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == (
        f"dashpot: Issue Reference {hint!r} did not match an Issue in this Project\n"
    )
    assert not (tmp_path / "bin" / "calls").exists()


@pytest.mark.parametrize("form", HINT_FORMS)
def test_the_longest_number_is_still_asked_of_github(
    tmp_path: Path,
    github_project: Path,
    capsys: pytest.CaptureFixture[str],
    form: str,
) -> None:
    number = "9" * MAX_ISSUE_NUMBER_DIGITS

    assert cli.main(["issue", "show", form.format(number)]) == 2

    assert "did not match an Issue in this Project" in capsys.readouterr().err
    assert f"number={number}" in (tmp_path / "bin" / "calls").read_text()


@pytest.mark.parametrize("form", HINT_FORMS)
def test_an_oversized_number_is_a_miss_in_a_markdown_project(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    form: str,
) -> None:
    monkeypatch.chdir(repository(tmp_path / "repo"))
    hint = form.format("1" * 4301)

    assert cli.main(["issue", "show", hint]) == 2

    error = capsys.readouterr().err
    assert error.startswith(f"dashpot: Issue Reference {hint!r} did not match an Issue")
    assert error.count("\n") == 1

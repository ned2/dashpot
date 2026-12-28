"""Whether a Branch's own Pull Request merged at one commit, as GitHub answers it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from dashpot.core.commands import CommandError, CommandResult
from dashpot.github.github import LatestRateLimit
from dashpot.issues.merged_pull_requests import (
    MergedPullRequest,
    MergedPullRequestError,
    github_merged_pull_requests,
)
from factories import completed, write_project_config

HEAD = "a" * 40
OLDER = "b" * 40
REPOSITORY = "repository:test"


def node(**changes: object) -> dict[str, Any]:
    """A merged Pull Request of the Repository's own Branch ``feat`` into ``main``."""
    return {
        "number": 12,
        "url": "https://github.com/example/project/pull/12",
        "state": "MERGED",
        "headRefName": "feat",
        "headRefOid": HEAD,
        "baseRefName": "main",
        "isCrossRepository": False,
        **changes,
    }


def page(
    *nodes: dict[str, Any], cursor: str | None = None, repository: str = REPOSITORY
) -> CommandResult:
    """GitHub's answer holding ``nodes``, with another page after ``cursor`` if given."""
    return completed(
        json.dumps(
            {
                "data": {
                    "node": {
                        "id": repository,
                        "pullRequests": {
                            "nodes": list(nodes),
                            "pageInfo": {
                                "hasNextPage": cursor is not None,
                                "endCursor": cursor,
                            },
                        },
                    }
                }
            }
        )
    )


class FakeGitHub:
    """Answer each ``gh`` request in turn, keeping what was asked."""

    def __init__(self, *answers: CommandResult | Exception) -> None:
        self.answers = list(answers)
        self.asked: list[list[str]] = []

    def __call__(self, args: Any, cwd: Path, timeout: float) -> CommandResult:
        self.asked.append(list(args))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A checkout configured for a Project with GitHub Issues."""
    write_project_config(tmp_path, issue_source={"kind": "github"})
    return tmp_path


def read(root: Path, github: FakeGitHub, **asked: str) -> MergedPullRequest:
    wanted = {"branch": "feat", "base": "main", "head": HEAD, **asked}
    return github_merged_pull_requests(5, runner=github)(root, **wanted)


def refusal(root: Path, github: FakeGitHub, **asked: str) -> str:
    with pytest.raises(MergedPullRequestError) as raised:
        read(root, github, **asked)
    return str(raised.value)


def test_the_pull_request_that_merged_the_tip_is_found(root: Path) -> None:
    github = FakeGitHub(page(node()))

    assert read(root, github) == MergedPullRequest(
        number=12,
        url="https://github.com/example/project/pull/12",
        head_commit=HEAD,
        base_branch="main",
    )
    (asked,) = github.asked
    assert "branch=feat" in asked
    assert f"repositoryId={REPOSITORY}" in asked


def test_any_of_several_pull_requests_may_be_the_one(root: Path) -> None:
    # The Branch was merged, reopened with more work, and merged elsewhere too.
    github = FakeGitHub(
        page(
            node(number=14, headRefOid=OLDER),
            node(number=13, baseRefName="release"),
            cursor="next",
        ),
        page(node(number=11)),
    )

    assert read(root, github).number == 11
    assert "cursor=next" in github.asked[1]


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (page(), "GitHub has no merged Pull Request of the Branch feat"),
        # A fork's Branch may carry the same name, even at the same commit.
        (
            page(node(isCrossRepository=True)),
            "GitHub has no merged Pull Request of the Branch feat",
        ),
        (
            page(node(headRefName="feat-2")),
            "GitHub has no merged Pull Request of the Branch feat",
        ),
        # The Branch has a later commit, or its name was used again.
        (
            page(node(headRefOid=OLDER)),
            "Pull Request #12 merged feat at bbbbbbb, and the Branch is now at aaaaaaa",
        ),
        (
            page(node(baseRefName="release")),
            "Pull Request #12 merged feat into release, not into main",
        ),
    ],
    ids=["none", "fork", "other-name", "other-head", "other-base"],
)
def test_no_other_pull_request_stands_in(
    root: Path, answer: CommandResult, reason: str
) -> None:
    assert refusal(root, FakeGitHub(answer)) == reason


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (CommandError("gh timed out after 5s"), "timed out"),
        (CommandError("error connecting to api.github.com"), "connecting"),
        (completed(stderr="API rate limit exceeded", returncode=1), "rate limit"),
        (completed(stderr="gh auth login", returncode=4), "gh auth login"),
        (completed("not json"), "malformed JSON"),
        (completed(json.dumps({"data": {"node": None}})), "malformed"),
        (page({**node(), "headRefOid": None}), "malformed"),
        (page(node(), repository="repository:other"), "repository:other"),
    ],
    ids=[
        "timeout",
        "offline",
        "rate-limited",
        "signed-out",
        "not-json",
        "no-repository",
        "no-head",
        "other-repository",
    ],
)
def test_an_answer_that_could_not_be_had_is_never_a_merge(
    root: Path, answer: CommandResult | Exception, reason: str
) -> None:
    said = refusal(root, FakeGitHub(answer))

    assert said.startswith("GitHub could not say whether a Pull Request merged feat: ")
    assert reason in said


def test_a_rate_limit_pause_holds_the_next_question(root: Path) -> None:
    shared = LatestRateLimit()
    github = FakeGitHub(completed(stderr="API rate limit exceeded", returncode=1))
    reader = github_merged_pull_requests(5, latest_rate_limit=shared, runner=github)

    for _ in range(2):
        with pytest.raises(MergedPullRequestError):
            reader(root, branch="feat", base="main", head=HEAD)

    assert len(github.asked) == 1


def test_a_local_markdown_project_is_not_asked_about(tmp_path: Path) -> None:
    write_project_config(tmp_path)
    github = FakeGitHub()

    assert "Local Markdown" in refusal(tmp_path, github)
    assert github.asked == []


def test_a_project_configuration_that_cannot_be_read_is_not_asked_about(
    tmp_path: Path,
) -> None:
    github = FakeGitHub()

    assert "could not be read" in refusal(tmp_path, github)
    assert github.asked == []

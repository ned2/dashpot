"""Read whether Branches' own Pull Requests merged, each at one commit.

The passive Pull Request queries carry no head commit and gain none: only an
explicit Cleanup or ``worktree check`` asks this (ADR 0213). One request
answers for several Branches. Anything but a matching Pull Request is an
error with its reason, so an answer that could not be had never reads as one.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import Field, HttpUrl, ValidationError

from ..core.commands import CommandRunner
from ..core.errors import DashpotError
from ..core.pydantic import LaxSequence, NonEmptyString, PublishedModel, WireModel
from ..github.authentication import diagnostic_text
from ..github.github import (
    DEFAULT_REFRESH_BUDGET,
    MALFORMED_RESPONSE,
    NOT_FOUND,
    RATE_LIMIT_SELECTION,
    CursorTrail,
    GitHubGateway,
    GitHubRequestError,
    LatestRateLimit,
    run_gh,
)
from ..github.github_wire import PageInfo
from ..project.project_config import (
    PULL_REQUEST_SOURCE_KEY,
    ProjectConfigError,
    load_project_config,
)

# ``headRefName`` also matches a fork's Branch of the same name, so each node
# says whether it came from one.
_CONNECTION = """
      {alias}: pullRequests(
        first: 100
        after: ${alias}Cursor
        headRefName: ${alias}Branch
        states: [MERGED]
        orderBy: {{field: CREATED_AT, direction: DESC}}
      ) {{
        nodes {{
          number
          url
          state
          headRefName
          headRefOid
          baseRefName
          isCrossRepository
          mergeCommit {{ oid }}
        }}
        pageInfo {{ hasNextPage endCursor }}
      }}
""".strip("\n")


def _query(aliases: Iterable[str]) -> str:
    """One query with a connection for each alias, each paged by its own cursor."""
    named = list(aliases)
    variables = ", ".join(
        f"${alias}Branch: String!, ${alias}Cursor: String" for alias in named
    )
    connections = "\n".join(_CONNECTION.format(alias=alias) for alias in named)
    return f"""
query DashpotMergedPullRequests($repositoryId: ID!, {variables}) {{
  {RATE_LIMIT_SELECTION}
  node(id: $repositoryId) {{
    ... on Repository {{
      id
{connections}
    }}
  }}
}}
""".strip()


class MergedPullRequestError(DashpotError):
    """No Pull Request is known to have merged the commit, and why."""


class MergeLookupError(MergedPullRequestError):
    """GitHub could not be asked at all, so it would answer for no Branch.

    ``reason`` is why without the Branch, for a caller that asked of several.
    """

    def __init__(self, message: str, reason: str) -> None:
        super().__init__(message)
        self.reason = reason


class MergedPullRequest(PublishedModel):
    """The Pull Request that merged a Branch at ``head_commit`` into ``base_branch``.

    ``landing_commit`` is the commit it put there, when GitHub names one: the
    squashed or merge commit, or the last one of a rebase.
    """

    number: int
    url: str
    head_commit: str
    base_branch: str
    landing_commit: str | None = None


@dataclass(frozen=True, slots=True)
class MergeQuestion:
    """Which Pull Request merged ``branch`` at the commit ``head`` into ``base``?"""

    branch: str
    base: str
    head: str


MergeAnswer = MergedPullRequest | MergedPullRequestError


class MergedPullRequestReader(Protocol):
    """Ask for the Pull Request that merged ``branch`` at ``head`` into ``base``.

    ``root`` is the checkout whose Project configuration names the
    Repository, and where ``gh`` runs. Every other outcome, an answer that
    could not be had included, is a ``MergedPullRequestError``.
    """

    def __call__(
        self, root: Path, /, *, branch: str, base: str, head: str
    ) -> MergedPullRequest: ...


class MergedPullRequestsReader(Protocol):
    """Answer several questions about the Project at ``root`` together."""

    def __call__(
        self, root: Path, questions: Sequence[MergeQuestion], /
    ) -> Mapping[MergeQuestion, MergeAnswer]: ...


class _Commit(WireModel):
    # Git is given it as an argument, so it is held to an object name.
    oid: str = Field(pattern=r"^[0-9a-f]{40,64}$")


class _Node(WireModel):
    number: int = Field(gt=0)
    url: HttpUrl
    state: Literal["MERGED"]
    head_ref_name: NonEmptyString
    head_ref_oid: NonEmptyString
    base_ref_name: NonEmptyString
    is_cross_repository: bool
    merge_commit: _Commit | None


class _Connection(WireModel):
    nodes: LaxSequence[_Node]
    page_info: PageInfo


def github_merged_pull_requests(
    timeout: float,
    *,
    latest_rate_limit: LatestRateLimit | None = None,
    runner: CommandRunner = run_gh,
) -> MergedPullRequestReader:
    """The reader that asks GitHub, holding to the Rate Limit Pause it shares."""
    shared = latest_rate_limit or LatestRateLimit()

    def read(root: Path, *, branch: str, base: str, head: str) -> MergedPullRequest:
        question = MergeQuestion(branch, base, head)
        answer = read_merged_pull_requests(
            root,
            [question],
            timeout=timeout,
            latest_rate_limit=shared,
            runner=runner,
        )[question]
        if isinstance(answer, MergedPullRequestError):
            raise answer
        return answer

    return read


def read_merged_pull_requests(
    root: Path,
    questions: Sequence[MergeQuestion],
    *,
    timeout: float,
    latest_rate_limit: LatestRateLimit | None = None,
    runner: CommandRunner = run_gh,
) -> dict[MergeQuestion, MergeAnswer]:
    """Answer every question about the Project at ``root``, in as few requests as pages allow.

    An answer that could not be had is the same error for each question.
    """
    if not questions:
        return {}
    branches = list(dict.fromkeys(question.branch for question in questions))
    gateway = GitHubGateway(
        root,
        timeout=timeout,
        runner=runner,
        latest_rate_limit=latest_rate_limit or LatestRateLimit(),
    )
    try:
        own = _merged_from(gateway, _repository_id(root), branches)
    except MergedPullRequestError as exc:
        return dict.fromkeys(questions, exc)
    except GitHubRequestError as exc:
        reason = diagnostic_text(exc, environ=os.environ)
        return {
            question: MergeLookupError(
                "GitHub could not say whether a Pull Request merged "
                f"{question.branch}: {reason}",
                reason,
            )
            for question in questions
        }
    return {
        question: _matching(own[question.branch], question) for question in questions
    }


def _repository_id(root: Path) -> str:
    """The GitHub repository the Project at ``root`` has its Pull Requests in."""
    try:
        config = load_project_config(root)
    except ProjectConfigError as exc:
        reason = f"the Project's GitHub repository could not be read: {exc}"
        raise MergeLookupError(reason, reason) from exc
    repository_id = config.pull_request_repository_id
    if repository_id is None:
        reason = (
            f"a Project with Local Markdown Issues and no {PULL_REQUEST_SOURCE_KEY} "
            "has no Pull Requests to read"
        )
        raise MergeLookupError(reason, reason)
    return repository_id


def _merged_from(
    gateway: GitHubGateway, repository_id: str, branches: Sequence[str]
) -> dict[str, list[_Node]]:
    """Each Branch's merged Pull Requests from the Repository itself, newest first.

    Each request asks only about the Branches that still have a page to come.
    """
    meter = DEFAULT_REFRESH_BUDGET.start()
    own: dict[str, list[_Node]] = {branch: [] for branch in branches}
    waiting = {f"b{index}": branch for index, branch in enumerate(branches)}
    trails = {
        alias: CursorTrail(f"merged Pull Request collection of {branch}")
        for alias, branch in waiting.items()
    }
    cursors: dict[str, str] = {}
    while waiting:
        meter.next_request(f"{sum(map(len, own.values()))} merged Pull Requests")
        variables = {"repositoryId": repository_id}
        for alias, branch in waiting.items():
            variables[f"{alias}Branch"] = branch
            if alias in cursors:
                variables[f"{alias}Cursor"] = cursors[alias]
        pages = _pages(
            gateway.graphql(_query(waiting), variables), repository_id, waiting
        )
        for alias, page in pages.items():
            branch = waiting[alias]
            own[branch].extend(
                node
                for node in page.nodes
                if node.head_ref_name == branch and not node.is_cross_repository
            )
            if page.page_info.has_next_page:
                cursors[alias] = trails[alias].follow(page.page_info.end_cursor)
            else:
                del waiting[alias]
    return own


def _pages(
    data: Mapping[str, Any], repository_id: str, aliases: Iterable[str]
) -> dict[str, _Connection]:
    """One page for each alias, from an answer holding those and nothing else."""
    expected = set(aliases)
    repository = data.get("node")
    if repository == {}:
        # What GitHub answers for the id of something else, such as a user.
        raise GitHubRequestError(
            NOT_FOUND, f"GitHub has no repository with the id {repository_id}"
        )
    if not isinstance(repository, dict) or set(repository) != {"id", *expected}:
        raise _malformed()
    if repository["id"] != repository_id:
        raise GitHubRequestError(
            MALFORMED_RESPONSE,
            f"GitHub answered for the repository {repository['id']}, "
            f"not the configured {repository_id}",
        )
    try:
        return {
            alias: _Connection.model_validate(repository[alias])
            for alias in sorted(expected)
        }
    except ValidationError as exc:
        raise _malformed() from exc


def _malformed() -> GitHubRequestError:
    return GitHubRequestError(
        MALFORMED_RESPONSE, "GitHub's answer about merged Pull Requests is malformed"
    )


def _matching(own: Sequence[_Node], question: MergeQuestion) -> MergeAnswer:
    """The Pull Request that merged exactly that head into that base, or why none did.

    A Branch name can be used again, and one Branch can have several Pull
    Requests, so any of them may be the one.
    """
    branch, base, head = question.branch, question.base, question.head
    at_tip = [node for node in own if node.head_ref_oid == head]
    for node in at_tip:
        if node.base_ref_name == base:
            landing = node.merge_commit
            return MergedPullRequest(
                number=node.number,
                url=str(node.url),
                head_commit=node.head_ref_oid,
                base_branch=node.base_ref_name,
                landing_commit=landing.oid if landing is not None else None,
            )
    if at_tip:
        return MergedPullRequestError(
            f"Pull Request #{at_tip[0].number} merged {branch} into "
            f"{at_tip[0].base_ref_name}, not into {base}"
        )
    if own:
        return MergedPullRequestError(
            f"Pull Request #{own[0].number} merged {branch} at "
            f"{own[0].head_ref_oid[:7]}, and the Branch is now at {head[:7]}"
        )
    return MergedPullRequestError(
        f"GitHub has no merged Pull Request of the Branch {branch}"
    )

"""Read whether a Branch's own Pull Request merged at one commit.

The passive Pull Request queries carry no head commit and gain none: only an
explicit Cleanup or ``worktree check`` asks this, for one Branch at a time
(ADR 0213). Anything but a matching Pull Request is an error with its reason,
so an answer that could not be had never reads as one.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import Field, HttpUrl, ValidationError

from ..core.commands import CommandRunner, run_command
from ..core.errors import DashpotError
from ..core.pydantic import LaxSequence, NonEmptyString, PublishedModel, WireModel
from ..github.authentication import diagnostic_text
from ..github.github import (
    DEFAULT_REFRESH_BUDGET,
    MALFORMED_RESPONSE,
    RATE_LIMIT_SELECTION,
    CursorTrail,
    GitHubGateway,
    GitHubRequestError,
    LatestRateLimit,
)
from ..github.github_wire import PageInfo
from ..project.project_config import (
    GitHubIssueSourceConfig,
    ProjectConfigError,
    load_project_config,
)

# ``headRefName`` also matches a fork's Branch of the same name, so each node
# says whether it came from one.
_MERGED_PULL_REQUESTS_QUERY = f"""
query DashpotMergedPullRequests(
  $repositoryId: ID!, $branch: String!, $cursor: String
) {{
  {RATE_LIMIT_SELECTION}
  node(id: $repositoryId) {{
    ... on Repository {{
      id
      pullRequests(
        first: 100
        after: $cursor
        headRefName: $branch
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
        }}
        pageInfo {{ hasNextPage endCursor }}
      }}
    }}
  }}
}}
""".strip()


class MergedPullRequestError(DashpotError):
    """No Pull Request is known to have merged the commit, and why."""


class MergedPullRequest(PublishedModel):
    """The Pull Request that merged a Branch at ``head_commit`` into ``base_branch``."""

    number: int
    url: str
    head_commit: str
    base_branch: str


class MergedPullRequestReader(Protocol):
    """Ask for the Pull Request that merged ``branch`` at ``head`` into ``base``.

    ``root`` is the checkout whose Project configuration names the
    Repository, and where ``gh`` runs. Every other outcome, an answer that
    could not be had included, is a ``MergedPullRequestError``.
    """

    def __call__(
        self, root: Path, /, *, branch: str, base: str, head: str
    ) -> MergedPullRequest: ...


class _Node(WireModel):
    number: int = Field(gt=0)
    url: HttpUrl
    state: Literal["MERGED"]
    head_ref_name: NonEmptyString
    head_ref_oid: NonEmptyString
    base_ref_name: NonEmptyString
    is_cross_repository: bool


class _Connection(WireModel):
    nodes: LaxSequence[_Node]
    page_info: PageInfo


class _RepositoryPage(WireModel):
    id: NonEmptyString
    pull_requests: _Connection


def github_merged_pull_requests(
    timeout: float,
    *,
    latest_rate_limit: LatestRateLimit | None = None,
    runner: CommandRunner = run_command,
) -> MergedPullRequestReader:
    """The reader that asks GitHub, holding to the Rate Limit Pause it shares."""
    shared = latest_rate_limit or LatestRateLimit()

    def read(root: Path, *, branch: str, base: str, head: str) -> MergedPullRequest:
        repository_id = _repository_id(root)
        gateway = GitHubGateway(
            root, timeout=timeout, runner=runner, latest_rate_limit=shared
        )
        try:
            own = _merged_from(gateway, repository_id, branch)
        except GitHubRequestError as exc:
            raise MergedPullRequestError(
                f"GitHub could not say whether a Pull Request merged {branch}: "
                f"{diagnostic_text(exc, environ=os.environ)}"
            ) from exc
        return _matching(own, branch=branch, base=base, head=head)

    return read


def _repository_id(root: Path) -> str:
    """The GitHub repository the Project at ``root`` declares."""
    try:
        config = load_project_config(root)
    except ProjectConfigError as exc:
        raise MergedPullRequestError(
            f"the Project's GitHub repository could not be read: {exc}"
        ) from exc
    if not isinstance(config.issue_source, GitHubIssueSourceConfig):
        raise MergedPullRequestError(
            "a Project with Local Markdown Issues has no Pull Requests to read"
        )
    return config.repository_id


def _merged_from(
    gateway: GitHubGateway, repository_id: str, branch: str
) -> list[_Node]:
    """Every merged Pull Request from the Repository's own Branch ``branch``, newest first."""
    meter = DEFAULT_REFRESH_BUDGET.start()
    trail = CursorTrail("merged Pull Request collection")
    own: list[_Node] = []
    variables = {"repositoryId": repository_id, "branch": branch}
    while True:
        meter.next_request(f"{len(own)} merged Pull Requests")
        page = _page(
            gateway.graphql(_MERGED_PULL_REQUESTS_QUERY, variables), repository_id
        )
        own.extend(
            node
            for node in page.nodes
            if node.head_ref_name == branch and not node.is_cross_repository
        )
        if not page.page_info.has_next_page:
            return own
        variables["cursor"] = trail.follow(page.page_info.end_cursor)


def _page(data: Mapping[str, Any], repository_id: str) -> _Connection:
    try:
        repository = _RepositoryPage.model_validate(data.get("node"))
    except ValidationError as exc:
        raise GitHubRequestError(
            MALFORMED_RESPONSE,
            "GitHub's answer about merged Pull Requests is malformed",
        ) from exc
    if repository.id != repository_id:
        raise GitHubRequestError(
            MALFORMED_RESPONSE,
            f"GitHub answered for the repository {repository.id}, "
            f"not the configured {repository_id}",
        )
    return repository.pull_requests


def _matching(
    own: list[_Node], *, branch: str, base: str, head: str
) -> MergedPullRequest:
    """The Pull Request that merged exactly ``head`` into ``base``, or why none did.

    A Branch name can be used again, and one Branch can have several Pull
    Requests, so any of them may be the one.
    """
    at_tip = [node for node in own if node.head_ref_oid == head]
    for node in at_tip:
        if node.base_ref_name == base:
            return MergedPullRequest(
                number=node.number,
                url=str(node.url),
                head_commit=node.head_ref_oid,
                base_branch=node.base_ref_name,
            )
    if at_tip:
        reason = (
            f"Pull Request #{at_tip[0].number} merged {branch} into "
            f"{at_tip[0].base_ref_name}, not into {base}"
        )
    elif own:
        reason = (
            f"Pull Request #{own[0].number} merged {branch} at "
            f"{own[0].head_ref_oid[:7]}, and the Branch is now at {head[:7]}"
        )
    else:
        reason = f"GitHub has no merged Pull Request of the Branch {branch}"
    raise MergedPullRequestError(reason)

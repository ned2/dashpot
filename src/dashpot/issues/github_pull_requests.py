"""Observe GitHub Pull Requests as one bounded complete collection."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, override

from pydantic import Field, HttpUrl, ValidationError

from ..core.commands import CommandRunner
from ..core.model import (
    PullRequest,
    PullRequestCheckStatus,
    PullRequestMergeability,
    PullRequestReviewDecision,
)
from ..core.pydantic import (
    LaxSequence,
    NonEmptyString,
    Rfc3339Timestamp,
    WireModel,
)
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
    RefreshBudget,
    rate_limit_diagnostics,
    run_gh,
)
from ..github.github_wire import (
    PULL_REQUEST_FIELDS,
    PULL_REQUEST_STATES,
    PageInfo,
)
from .pull_request_sources import (
    CollectedPullRequests,
    PullRequestSource,
    PullRequestSourceRefreshError,
)
from .retaining_source import Clock, SourceRefreshError

_PAGE_SIZE = 100

_REVIEW_DECISIONS: Mapping[str, PullRequestReviewDecision] = {
    "APPROVED": "approved",
    "CHANGES_REQUESTED": "changes-requested",
    "REVIEW_REQUIRED": "review-required",
}
_CHECK_STATUSES: Mapping[str, PullRequestCheckStatus] = {
    "ERROR": "error",
    "EXPECTED": "expected",
    "FAILURE": "failure",
    "PENDING": "pending",
    "SUCCESS": "success",
}
_MERGEABILITY: Mapping[str, PullRequestMergeability | None] = {
    "CONFLICTING": "conflicting",
    "MERGEABLE": "mergeable",
    "UNKNOWN": None,
}

_PULL_REQUEST_FIELDS = "\n          ".join(PULL_REQUEST_FIELDS)

_PULL_REQUESTS_QUERY = f"""
query DashpotPullRequests($repositoryId: ID!, $cursor: String) {{
  {RATE_LIMIT_SELECTION}
  node(id: $repositoryId) {{
    ... on Repository {{
      id
      pullRequests(
        first: {_PAGE_SIZE}
        after: $cursor
        states: [OPEN, CLOSED, MERGED]
        orderBy: {{field: CREATED_AT, direction: ASC}}
      ) {{
        totalCount
        nodes {{
          {_PULL_REQUEST_FIELDS}
        }}
        pageInfo {{ hasNextPage endCursor }}
      }}
    }}
  }}
}}
""".strip()


class _Actor(WireModel):
    login: NonEmptyString


class _StatusCheckRollup(WireModel):
    state: Literal["ERROR", "EXPECTED", "FAILURE", "PENDING", "SUCCESS"]


class _PullRequestNode(WireModel):
    id: NonEmptyString
    number: int = Field(gt=0)
    title: NonEmptyString
    url: HttpUrl
    state: Literal["OPEN", "CLOSED", "MERGED"]
    is_draft: bool
    head_ref_name: NonEmptyString
    base_ref_name: NonEmptyString
    author: _Actor | None
    review_decision: Literal["APPROVED", "CHANGES_REQUESTED", "REVIEW_REQUIRED"] | None
    status_check_rollup: _StatusCheckRollup | None
    mergeable: Literal["CONFLICTING", "MERGEABLE", "UNKNOWN"]
    created_at: Rfc3339Timestamp
    updated_at: Rfc3339Timestamp


class _PullRequestConnection(WireModel):
    total_count: int = Field(ge=0)
    nodes: LaxSequence[_PullRequestNode]
    page_info: PageInfo


class _RepositoryPage(WireModel):
    id: NonEmptyString
    pull_requests: _PullRequestConnection


def normalize_github_pull_request(record: Mapping[str, Any]) -> PullRequest:
    """Validate one GitHub node and publish its compact Pull Request facts."""
    try:
        node = _PullRequestNode.model_validate(record)
    except ValidationError as exc:
        raise PullRequestSourceRefreshError(
            MALFORMED_RESPONSE, f"GitHub Pull Request is malformed: {exc}"
        ) from exc
    review = (
        _REVIEW_DECISIONS[node.review_decision]
        if node.review_decision is not None
        else None
    )
    checks = (
        _CHECK_STATUSES[node.status_check_rollup.state]
        if node.status_check_rollup is not None
        else None
    )
    mergeability = _MERGEABILITY[node.mergeable]
    return PullRequest(
        id=node.id,
        number=node.number,
        title=node.title,
        url=str(node.url),
        state=PULL_REQUEST_STATES[node.state],
        is_draft=node.is_draft,
        head_branch=node.head_ref_name,
        base_branch=node.base_ref_name,
        author=node.author.login if node.author is not None else None,
        review_decision=review,
        check_status=checks,
        mergeability=mergeability,
        created_at=node.created_at,
        updated_at=node.updated_at,
    )


class GitHubPullRequestsSource(PullRequestSource):
    """Collect every Pull Request of one configured GitHub repository."""

    def __init__(
        self,
        root: Path,
        *,
        repository_id: str,
        timeout: float = 10,
        runner: CommandRunner = run_gh,
        clock: Clock | None = None,
        budget: RefreshBudget = DEFAULT_REFRESH_BUDGET,
        monotonic: Callable[[], float] | None = None,
        latest_rate_limit: LatestRateLimit | None = None,
    ) -> None:
        super().__init__(clock=clock)
        self.repository_id = repository_id
        self.gateway = GitHubGateway(
            root,
            timeout=timeout,
            runner=runner,
            latest_rate_limit=latest_rate_limit,
        )
        self.budget = budget
        self.monotonic = monotonic

    @property
    @override
    def name(self) -> str:
        return "github-pull-requests"

    @property
    @override
    def code_prefix(self) -> str:
        return "github"

    @override
    def _failure_text(self, exc: SourceRefreshError) -> str:
        """Name the cause too when GitHub authentication failed."""
        return diagnostic_text(exc, environ=os.environ)

    @override
    def _collect(self) -> CollectedPullRequests:
        meter = (
            self.budget.start(self.monotonic) if self.monotonic else self.budget.start()
        )
        records: list[_PullRequestNode] = []
        total_count: int | None = None
        cursor: str | None = None
        trail = CursorTrail("Pull Request collection")
        try:
            while True:
                variables: dict[str, str | int | Sequence[str]] = {
                    "repositoryId": self.repository_id
                }
                if cursor is not None:
                    variables["cursor"] = cursor
                meter.next_request(f"{len(records)} Pull Requests")
                data = self.gateway.graphql(_PULL_REQUESTS_QUERY, variables)
                repository = self._repository_page(data)
                connection = repository.pull_requests
                if total_count is not None and connection.total_count != total_count:
                    raise PullRequestSourceRefreshError(
                        "github-pull-request-count",
                        "GitHub Pull Request count changed during collection; retry refresh",
                    )
                total_count = connection.total_count
                records.extend(connection.nodes)
                page = repository.pull_requests.page_info
                if not page.has_next_page:
                    break
                cursor = trail.follow(page.end_cursor)
        except GitHubRequestError as exc:
            raise PullRequestSourceRefreshError(exc.code, str(exc)) from exc
        if len(records) != total_count:
            raise PullRequestSourceRefreshError(
                "github-pull-request-count",
                f"GitHub reported {total_count} Pull Requests but returned {len(records)}; "
                "retry refresh",
            )
        pull_requests = tuple(
            normalize_github_pull_request(record.model_dump(by_alias=True, mode="json"))
            for record in records
        )
        pull_requests = tuple(
            sorted(pull_requests, key=lambda pull_request: pull_request.number)
        )
        pull_requests = tuple(
            sorted(
                pull_requests,
                key=lambda pull_request: pull_request.updated_at,
                reverse=True,
            )
        )
        diagnostics = rate_limit_diagnostics(self.gateway.rate_limit, self.name)
        return CollectedPullRequests(pull_requests, diagnostics)

    def _repository_page(self, data: Mapping[str, Any]) -> _RepositoryPage:
        node = data.get("node")
        if node is None:
            raise PullRequestSourceRefreshError(
                "github-repository",
                f"GitHub Repository identity {self.repository_id} was not found",
            )
        if node == {}:
            # What GitHub answers for the id of something else, such as a user.
            raise PullRequestSourceRefreshError(
                NOT_FOUND,
                f"GitHub has no repository with the id {self.repository_id}",
            )
        try:
            repository = _RepositoryPage.model_validate(node)
        except ValidationError as exc:
            raise PullRequestSourceRefreshError(
                MALFORMED_RESPONSE, f"GitHub Pull Request page is malformed: {exc}"
            ) from exc
        if repository.id != self.repository_id:
            raise PullRequestSourceRefreshError(
                "github-repository",
                f"GitHub answered Repository identity {repository.id} for configured "
                f"identity {self.repository_id}",
            )
        return repository

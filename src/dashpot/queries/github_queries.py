"""Query GitHub pages, totals and identities without observing whole history."""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Annotated, Any, override

from pydantic import Field

from ..core.commands import CommandRunner
from ..core.diagnostics import Diagnostic
from ..core.issue_profile import IssueProfile
from ..core.model import PullRequest
from ..core.observation_errors import QUERY_OBSERVATION_FAILURES
from ..core.pydantic import WireModel
from ..github.authentication import explain_authentication_failure, github_host
from ..github.github import (
    AUTHENTICATION,
    DEFAULT_REFRESH_BUDGET,
    NOT_FOUND,
    RATE_LIMIT_SELECTION,
    GitHubGateway,
    GitHubRequestError,
    GraphQLVariables,
    LatestRateLimit,
    RefreshBudget,
    RefreshMeter,
    graphql_failure,
    pause_diagnostics,
    rate_limit_diagnostics,
    run_gh,
)
from ..github.github_wire import (
    ISSUE_NODE_FIELDS,
    PULL_REQUEST_FIELDS,
    Identity,
    Repository,
    SearchConnection,
)
from ..issues.github_issues import (
    GitHubIssuesSource,
    graphql_issue_activity,
    label_colors,
    normalize_github_issue,
    open_blockers,
)
from ..issues.github_pull_requests import (
    GitHubPullRequestsSource,
    normalize_github_pull_request,
)
from ..project.project_config import (
    PROJECT_CONFIG_NAME,
    PULL_REQUEST_SOURCE_KEY,
    ProjectConfig,
    load_project_config,
)
from .cached_source import CachedQuerySource
from .pages import (
    PAGED_KINDS,
    AuxiliaryObservation,
    Continuation,
    InvalidContinuation,
    ProjectTotals,
    QueryPage,
    QueryRequest,
    ResolvedIssue,
    ResourceKind,
    SourceContext,
    SourceEnumeration,
    context_fingerprint,
    cursor_digest,
    encode_continuation,
)

_COLUMN_SORTS = {"created": "created", "last_action": "updated", "comments": "comments"}

# The Repository and principal a response answers for. Every query selects
# them beside its own data, so the context is verified in the response rather
# than observed by a request of its own (ADR 0055).
_CONTEXT_FIELDS = """repository: node(id: $repositoryId) { ... on Repository { id nameWithOwner } }
  viewer { id }"""
_CONTEXT = f"""query DashpotQueryContext($repositoryId: ID!) {{
  {RATE_LIMIT_SELECTION}
  {_CONTEXT_FIELDS}
}}"""
_PR_FIELDS = (
    " ".join(PULL_REQUEST_FIELDS[:9]) + "\n" + " ".join(PULL_REQUEST_FIELDS[9:])
)


def _search_query(kind: ResourceKind) -> str:
    """One kind's Query Page request, which also counts its Project Totals.

    The counts select the Repository node the context is verified on, so they
    cost nothing beyond the search (ADR 0057).
    """
    field = "issues" if kind == "issues" else "pullRequests"
    closed = "CLOSED" if kind == "issues" else "CLOSED, MERGED"
    return f"""query DashpotQueryPage($repositoryId: ID!, $searchQuery: String!, $size: Int!, $cursor: String) {{
  {RATE_LIMIT_SELECTION}
  {_CONTEXT_FIELDS}
  totals: node(id: $repositoryId) {{ ... on Repository {{
    opened: {field}(states: [OPEN]) {{ totalCount }}
    closed: {field}(states: [{closed}]) {{ totalCount }}
  }} }}
  search(query: $searchQuery, type: ISSUE_ADVANCED, first: $size, after: $cursor) {{
    issueCount nodes {{ __typename ... on Issue {{ id repository {{ id }} }}
      ... on PullRequest {{ {_PR_FIELDS} repository {{ id }} }} }}
    pageInfo {{ hasNextPage endCursor }}
  }}
}}"""


_SEARCH = {kind: _search_query(kind) for kind in PAGED_KINDS}
_IDENTITIES = f"""query DashpotResolvedIssues($repositoryId: ID!, $ids: [ID!]!) {{
  {RATE_LIMIT_SELECTION}
  {_CONTEXT_FIELDS}
  nodes(ids: $ids) {{ __typename ... on Issue {{ {ISSUE_NODE_FIELDS} }} }}
}}"""


class _Context(WireModel):
    repository: Repository
    viewer: Identity


class _Count(WireModel):
    total_count: Annotated[int, Field(ge=0)]


class _Totals(WireModel):
    opened: _Count
    closed: _Count


def _on_search(error: Mapping[str, Any]) -> bool:
    """Report whether a GraphQL error belongs to the search alone."""
    path = error.get("path")
    return isinstance(path, list) and path[:1] == ["search"]


# What Dashpot reads literally in a search: a quoted value, in which a backslash
# escapes, or an escaped character outside one. An escaped space still ends a
# word. The quantifier is possessive, so an unclosed quote costs one pass.
_LITERAL = re.compile(r'"(?:\\.|[^"\\])*+"|\\\S', re.DOTALL)
# ASCII, since GitHub ends a word at no other whitespace, such as a no-break space.
# Case-sensitive, since GitHub takes ``SORT:`` and ``Sort:`` as ordinary text.
_SORT_QUALIFIER = re.compile(r"(?:^|[\s()])sort:", re.ASCII)


def _mask_literals(query: str) -> str:
    """Replace each literal with a word character, leaving the search's structure.

    An unclosed quote or a trailing backslash is no literal, so it is left.
    """
    return _LITERAL.sub("_", query)


def explicit_sort(query: str) -> bool:
    """Whether a lowercase ``sort:`` starts a word of the search outside quotes."""
    return _SORT_QUALIFIER.search(_mask_literals(query)) is not None


def validate_grouping(text: str) -> None:
    """Keep the submitted expression inside the Repository scope wrapper."""
    structure = _mask_literals(text)
    depth = 0
    for character in structure:
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth < 0:
                break
    if depth != 0 or '"' in structure or structure.endswith("\\"):
        raise GitHubRequestError(
            "github-search-syntax",
            "Close every quote and parenthesis before submitting the search",
        )


def effective_ordering(request: QueryRequest) -> str:
    """Let a submitted provider qualifier own ordering."""
    return "query" if explicit_sort(request.query) else request.ordering


# A blocker's facts beside the identity the Profile keeps: an error reading
# one of them fails the auxiliary facts, never the Issue.
_BLOCKER_AUXILIARY_FIELDS = frozenset({"number", "state", "repository"})


def search_qualifiers(request: QueryRequest, ordering: str) -> str:
    """The search expression after its Repository scope: kind, state, query and sort."""
    expression = f"is:{'issue' if request.kind == 'issues' else 'pr'}"
    if request.state == "ready":
        # GitHub counts only open blockers toward ``is:blocked``.
        expression += " is:open -is:blocked"
    elif request.state != "all":
        expression += f" is:{request.state}"
    if request.query.strip():
        expression += f" ({request.query})"
    if ordering not in {"query", "provider-default"}:
        column, _, direction = ordering.rpartition(":")
        if column not in _COLUMN_SORTS or direction not in {"asc", "desc"}:
            raise ValueError("This column has no exact GitHub source ordering")
        expression += f" sort:{_COLUMN_SORTS[column]}-{direction}"
    return expression


class GitHubQuerySource(CachedQuerySource):
    result_limit = 1000

    def __init__(
        self,
        root: Path,
        config: ProjectConfig,
        *,
        timeout: float = 10,
        runner: CommandRunner = run_gh,
        budget: RefreshBudget = DEFAULT_REFRESH_BUDGET,
        latest_rate_limit: LatestRateLimit | None = None,
    ) -> None:
        """Build the source over gateways that share ``latest_rate_limit``.

        Every gateway behind the source records into it, as do those of every
        other source given the same one, so the warning the source reports is
        the most recent reading any of them received.
        """
        repository_id = self.configured_repository(config)
        super().__init__(
            SourceContext(
                project_id=config.project_id,
                repository_id=repository_id,
                source="github",
                location=github_host(os.environ),
            )
        )
        self.root = root
        self.config = config
        self.latest_rate_limit = latest_rate_limit or LatestRateLimit()
        self.gateway = GitHubGateway(
            root,
            timeout=timeout,
            runner=runner,
            latest_rate_limit=self.latest_rate_limit,
        )
        self.budget = budget
        self._meter: RefreshMeter = budget.start()
        self.profiles = GitHubIssuesSource(
            root,
            project_id=config.project_id,
            repository_id=repository_id,
            timeout=timeout,
            runner=runner,
            budget=budget,
            latest_rate_limit=self.latest_rate_limit,
        )
        self.pull_requests = GitHubPullRequestsSource(
            root,
            repository_id=repository_id,
            timeout=timeout,
            runner=runner,
            budget=budget,
            latest_rate_limit=self.latest_rate_limit,
        )
        self.repository_name = ""
        self._last_context: SourceContext | None = None

    @staticmethod
    def configured_repository(config: ProjectConfig) -> str:
        """The durable id of the GitHub repository the source asks about."""
        return config.repository_id

    @override
    def search_prompt(self, kind: ResourceKind) -> str:
        return "GitHub advanced query (Enter)"

    @override
    def supports_sort(self, request: QueryRequest, column: str) -> bool:
        return column in _COLUMN_SORTS and not explicit_sort(request.query)

    @override
    def source_diagnostics(self) -> tuple[Diagnostic, ...]:
        """Warn while the hour's points run low, and while GitHub queries are paused."""
        latest = self.latest_rate_limit
        return (
            *rate_limit_diagnostics(latest.reading, self.diagnostic_source),
            *pause_diagnostics(latest.pause, self.diagnostic_source),
        )

    @override
    def diagnostic(self, exc: Exception) -> Diagnostic:
        """Report a failure, naming the cause when GitHub authentication failed."""
        reported = super().diagnostic(exc)
        if reported.code != AUTHENTICATION:
            return reported
        return reported.model_copy(
            update={"message": explain_authentication_failure(exc, environ=os.environ)}
        )

    @override
    def request_context(self) -> SourceContext:
        """Start a request under the last observed context and the current configuration.

        Each request restarts the Refresh Budget and re-reads the Project
        configuration, which is local, so an edited configuration is still
        detected on the next refresh.
        """
        self._meter = self.budget.start()
        return (self._last_context or self.context).model_copy(
            update={"configuration": load_project_config(self.root).model_dump_json()}
        )

    @override
    def observe_continuation(self, context: SourceContext) -> SourceContext:
        """Observe Repository and principal identities before interpreting continuation."""
        return self._observe(context)

    @override
    def last_known_context(self) -> SourceContext | None:
        return self._last_context

    def _observe(self, context: SourceContext) -> SourceContext:
        self._meter.next_request("Repository and principal context")
        return self._verify(
            self.gateway.graphql(
                _CONTEXT, {"repositoryId": self.context.repository_id}
            ),
            context,
        )

    def _verify(
        self,
        data: Mapping[str, Any],
        context: SourceContext,
        *,
        principal: str | None = None,
    ) -> SourceContext:
        """Verify the context a response answered for and record it as the last known.

        A response for another Repository is refused. ``principal``, when
        given, is the principal the request was sent under: a response
        answering for another is discarded rather than shown. Records the
        Repository's current name for the next search, and the verified
        context for :meth:`last_known_context`.
        """
        value = _Context.model_validate(
            {"repository": data.get("repository"), "viewer": data.get("viewer")}
        )
        if value.repository.id != self.context.repository_id:
            raise ValueError("GitHub answered a different Repository Identity")
        if principal is not None and value.viewer.id != principal:
            # The refused answer still says whom GitHub now answers for, so a
            # failure is never shown the previous principal's observation.
            self._last_context = context.model_copy(
                update={"principal": value.viewer.id}
            )
            raise ValueError(
                "GitHub answered for a different principal; restart from page one"
            )
        self.repository_name = value.repository.name_with_owner
        observed = context.model_copy(update={"principal": value.viewer.id})
        self._last_context = observed
        return observed

    @override
    def fetch_page(
        self,
        context: SourceContext,
        request: QueryRequest,
        token: Continuation | None,
        attempted: str,
        count_totals: Callable[[ProjectTotals], None],
    ) -> QueryPage:
        """Complete exactly one provider page and preserve its search ordering.

        An error inside the search's results leaves the rest of the answer
        usable, so the Project Totals it carries are counted before the error
        fails the page.
        """
        if context.configuration != self.config.model_dump_json():
            raise ValueError(
                "Project source configuration changed; reopen the dashboard"
            )
        validate_grouping(request.query)
        ordering = effective_ordering(request)
        qualifiers = search_qualifiers(request, ordering)
        offset = token.offset if token else 0
        if offset >= 1000:
            raise InvalidContinuation(
                "GitHub search exposes only the first 1,000 results; narrow the query"
            )
        meter = self._meter
        variables: GraphQLVariables = {
            "repositoryId": self.context.repository_id,
            "size": min(request.page_size, 1000 - offset),
        }
        if token:
            if (
                not token.provider_cursor
                or not token.trail
                or cursor_digest(token.provider_cursor) != token.trail[-1]
            ):
                raise InvalidContinuation(
                    "Invalid GitHub continuation; restart from page one"
                )
            variables["cursor"] = token.provider_cursor
        elif not self.repository_name:
            # The search names the Repository, so the first page a source asks
            # for learns that name by observing the context first.
            context = self._observe(context)
        data: Mapping[str, Any] = {}
        for _ in range(2):
            name = self.repository_name
            variables["searchQuery"] = f"repo:{name} {qualifiers}"
            meter.next_request("Query Page")
            response = self.gateway.graphql_result(_SEARCH[request.kind], variables)
            data, errors = response.data, response.errors
            if not all(_on_search(error) for error in errors):
                raise graphql_failure(errors)
            # A continuation was sent under a context observed just before;
            # page one takes its principal from the response itself.
            context = self._verify(
                data, context, principal=context.principal if token else None
            )
            count_totals(self._counted_totals(data, context, request.kind, attempted))
            if self.repository_name == name:
                if errors:
                    raise graphql_failure(errors)
                break
            if token:
                raise InvalidContinuation(
                    "The Repository was renamed; restart from page one"
                )
        else:
            raise ValueError("GitHub reported the Repository renamed during one page")
        connection = SearchConnection.model_validate(data.get("search"))
        issues: list[IssueProfile] = []
        prs: list[PullRequest] = []
        auxiliary: dict[str, AuxiliaryObservation] = {}
        ids: list[str] = []
        for raw in connection.nodes:
            expected = "Issue" if request.kind == "issues" else "PullRequest"
            if (
                raw.get("__typename") != expected
                or Identity.model_validate(raw.get("repository")).id
                != context.repository_id
            ):
                raise ValueError(
                    "GitHub query escaped the configured Repository or resource kind"
                )
            ids.append(Identity.model_validate({"id": raw.get("id")}).id)
            if request.kind == "pull-requests":
                prs.append(
                    normalize_github_pull_request(
                        {
                            key: value
                            for key, value in raw.items()
                            if key not in {"repository", "__typename"}
                        }
                    )
                )
        if len(ids) != len(set(ids)):
            raise ValueError("GitHub returned duplicate Query Page identities")
        if request.kind == "issues":
            outcomes = self._resolve(
                context, ids, attempted, meter, principal=context.principal
            )
            for outcome in outcomes:
                if outcome.outcome != "resolved" or outcome.issue is None:
                    reason = (
                        outcome.diagnostics[0].message
                        if outcome.diagnostics
                        else outcome.outcome
                    )
                    raise ValueError(
                        f"Cannot complete Query Page Issue {outcome.issue_id}: {reason}"
                    )
                issues.append(outcome.issue)
                if outcome.auxiliary:
                    auxiliary[outcome.issue_id] = outcome.auxiliary
        count = len(ids)
        end = offset + count
        if count > request.page_size or (
            not count and connection.page_info.has_next_page
        ):
            raise ValueError("GitHub returned an invalid Query Page length")
        if not connection.page_info.has_next_page and end < min(
            connection.issue_count, 1000
        ):
            raise ValueError("GitHub returned an incomplete Query Page")
        trail = tuple(token.trail) if token else ()
        next_cursor: str | None = None
        continuation = "end"
        if end >= 1000 and (
            connection.issue_count > end or connection.page_info.has_next_page
        ):
            continuation = "provider-limit"
        elif connection.page_info.has_next_page:
            cursor = connection.page_info.end_cursor
            if not cursor or cursor_digest(cursor) in trail:
                raise ValueError(
                    "GitHub repeated or omitted its forward cursor; restart from page one"
                )
            next_cursor = encode_continuation(
                Continuation(
                    fingerprint=context_fingerprint(context, request),
                    offset=end,
                    provider_cursor=cursor,
                    trail=(*trail, cursor_digest(cursor)),
                )
            )
            continuation = "more"
        return QueryPage(
            context=context,
            request=request,
            effective_ordering=ordering,
            status="fresh",
            attempted_at=attempted,
            last_good_at=attempted,
            issues=issues,
            pull_requests=prs,
            auxiliary=auxiliary,
            returned_count=count,
            matched_count=connection.issue_count,
            next_cursor=next_cursor,
            continuation=continuation,
            result_limit=1000,
        )

    @staticmethod
    def _counted_totals(
        data: Mapping[str, Any],
        context: SourceContext,
        kind: ResourceKind,
        attempted: str,
    ) -> ProjectTotals:
        """Read the lifecycle totals a verified Query Page answer carries."""
        counts = _Totals.model_validate(data.get("totals"))
        return ProjectTotals(
            context=context,
            kind=kind,
            open_count=counts.opened.total_count,
            closed_count=counts.closed.total_count,
            status="fresh",
            attempted_at=attempted,
            last_good_at=attempted,
        )

    @override
    def fetch_identities(
        self, context: SourceContext, identities: Sequence[str], attempted: str
    ) -> tuple[ResolvedIssue, ...]:
        """Resolve only the requested identities under a bounded request budget."""
        return self._resolve(context, identities, attempted, self._meter)

    def _resolve(
        self,
        context: SourceContext,
        identities: Sequence[str],
        attempted: str,
        meter: RefreshMeter,
        *,
        principal: str | None = None,
    ) -> tuple[ResolvedIssue, ...]:
        """Resolve identities in batches that all answer for one principal.

        ``principal`` is the one a Query Page's search already answered for;
        without it, the first batch's answer supplies the principal and every
        later batch must match it.
        """
        expected = principal
        results: list[ResolvedIssue] = []
        completed: dict[str, Mapping[str, Any]] = {}
        for start in range(0, len(identities), 24):
            batch = identities[start : start + 24]
            try:
                meter.next_request(f"{start} resolved Issues")
                response = self.gateway.graphql_result(
                    _IDENTITIES,
                    {"repositoryId": self.context.repository_id, "ids": list(batch)},
                )
                data, errors = response.data, response.errors
                context = self._verify(data, context, principal=expected)
                expected = context.principal
                attributed: dict[int, list[Mapping[str, Any]]] = {}
                for error in errors:
                    path = error.get("path")
                    if (
                        not isinstance(path, list)
                        or len(path) < 2
                        or path[0] != "nodes"
                        or type(path[1]) is not int
                        or not 0 <= path[1] < len(batch)
                    ):
                        raise ValueError(
                            "GitHub identity failure cannot be attributed to a requested identity"
                        )
                    attributed.setdefault(path[1], []).append(error)
                nodes = data.get("nodes")
                if not isinstance(nodes, list) or len(nodes) != len(batch):
                    raise ValueError(
                        "GitHub must answer one position per requested identity"
                    )
            except QUERY_OBSERVATION_FAILURES as exc:
                results.extend(
                    ResolvedIssue(
                        context=context,
                        issue_id=identity,
                        outcome="unavailable",
                        status="unavailable",
                        attempted_at=attempted,
                        last_good_at=None,
                        diagnostics=(self.diagnostic(exc),),
                    )
                    for identity in batch
                )
                continue
            for index, (identity, raw) in enumerate(zip(batch, nodes, strict=True)):
                try:
                    auxiliary_failed = False
                    for error in attributed.get(index, []):
                        path = error["path"]
                        if (
                            len(path) == 2
                            and error.get("type") == "NOT_FOUND"
                            and raw is None
                        ):
                            continue
                        if len(path) > 2 and (
                            path[2] in {"comments", "closedByPullRequestsReferences"}
                            or (path[2] == "labels" and path[-1] == "color")
                            or (
                                path[2] == "blockedBy"
                                and len(path) > 5
                                and path[3] == "nodes"
                                and path[5] in _BLOCKER_AUXILIARY_FIELDS
                            )
                        ):
                            auxiliary_failed = True
                            continue
                        raise ValueError(
                            str(error.get("message", "Issue observation failed"))
                        )
                    result = self._resolve_record(
                        context, identity, raw, attempted, meter, completed
                    )
                    if auxiliary_failed and identity in completed:
                        completed[identity] = {
                            **completed[identity],
                            "auxiliaryError": "GitHub could not observe auxiliary Issue facts",
                        }
                except QUERY_OBSERVATION_FAILURES as exc:
                    result = ResolvedIssue(
                        context=context,
                        issue_id=identity,
                        outcome="unavailable",
                        status="unavailable",
                        attempted_at=attempted,
                        last_good_at=None,
                        diagnostics=(self.diagnostic(exc),),
                    )
                results.append(result)
        auxiliary_meter = self.budget.start()
        return tuple(
            result.model_copy(
                update={
                    "auxiliary": self._auxiliary(
                        completed[result.issue_id], attempted, auxiliary_meter
                    )
                }
            )
            if result.issue_id in completed
            else result
            for result in results
        )

    def _resolve_record(
        self,
        context: SourceContext,
        identity: str,
        raw: object,
        attempted: str,
        meter: RefreshMeter,
        completed: dict[str, Mapping[str, Any]],
    ) -> ResolvedIssue:
        if raw is None:
            return ResolvedIssue(
                context=context,
                issue_id=identity,
                status="fresh",
                attempted_at=attempted,
                last_good_at=attempted,
                outcome="not-resolved",
                diagnostics=(
                    Diagnostic(
                        source="github",
                        severity="warning",
                        code="issue-not-resolved",
                        message=f"Issue {identity} is missing or inaccessible",
                    ),
                ),
            )
        if (
            not isinstance(raw, dict)
            or raw.get("id") != identity
            or raw.get("__typename") != "Issue"
        ):
            raise ValueError(
                "GitHub identity response is malformed or answered another resource"
            )
        repository = Repository.model_validate(raw.get("repository"))
        if repository.id != context.repository_id:
            reference = f"{repository.name_with_owner}#{raw['number']}"
            # A sub-issue or blocker in another Repository is an ordinary
            # relationship, so the outcome reports where the Issue is rather
            # than warning that it moved.
            return ResolvedIssue(
                context=context,
                issue_id=identity,
                status="fresh",
                attempted_at=attempted,
                last_good_at=attempted,
                outcome="outside-repository",
                diagnostics=(
                    Diagnostic(
                        source="github",
                        severity="info",
                        code="issue-outside-repository",
                        message=(
                            f"Issue {reference} is outside the configured Repository"
                        ),
                    ),
                ),
                observed_repository_id=repository.id,
                reference=reference,
            )
        complete = self.profiles.complete_nested_connections(raw, meter)
        issue = normalize_github_issue(
            complete, project_id=context.project_id, repository_id=context.repository_id
        )
        completed[identity] = complete
        return ResolvedIssue(
            context=context,
            issue_id=identity,
            status="fresh",
            attempted_at=attempted,
            last_good_at=attempted,
            outcome="resolved",
            issue=issue,
            reference=issue.reference,
        )

    def _auxiliary(
        self, raw: Mapping[str, Any], attempted: str, meter: RefreshMeter
    ) -> AuxiliaryObservation:
        try:
            if "auxiliaryError" in raw:
                raise ValueError(str(raw["auxiliaryError"]))
            # Number ordering is not available on this connection. Complete it
            # deliberately to retain the declared lowest-numbered display subset.
            complete = self.profiles.complete_linked_pull_requests(raw, meter)
            comments = complete.get("comments")
            linked = complete.get("closedByPullRequestsReferences")
            if (
                not isinstance(comments, dict)
                or type(comments.get("totalCount")) is not int
                or comments["totalCount"] < 0
            ):
                raise ValueError("Comment count is unavailable")
            if (
                not isinstance(linked, dict)
                or type(linked.get("totalCount")) is not int
                or not isinstance(linked.get("nodes"), list)
            ):
                raise ValueError("Linked Pull Request observation is unavailable")
            if len(linked["nodes"]) != linked["totalCount"]:
                raise ValueError(
                    "Linked Pull Request display completion is unavailable"
                )
            activity = graphql_issue_activity(complete)
            if len(activity.linked_pull_requests) != min(linked["totalCount"], 20):
                raise ValueError("Linked Pull Request observation is malformed")
            colors = label_colors(complete)
            labels = complete["labels"]["nodes"]
            if len(colors) != len(labels):
                raise ValueError("Label colour observation is unavailable")
            return AuxiliaryObservation(
                status="fresh",
                attempted_at=attempted,
                last_good_at=attempted,
                activity=activity,
                label_colors=colors,
                open_blockers=open_blockers(complete),
            )
        except QUERY_OBSERVATION_FAILURES as exc:
            return AuxiliaryObservation(
                status="unavailable",
                attempted_at=attempted,
                last_good_at=None,
                diagnostics=(self.diagnostic(exc),),
            )

    @override
    def enumerate_source(self, kind: ResourceKind) -> SourceEnumeration:
        """Enumerate complete repository connections with legacy export semantics."""
        if kind == "issues":
            observation = self.profiles.refresh()
            return SourceEnumeration(
                context=self.context,
                kind=kind,
                issues=observation.issues,
                auxiliary={
                    issue.id: AuxiliaryObservation(
                        status=observation.status,
                        attempted_at=observation.attempted_at,
                        last_good_at=observation.last_good_at,
                        activity=observation.issue_activity.get(issue.id),
                        label_colors=observation.label_colors,
                    )
                    for issue in observation.issues
                },
                status=observation.status,
                attempted_at=observation.attempted_at,
                last_good_at=observation.last_good_at,
                diagnostics=tuple(observation.diagnostics),
            )
        pulls = self.pull_requests.refresh()
        return SourceEnumeration(
            context=self.context,
            kind=kind,
            pull_requests=pulls.pull_requests,
            status=pulls.status,
            attempted_at=pulls.attempted_at,
            last_good_at=pulls.last_good_at,
            diagnostics=tuple(pulls.diagnostics),
        )


class GitHubPullRequestsQuerySource(GitHubQuerySource):
    """The Pull Requests of the GitHub repository a Local Markdown Project names.

    Its Diagnostics name the Pull Requests, since the Project's Issues do not
    come from GitHub and are not affected (ADR 0246).
    """

    @staticmethod
    @override
    def configured_repository(config: ProjectConfig) -> str:
        repository_id = config.pull_request_repository_id
        assert repository_id is not None
        return repository_id

    @property
    @override
    def diagnostic_source(self) -> str:
        return self.pull_requests.name

    @override
    def diagnostic(self, exc: Exception) -> Diagnostic:
        """Report a failure, naming the key when its repository was not found."""
        reported = super().diagnostic(exc)
        if isinstance(exc, GitHubRequestError) and len(exc.path) > 1:
            # Something inside the answer was not found, not the repository.
            return reported
        return _explain_missing_repository(reported)

    @override
    def _verify(
        self,
        data: Mapping[str, Any],
        context: SourceContext,
        *,
        principal: str | None = None,
    ) -> SourceContext:
        """Verify the context, first refusing an id that names no Repository.

        GitHub answers an empty object for the id of something else.
        """
        if not data.get("repository"):
            raise GitHubRequestError(
                NOT_FOUND,
                f"GitHub has no repository with the id {self.context.repository_id}",
            )
        return super()._verify(data, context, principal=principal)

    @override
    def enumerate_source(self, kind: ResourceKind) -> SourceEnumeration:
        """Enumerate the Pull Requests, explaining a repository not found alike."""
        found = super().enumerate_source(kind)
        return found.model_copy(
            update={
                "diagnostics": tuple(
                    _explain_missing_repository(diagnostic)
                    for diagnostic in found.diagnostics
                )
            }
        )


def _explain_missing_repository(diagnostic: Diagnostic) -> Diagnostic:
    """Say what a repository not found can mean, and which key named it.

    GitHub answers alike for a repository that is gone and for one it will
    not show this login.
    """
    if diagnostic.code != NOT_FOUND:
        return diagnostic
    return diagnostic.model_copy(
        update={
            "message": (
                f"the repository {PULL_REQUEST_SOURCE_KEY} names in "
                f"{PROJECT_CONFIG_NAME} no longer exists, or this GitHub login "
                f"cannot see it: {diagnostic.message}"
            )
        }
    )

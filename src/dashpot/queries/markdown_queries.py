"""Query a deterministic revision of configured Local Issue documents."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TypeGuard, override

from ..core.diagnostics import Diagnostic
from ..core.issue_profile import IssueProfile
from ..core.model import OpenBlocker, ProjectObservation
from ..issues.issue_sources import IssueSourceRefreshError
from ..issues.lifecycle import collection_open_blockers, in_lifecycle
from ..issues.local_markdown_issues import LocalMarkdownIssuesSource
from ..issues.ordering import IssueSortColumn, is_issue_sort_column, sort_issues
from ..issues.search import IssueSearchField, matches_issue_search, parse_search
from ..project.project_config import (
    PROJECT_CONFIG_NAME,
    PULL_REQUEST_SOURCE_KEY,
    LocalMarkdownIssueSourceConfig,
    ProjectConfig,
    load_project_config,
    require_local_issues,
)
from .cached_source import CachedQuerySource
from .pages import (
    AuxiliaryObservation,
    Continuation,
    InvalidContinuation,
    PageObservation,
    ProjectTotals,
    QueryPage,
    QueryRequest,
    ResolvedIssue,
    ResourceKind,
    SourceContext,
    SourceEnumeration,
    context_fingerprint,
    encode_continuation,
)

# A Local Markdown Project need not name a Pull Request Source: a fact of its
# configuration, not a fault, which every Pull Request observation reports the
# same way.
PULL_REQUESTS_NOT_CONFIGURED = Diagnostic(
    source="pull-requests",
    severity="info",
    code="pull-requests-not-configured",
    message=(
        f"Pull Requests are not configured: {PROJECT_CONFIG_NAME} has no "
        f"{PULL_REQUEST_SOURCE_KEY}"
    ),
)


def is_local_sort_column(column: str) -> TypeGuard[IssueSortColumn]:
    """Tell whether Local Issues can be ordered by a column.

    They keep no comments, so an ordering by them would order by nothing.
    """
    return is_issue_sort_column(column) and column != "comments"


def pull_requests_not_configured(page: QueryPage) -> bool:
    """Tell whether a Pull Request page is empty because its Project names no source."""
    return PULL_REQUESTS_NOT_CONFIGURED in page.diagnostics


class MarkdownQuerySource(CachedQuerySource):
    """Query the Local Issues of one checkout.

    ``root`` is the checkout ``local_issue_checkout`` finds. Every request reads
    the configuration there, never that of the Worktree the dashboard is in.
    """

    def __init__(self, root: Path, config: ProjectConfig) -> None:
        assert isinstance(config.issue_source, LocalMarkdownIssueSourceConfig)
        self.root = root.resolve()
        self.config = config
        self.path = (self.root / config.issue_source.path).resolve()
        self.records: tuple[IssueProfile, ...] = ()
        # The configuration the source was built with, and the one its file
        # held when last read.
        self.built_configuration = self.read_configuration = config.model_dump_json()
        self.issue_source = LocalMarkdownIssuesSource(
            self.root,
            project_id=config.project_id,
            issues_path=Path(config.issue_source.path),
        )
        super().__init__(
            SourceContext(
                project_id=config.project_id,
                repository_id=config.repository_id,
                source="local-markdown",
                location=str(self.path),
            )
        )

    @override
    def search_prompt(self, kind: ResourceKind) -> str | None:
        """Offer a search of the Local Issues, which are all the source holds."""
        return "Local text search (Enter)" if kind == "issues" else None

    @override
    def supports_sort(self, request: QueryRequest, column: str) -> bool:
        return is_local_sort_column(column) and parse_search(request.query).sort is None

    @override
    def query_page(self, request: QueryRequest) -> PageObservation:
        """Answer an Issue query, or a Pull Request one as not configured.

        A Pull Request query reads no Local Issue: there is nothing it could
        answer, so its page and totals are unavailable at once, reporting
        the configuration as the export path does rather than as a failure.
        """
        if request.kind == "issues":
            return super().query_page(request)
        attempted = self.clock()
        return PageObservation(
            QueryPage(
                context=self.context,
                request=request,
                effective_ordering=request.ordering,
                status="unavailable",
                attempted_at=attempted,
                last_good_at=None,
                diagnostics=(PULL_REQUESTS_NOT_CONFIGURED,),
                returned_count=0,
                matched_count=None,
                next_cursor=None,
                continuation="unavailable",
                result_limit=None,
            ),
            ProjectTotals(
                context=self.context,
                kind=request.kind,
                open_count=None,
                closed_count=None,
                status="unavailable",
                attempted_at=attempted,
                last_good_at=None,
                diagnostics=(PULL_REQUESTS_NOT_CONFIGURED,),
            ),
        )

    @override
    def request_context(self) -> SourceContext:
        """Read the documents once for both the revision and complete Profiles.

        The Issue Source reads them, so a refused collection fails here
        with the same Diagnostic code an export reports for it. The
        configuration is read before them, so that such a failure still knows
        whether it changed.
        """
        self._read_configuration()
        try:
            documents = self.issue_source.read_documents()
        except IssueSourceRefreshError:
            # The path it was built with can be missing because another is
            # configured now, which is then what to say.
            self._refuse_another_configuration()
            raise
        digest = hashlib.sha256()
        for document in documents:
            for part in (document.path.encode(), document.content):
                digest.update(len(part).to_bytes(8, "big"))
                digest.update(part)
        self.records = tuple(document.issue for document in documents)
        return self.context.model_copy(
            update={
                "revision": digest.hexdigest(),
                "configuration": self.read_configuration,
            }
        )

    def _read_configuration(self) -> None:
        """Read the configuration again, refusing one that declares no Local Issues here."""
        declared = load_project_config(self.root)
        self.read_configuration = declared.model_dump_json()
        require_local_issues(declared, self.root, self.config.project_id)

    def _refuse_another_configuration(self) -> None:
        """Refuse Issues read under a configuration the source was not built with."""
        if self.read_configuration != self.built_configuration:
            raise ValueError(
                "Project source configuration changed; reopen the dashboard"
            )

    @override
    def last_known_context(self) -> SourceContext | None:
        """The one context the source ever reads Issues under, whatever their revision.

        ``None`` while the Project names another configuration: what was read
        under the one the source was built with is then never shown as stale.
        """
        if self.read_configuration != self.built_configuration:
            return None
        return self.context.model_copy(
            update={"configuration": self.built_configuration}
        )

    @override
    def fetch_page(
        self,
        context: SourceContext,
        request: QueryRequest,
        token: Continuation | None,
        attempted: str,
        count_totals: Callable[[ProjectTotals], None],
    ) -> QueryPage:
        """Filter and order the local collection before selecting a page.

        The Project Totals count the complete collection before the search is
        interpreted, so a search the source refuses still reports them.
        """
        self._refuse_another_configuration()
        opened = sum(issue.state == "open" for issue in self.records)
        count_totals(
            ProjectTotals(
                context=context,
                kind=request.kind,
                open_count=opened,
                closed_count=len(self.records) - opened,
                status="fresh",
                attempted_at=attempted,
                last_good_at=attempted,
            )
        )
        project = ProjectObservation(
            project_id=context.project_id,
            repository_id=context.repository_id,
            display_label=self.config.display_label,
            workspaces=(),
            anchors=(str(self.root),),
            primary_anchor=str(self.root),
            status="fresh",
            elapsed_ms=0,
            snapshot=None,
            diagnostics=(),
        )
        parsed = parse_search(request.query)
        # A quote still being typed is searched as typed; only a qualifier
        # the local search cannot answer fails the page.
        if parsed.refusals:
            raise ValueError("; ".join(parsed.refusals))
        terms = tuple(term.casefold() for term in parsed.terms)
        open_blockers = collection_open_blockers(self.records)
        records = [
            issue
            for issue in self.records
            if in_lifecycle(issue, request.state, open_blockers)
            and matches_issue_search(issue, project, frozenset(IssueSearchField), terms)
        ]
        ordering = (
            "last_action:desc"
            if request.ordering == "provider-default"
            else request.ordering
        )
        if parsed.sort:
            column = "created" if parsed.sort.field == "created" else "last_action"
            ordering = column + (":desc" if parsed.sort.descending else ":asc")
        if ordering != "provider-default":
            column, _, direction = ordering.rpartition(":")
            if not is_local_sort_column(column) or direction not in {"asc", "desc"}:
                raise ValueError("Unsupported local column ordering")
            records = sort_issues(
                records, project, column, descending=direction == "desc"
            )
        offset = token.offset if token else 0
        if token and offset >= len(records):
            raise InvalidContinuation(
                "Local continuation is outside the query result; restart from page one"
            )
        page = records[offset : offset + request.page_size]
        end = offset + len(page)
        next_cursor = (
            encode_continuation(
                Continuation(
                    fingerprint=context_fingerprint(context, request), offset=end
                )
            )
            if end < len(records)
            else None
        )
        return QueryPage(
            context=context,
            request=request,
            effective_ordering="path-asc"
            if ordering == "provider-default"
            else ordering,
            status="fresh",
            attempted_at=attempted,
            last_good_at=attempted,
            issues=page,
            auxiliary={
                issue.id: _auxiliary(open_blockers[issue.id], attempted)
                for issue in page
            },
            returned_count=len(page),
            matched_count=len(records),
            next_cursor=next_cursor,
            continuation="more" if next_cursor else "end",
            result_limit=None,
        )

    @override
    def fetch_identities(
        self, context: SourceContext, identities: Sequence[str], attempted: str
    ) -> tuple[ResolvedIssue, ...]:
        """Resolve opaque identities independently of local page membership.

        Each Issue carries its Open Blockers, as it does on a page.
        """
        records = {issue.id: issue for issue in self.records}
        open_blockers = collection_open_blockers(self.records)
        return tuple(
            ResolvedIssue(
                context=context,
                issue_id=identity,
                issue=records.get(identity),
                auxiliary=_auxiliary(open_blockers[identity], attempted)
                if identity in records
                else None,
                outcome="resolved" if identity in records else "not-resolved",
                status="fresh",
                attempted_at=attempted,
                last_good_at=attempted,
            )
            for identity in identities
        )

    @override
    def enumerate_source(self, kind: ResourceKind) -> SourceEnumeration:
        """Publish complete local exports with their existing last-good semantics."""
        if kind != "issues":
            return SourceEnumeration(
                context=self.context,
                kind=kind,
                status="unavailable",
                attempted_at=self.clock(),
                last_good_at=None,
                diagnostics=(PULL_REQUESTS_NOT_CONFIGURED,),
            )
        self._read_configuration()
        observation = self.issue_source.refresh()
        return SourceEnumeration(
            context=self.context,
            kind=kind,
            issues=observation.issues,
            status=observation.status,
            attempted_at=observation.attempted_at,
            last_good_at=observation.last_good_at,
            diagnostics=tuple(
                Diagnostic(
                    source=d.source, severity=d.severity, code=d.code, message=d.message
                )
                for d in observation.diagnostics
            ),
        )


def _auxiliary(
    open_blockers: Sequence[OpenBlocker], attempted: str
) -> AuxiliaryObservation:
    """The one fact Local Issue files answer beside a Profile: its Open Blockers."""
    return AuxiliaryObservation(
        status="fresh",
        attempted_at=attempted,
        last_good_at=attempted,
        open_blockers=open_blockers,
    )

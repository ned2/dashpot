"""Read the Project configuration tracked at a Worktree's root."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any, Literal
from warnings import deprecated

from pydantic import (
    AfterValidator,
    Field,
    FiniteFloat,
    ValidationError,
    model_validator,
)

from ..core.errors import DashpotError
from ..core.git import Git
from ..core.pydantic import (
    ConfigModel,
    NonBlankString,
    repository_relative,
    translate_validation_error,
)
from ..core.state_paths import PROJECT_CONFIG_PATH
from ..core.worktree_paths import main_working_tree

# The configuration's path as text, for a message or a path within a commit.
PROJECT_CONFIG_NAME = PROJECT_CONFIG_PATH.as_posix()
DEFAULT_RECONCILIATION_SECONDS = 300.0
# The key naming where a Project with Local Markdown Issues has its Pull Requests.
PULL_REQUEST_SOURCE_KEY = "pullRequestSource"


class ProjectConfigError(DashpotError):
    """A Project configuration that is missing, unreadable, or does not validate."""


class GitHubIssueSourceConfig(ConfigModel):
    """Issues come from the GitHub repository at the Worktree's origin."""

    kind: Literal["github"]
    # Retired with Reconciliation (ADR 0033): still parsed, never read, so a
    # config written for an earlier alpha keeps loading (ADR 0034). The
    # deprecation makes "never read" a contract: reading the field warns, and
    # the suite treats a warning as a failure.
    reconciliation_seconds: Annotated[
        FiniteFloat,
        Field(
            gt=0,
            deprecated=deprecated(
                "reconciliationSeconds is retired with Reconciliation (ADR 0033); "
                "Dashpot parses it for compatibility and never reads it."
            ),
        ),
    ] = DEFAULT_RECONCILIATION_SECONDS


class LocalMarkdownIssueSourceConfig(ConfigModel):
    """Issues come from Markdown files under a repository-relative path."""

    kind: Literal["markdown"]
    path: Annotated[NonBlankString, AfterValidator(repository_relative)]


IssueSourceConfig = Annotated[
    GitHubIssueSourceConfig | LocalMarkdownIssueSourceConfig,
    Field(discriminator="kind"),
]


def _durable_repository_id(value: str) -> str:
    """Refuse ``OWNER/NAME``, which can come to name another repository."""
    if "/" in value:
        raise ValueError(
            "must be GitHub's durable repository id, not OWNER/NAME; "
            "'gh api repos/OWNER/NAME --jq .node_id' prints it"
        )
    return value


class GitHubPullRequestSourceConfig(ConfigModel):
    """Pull Requests come from the GitHub repository with this durable id."""

    kind: Literal["github"]
    repository_id: Annotated[NonBlankString, AfterValidator(_durable_repository_id)]


class ProjectConfig(ConfigModel):
    """What ``.dashpot/config.json`` declares about one Project."""

    project_id: NonBlankString
    display_label: NonBlankString
    repository_id: NonBlankString
    issue_source: IssueSourceConfig
    pull_request_source: GitHubPullRequestSourceConfig | None = None

    @model_validator(mode="after")
    def refuse_a_null_pull_request_source(self) -> ProjectConfig:
        """Refuse ``null``: a Project that names no repository leaves the key out."""
        if (
            self.pull_request_source is None
            and "pull_request_source" in self.model_fields_set
        ):
            raise ValueError(
                f"{PULL_REQUEST_SOURCE_KEY} must be an object, or be left out"
            )
        return self

    @model_validator(mode="after")
    def refuse_a_second_repository(self) -> ProjectConfig:
        """Refuse a Pull Request Source where the Issue Source already gives one."""
        if self.pull_request_source is not None and isinstance(
            self.issue_source, GitHubIssueSourceConfig
        ):
            raise ValueError(
                f"{PULL_REQUEST_SOURCE_KEY} is only for a Project with Local "
                "Markdown Issues; a GitHub Project's Pull Requests come from the "
                "repository its repositoryId names"
            )
        return self

    @property
    def pull_request_repository_id(self) -> str | None:
        """The GitHub repository the Project's Pull Requests are in, if it has one."""
        if isinstance(self.issue_source, GitHubIssueSourceConfig):
            return self.repository_id
        if self.pull_request_source is not None:
            return self.pull_request_source.repository_id
        return None


_FIELD_ORDER = (
    "projectId",
    "displayLabel",
    "repositoryId",
    "issueSource",
    PULL_REQUEST_SOURCE_KEY,
)


def load_project_config(root: Path) -> ProjectConfig:
    """Read the Project configuration tracked at a Worktree's root."""
    path = root / PROJECT_CONFIG_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ProjectConfigError(f"Project configuration not found: {path}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise ProjectConfigError(
            f"cannot read Project configuration {path}: {exc}"
        ) from exc
    return parse_project_config(text, path)


def declared_project_id(root: Path) -> str | None:
    """The Project Identity the configuration at a Worktree's root declares, if it reads.

    Every failure to read or validate it is a ``ProjectConfigError``, and
    none is raised here: the identity only names a Project in a record, and
    the command recording it has already done what it did.
    """
    try:
        return load_project_config(root).project_id
    except ProjectConfigError:
        return None


def parse_project_config(text: str, path: Path) -> ProjectConfig:
    """Validate Project configuration text; ``path`` names it in diagnostics."""
    try:
        raw: Any = json.loads(text)
    # JSON nested too deeply to decode raises ``RecursionError``: as
    # unreadable as malformed JSON, and refused as such.
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ProjectConfigError(
            f"cannot read Project configuration {path}: {exc}"
        ) from exc
    if not isinstance(raw, dict):
        raise ProjectConfigError(f"{path} must contain a JSON object")
    try:
        config = ProjectConfig.model_validate(raw)
    except ValidationError as exc:
        message = translate_validation_error(
            exc,
            root="",
            field_order=_FIELD_ORDER,
            union_tags=frozenset({"github", "markdown"}),
            union_message="kind must be 'github' or 'markdown'",
        )
        raise ProjectConfigError(f"{path} {message.lstrip()}") from exc
    return config


def local_issue_checkout(root: Path, git: Git) -> Path:
    """The checkout whose files are the Local Issues of the Project at ``root``.

    A Repository has one copy, in its main working tree, which every Worktree
    reads. Only where Git can name no main working tree does a Worktree read
    its own files. Every reader asks here
    ([ADR 0259](../../../docs/adr/0259-read-local-issues-from-the-main-working-tree.md)).
    """
    return main_working_tree(root, git) or root


def require_local_issues(
    config: ProjectConfig, checkout: Path, project_id: str
) -> LocalMarkdownIssueSourceConfig:
    """The Local Issues the configuration at ``checkout`` declares for a Project.

    Refused where it declares none: the main working tree can be on a Branch
    that configures another Project, or takes its Issues from GitHub.
    """
    source = config.issue_source
    if config.project_id != project_id or not isinstance(
        source, LocalMarkdownIssueSourceConfig
    ):
        raise ProjectConfigError(
            f"Local Issues are read from {checkout}, whose {PROJECT_CONFIG_NAME} "
            f"declares none for the Project {project_id}"
        )
    return source

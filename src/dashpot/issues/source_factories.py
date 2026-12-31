"""Build the Issue Source a Project's configuration declares.

Issue resolution builds its source here, and the coordinator checks here
that the Repository Anchor can serve the configured source, so a configured
kind is interpreted the same way at every seam and neither imports the
other.
"""

from __future__ import annotations

from pathlib import Path

from ..core.errors import DashpotError
from ..core.git import Git
from ..github.github_repository import github_repo_from_remote
from ..project.project_config import (
    GitHubIssueSourceConfig,
    LocalMarkdownIssueSourceConfig,
    ProjectConfig,
    load_project_config,
    local_issue_checkout,
    require_local_issues,
)
from .issue_sources import IssueSource


class IssueSourceError(DashpotError):
    """A configured Issue Source the Repository Anchor cannot serve."""


def check_issue_source(
    root: Path, config: ProjectConfig, *, git: Git | None = None
) -> None:
    """Refuse a configured Issue Source the Repository Anchor cannot serve.

    A GitHub Issue Source needs a GitHub origin remote. ``git`` reuses a
    caller's adapter for that check instead of probing again.
    """
    if isinstance(
        config.issue_source, GitHubIssueSourceConfig
    ) and not github_repo_from_remote(root, git):
        raise IssueSourceError(
            "A GitHub Issue Source requires the Repository Anchor to have "
            "a GitHub origin remote"
        )


def build_issue_source(
    root: Path,
    config: ProjectConfig,
    *,
    timeout: float,
    git: Git | None = None,
) -> IssueSource:
    """Build the Issue Source the Project's configuration declares.

    ``git`` reuses a caller's adapter, for the origin-remote check and to find
    the checkout Local Issues are read from. Each kind's module loads when it
    is the one configured.
    """
    check_issue_source(root, config, git=git)
    if isinstance(config.issue_source, GitHubIssueSourceConfig):
        from .github_issues import GitHubIssuesSource

        return GitHubIssuesSource(
            root,
            project_id=config.project_id,
            repository_id=config.repository_id,
            timeout=timeout,
        )
    if isinstance(config.issue_source, LocalMarkdownIssueSourceConfig):
        from .local_markdown_issues import LocalMarkdownIssuesSource

        adapter = git if git is not None else Git(root, timeout)
        checkout = local_issue_checkout(root, adapter)
        # Which files are the Issues is read where the files are.
        declared = config if checkout == root else load_project_config(checkout)
        return LocalMarkdownIssuesSource(
            checkout,
            project_id=config.project_id,
            issues_path=Path(
                require_local_issues(declared, checkout, config.project_id).path
            ),
        )
    raise RuntimeError(  # pragma: no cover - exhaustive guard for future kinds.
        "unsupported configured Issue Source"
    )

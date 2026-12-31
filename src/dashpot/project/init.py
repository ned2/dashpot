"""Write a new Project configuration into the current Repository."""

from __future__ import annotations

import uuid
from contextlib import suppress
from pathlib import Path

from pydantic import ValidationError

from ..core.commands import CommandRunner
from ..core.errors import DashpotError, failure_text
from ..core.git import Git, GitError
from ..core.pydantic import describe_validation_error
from ..core.state_paths import PROJECT_CONFIG_PATH
from ..core.worktree_paths import worktree_root
from ..github.github import run_gh
from ..github.github_repository import (
    github_repo_from_remote,
    is_github_reference,
    observe_github_repository_identity,
)
from .project_config import (
    PROJECT_CONFIG_NAME,
    PULL_REQUEST_SOURCE_KEY,
    GitHubIssueSourceConfig,
    IssueSourceConfig,
    LocalMarkdownIssueSourceConfig,
    ProjectConfig,
    local_issue_checkout,
)

# Printed for every Local Markdown Project created without the key: Dashpot does
# not read the remote to guess which of them is on GitHub (ADR 0246).
PULL_REQUEST_SOURCE_HINT = (
    "if its Pull Requests are on GitHub, add "
    f'"{PULL_REQUEST_SOURCE_KEY}": {{"kind": "github", "repositoryId": "ID"}} to '
    f"{PROJECT_CONFIG_NAME}; 'gh api repos/OWNER/NAME --jq .node_id' prints the ID"
)


class InitError(DashpotError):
    """A ``dashpot init`` refused, or whose Project configuration could not be written."""


def initialize_project(
    current: Path,
    *,
    markdown_path: str | None = None,
    pull_requests: str | None = None,
    timeout: float = 10,
    runner: CommandRunner = run_gh,
    git: Git | None = None,
) -> list[str]:
    """Write a new Project configuration and return messages to display.

    ``pull_requests`` is the ``OWNER/NAME`` of the GitHub repository a Project
    with Local Markdown Issues has its Pull Requests in, declared by the
    durable id GitHub gives for it. ``git`` answers every Git question;
    ``runner`` runs only ``gh``, which keeps its own seam.
    """
    if pull_requests is not None:
        _check_pull_requests(pull_requests, markdown_path)
    adapter = git if git is not None else Git(current, timeout)
    try:
        root = worktree_root(current, adapter)
    except GitError as exc:
        raise InitError("dashpot init must run inside a Git repository") from exc
    adapter = adapter.at(root)
    config_path = root / PROJECT_CONFIG_PATH
    if config_path.is_file():
        raise InitError(f"already configured: {config_path}")
    declared: dict[str, object] = {}
    issues_checkout = root
    if markdown_path is not None:
        try:
            issue_source: IssueSourceConfig = LocalMarkdownIssueSourceConfig(
                kind="markdown", path=markdown_path
            )
        except ValidationError as exc:
            raise InitError(f"--markdown {describe_validation_error(exc)}") from exc
        issues_checkout = local_issue_checkout(root, adapter)
        repository_id = f"repository:{uuid.uuid4()}"
        display_label = root.name
        if pull_requests is not None:
            pull_request_repository, _ = observe_github_repository_identity(
                root, pull_requests, timeout, runner
            )
            declared[PULL_REQUEST_SOURCE_KEY] = {
                "kind": "github",
                "repositoryId": pull_request_repository,
            }
    elif (reference := github_repo_from_remote(root, adapter)) is not None:
        repository_id, observed_reference = observe_github_repository_identity(
            root, reference, timeout, runner
        )
        display_label = observed_reference.rpartition("/")[2]
        issue_source = GitHubIssueSourceConfig(kind="github")
    else:
        raise InitError(
            f"{root} has no GitHub origin remote; pass --markdown PATH to "
            f"declare a Local Issue Markdown source"
        )
    try:
        # Validated under the file's own keys, so a refusal names the field
        # as the configuration spells it.
        config = ProjectConfig.model_validate(
            {
                "projectId": f"project:{uuid.uuid4()}",
                "displayLabel": display_label,
                "repositoryId": repository_id,
                "issueSource": issue_source,
                **declared,
            }
        )
    except ValidationError as exc:
        raise InitError(
            f"cannot declare this Project: {describe_validation_error(exc)}"
        ) from exc
    # Only the fields init chose are written: a default the loader supplies,
    # such as the retired ``reconciliationSeconds``, stays out of the file.
    text = config.model_dump_json(by_alias=True, exclude_unset=True, indent=2)
    try:
        config_path.parent.mkdir(exist_ok=True)
        config_path.write_text(text + "\n", encoding="utf-8")
    except OSError as exc:
        # A write that failed part-way must not leave a file a second run
        # would take for a configuration; none was there before it.
        with suppress(OSError):
            config_path.unlink(missing_ok=True)
        raise InitError(
            f"cannot write Project configuration {config_path}: {failure_text(exc)}"
        ) from exc
    messages = [f"created {config_path}"]
    elsewhere = f" in {issues_checkout}" if issues_checkout != root else ""
    if elsewhere:
        messages.append(
            f"Local Issues are read from {issues_checkout}, which must have the "
            f"same {PROJECT_CONFIG_NAME}: copy this one there, or replace this "
            "one with the one it has; until then the Project's Issues are "
            "unavailable"
        )
    if markdown_path is not None and not (issues_checkout / markdown_path).exists():
        messages.append(
            f"{markdown_path} does not exist yet{elsewhere}; create it as a "
            "directory of Local Issue Markdown files, or as one such file: until "
            "then the Project's Issues are unavailable"
        )
    if markdown_path is not None and pull_requests is None:
        messages.append(PULL_REQUEST_SOURCE_HINT)
    return messages


def _check_pull_requests(reference: str, markdown_path: str | None) -> None:
    """Refuse a ``--pull-requests`` that no request to GitHub could satisfy."""
    if markdown_path is None:
        raise InitError(
            "--pull-requests is only for a Project with Local Markdown Issues, "
            "declared with --markdown PATH; a GitHub Project's Pull Requests come "
            "from the same repository as its Issues"
        )
    if not is_github_reference(reference):
        raise InitError(
            f"--pull-requests must be OWNER/NAME, naming a GitHub repository, "
            f"not {reference!r}"
        )

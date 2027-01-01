from __future__ import annotations

import errno
import json
import os
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from dashpot.core.commands import CommandError, CommandResult, CommandRunner
from dashpot.core.git import Git, GitError
from dashpot.github.github import GitHubRequestError
from dashpot.project.init import (
    PULL_REQUEST_SOURCE_HINT,
    InitError,
    initialize_project,
)
from dashpot.project.project_config import (
    GitHubIssueSourceConfig,
    GitHubPullRequestSourceConfig,
    LocalMarkdownIssueSourceConfig,
    ProjectConfig,
    load_project_config,
)
from factories import git, init_repository


def gh_runner(payload: dict[str, Any]) -> tuple[list[list[str]], CommandRunner]:
    calls: list[list[str]] = []

    def runner(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        calls.append(list(args))
        return CommandResult(list(args), 0, json.dumps(payload), "")

    return calls, runner


def load_config(root: Path, *declared: str) -> ProjectConfig:
    """Read what init wrote the way every reader does, and check its keys."""
    raw = json.loads((root / ".dashpot" / "config.json").read_text())
    # Only the fields init chose: no default the loader supplies, such as the
    # retired reconciliationSeconds, is written into the file.
    assert set(raw) == {
        "projectId",
        "displayLabel",
        "repositoryId",
        "issueSource",
        *declared,
    }
    return load_project_config(root)


def test_github_origin_initializes_with_resolved_identity(tmp_path: Path) -> None:
    root = init_repository(
        tmp_path / "repo", origin="https://github.com/ned2/dashpot.git"
    )
    calls, runner = gh_runner({"node_id": "R_dashpot", "full_name": "ned2/dashpot"})

    messages = initialize_project(root, runner=runner)

    config = load_config(root)
    assert config.repository_id == "R_dashpot"
    assert config.display_label == "dashpot"
    assert config.issue_source == GitHubIssueSourceConfig(kind="github")
    assert config.project_id.startswith("project:")
    assert ["gh", "api", "repos/ned2/dashpot"] in calls
    assert messages[0] == f"created {root / '.dashpot' / 'config.json'}"


@pytest.mark.parametrize(
    "origin",
    ["https://github.com/ned2/dashpot/", "ssh://git@github.com:22/ned2/dashpot.git"],
)
def test_github_origin_with_a_trailing_slash_or_a_port_initializes(
    tmp_path: Path, origin: str
) -> None:
    root = init_repository(tmp_path / "repo", origin=origin)
    calls, runner = gh_runner({"node_id": "R_dashpot", "full_name": "ned2/dashpot"})

    initialize_project(root, runner=runner)

    assert load_config(root).repository_id == "R_dashpot"
    assert ["gh", "api", "repos/ned2/dashpot"] in calls


def test_look_alike_host_is_no_github_origin(tmp_path: Path) -> None:
    # A host merely ending in github.com must not bind the Project to the
    # github.com repository that happens to share the owner and name.
    root = init_repository(
        tmp_path / "repo", origin="https://notgithub.com/ned2/dashpot"
    )
    calls, runner = gh_runner({"node_id": "R_dashpot", "full_name": "ned2/dashpot"})

    with pytest.raises(InitError, match="no GitHub origin remote"):
        initialize_project(root, runner=runner)

    assert calls == []
    assert not (root / ".dashpot").exists()


def test_markdown_initializes_without_github(git_repository: Path) -> None:
    root = git_repository

    initialize_project(root, markdown_path="issues")

    config = load_config(root)
    assert config.repository_id.startswith("repository:")
    assert config.display_label == "repo"
    assert config.issue_source == LocalMarkdownIssueSourceConfig(
        kind="markdown", path="issues"
    )


def test_markdown_takes_precedence_over_github_origin(tmp_path: Path) -> None:
    root = init_repository(
        tmp_path / "repo", origin="https://github.com/ned2/dashpot.git"
    )
    calls, runner = gh_runner({})

    initialize_project(root, markdown_path="issues", runner=runner)

    assert load_config(root).issue_source.kind == "markdown"
    assert not [call for call in calls if call[0] == "gh"]


@pytest.mark.parametrize(
    "origin", [None, "https://github.com/ned2/dashpot.git", "https://example.com/a/b"]
)
def test_markdown_says_how_to_add_pull_requests_whatever_the_remote(
    tmp_path: Path, origin: str | None
) -> None:
    root = init_repository(tmp_path / "repo", origin=origin)
    calls, runner = gh_runner({"node_id": "R_dashpot", "full_name": "ned2/dashpot"})

    (root / "issues").mkdir()
    messages = initialize_project(root, markdown_path="issues", runner=runner)

    # The remote is no evidence that the Project's Pull Requests are there.
    assert messages[1:] == [PULL_REQUEST_SOURCE_HINT]
    assert load_config(root).pull_request_source is None
    assert calls == []

    # What the line says to add is what the configuration accepts.
    path = root / ".dashpot" / "config.json"
    example = re.search(r'"pullRequestSource": (\{.*?\})', PULL_REQUEST_SOURCE_HINT)
    assert example is not None
    raw = json.loads(path.read_text())
    path.write_text(json.dumps(raw | {"pullRequestSource": json.loads(example[1])}))
    assert load_project_config(root).pull_request_repository_id == "ID"


def test_pull_requests_are_declared_by_the_durable_id_github_gives(
    git_repository: Path,
) -> None:
    calls, runner = gh_runner({"node_id": "R_dashpot", "full_name": "ned2/dashpot"})

    (git_repository / "issues").mkdir()
    messages = initialize_project(
        git_repository,
        markdown_path="issues",
        pull_requests="ned2/dashpot",
        runner=runner,
    )

    config = load_config(git_repository, "pullRequestSource")
    assert config.pull_request_source == GitHubPullRequestSourceConfig(
        kind="github", repository_id="R_dashpot"
    )
    # The Project keeps an identity of its own.
    assert config.repository_id.startswith("repository:")
    assert config.issue_source.kind == "markdown"
    assert calls == [["gh", "api", "repos/ned2/dashpot"]]
    assert messages == [f"created {git_repository / '.dashpot' / 'config.json'}"]


@pytest.mark.parametrize(
    ("markdown_path", "reference", "message"),
    [
        (None, "ned2/dashpot", "--pull-requests is only for a Project with Local"),
        ("issues", "dashpot", "--pull-requests must be OWNER/NAME"),
        ("issues", "https://github.com/ned2/dashpot", "must be OWNER/NAME"),
    ],
)
def test_pull_requests_no_request_could_resolve_are_refused_before_asking(
    tmp_path: Path, markdown_path: str | None, reference: str, message: str
) -> None:
    root = init_repository(
        tmp_path / "repo", origin="https://github.com/ned2/dashpot.git"
    )
    calls, runner = gh_runner({"node_id": "R_dashpot", "full_name": "ned2/dashpot"})

    with pytest.raises(InitError, match=message):
        initialize_project(
            root, markdown_path=markdown_path, pull_requests=reference, runner=runner
        )

    assert calls == []
    assert not (root / ".dashpot").exists()


def test_pull_requests_github_cannot_resolve_leave_no_configuration(
    git_repository: Path,
) -> None:
    def runner(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        return CommandResult(list(args), 1, "", "gh: Not Found")

    with pytest.raises(
        GitHubRequestError, match="cannot resolve GitHub repository ned2/gone"
    ):
        initialize_project(
            git_repository,
            markdown_path="issues",
            pull_requests="ned2/gone",
            runner=runner,
        )

    assert not (git_repository / ".dashpot").exists()


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("/absolute", "--markdown path must be a repository-relative POSIX path"),
        ("../outside", "--markdown path must be a repository-relative POSIX path"),
        (" ", "--markdown path must be a non-empty string"),
    ],
)
def test_markdown_path_must_be_repository_relative(
    git_repository: Path, path: str, message: str
) -> None:
    root = git_repository

    with pytest.raises(InitError) as refused:
        initialize_project(root, markdown_path=path)

    assert str(refused.value) == message
    assert not (root / ".dashpot").exists()


@pytest.mark.parametrize("blocker", [".dashpot", ".dashpot/config.json"])
def test_a_configuration_that_cannot_be_written_is_a_refusal(
    git_repository: Path, blocker: str
) -> None:
    # A file where the directory belongs, or a directory where the file does.
    root = git_repository
    if blocker == ".dashpot":
        (root / ".dashpot").write_text("")
    else:
        (root / blocker).mkdir(parents=True)

    with pytest.raises(InitError, match="cannot write Project configuration"):
        initialize_project(root, markdown_path="issues")


def test_a_label_the_configuration_refuses_is_refused_before_writing(
    tmp_path: Path,
) -> None:
    root = init_repository(
        tmp_path / "repo", origin="https://github.com/ned2/dashpot.git"
    )
    _calls, runner = gh_runner({"node_id": "R_dashpot", "full_name": "ned2/ "})

    with pytest.raises(InitError, match="displayLabel must be a non-empty string"):
        initialize_project(root, runner=runner)

    assert not (root / ".dashpot").exists()


def test_init_requires_a_git_repository(tmp_path: Path) -> None:
    with pytest.raises(InitError, match="inside a Git repository"):
        initialize_project(tmp_path)


def test_init_refuses_to_overwrite_existing_configuration(
    git_repository: Path,
) -> None:
    root = git_repository
    initialize_project(root, markdown_path="issues")

    with pytest.raises(InitError, match="already configured"):
        initialize_project(root, markdown_path="issues")


def test_no_origin_without_markdown_is_an_actionable_error(
    git_repository: Path,
) -> None:
    root = git_repository

    with pytest.raises(InitError, match="--markdown"):
        initialize_project(root)

    assert not (root / ".dashpot").exists()


def test_gh_failure_leaves_no_partial_configuration(tmp_path: Path) -> None:
    root = init_repository(
        tmp_path / "repo", origin="https://github.com/ned2/dashpot.git"
    )

    def runner(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        return CommandResult(list(args), 1, "", "gh: Not Found")

    with pytest.raises(GitHubRequestError, match="cannot resolve GitHub repository"):
        initialize_project(root, runner=runner)

    assert not (root / ".dashpot").exists()


def test_gives_no_ignore_advice_since_the_state_directory_ignores_itself(
    git_repository: Path,
) -> None:
    root = git_repository

    (root / "issues").mkdir()
    messages = initialize_project(root, markdown_path="issues")

    assert messages == [
        f"created {root / '.dashpot' / 'config.json'}",
        PULL_REQUEST_SOURCE_HINT,
    ]
    assert not (root / ".gitignore").exists()
    assert not (root / ".dashpot" / "state").exists()


@pytest.mark.parametrize("path", ["issues", "docs/issues.md"])
def test_markdown_says_when_its_path_does_not_exist(
    git_repository: Path, path: str
) -> None:
    messages = initialize_project(git_repository, markdown_path=path)

    assert messages == [
        f"created {git_repository / '.dashpot' / 'config.json'}",
        f"{path} does not exist yet; create it as a directory of Local Issue "
        "Markdown files, or as one such file: until then the Project's Issues are "
        "unavailable",
        PULL_REQUEST_SOURCE_HINT,
    ]
    assert not (git_repository / path).exists()


def test_a_markdown_path_is_looked_for_at_the_worktree_root(
    git_repository: Path,
) -> None:
    nested = git_repository / "nested"
    (nested / "issues").mkdir(parents=True)

    [_created, missing, _hint] = initialize_project(nested, markdown_path="issues")

    assert missing.startswith("issues does not exist yet")


def test_markdown_in_a_linked_worktree_looks_in_the_main_working_tree(
    git_repository: Path, tmp_path: Path
) -> None:
    main = git_repository.resolve()
    git(main, "commit", "-q", "--allow-empty", "-m", "first")
    linked = tmp_path / "linked"
    git(main, "worktree", "add", "-q", "-b", "topic", str(linked))
    needs_configuration = (
        f"Local Issues are read from {main}, which must have the same "
        ".dashpot/config.json: copy this one there, or replace this one with the "
        "one it has; until then the Project's Issues are unavailable"
    )

    created, configuration, missing, hint = initialize_project(
        linked, markdown_path="issues"
    )
    assert configuration == needs_configuration
    assert missing.startswith(f"issues does not exist yet in {main}; create it")

    config = linked / ".dashpot" / "config.json"
    config.unlink()
    (main / "issues").mkdir()
    # One that is there already declares another Project than a new one does.
    initialize_project(main, markdown_path="issues")
    assert initialize_project(linked, markdown_path="issues") == [
        created,
        needs_configuration,
        hint,
    ]


def test_init_runs_at_the_worktree_root_from_a_subdirectory(
    git_repository: Path,
) -> None:
    root = git_repository
    nested = root / "src" / "package"
    nested.mkdir(parents=True)

    initialize_project(nested, markdown_path="issues")

    assert (root / ".dashpot" / "config.json").is_file()


GITHUB_ORIGIN = "https://github.com/ned2/dashpot.git"


def test_a_configured_repository_is_refused_before_github_is_asked(
    tmp_path: Path,
) -> None:
    root = init_repository(tmp_path / "repo", origin=GITHUB_ORIGIN)
    initialize_project(root, markdown_path="issues")
    calls, runner = gh_runner({"node_id": "R_dashpot", "full_name": "ned2/dashpot"})

    with pytest.raises(InitError, match="already configured"):
        initialize_project(root, runner=runner)

    assert calls == []


def config_written_while_asking(root: Path) -> tuple[list[bytes], CommandRunner]:
    """A ``gh`` that has another ``init`` finish in ``root`` before it answers."""
    _calls, answer = gh_runner({"node_id": "R_dashpot", "full_name": "ned2/dashpot"})
    written: list[bytes] = []

    def runner(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        messages = initialize_project(root, markdown_path="issues")
        config = root / ".dashpot" / "config.json"
        assert messages[0] == f"created {config}"
        written.append(config.read_bytes())
        return answer(args, cwd, timeout)

    return written, runner


def refuse_to_write(monkeypatch: pytest.MonkeyPatch, name: str = "config.json") -> None:
    """Have the disk fill up once the file ``name`` is open and part written."""
    opened = Path.open

    def opening(path: Path, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        stream: Any = opened(path, mode, *args, **kwargs)
        if path.name == name and mode != "r":
            write = stream.write

            def part_way(text: str) -> int:
                write(text[: len(text) // 2])
                stream.flush()
                raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

            stream.write = part_way
        return stream

    monkeypatch.setattr(Path, "open", opening)


def test_the_second_of_two_runs_at_once_leaves_the_firsts_configuration(
    tmp_path: Path,
) -> None:
    root = init_repository(tmp_path / "repo", origin=GITHUB_ORIGIN).resolve()
    written, runner = config_written_while_asking(root)
    config = root / ".dashpot" / "config.json"

    with pytest.raises(InitError) as refused:
        initialize_project(root, runner=runner)

    assert str(refused.value) == f"already configured: {config}"
    assert [config.read_bytes()] == written


def test_a_second_run_that_could_not_write_leaves_the_firsts_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = init_repository(tmp_path / "repo", origin=GITHUB_ORIGIN).resolve()
    written, finish_first = config_written_while_asking(root)

    def runner(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        answer = finish_first(args, cwd, timeout)
        refuse_to_write(monkeypatch)
        return answer

    with pytest.raises(InitError, match="already configured"):
        initialize_project(root, runner=runner)

    assert [(root / ".dashpot" / "config.json").read_bytes()] == written


def test_a_write_that_fails_part_way_leaves_no_configuration(
    git_repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = git_repository / ".dashpot" / "config.json"

    with monkeypatch.context() as full:
        refuse_to_write(full)
        with pytest.raises(InitError, match="cannot write Project configuration"):
            initialize_project(git_repository, markdown_path="issues")
    assert not config.exists()

    initialize_project(git_repository, markdown_path="issues")
    assert load_config(git_repository)


@pytest.mark.parametrize(
    "destination", ["missing", "no-directory/missing", "directory", "config.json"]
)
def test_a_symbolic_link_in_the_configurations_place_is_left_alone(
    git_repository: Path, destination: str
) -> None:
    config = git_repository / ".dashpot" / "config.json"
    config.parent.mkdir()
    (config.parent / "directory").mkdir()
    config.symlink_to(destination)
    before = sorted(config.parent.rglob("*"))

    with pytest.raises(InitError) as refused:
        initialize_project(git_repository, markdown_path="issues")

    assert str(refused.value) == (
        f"cannot write Project configuration {config}: it is a symbolic link that "
        "leads to no readable file"
    )
    assert os.readlink(config) == destination
    assert sorted(config.parent.rglob("*")) == before


def test_a_symbolic_link_to_a_configuration_is_already_configured(
    git_repository: Path,
) -> None:
    config = git_repository / ".dashpot" / "config.json"
    config.parent.mkdir()
    shared = git_repository / "shared.json"
    shared.write_text("{}")
    config.symlink_to(shared)

    with pytest.raises(InitError, match="already configured"):
        initialize_project(git_repository, markdown_path="issues")

    assert config.is_symlink()
    assert shared.read_text() == "{}"


def test_a_directory_in_the_configurations_place_cannot_be_written(
    git_repository: Path,
) -> None:
    config = git_repository / ".dashpot" / "config.json"
    config.mkdir(parents=True)

    with pytest.raises(InitError) as refused:
        initialize_project(git_repository, markdown_path="issues")

    assert str(refused.value) == (
        f"cannot write Project configuration {config}: what is there is not a file"
    )


@pytest.mark.parametrize(
    "failure",
    [
        CommandError("git timed out after 1s", code="command-timed-out"),
        CommandError("git was not found", code="command-not-found"),
    ],
)
def test_init_says_why_git_gave_no_answer(
    git_repository: Path, failure: CommandError
) -> None:
    def runner(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        raise failure

    with pytest.raises(GitError, match=str(failure)):
        initialize_project(
            git_repository,
            markdown_path="issues",
            git=Git(git_repository, runner=runner),
        )

    assert not (git_repository / ".dashpot").exists()


def test_init_reports_a_checkout_git_refuses_as_git_does(
    git_repository: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_TEST_ASSUME_DIFFERENT_OWNER", "1")
    nested = git_repository / "nested"
    nested.mkdir()

    with pytest.raises(GitError) as refused:
        initialize_project(nested, markdown_path="issues")

    assert "must run inside" not in str(refused.value)
    assert not (git_repository / ".dashpot").exists()

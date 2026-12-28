"""What each surface prints when ``gh`` cannot authenticate, over a stub ``gh``."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from dashpot import cli
from dashpot.cli import root as cli_root
from dashpot.core.event_log import EventLogDestination
from dashpot.event_logs import LEVEL_VARIABLE
from dashpot.sessions import work
from factories import git, init_repository, write_project_config
from test_github import SENT_WITHOUT_TOKEN
from test_runtime_spans import executable

GH_TOKEN = "gho_first-fake-token"
GITHUB_TOKEN = "ghp_second-fake-token"
GUIDE = (
    'see "Credentials in a linked Worktree": https://github.com/ned2/dashpot/blob/'
    "main/docs/installation.md#credentials-in-a-linked-worktree"
)
# What gh 2.108.0 prints, without the word the text classifier would catch.
MISSING = (
    "import sys\n"
    "print('To get started with GitHub CLI, please run:  gh auth login\\n'\n"
    "      'Alternatively, populate the GH_TOKEN environment variable.',\n"
    "      file=sys.stderr)\n"
    "sys.exit(4)"
)
REJECTED = (
    "import sys\n"
    'print(\'{"message": "Bad credentials", "status": "401"}\')\n'
    "print('gh: Bad credentials (HTTP 401)', file=sys.stderr)\n"
    "sys.exit(1)"
)
UNSENT = (
    "import json, sys\n"
    f"message = {SENT_WITHOUT_TOKEN!r}\n"
    "print(json.dumps({'message': message}))\n"
    "print(f'gh: {message} (HTTP 403)', file=sys.stderr)\n"
    "sys.exit(1)"
)


@pytest.fixture(autouse=True)
def gh_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty ``gh`` store of the test's own, and no token in the environment."""
    store = tmp_path / "gh-store"
    store.mkdir()
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_HOST"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GH_CONFIG_DIR", str(store))
    return store


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The main checkout of a GitHub Project, as the working directory."""
    root = init_repository(
        tmp_path / "repo", origin="git@github.com:ned2/dashpot.git"
    ).resolve()
    write_project_config(root, issue_source={"kind": "github"})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "first")
    monkeypatch.chdir(root)
    return root


def after_the_identity(code: str) -> str:
    """A ``gh`` that answers the Repository's REST identity, then runs ``code``."""
    return (
        "import sys\n"
        "if sys.argv[2].startswith('repos/'):\n"
        '    print(\'{"node_id": "R_dashpot", "full_name": "ned2/dashpot"}\')\n'
        "    sys.exit(0)\n"
        f"{code}"
    )


def stub_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str) -> None:
    directory = tmp_path / "stub"
    executable(directory, "gh", code)
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")


@pytest.mark.parametrize(
    "command",
    [
        ["issue", "show", "1"],
        ["issue", "show", "1", "--json"],
        ["worktree", "create", "1", "--dry-run"],
    ],
)
def test_a_missing_credential_is_one_line_naming_the_empty_store(
    tmp_path, monkeypatch, capsys, project, gh_store, command
):
    stub_gh(tmp_path, monkeypatch, MISSING)

    assert cli.main(command) == 2

    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == (
        "dashpot: To get started with GitHub CLI, please run: gh auth login "
        "Alternatively, populate the GH_TOKEN environment variable; neither GH_TOKEN "
        "nor GITHUB_TOKEN is set for this command, and gh has no stored login in "
        f"{gh_store}; {GUIDE}\n"
    )


def test_work_start_names_the_cause_when_it_cannot_resolve_its_issue(
    tmp_path, monkeypatch, capsys, project, gh_store
):
    # Only the enclosing Agent Session is left out; the Issue is asked of ``gh``.
    monkeypatch.setattr(work, "enclosing_session", lambda *_, **__: (None, []))
    stub_gh(tmp_path, monkeypatch, MISSING)

    assert cli.main(["work", "start", "1"]) == 2

    error = capsys.readouterr().err
    assert error.endswith(f"gh has no stored login in {gh_store}; {GUIDE}\n")
    assert error.count("\n") == 1


def test_init_names_the_cause_after_the_repository_it_could_not_resolve(
    tmp_path, monkeypatch, capsys, gh_store
):
    root = init_repository(tmp_path / "new", origin="git@github.com:ned2/dashpot.git")
    monkeypatch.chdir(root)
    stub_gh(tmp_path, monkeypatch, MISSING)

    assert cli.main(["init"]) == 2

    error = capsys.readouterr().err
    assert error.startswith(
        "dashpot: cannot resolve GitHub repository ned2/dashpot: To get started"
    )
    assert error.endswith(f"gh has no stored login in {gh_store}; {GUIDE}\n")
    assert error.count("\n") == 1


@pytest.mark.parametrize("stub", [MISSING, REJECTED], ids=["missing", "rejected"])
@pytest.mark.parametrize(
    ("tokens", "named"),
    [
        ({"GH_TOKEN": GH_TOKEN, "GITHUB_TOKEN": GITHUB_TOKEN}, "GH_TOKEN"),
        ({"GH_TOKEN": "", "GITHUB_TOKEN": GITHUB_TOKEN}, "GITHUB_TOKEN"),
    ],
    ids=["both", "github-token-only"],
)
def test_no_surface_or_runtime_event_holds_a_token(
    tmp_path, monkeypatch, capsys, project, stub, tokens, named
):
    for name, value in tokens.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv(LEVEL_VARIABLE, "debug")
    stub_gh(tmp_path, monkeypatch, stub)
    log = EventLogDestination(tmp_path / "events")

    assert cli.main(["worktree", "create", "1"], event_log=log) == 2
    failure = capsys.readouterr()
    assert cli.main(["issue", "list"], event_log=log) == 0
    listing = capsys.readouterr()

    if stub == REJECTED:
        assert f"GitHub rejected the token in {named}, which" in failure.err
    else:
        assert f"although {named} is set for this command" in failure.err
    assert failure.err.count("\n") == 1
    events = "".join(path.read_text() for path in log.directory.glob("*.jsonl"))
    assert '"github-authentication"' in events
    for text in (failure.err, failure.out, listing.out, listing.err, events):
        assert GH_TOKEN not in text
        assert GITHUB_TOKEN not in text
    # The Event Log records the code alone.
    assert "stored login" not in events
    assert "installation.md" not in events


def test_only_the_command_line_names_the_linked_worktree_it_runs_in(
    tmp_path, monkeypatch, capsys, project
):
    linked = tmp_path / "repo.worktrees" / "topic"
    git(project, "worktree", "add", "-q", "-b", "topic", str(linked))
    monkeypatch.chdir(linked)
    stub_gh(tmp_path, monkeypatch, REJECTED)

    assert cli.main(["issue", "show", "1"]) == 2
    assert capsys.readouterr().err.endswith(
        f"; this command runs in the linked Worktree {linked.resolve()}, where a "
        "credential scoped to the main checkout's directory does not apply by itself; "
        f"{GUIDE}\n"
    )

    assert cli.main(["issue", "list"]) == 0
    assert "this command runs in" not in capsys.readouterr().out


def test_a_submodule_is_not_named_as_a_linked_worktree(
    tmp_path, monkeypatch, capsys, project
):
    outer = init_repository(tmp_path / "outer")
    git(
        outer,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "-q",
        str(project),
        "nested",
    )
    nested = outer / "nested"
    git(nested, "remote", "set-url", "origin", "git@github.com:ned2/dashpot.git")
    monkeypatch.chdir(nested)
    stub_gh(tmp_path, monkeypatch, MISSING)

    assert cli.main(["issue", "show", "1"]) == 2
    error = capsys.readouterr().err
    assert "neither GH_TOKEN nor GITHUB_TOKEN is set for this command" in error
    assert "this command runs in" not in error


@pytest.mark.parametrize("command", [["issue", "list"], ["pr", "list"]])
def test_a_query_page_s_diagnostic_carries_the_hint_on_one_line(
    tmp_path, monkeypatch, capsys, project, gh_store, command
):
    stub_gh(tmp_path, monkeypatch, REJECTED)

    assert cli.main(command) == 0

    document = json.loads(capsys.readouterr().out)
    (reported,) = document["page"]["diagnostics"]
    assert reported["code"] == "github-authentication"
    assert reported["message"] == (
        "Bad credentials (HTTP 401); GitHub rejected gh's stored login in "
        f"{gh_store}, which `gh auth status` describes; {GUIDE}"
    )


def test_another_failure_keeps_its_text_alone(tmp_path, monkeypatch, capsys, project):
    stub_gh(
        tmp_path,
        monkeypatch,
        "import sys\nprint('error connecting to api.github.com', file=sys.stderr)\n"
        "sys.exit(1)",
    )

    assert cli.main(["issue", "show", "1"]) == 2
    assert capsys.readouterr().err == "dashpot: error connecting to api.github.com\n"


def test_an_unreadable_working_directory_leaves_the_worktree_fact_out(
    tmp_path, monkeypatch, capsys, project
):
    linked = tmp_path / "linked"
    git(project, "worktree", "add", "-q", "-b", "topic", str(linked))
    monkeypatch.chdir(linked)
    stub_gh(tmp_path, monkeypatch, MISSING)
    monkeypatch.setattr(cli_root, "working_directory", lambda: None)

    assert cli.main(["issue", "show", "1"]) == 2
    assert "this command runs in" not in capsys.readouterr().err


def test_an_unreadable_stored_login_is_not_reported_as_a_rate_limit(
    tmp_path, monkeypatch, capsys, project, gh_store
):
    stub_gh(tmp_path, monkeypatch, UNSENT)
    advice = (
        f"its stored login in {gh_store} is missing or cannot be read, as when the "
        f"keyring is locked; unlock the keyring, or run `gh auth login`; {GUIDE}"
    )

    assert cli.main(["issue", "show", "1"]) == 2
    error = capsys.readouterr().err
    assert error.endswith(f"{advice}\n")
    assert error.count("\n") == 1

    assert cli.main(["issue", "list"]) == 0
    (reported,) = json.loads(capsys.readouterr().out)["page"]["diagnostics"]
    assert reported["code"] == "github-authentication"
    assert reported["message"].endswith(advice)


def snapshot_diagnostics(capsys: pytest.CaptureFixture[str]) -> list[dict[str, str]]:
    """Every authentication Diagnostic of a headless snapshot, wherever it sits."""
    assert cli.main(["--json"]) == 0
    printed = capsys.readouterr().out
    assert GH_TOKEN not in printed
    assert GITHUB_TOKEN not in printed
    found: list[dict[str, str]] = []

    def read(value: object) -> None:
        if isinstance(value, dict):
            if value.get("code") == "github-authentication" and "message" in value:
                found.append(value)
            for item in value.values():
                read(item)
        elif isinstance(value, list):
            for item in value:
                read(item)

    read(json.loads(printed))
    return found


@pytest.mark.parametrize("identified", [False, True], ids=["anchor", "sources"])
@pytest.mark.parametrize("token", ["", GITHUB_TOKEN], ids=["stored-login", "token"])
@pytest.mark.parametrize(
    ("stub", "stored", "given"),
    [
        (
            MISSING,
            "gh has no stored login in",
            "gh found no credential, although GITHUB_TOKEN is set",
        ),
        (
            REJECTED,
            "GitHub rejected gh's stored login in",
            "GitHub rejected the token in GITHUB_TOKEN, which",
        ),
        (
            UNSENT,
            "gh sent its request without a token: its stored login in",
            "gh sent its request without a token, although GITHUB_TOKEN is set",
        ),
    ],
    ids=["missing", "rejected", "unsent"],
)
def test_the_headless_snapshot_names_the_cause_once_and_no_token(
    tmp_path, monkeypatch, capsys, gh_store, stub, stored, given, token, identified
):
    root = init_repository(
        tmp_path / "repo", origin="git@github.com:ned2/dashpot.git"
    ).resolve()
    write_project_config(
        root, repository_id="R_dashpot", issue_source={"kind": "github"}
    )
    monkeypatch.chdir(root)
    monkeypatch.setenv("GITHUB_TOKEN", token)
    stub_gh(tmp_path, monkeypatch, after_the_identity(stub) if identified else stub)

    diagnostics = snapshot_diagnostics(capsys)

    # The Repository Anchor's own failure, or one for each source enumerated.
    assert {item["source"] for item in diagnostics} == (
        {"github-issues", "github-pull-requests"} if identified else {f"anchor:{root}"}
    )
    for item in diagnostics:
        cause = given if token else f"{stored} {gh_store}"
        assert item["message"].count(cause) == 1
        assert item["message"].endswith(f"; {GUIDE}")
        assert item["message"].count(GUIDE) == 1
        assert "\n" not in item["message"]


def test_an_empty_gh_host_reads_as_github_com(tmp_path, monkeypatch, capsys, project):
    monkeypatch.setenv("GH_HOST", "")
    stub_gh(tmp_path, monkeypatch, REJECTED)

    assert cli.main(["issue", "list"]) == 0

    page = json.loads(capsys.readouterr().out)["page"]
    assert page["context"]["location"] == "github.com"


def test_a_failure_of_several_lines_is_printed_as_one(
    tmp_path, monkeypatch, capsys, project
):
    stub_gh(
        tmp_path,
        monkeypatch,
        "import sys\nprint('gh: Something broke (HTTP 502)\\n\\n'\n"
        "      '  Try again later.\\r\\nSee https://www.githubstatus.com',\n"
        "      file=sys.stderr)\nsys.exit(1)",
    )

    assert cli.main(["issue", "show", "1"]) == 2
    assert capsys.readouterr().err == (
        "dashpot: gh: Something broke (HTTP 502); Try again later. "
        "See https://www.githubstatus.com\n"
    )

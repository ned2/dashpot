"""A Local Markdown Project that names the GitHub repository of its Pull Requests (#940).

The commands and the dashboard run as shipped, over a real configuration, with
a ``gh`` first on ``PATH`` that records each call and answers as the test
sets. So a Project without the key is shown to ask GitHub nothing, and one with
it to ask only about its Pull Requests (ADR 0246).
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from textual.widgets import Static

from app_harness import (
    await_screen,
    first_load_landed,
    issue_metadata_text,
    open_issue_view,
    pane_title,
    show_query_peer,
)
from dashpot import cli
from dashpot.composition import (
    ObservationOptions,
    create_collector,
    create_query_sources,
    reads_github,
)
from dashpot.ui.app import DashpotApp
from dashpot.ui.runtime_stats_view import StatsSection
from dashpot.ui.runtime_view import RuntimeScreen
from factories import git, init_repository, local_issue_document, write_project_config
from helpers import required, wait_until
from test_github_pull_requests import pull_request_node
from test_runtime_spans import executable

DECLARED = "R_declared"
SOURCE = {"kind": "github", "repositoryId": DECLARED}
# How a request for the declared repository is answered: by an exit status, with
# what is printed on each stream.
FAILURES: dict[str, tuple[int, str, str]] = {
    "logged-out": (4, "", "To get started with GitHub CLI, please run: gh auth login"),
    "no-network": (1, "", "error connecting to api.github.com"),
    "rate-limited": (1, "", "gh: API rate limit exceeded (HTTP 403)"),
    "not-visible": (
        1,
        json.dumps(
            {
                "data": {"repository": None, "node": None},
                "errors": [
                    {
                        "type": "NOT_FOUND",
                        "path": ["repository"],
                        "message": "Could not resolve to a node with the global id "
                        f"of '{DECLARED}'",
                    }
                ],
            }
        ),
        "",
    ),
}
CODES = {
    "missing": "github-cli-unavailable",
    "logged-out": "github-authentication",
    "no-network": "github-network",
    "rate-limited": "github-rate-limit",
    "not-visible": "github-not-found",
}


def granted(number: int = 83) -> dict[str, dict[str, Any]]:
    """GitHub's answers about the declared repository, by the query's name."""
    pull = pull_request_node(number)
    whole = {"hasNextPage": False, "endCursor": None}
    context = {
        "repository": {"id": DECLARED, "nameWithOwner": "example/code"},
        "viewer": {"id": "U_1"},
    }
    return {
        "DashpotQueryContext": context,
        "DashpotQueryPage": {
            **context,
            "totals": {"opened": {"totalCount": 1}, "closed": {"totalCount": 4}},
            "search": {
                "issueCount": 1,
                "nodes": [
                    {
                        **pull,
                        "__typename": "PullRequest",
                        "repository": {"id": DECLARED},
                    }
                ],
                "pageInfo": whole,
            },
        },
        "DashpotPullRequests": {
            "node": {
                "id": DECLARED,
                "pullRequests": {"totalCount": 1, "nodes": [pull], "pageInfo": whole},
            }
        },
    }


@dataclass
class Gh:
    """The ``gh`` first on ``PATH``: what it was asked, and how it answers."""

    directory: Path

    @property
    def calls(self) -> list[list[str]]:
        record = self.directory / "calls"
        if not record.exists():
            return []
        return [json.loads(line) for line in record.read_text().splitlines()]

    def answer(self, answers: dict[str, dict[str, Any]]) -> None:
        self._set(
            {
                name: (0, json.dumps({"data": data}), "")
                for name, data in answers.items()
            }
        )

    def fail(self, failure: str) -> None:
        """Answer every query with one of ``FAILURES``, or be missing from ``PATH``."""
        if failure == "missing":
            (self.directory / "gh").unlink()
            return
        self._set({"": FAILURES[failure]})

    def _set(self, answers: dict[str, tuple[int, str, str]]) -> None:
        (self.directory / "answers").write_text(json.dumps(answers))


@pytest.fixture
def gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Gh:
    """Put a recording ``gh`` on a ``PATH`` that holds no other."""
    directory = tmp_path / "bin"
    executable(
        directory,
        "gh",
        "import json, pathlib, re, sys\n"
        "here = pathlib.Path(__file__).parent\n"
        "with open(here / 'calls', 'a') as calls:\n"
        "    calls.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "answers = json.loads((here / 'answers').read_text())\n"
        "name = re.search(r'query (\\w+)', ' '.join(sys.argv))\n"
        "code, out, err = answers.get(name[1] if name else '') or answers['']\n"
        "print(out)\n"
        "print(err, file=sys.stderr)\n"
        "sys.exit(code)",
    )
    # A real ``gh`` must not answer for a missing one, so PATH holds only this
    # directory and what the commands need beside it.
    for name in ("git", "ps", "tmux"):
        found = shutil.which(name)
        if found is not None:
            (directory / name).symlink_to(found)
    monkeypatch.setenv("PATH", str(directory))
    fake = Gh(directory)
    fake.fail("no-network")
    return fake


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The working directory: a Local Markdown Project whose ``origin`` is on GitHub."""
    root = init_repository(
        tmp_path / "project", origin="https://github.com/example/code.git"
    )
    git(root, "config", "user.name", "Test")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "issues").mkdir()
    (root / "issues" / "1.md").write_text(
        local_issue_document(
            issue_id="I_1", number=1, reference="issue-1", title="A Local Issue"
        )
    )
    configure(root)
    git(root, "add", "issues", ".dashpot/config.json")
    git(root, "commit", "-q", "-m", "Start")
    monkeypatch.chdir(root)
    return root


def configure(root: Path, source: dict[str, Any] | None = None) -> None:
    write_project_config(root, pull_request_source=source)


def dashboard(root: Path) -> DashpotApp:
    """The dashboard as the command composes it, without its timers."""
    collector = create_collector(ObservationOptions())
    return DashpotApp(
        collector,
        sources=create_query_sources(collector),
        refresh_seconds=0,
        query_refresh_seconds=0,
    )


Printed = Callable[..., dict[str, Any]]


@pytest.fixture
def printed(capsys: pytest.CaptureFixture[str]) -> Printed:
    def run(*argv: str) -> dict[str, Any]:
        assert cli.main(list(argv)) == 0
        return json.loads(capsys.readouterr().out)

    return run


# --- Without the key ----------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        ("--json",),
        ("issue", "list"),
        ("issue", "show", "issue-1"),
        ("pr", "list"),
        ("worktree", "check"),
        ("worktree", "check", "{linked}"),
        ("worktree", "remove", "{linked}", "--dry-run"),
    ],
    ids=" ".join,
)
def test_without_the_key_no_command_asks_github(
    project: Path, gh: Gh, argv: tuple[str, ...]
) -> None:
    linked = project.parent / "linked"
    git(project, "worktree", "add", "-q", "-b", "feat", str(linked))

    assert cli.main([one.format(linked=linked) for one in argv]) == 0

    assert gh.calls == []


def test_without_the_key_init_asks_github_nothing(
    tmp_path: Path, gh: Gh, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = init_repository(
        tmp_path / "new", origin="https://github.com/example/code.git"
    )
    monkeypatch.chdir(root)

    assert cli.main(["init", "--markdown", "issues"]) == 0

    assert gh.calls == []


@pytest.mark.asyncio
async def test_without_the_key_no_dashboard_refresh_asks_github(
    project: Path, gh: Gh
) -> None:
    app = dashboard(project)
    assert not reads_github(app.queries.sources)
    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        for refresh in (app.timer_refresh, app.timer_query_refresh, app.action_refresh):
            await wait_until(lambda: not app.observations.in_flight)
            await wait_until(lambda: not app.queries.busy)
            refresh()
            await pilot.pause()
        await wait_until(lambda: not app.observations.in_flight)
        await wait_until(lambda: not app.queries.busy)

        page = app.queries.navigation["pull-requests"].page
        assert page is not None
        assert [one.code for one in page.diagnostics] == [
            "pull-requests-not-configured"
        ]
        assert app.query_screen.issue_table().row_count == 1
    assert gh.calls == []


@pytest.mark.asyncio
async def test_without_the_key_the_dashboard_says_what_the_project_does_not_have(
    project: Path, gh: Gh
) -> None:
    app = dashboard(project)
    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        screen = await show_query_peer(app, pilot)
        pane = screen.pull_requests_pane()

        assert pane_title(screen, "#pull-requests-pane") == (
            "PULL REQUESTS · not configured"
        )
        assert pane.border_subtitle is None
        assert str(pane.query_one(".list-pane-empty", Static).render()) == (
            "Pull Requests are not configured: .dashpot/config.json has no "
            "pullRequestSource"
        )
        controls = required(pane.controls)
        assert str(controls.count.render()) == "not configured"
        assert controls.search.placeholder == "Nothing to search"
        assert controls.search.disabled

        # The search key goes to the one search there is.
        pane.table.focus()
        await pilot.press("slash")
        await wait_until(lambda: app.focused is screen.issue_filter_bar.search)

        # A header that cannot order carries no sort marker.
        controller = screen.issue_table_controller
        assert controller.column_label("comments").plain == "COMMENTS"
        assert controller.column_label("last_action").plain != "LAST ACTION"
    assert gh.calls == []


@pytest.mark.asyncio
async def test_without_the_key_runtime_stats_waits_for_no_rate_limit(
    project: Path, gh: Gh
) -> None:
    app = dashboard(project)
    async with app.run_test(size=(100, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.press("s")
        screen = await await_screen(app, RuntimeScreen)

        section = screen.query_one("#stats-allowance", StatsSection)
        assert [row.text.plain for row in section.rows] == [
            "this dashboard asks GitHub nothing"
        ]


@pytest.mark.asyncio
async def test_the_issue_view_says_what_a_local_issue_keeps_and_what_blocks_it(
    project: Path, gh: Gh
) -> None:
    (project / "issues" / "2.md").write_text(
        local_issue_document(
            issue_id="I_2",
            number=2,
            reference="issue-2",
            title="The blocker",
            updatedAt="2020-01-01T00:00:00Z",
            relationships={
                "parent": None,
                "subIssues": [],
                "blockedBy": [],
                "blocking": ["I_1"],
            },
        )
    )
    app = dashboard(project)
    async with app.run_test(size=(150, 55)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        view = await open_issue_view(app, pilot)
        assert view.issue.id == "I_1"

        lines = issue_metadata_text(view.context).splitlines()
        assert "Comments: not kept by the Issue Source" in lines
        assert "Linked Pull Requests: not kept by the Issue Source" in lines
        # Its identity was resolved with the Issue's, so it is named in full.
        assert "  Blocked by: #2 The blocker (open)" in lines
    assert gh.calls == []


# --- With the key -------------------------------------------------------------


def test_with_the_key_the_commands_read_its_repository(
    project: Path, gh: Gh, printed: Printed
) -> None:
    configure(project, SOURCE)
    gh.answer(granted())

    listed = printed("pr", "list")
    assert listed["page"]["status"] == "fresh"
    assert [one["number"] for one in listed["page"]["pullRequests"]] == [83]
    assert listed["page"]["context"]["repositoryId"] == DECLARED
    assert listed["totals"]["closedCount"] == 4

    (observed,) = printed("--json")["projects"]
    snapshot = observed["snapshot"]
    assert snapshot["repositoryId"] == "repository:test"
    assert snapshot["issueSourceStatus"] == snapshot["pullRequestStatus"] == "fresh"
    assert [one["number"] for one in snapshot["pullRequests"]] == [83]
    assert [one["reference"] for one in snapshot["issues"]] == ["issue-1"]
    assert snapshot["diagnostics"] == []

    # Every request was about the declared repository and its Pull Requests.
    assert gh.calls
    assert all(f"repositoryId={DECLARED}" in call for call in gh.calls)
    asked = len(gh.calls)
    assert printed("issue", "list")["page"]["context"]["source"] == "local-markdown"
    assert printed("issue", "show", "issue-1", "--json")["id"] == "I_1"
    assert len(gh.calls) == asked


@pytest.mark.parametrize("failure", CODES)
def test_a_github_that_does_not_answer_leaves_the_issues_fresh(
    project: Path, gh: Gh, printed: Printed, failure: str
) -> None:
    configure(project, SOURCE)
    gh.fail(failure)

    (observed,) = printed("--json")["projects"]
    snapshot = observed["snapshot"]
    assert snapshot["issueSourceStatus"] == "fresh"
    assert [one["reference"] for one in snapshot["issues"]] == ["issue-1"]
    assert snapshot["targetStatus"] == "fresh"
    assert snapshot["pullRequestStatus"] == "unavailable"
    (headless,) = snapshot["diagnostics"]

    issues = printed("issue", "list")["page"]
    assert (issues["status"], issues["diagnostics"]) == ("fresh", [])

    page = printed("pr", "list")["page"]
    assert page["status"] == "unavailable"
    # A refusal for the rate limit also reports the pause it starts.
    assert {one["source"] for one in page["diagnostics"]} == {"github-pull-requests"}
    reported = page["diagnostics"][0]
    for diagnostic in (headless, reported):
        assert diagnostic["source"] == "github-pull-requests"
        assert diagnostic["code"] == CODES[failure]
        if failure == "not-visible":
            assert diagnostic["message"].startswith(
                "the repository pullRequestSource names in .dashpot/config.json no "
                "longer exists, or this GitHub login cannot see it: "
            )


def test_an_id_of_something_other_than_a_repository_is_not_found(
    project: Path, gh: Gh, printed: Printed
) -> None:
    configure(project, SOURCE)
    gh.answer(
        {
            "DashpotQueryContext": {"repository": {}, "viewer": {"id": "U_1"}},
            "DashpotPullRequests": {"node": {}},
        }
    )

    (reported,) = printed("pr", "list")["page"]["diagnostics"]
    (observed,) = printed("--json")["projects"]
    (headless,) = observed["snapshot"]["diagnostics"]
    for diagnostic in (reported, headless):
        assert diagnostic["code"] == "github-not-found"
        assert "pullRequestSource names" in diagnostic["message"]
        assert f"no repository with the id {DECLARED}" in diagnostic["message"]


def test_something_else_not_found_is_not_said_of_the_repository(
    project: Path, gh: Gh, printed: Printed
) -> None:
    configure(project, SOURCE)
    gh.answer(granted())
    answers = json.loads((gh.directory / "answers").read_text())
    _, answered, _ = answers["DashpotQueryPage"]
    error = {
        "type": "NOT_FOUND",
        "path": ["search", "nodes", 0, "headRef"],
        "message": "Could not resolve to a Ref",
    }
    partial = json.dumps({**json.loads(answered), "errors": [error]})
    answers["DashpotQueryPage"] = (1, partial, "")
    (gh.directory / "answers").write_text(json.dumps(answers))

    (reported,) = printed("pr", "list")["page"]["diagnostics"]

    assert reported["code"] == "github-not-found"
    assert "Could not resolve to a Ref" in reported["message"]
    assert "pullRequestSource" not in reported["message"]


@pytest.mark.asyncio
async def test_the_dashboard_shows_its_pull_requests_and_keeps_them_when_github_fails(
    project: Path, gh: Gh
) -> None:
    configure(project, SOURCE)
    gh.answer(granted())
    app = dashboard(project)
    async with app.run_test(size=(150, 55)):
        await wait_until(lambda: first_load_landed(app))
        pane = app.query_screen.pull_requests_pane()
        table = pane.table
        await wait_until(lambda: table.row_count == 1)
        search = required(pane.controls).search
        assert search.placeholder == "GitHub advanced query (Enter)"
        assert not search.disabled
        assert app.query_screen.issue_table().row_count == 1
        assert list(app.store.diagnostics()) == []

        gh.fail("no-network")
        app.timer_query_refresh()
        await wait_until(lambda: app.store.totals["pull-requests"].status == "stale")
        app.timer_refresh()
        await wait_until(lambda: not app.queries.busy)

        assert table.row_count == 1
        assert app.store.pages["issues"].status == "fresh"
        assert app.store.totals["issues"].status == "fresh"
        assert {one.diagnostic.source for one in app.store.diagnostics()} == {
            "github-pull-requests"
        }

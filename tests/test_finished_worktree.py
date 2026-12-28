"""Let a person remove a Finished Worktree while sub-agents are listed (#817).

A listed sub-agent blocks every Worktree of its Repository (ADR 0066). For a
Worktree whose Branch's own Pull Request merged its tip, that nothing else
holds and no Worker is assigned to, it warns a person instead (ADR 0213).
Whatever is not known keeps the block, so each unknown has a test of its own.
Every Repository here is a throwaway in the test's temporary directory, and
GitHub is a fake.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, NoReturn
from unittest import mock

import pytest
from textual.widgets import Button, Static

from app_harness import (
    SequenceCollector,
    await_cleanup_preview,
    dashboard_app,
    first_load_landed,
    settle_screen,
)
from dashpot import cli, composition
from dashpot.cli import worktrees as cli_worktrees
from dashpot.core.commands import CommandResult
from dashpot.core.event_log import EventLog
from dashpot.core.git import GitError
from dashpot.github.github import LatestRateLimit
from dashpot.issues.merged_pull_requests import (
    MergedPullRequest,
    MergedPullRequestError,
    github_merged_pull_requests,
)
from dashpot.observation.issue_list import row_key
from dashpot.repository.cleanup import (
    CHANGED_SINCE_PREVIEW,
    Acknowledgement,
    CleanupConfirmation,
    CleanupPreview,
    CleanupReport,
    FinishedCheck,
    ListedSubagents,
    WorktreeCleanupRequest,
    adapter,
    describe_cleanup_preview,
    describe_cleanup_report,
    inspect_cleanup,
    override_offer,
    perform_cleanup,
)
from dashpot.repository.cleanup.adapter import GitCleanupAdapter
from dashpot.repository.cleanup.finished import assess_finished
from dashpot.repository.cleanup.obstacles import locate_worktree
from dashpot.repository.refs import RefIndex
from dashpot.repository.worktrees.removability import (
    WorktreeRemovability,
    check_worktree,
    describe_removability,
)
from dashpot.serialization import cleanup_preview_document, removability_document
from dashpot.sessions.hook_records import session_directory
from dashpot.sessions.work_store import WorkStore
from dashpot.sessions.working_directories import (
    ProcessDirectory,
    ProcessScan,
    WorkingDirectories,
)
from dashpot.ui import launch
from factories import completed, git, write_project_config
from helpers import scan_of, wait_until
from test_cleanup import (
    PARENT_SESSION,
    branch,
    commit,
    integrate,
    kinds,
    publish_subagent,
    repo,
    serve,
    track,
)
from test_cleanup_scenarios import squash_merge
from test_dashboard_cleanup import (
    PROJECT,
    InspectingCleaner,
    callout_text,
    confirm_button,
    details,
    focus_row,
    local,
    observed,
)
from test_merged_pull_requests import FakeGitHub, node, page
from test_sub_agent_blocker import LIVE, assignment, bind_lead, list_agents
from test_subagent_override import acknowledgements, memory_log, perform

AGENT = "areviewer"
DOUBT = "CLAUDE_PID is set, as in a shell an agent uses"


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


class Merges:
    """GitHub's merged Pull Requests, as the reader answers for them.

    ``before`` runs ahead of the answer to the numbered question, so that a
    test can change the Repository between a preview and a step.
    """

    def __init__(self, *merged: tuple[str, str, str]) -> None:
        self.merged = {
            asked: MergedPullRequest(
                number=number,
                url=f"https://github.com/example/project/pull/{number}",
                head_commit=asked[2],
                base_branch=asked[1],
            )
            for number, asked in enumerate(merged, 12)
        }
        self.asked = 0
        self.before: dict[int, Callable[[], object]] = {}

    def __call__(
        self, root: Path, /, *, branch: str, base: str, head: str
    ) -> MergedPullRequest:
        self.asked += 1
        self.before.get(self.asked, lambda: None)()
        try:
            return self.merged[branch, base, head]
        except KeyError:
            raise MergedPullRequestError(
                f"GitHub has no merged Pull Request of the Branch {branch}"
            ) from None

    def forget(self) -> None:
        self.merged.clear()


def a_person() -> str | None:
    return None


def an_agent() -> str | None:
    return DOUBT


class Landed:
    """A Repository whose Branch ``feat`` landed by a squash merge, checked out apart.

    The session at the main Worktree lists one sub-agent, so the Worktree at
    ``path`` is a Finished Worktree nothing but that sub-agent holds.
    """

    def __init__(self, tmp_path: Path, *, squash: bool = True) -> None:
        self.root = repo(tmp_path)
        self.path = tmp_path / "wt"
        self.tip = branch(self.root, "feat")
        if squash:
            squash_merge(self.root, "feat", "feat (#12)")
        else:
            integrate(self.root, "feat")
        git(self.root, "worktree", "add", "-q", str(self.path), "feat")
        self.github = Merges(("feat", "main", self.tip))
        self.finished = FinishedCheck(self.github, a_person)
        list_agents(self.root, AGENT)

    @property
    def request(self) -> WorktreeCleanupRequest:
        return WorktreeCleanupRequest(self.root, self.path)

    def preview(self, scan: ProcessScan | None = None) -> CleanupPreview:
        return inspect_cleanup(
            self.request, lookup=LIVE, scan=scan or scan_of(), finished=self.finished
        )

    def check(self) -> WorktreeRemovability:
        return check_worktree(
            self.root, self.path, lookup=LIVE, scan=scan_of(), finished=self.finished
        )

    def remove(
        self,
        preview: CleanupPreview,
        *kinds: str,
        scan: ProcessScan | None = None,
        dry_run: bool = False,
        despite: Acknowledgement | None = None,
        finished: FinishedCheck | None = None,
    ) -> CleanupReport:
        """Confirm the targets of ``kinds``, the Worktree and its local Branch if none."""
        chosen = kinds or ("worktree", "local-branch")
        return perform_cleanup(
            CleanupConfirmation(
                self.request,
                preview.fingerprint,
                tuple(one.identity for one in preview.targets if one.kind in chosen),
                despite_subagents=despite or frozenset(),
            ),
            lookup=LIVE,
            scan=scan or scan_of(),
            dry_run=dry_run,
            finished=finished or self.finished,
        )


@pytest.fixture
def landed(tmp_path: Path) -> Landed:
    return Landed(tmp_path)


def unmet(preview: CleanupPreview | WorktreeRemovability) -> dict[str, str]:
    """Each condition the verdict names, with its reason."""
    assert preview.finished is not None
    assert preview.finished.finished is False
    return {one.condition: one.reason for one in preview.finished.unmet}


def assert_kept(landed: Landed, *conditions: str) -> dict[str, str]:
    """Require the block kept on every surface for exactly ``conditions``."""
    preview = landed.preview()
    worktree = preview.targets[0]
    assert "sub-agent" in kinds(worktree)
    assert preview.sub_agent_warnings == ()
    failed = unmet(preview)
    assert set(failed) == set(conditions)
    report = landed.check()
    assert report.removable is False
    assert unmet(report) == failed
    assert landed.remove(preview).performed is False
    assert landed.path.exists()
    return failed


# --- A Finished Worktree ------------------------------------------------------


@pytest.mark.parametrize("squash", [True, False], ids=["squash", "fast-forward"])
def test_a_finished_worktree_is_offered_with_a_warning_on_every_surface(
    tmp_path: Path, squash: bool
) -> None:
    landed = Landed(tmp_path, squash=squash)

    preview = landed.preview()

    assert all(target.available for target in preview.targets)
    assert preview.finished is not None
    assert preview.finished.finished is True
    (warning,) = preview.sub_agent_warnings
    assert (warning.session_id, warning.agents) == (PARENT_SESSION, (AGENT,))
    merged = (
        f"Finished: Pull Request #12 merged its Branch at {landed.tip[:7]} into "
        "main (https://github.com/example/project/pull/12)."
    )
    opening = (
        f"warning: Claude Code session {PARENT_SESSION} at {landed.root} (live, "
        "bound to no Issue) has 1 sub-agent listed as working:"
    )
    text = describe_cleanup_preview(preview)
    assert f"      {merged}" in text
    assert f"      {opening}" in text
    assert not any("blocked:" in line for line in text)

    report = landed.check()
    assert report.removable is True
    assert report.obstacles == ()
    assert report.sub_agent_warnings == preview.sub_agent_warnings
    said = describe_removability(report)
    assert f"           {merged}" in said
    assert f"           {opening}" in said
    # Raw Git would remove it without checking it again.
    assert report.remove_commands == (
        f"dashpot worktree remove {landed.path} --delete-branch",
    )

    planned = describe_cleanup_report(landed.remove(preview, dry_run=True))
    assert f"     {opening}" in planned
    removed = landed.remove(preview)
    assert removed.succeeded is True
    assert f"      {opening}" in describe_cleanup_report(removed)
    assert not landed.path.exists()


def test_the_json_carries_the_listed_sub_agents_and_the_verdict(
    landed: Landed,
) -> None:
    for document in (
        cleanup_preview_document(landed.preview()),
        removability_document(landed.check()),
    ):
        (warning,) = document["subAgentWarnings"]
        assert warning["sessionId"] == PARENT_SESSION
        assert warning["harness"] == "claude-code"
        assert warning["agents"] == [AGENT]
        assert warning["listing"]["worktree"] == str(landed.root)
        assert "would lose its checkout" in warning["detail"]
        assert document["finished"] == {
            "unmet": [],
            "pullRequest": {
                "number": 12,
                "url": "https://github.com/example/project/pull/12",
                "headCommit": landed.tip,
                "baseBranch": "main",
            },
            "finished": True,
        }
        assert document["personDoubt"] is None


def test_the_check_names_the_ignored_content_its_command_deletes(
    landed: Landed,
) -> None:
    (landed.path / ".venv").mkdir()
    (landed.path / ".venv" / "file").write_text("x\n")

    report = landed.check()

    assert report.remove_commands[0].endswith("--delete-branch --delete-ignored")
    assert "ignored path" in describe_removability(report)[-1]


def test_github_is_not_asked_where_no_sub_agent_is_listed(landed: Landed) -> None:
    publish_subagent(
        session_directory(landed.root), landed.root, "SubagentStop", AGENT, minute=50
    )

    preview = landed.preview()

    assert preview.targets[0].available is True
    assert preview.finished is None
    assert landed.remove(preview).succeeded is True
    assert landed.github.asked == 0


def test_the_check_keeps_a_branch_another_worktree_uses(
    landed: Landed, tmp_path: Path
) -> None:
    # Dashpot's command refuses to delete such a Branch, so it is not told to.
    git(
        landed.root,
        "worktree",
        "add",
        "-q",
        "--force",
        str(tmp_path / "twin"),
        "feat",
    )

    assert landed.check().remove_commands == (f"dashpot worktree remove {landed.path}",)


def test_a_finished_branch_that_is_not_on_its_upstream_is_removable(
    landed: Landed,
) -> None:
    # A squash merge leaves its commits on no upstream, which holds a Branch
    # up only where nothing shows that its Pull Request merged them.
    git(landed.path, "branch", "-q", "--set-upstream-to", "origin/main", "feat")

    assert landed.check().removable is True


# --- Only a person ------------------------------------------------------------


def test_an_agent_is_blocked_as_before_and_told_why(landed: Landed) -> None:
    before = inspect_cleanup(landed.request, lookup=LIVE, scan=scan_of())
    landed.finished = FinishedCheck(landed.github, an_agent)

    preview = landed.preview()

    assert preview.targets == before.targets
    assert preview.finished is None
    assert preview.person_doubt == DOUBT
    assert landed.github.asked == 0
    said = (
        "Only a person may remove a finished Worktree while sub-agents are "
        f"listed, and this command may be an agent's: {DOUBT}."
    )
    assert f"      {said}" in describe_cleanup_preview(preview)
    report = landed.check()
    assert report.removable is False
    assert f"  {said}" in describe_removability(report)
    refused = landed.remove(preview)
    assert f"{' ' * 16}{said}" in describe_cleanup_report(refused)
    assert landed.path.exists()


def test_a_persons_preview_does_not_carry_over_to_an_agent(landed: Landed) -> None:
    preview = landed.preview()

    report = landed.remove(preview, finished=FinishedCheck(landed.github, an_agent))

    assert report.changed is True
    assert landed.path.exists()


def test_the_production_check_asks_who_runs_it(
    landed: Landed, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Every surface builds its check so, and an agent's asks GitHub nothing.
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "an-agent")
    asked = FinishedCheck.asking_github(5)
    landed.finished = replace(asked, merged=landed.github)

    preview = landed.preview()

    assert "sub-agent" in kinds(preview.targets[0])
    assert preview.person_doubt is not None
    assert "CLAUDE_CODE_SESSION_ID" in preview.person_doubt
    assert landed.github.asked == 0


@pytest.mark.parametrize("agent", [True, False], ids=["agent", "person"])
def test_the_command_line_asks_who_runs_it(
    landed: Landed,
    agent: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(landed.root)
    finished = FinishedCheck(landed.github, an_agent if agent else a_person)
    monkeypatch.setattr(
        FinishedCheck, "asking_github", classmethod(lambda _cls, _timeout: finished)
    )
    with (
        mock.patch.object(
            cli_worktrees, "check_worktree", partial(check_worktree, lookup=LIVE)
        ),
        mock.patch.object(
            composition, "inspect_cleanup", partial(inspect_cleanup, lookup=LIVE)
        ),
        mock.patch.object(
            composition, "perform_cleanup", partial(perform_cleanup, lookup=LIVE)
        ),
    ):
        assert cli.main(["worktree", "check", str(landed.path), "--json"]) == 0
        checked = json.loads(capsys.readouterr().out)
        status = cli.main(["worktree", "remove", str(landed.path), "--json"])
        removed = json.loads(capsys.readouterr().out)

    assert checked["removable"] is not agent
    assert (status == 0) is not agent
    assert removed["performed"] is not agent
    assert landed.path.exists() is agent
    if not agent:
        (warning,) = removed["preview"]["subAgentWarnings"]
        assert warning["agents"] == [AGENT]


# --- What is not finished stays blocked ---------------------------------------


def test_a_new_branch_stays_blocked(landed: Landed) -> None:
    # It reads as integrated, like one landed by a fast-forward.
    git(landed.path, "checkout", "-q", "-b", "new", "main")

    failed = assert_kept(landed, "pull-request")

    assert failed["pull-request"] == (
        "GitHub has no merged Pull Request of the Branch new"
    )
    note = describe_cleanup_preview(landed.preview())
    assert (
        "      This Worktree is not known to be finished, so the listed "
        f"sub-agents block it: {failed['pull-request']}."
    ) in note


def test_a_branch_cut_from_a_landed_one_stays_blocked(landed: Landed) -> None:
    git(landed.path, "checkout", "-q", "-b", "next")

    assert_kept(landed, "pull-request")


def test_a_later_commit_that_undoes_the_work_stays_blocked(landed: Landed) -> None:
    # Its content reads as integrated, though the commit never landed (#820).
    git(landed.path, "commit", "-q", "--allow-empty", "-m", "later")

    assert_kept(landed, "pull-request")


def test_a_later_commit_with_work_stays_blocked(landed: Landed) -> None:
    commit(landed.path, "later", path="later.txt")

    assert_kept(landed, "integrated", "pull-request")


def test_a_merge_git_does_not_find_stays_blocked_and_says_why(
    tmp_path: Path,
) -> None:
    landed = Landed(tmp_path)
    # The last fetch was before the merge.
    track(landed.root, "main", "main~1")

    failed = assert_kept(landed, "integrated")

    assert failed["integrated"] == (
        f"Pull Request #12 merged feat at {landed.tip[:7]}, but Git does not find "
        "its work on origin/main: fetch if the last fetch was before the merge, "
        "or compare the two if the work changed as it merged"
    )
    assert any(
        failed["integrated"] in line for line in describe_removability(landed.check())
    )


def test_a_detached_head_stays_blocked(landed: Landed) -> None:
    git(landed.path, "checkout", "-q", "--detach")

    assert_kept(landed, "branch")
    assert landed.github.asked == 0


def test_a_dirty_worktree_stays_blocked(landed: Landed) -> None:
    (landed.path / "draft").write_text("unsaved\n")

    assert "dirty" in assert_kept(landed, "unobstructed")["unobstructed"]
    assert landed.github.asked == 0


def test_a_locked_worktree_stays_blocked(landed: Landed) -> None:
    git(landed.root, "worktree", "lock", str(landed.path))

    assert "locked" in assert_kept(landed, "unobstructed")["unobstructed"]


def test_a_protected_checkout_stays_blocked(landed: Landed) -> None:
    preview = inspect_cleanup(
        landed.request,
        lookup=LIVE,
        scan=scan_of(),
        protected=[landed.path],
        finished=landed.finished,
    )

    assert kinds(preview.targets[0]) == {"protected", "sub-agent"}
    assert set(unmet(preview)) == {"unobstructed"}


def _session_inside(landed: Landed) -> None:
    publish_subagent(
        session_directory(landed.path),
        landed.path,
        "SubagentStart",
        "aother",
        session="77777777-aaaa-4bbb-8ccc-222222222222",
    )


def _run_inside(landed: Landed) -> None:
    bind_lead(landed.path)


def _unread_run_inside(landed: Landed) -> None:
    store = WorkStore(landed.path).directory
    store.mkdir(parents=True)
    (store / "broken.json").write_text("{")


def _worktree_inside(landed: Landed) -> None:
    nested = landed.path / ".dashpot" / "nested"
    git(landed.root, "worktree", "add", "-q", "--detach", str(nested), "main")


OCCUPANTS: dict[str, Callable[[Landed], None]] = {
    "agent-session": _session_inside,
    "agent-run": _run_inside,
    "work-store": _unread_run_inside,
    "nested-worktree": _worktree_inside,
}


@pytest.fixture
def ignoring(landed: Landed) -> Landed:
    """A Finished Worktree whose own ``.dashpot`` does not make it dirty."""
    exclude = landed.root / ".git" / "info" / "exclude"
    exclude.write_text(".dashpot/\n")
    return landed


@pytest.mark.parametrize("kind", OCCUPANTS)
def test_an_occupant_is_never_lifted_with_the_sub_agents(
    ignoring: Landed, kind: str
) -> None:
    OCCUPANTS[kind](ignoring)

    preview = ignoring.preview()

    assert kind in kinds(preview.targets[0])
    assert preview.sub_agent_warnings == ()
    assert kind in unmet(preview)["unobstructed"]
    assert ignoring.check().removable is False


@pytest.mark.parametrize("kind", OCCUPANTS)
def test_an_occupant_that_arrives_before_a_step_refuses_it(
    ignoring: Landed, kind: str
) -> None:
    preview = ignoring.preview()
    ignoring.github.before[3] = lambda: OCCUPANTS[kind](ignoring)

    report = ignoring.remove(preview)

    assert report.results[0].outcome == "refused"
    assert kind in report.results[0].detail
    assert ignoring.path.exists()


def _corrupt(store: Path) -> None:
    (store / "session.json").write_text("{")


def _newer(store: Path) -> None:
    (store / "session.json").write_text('{"version": 3}')


def _unlistable(store: Path) -> None:
    store.rmdir()
    store.write_text("")


@pytest.mark.parametrize("spoil", [_corrupt, _newer, _unlistable])
def test_an_unreadable_hook_record_stays_blocked(
    ignoring: Landed, spoil: Callable[[Path], None]
) -> None:
    # It may place an Agent Session here that observation cannot show.
    store = session_directory(ignoring.path)
    store.mkdir(parents=True)
    spoil(store)

    preview = ignoring.preview()

    assert kinds(preview.targets[0]) == {"sub-agent"}
    assert str(store) in unmet(preview)["sessions-read"]
    assert ignoring.github.asked == 0


def test_a_hook_record_with_a_malformed_field_stays_blocked(landed: Landed) -> None:
    (record,) = session_directory(landed.root).glob("*.json")
    written = json.loads(record.read_text())
    record.write_text(json.dumps({**written, "branch": 7}))

    assert set(unmet(landed.preview())) == {"sessions-read"}


@pytest.mark.parametrize("recreated", [False, True])
def test_an_assignment_to_a_worktree_since_moved_stays_blocked(
    landed: Landed, tmp_path: Path, recreated: bool
) -> None:
    bind_lead(landed.root, assignment(AGENT, 472, landed.path))
    moved = tmp_path / "moved"
    git(landed.root, "worktree", "move", str(landed.path), str(moved))
    was, landed.path = landed.path, moved
    if recreated:
        # As a Worker does that still writes to the path it was given.
        (was / ".dashpot").mkdir(parents=True)

    reason = assert_kept(landed, "unassigned")["unassigned"]

    assert str(was) in reason
    assert AGENT in reason
    assert "dashpot work unassign" in reason


def test_a_process_inside_stays_blocked(landed: Landed) -> None:
    shell = ProcessDirectory(4242, 1, "bash", landed.path.resolve())

    preview = landed.preview(scan_of(shell))

    assert kinds(preview.targets[0]) == {"process", "sub-agent"}
    assert "process" in unmet(preview)["unobstructed"]


def test_an_incomplete_process_scan_stays_blocked(landed: Landed) -> None:
    preview = landed.preview(scan_of(incomplete="lsof-timeout"))

    assert kinds(preview.targets[0]) == {"sub-agent"}
    assert "were not all checked" in unmet(preview)["processes-checked"]
    assert landed.github.asked == 0


def test_an_unknown_integration_branch_stays_blocked(landed: Landed) -> None:
    git(landed.root, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
    git(landed.root, "update-ref", "-d", "refs/remotes/origin/main")
    git(landed.root, "branch", "-m", "main", "trunk")

    assert "no Integration Branch" in assert_kept(landed, "integrated")["integrated"]


def test_an_integration_git_cannot_tell_stays_blocked(
    landed: Landed, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "dashpot.repository.cleanup.obstacles.assess_content_integration",
        lambda *_args: None,
    )

    assert "Git could not tell" in unmet(landed.preview())["integrated"]


def _fails(*_args: object, **_options: object) -> NoReturn:
    raise GitError(("git",), Path(), detail="object store unreadable")


def test_an_integration_git_fails_to_compare_stays_blocked(
    landed: Landed, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("dashpot.repository.cleanup.finished.integration_fact", _fails)

    reason = unmet(landed.preview())["integrated"]

    assert "Git could not tell whether origin/main holds its work" in reason


def test_refs_that_cannot_be_read_are_not_finished(
    landed: Landed, monkeypatch: pytest.MonkeyPatch
) -> None:
    located = locate_worktree(landed.root, landed.path)
    monkeypatch.setattr(RefIndex, "read", _fails)

    verdict = assess_finished(
        located, (), unchecked_processes=None, merged=landed.github
    )

    assert [one.condition for one in verdict.unmet] == ["branch"]
    assert landed.github.asked == 0


def test_a_branch_that_moved_since_it_was_located_is_not_finished(
    landed: Landed,
) -> None:
    located = locate_worktree(landed.root, landed.path)
    git(landed.path, "commit", "-q", "--allow-empty", "-m", "late")

    verdict = assess_finished(
        located, (), unchecked_processes=None, merged=landed.github
    )

    assert "is not at the commit" in verdict.unmet[0].reason
    assert landed.github.asked == 0


def test_a_git_failure_before_a_step_refuses_it(
    landed: Landed, monkeypatch: pytest.MonkeyPatch
) -> None:
    preview = landed.preview()
    landed.github.before[3] = lambda: monkeypatch.setattr(
        "dashpot.repository.cleanup.perform.locate_worktree", _fails
    )

    report = landed.remove(preview)

    assert report.results[0].outcome == "refused"
    assert "no longer known to be finished" in report.results[0].detail
    assert landed.path.exists()


@pytest.mark.parametrize("listed", [True, False], ids=["listed", "unlisted"])
def test_an_assigned_worker_stays_blocked(landed: Landed, listed: bool) -> None:
    worker = AGENT if listed else "awaiting"
    bind_lead(landed.root, assignment(worker, 472, landed.path))

    failed = assert_kept(landed, "unassigned")

    assert failed["unassigned"] == (
        "1 Worker assigned to this Worktree, on example/project#472"
    )
    assert landed.github.asked == 0


def test_an_assignment_elsewhere_clears_and_holds_nothing(landed: Landed) -> None:
    bind_lead(landed.root, assignment(AGENT, 472, landed.root))

    preview = landed.preview()

    assert preview.targets[0].available is True
    (warning,) = preview.sub_agent_warnings
    assert warning.listing.workers[0].worker_id == AGENT


def test_an_unreadable_agent_run_stays_blocked(landed: Landed) -> None:
    store = WorkStore(landed.root).directory
    store.mkdir(parents=True)
    (store / "broken.json").write_text("{")

    assert (
        "could not be read"
        in assert_kept(landed, "assignments-read")["assignments-read"]
    )


def test_a_work_store_that_cannot_be_listed_stays_blocked(landed: Landed) -> None:
    # Read as a directory it is not there, which must not pass for empty.
    store = WorkStore(landed.root).directory
    store.parent.mkdir(parents=True, exist_ok=True)
    store.write_text("")

    reason = assert_kept(landed, "assignments-read")["assignments-read"]

    assert str(landed.root) in reason


def test_a_locked_worktree_that_is_away_may_hold_an_assignment(
    landed: Landed, tmp_path: Path
) -> None:
    away = tmp_path / "away"
    git(landed.root, "worktree", "add", "-q", "-b", "portable", str(away), "main")
    git(landed.root, "worktree", "lock", str(away))
    away.rename(tmp_path / "unmounted")

    assert str(away) in assert_kept(landed, "assignments-read")["assignments-read"]

    # One that is simply gone has no records left.
    git(landed.root, "worktree", "unlock", str(away))
    assert landed.preview().targets[0].available is True


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (completed(stderr="error connecting to api", returncode=1), "connecting"),
        (completed(stderr="API rate limit exceeded", returncode=1), "rate limit"),
        (completed(stderr="gh auth login", returncode=4), "gh auth login"),
        (completed("not json"), "malformed"),
        (page(), "no merged Pull Request"),
        (page(node(headRefOid="b" * 40)), "and the Branch is now at"),
        (None, "into release, not into main"),
    ],
    ids=[
        "unreachable",
        "rate-limited",
        "signed-out",
        "unreadable",
        "missing",
        "other-head",
        "other-base",
    ],
)
def test_no_answer_from_github_keeps_the_block(
    landed: Landed, answer: CommandResult | None, reason: str
) -> None:
    write_project_config(landed.root, issue_source={"kind": "github"})
    # Only the test knows the tip that merged into another Branch.
    if answer is None:
        answer = page(node(headRefOid=landed.tip, baseRefName="release"))
    landed.finished = FinishedCheck(
        github_merged_pull_requests(5, runner=FakeGitHub(answer)), a_person
    )

    preview = landed.preview()

    assert kinds(preview.targets[0]) == {"sub-agent"}
    assert reason in unmet(preview)["pull-request"]
    # The Sub-agent Override is what it was.
    assert override_offer(preview) == {
        ListedSubagents(PARENT_SESSION, frozenset({AGENT}))
    }


def test_a_local_markdown_project_stays_blocked(landed: Landed) -> None:
    write_project_config(landed.root)
    github = FakeGitHub()
    landed.finished = FinishedCheck(
        github_merged_pull_requests(5, runner=github), a_person
    )

    assert "no Pull Requests" in assert_kept(landed, "pull-request")["pull-request"]
    assert github.asked == []


def test_the_verdict_answers_for_a_worktree_no_sub_agent_holds(
    landed: Landed,
) -> None:
    located = locate_worktree(landed.root, landed.path)
    ask = partial(
        assess_finished, located, unchecked_processes=None, merged=landed.github
    )

    assert ask(()).finished is True
    landed.github.forget()
    assert [one.condition for one in ask(()).unmet] == ["pull-request"]


# --- Between the preview and each step ----------------------------------------


def test_a_sub_agent_that_starts_makes_the_preview_stale(landed: Landed) -> None:
    preview = landed.preview()
    list_agents(landed.root, AGENT, "alate")

    report = landed.remove(preview)

    assert report.changed is True
    assert report.refusals == (CHANGED_SINCE_PREVIEW,)
    (warning,) = report.preview.sub_agent_warnings
    assert warning.agents == ("alate", AGENT)
    assert landed.path.exists()
    assert landed.remove(report.preview).succeeded is True


def test_what_only_explains_the_sub_agents_leaves_the_preview_current(
    landed: Landed,
) -> None:
    preview = landed.preview()
    bind_lead(landed.root, assignment(AGENT, 472, landed.root))

    assert landed.preview().fingerprint == preview.fingerprint


def _late_commit(landed: Landed) -> None:
    git(landed.path, "commit", "-q", "--allow-empty", "-m", "late")


CHANGES: dict[str, tuple[Callable[[Landed], object], str]] = {
    "dirty": (lambda one: (one.path / "draft").write_text("x\n"), "dirty"),
    "commit": (_late_commit, "did not merge feat"),
    "detached": (
        lambda one: git(one.path, "checkout", "-q", "--detach"),
        "no Branch checked out",
    ),
    "assigned": (
        lambda one: bind_lead(one.root, assignment("anew", 472, one.path)),
        "assigned to this Worktree",
    ),
    "unread": (
        lambda one: WorkStore(one.root).directory.parent.joinpath("work").touch(),
        "could not be read",
    ),
    "unintegrated": (
        lambda one: track(one.root, "main", "main~1"),
        "Git does not find its work",
    ),
    "github": (lambda one: one.github.forget(), "no merged Pull Request"),
    "sub-agent": (
        lambda one: list_agents(one.root, "alate"),
        "1 sub-agent the preview did not name is now listed as working: alate",
    ),
}


@pytest.mark.parametrize("change", CHANGES)
def test_what_changes_before_a_step_refuses_that_step(
    landed: Landed, change: str
) -> None:
    preview = landed.preview()
    act, reason = CHANGES[change]
    # The preview asked once and the re-inspection asks again; the third
    # question belongs to the check just before the Worktree's removal.
    landed.github.before[3] = lambda: act(landed)

    report = landed.remove(preview)

    tree, its_branch = report.results
    assert tree.outcome == "refused"
    assert tree.detail.startswith("not attempted: ")
    assert reason in tree.detail
    assert its_branch.outcome == "refused"
    assert landed.path.exists()
    assert git(landed.root, "branch", "--list", "feat") != ""


@pytest.mark.parametrize("incomplete", [True, False], ids=["incomplete", "process"])
def test_a_process_check_that_fails_before_a_step_refuses_it(
    landed: Landed, incomplete: bool
) -> None:
    preview = landed.preview()
    shell = ProcessDirectory(4242, 1, "bash", landed.path.resolve())
    late = (
        WorkingDirectories(incomplete="lsof-timeout")
        if incomplete
        else WorkingDirectories((shell,))
    )

    report = landed.remove(
        preview, scan=lambda: late if landed.github.asked > 2 else WorkingDirectories()
    )

    assert report.results[0].outcome == "refused"
    assert ("not all checked" if incomplete else "process") in report.results[0].detail
    assert landed.path.exists()


def test_a_sub_agent_that_stops_before_a_step_does_not_refuse_it(
    landed: Landed,
) -> None:
    preview = landed.preview()
    landed.github.before[3] = lambda: publish_subagent(
        session_directory(landed.root), landed.root, "SubagentStop", AGENT, minute=50
    )

    assert landed.remove(preview).succeeded is True


def test_the_branch_at_the_remote_waits_for_the_same_check(
    landed: Landed, tmp_path: Path
) -> None:
    bare = serve(tmp_path, landed.root, "feat")
    preview = landed.preview()
    landed.github.before[3] = landed.github.forget

    report = landed.remove(preview, "remote-branch", "worktree", "local-branch")

    assert report.results[0].kind == "remote-branch"
    assert {one.outcome for one in report.results} == {"refused"}
    assert git(bare, "for-each-ref", "refs/heads/feat") != ""
    assert landed.path.exists()


def test_each_step_up_to_the_removal_asks_again(landed: Landed, tmp_path: Path) -> None:
    serve(tmp_path, landed.root, "feat")
    preview = landed.preview()

    report = landed.remove(preview, "remote-branch", "worktree", "local-branch")

    assert report.succeeded is True
    # Preview, re-inspection, the remote Branch and the Worktree; the local
    # Branch goes once no sub-agent can be working in the Worktree.
    assert landed.github.asked == 4


# --- Beside the Sub-agent Override --------------------------------------------


def test_an_acknowledgement_it_does_not_need_is_held_to_the_same_set(
    landed: Landed,
) -> None:
    preview = landed.preview()
    log: EventLog = memory_log()
    assert override_offer(preview) == frozenset()
    exact = frozenset({ListedSubagents(PARENT_SESSION, frozenset({AGENT}))})
    other = frozenset({ListedSubagents(PARENT_SESSION, frozenset({"another"}))})

    refused = landed.remove(preview, despite=other)
    assert refused.performed is False
    assert "not the" in refused.refusals[0]

    confirmation = CleanupConfirmation(
        landed.request,
        preview.fingerprint,
        (preview.targets[0].identity,),
        despite_subagents=exact,
        listed=exact,
    )
    with mock.patch(
        "test_subagent_override.perform_cleanup",
        partial(perform_cleanup, finished=landed.finished),
    ):
        report = perform(confirmation, lookup=LIVE, log=log)
    assert report.succeeded is True
    assert [one.agents for one in acknowledgements(log)] == [(AGENT,)]


# --- The dashboard's Cleanup dialog -------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("width", [120, 48])
async def test_the_dialog_offers_a_finished_worktree_with_the_warning(
    landed: Landed, width: int
) -> None:
    snapshot = observed(
        local("main"), local("feat"), anchor=str(landed.root), worktree=str(landed.path)
    )
    app = dashboard_app(
        SequenceCollector(snapshot),
        refresh_seconds=0,
        cleaner=replace(InspectingCleaner(LIVE), finished=landed.finished),
    )

    async with app.run_test(size=(width, 60)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(
            app,
            pilot,
            "worktrees-pane",
            row_key("worktree", PROJECT, str(landed.path)),
        )
        await pilot.press("x")
        screen = await await_cleanup_preview(app)
        await settle_screen(app, pilot, "the Cleanup preview")

        shown = details(app)
        assert "Finished: Pull Request #12 merged its Branch" in shown
        assert f"Claude Code session {PARENT_SESSION} at repo" in shown
        assert "would lose its checkout and the ignored files in it." in shown
        assert AGENT in shown
        # Nothing to vouch for: the Worktree is offered as it stands.
        assert not screen.query("#cleanup-despite-subagents")
        assert not screen.query_one("#cleanup-confirm", Button).disabled
        assert "despite 1 sub-agent listed as working in 1 session" in callout_text(app)
        confirm_button(app).press()
        await wait_until(lambda: app.cleanups.cleaning == {})
    assert not landed.path.exists()


@pytest.mark.asyncio
async def test_the_dialog_says_why_the_block_is_kept(landed: Landed) -> None:
    landed.github.forget()
    snapshot = observed(
        local("main"), local("feat"), anchor=str(landed.root), worktree=str(landed.path)
    )
    app = dashboard_app(
        SequenceCollector(snapshot),
        refresh_seconds=0,
        cleaner=replace(InspectingCleaner(LIVE), finished=landed.finished),
    )

    async with app.run_test(size=(120, 60)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(
            app,
            pilot,
            "worktrees-pane",
            row_key("worktree", PROJECT, str(landed.path)),
        )
        await pilot.press("x")
        screen = await await_cleanup_preview(app)
        await settle_screen(app, pilot, "the Cleanup preview")

        said = [
            str(one.render())
            for one in screen.query(".cleanup-blocker").results(Static)
        ]
        assert (
            "This Worktree is not known to be finished, so the listed sub-agents "
            "block it: GitHub has no merged Pull Request of the Branch feat."
        ) in said
        # The Sub-agent Override is still a person's to give.
        assert screen.query("#cleanup-despite-subagents")
        await pilot.press("escape")


def test_the_dashboards_own_cleaner_applies_the_check(landed: Landed) -> None:
    cleaner = GitCleanupAdapter(10, landed.finished)
    with (
        mock.patch.object(
            adapter, "inspect_cleanup", partial(inspect_cleanup, lookup=LIVE)
        ),
        mock.patch.object(
            adapter, "perform_cleanup", partial(perform_cleanup, lookup=LIVE)
        ),
    ):
        preview = cleaner.inspect(landed.request, protected=())
        report = cleaner.perform(
            CleanupConfirmation(
                landed.request,
                preview.fingerprint,
                (preview.targets[0].identity,),
            ),
            protected=(),
        )

    assert len(preview.sub_agent_warnings) == 1
    assert report.succeeded is True
    assert not landed.path.exists()


def test_the_dashboards_check_shares_its_rate_limit_pause(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: dict[str, Any] = {}

    class Dashboard:
        return_code = 0

        def __init__(self, _collector: object, **options: object) -> None:
            built.update(options)

        def run(self) -> None: ...

    monkeypatch.setattr(launch, "DashpotApp", Dashboard)
    shared = LatestRateLimit()
    with mock.patch.object(FinishedCheck, "asking_github") as asking:
        launch.run_dashboard(
            mock.Mock(),
            {},
            rate_limit=shared,
            refresh_seconds=0,
            query_refresh_seconds=0,
            unattended_seconds=None,
            timeout=7,
            event_log=None,
        )

    asking.assert_called_once_with(7, latest_rate_limit=shared)
    assert built["cleaner"].finished is asking.return_value

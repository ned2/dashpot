"""List the Finished Worktrees of a Project and remove the confirmed ones (#818).

One confirmation removes several Worktrees, so each test holds the list to
what is finished, and each removal to what was listed. Every Repository here
is a throwaway in the test's temporary directory, and GitHub is a fake.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any, override
from unittest import mock

import pytest

from dashpot.core.git import GitError
from dashpot.issues.merged_pull_requests import (
    MergeAnswer,
    MergedPullRequest,
    MergeLookupError,
    MergeQuestion,
    github_merged_pull_requests,
    read_merged_pull_requests,
)
from dashpot.repository.cleanup import (
    FinishedCheck,
    FinishedWorktree,
    FinishedWorktreeList,
    Vacate,
    WorktreeCleanupRequest,
    WorktreeRemoval,
    describe_removals,
    inspect_cleanup,
    removal_summary,
)
from dashpot.repository.cleanup import (
    finished_worktrees as module,
)
from dashpot.repository.cleanup import perform as perform_module
from dashpot.repository.cleanup.adapter import GitFinishedCleanupAdapter
from dashpot.repository.cleanup.finished_worktrees import (
    list_finished_worktrees,
    remove_finished_worktrees,
)
from dashpot.sessions.hook_records import session_directory
from dashpot.sessions.work_store import WorkStore
from dashpot.sessions.working_directories import (
    ProcessDirectory,
    ProcessScan,
    WorkingDirectories,
)
from factories import (
    completed,
    git,
    keep_git_directory_apart,
    write_project_config,
)
from helpers import scan_of
from test_cleanup import (
    branch,
    clone_inside,
    commit,
    publish_subagent,
    repo,
    serve,
    track,
)
from test_cleanup_scenarios import refs, squash_merge, worktree_paths
from test_finished_worktree import (
    AGENT,
    DECLARED,
    DOUBT,
    Merges,
    a_person,
    an_agent,
)
from test_merged_pull_requests import FakeGitHub, connection, node, page, pages
from test_sub_agent_blocker import LIVE, assignment, bind_lead, list_agents

UNREACHABLE = "gh could not reach api.github.com"


@pytest.fixture(autouse=True)
def _global_hook_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the global hook store in the test's own directory."""
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "global-state"))


class Several(Merges):
    """GitHub as the list asks it: about several Branches at once, then about each.

    ``offline`` holds the numbered questions about one Branch it cannot be
    asked, the first removal's being 1, and 0 stands for the list's own.
    """

    def __init__(self, *merged: tuple[str, str, str]) -> None:
        super().__init__(*merged)
        self.together: list[tuple[MergeQuestion, ...]] = []
        self.offline: set[int] = set()

    def several(
        self, root: Path, questions: Sequence[MergeQuestion], /
    ) -> Mapping[MergeQuestion, MergeAnswer]:
        self.together.append(tuple(questions))
        if 0 in self.offline:
            return {one: _unreachable(one.branch) for one in questions}
        alone = Merges()
        alone.merged = self.merged
        return module.answer_together(FinishedCheck(alone, a_person), root, questions)

    @override
    def __call__(
        self, root: Path, /, *, branch: str, base: str, head: str
    ) -> MergedPullRequest:
        if self.asked + 1 in self.offline:
            self.asked += 1
            raise _unreachable(branch)
        return super().__call__(root, branch=branch, base=base, head=head)


def _unreachable(name: str) -> MergeLookupError:
    return MergeLookupError(
        f"GitHub could not say whether a Pull Request merged {name}: {UNREACHABLE}",
        UNREACHABLE,
    )


class Finished:
    """A Repository with several squash-merged Branches, each in its own Worktree."""

    def __init__(self, tmp_path: Path, *names: str) -> None:
        self.root = repo(tmp_path)
        # What the store writes inside a Worktree must not make it dirty.
        (self.root / ".git" / "info" / "exclude").write_text(".dashpot/\n")
        self.directory = tmp_path / "worktrees"
        self.names = names
        tips = {name: branch(self.root, name) for name in names}
        landings: dict[str, str] = {}
        for number, name in enumerate(names, 12):
            squash_merge(self.root, name, f"{name} (#{number})")
            landings[name] = git(self.root, "rev-parse", "main")
        for name in names:
            git(self.root, "worktree", "add", "-q", str(self.path(name)), name)
        self.github = Several(*((name, "main", tips[name]) for name in names))
        self.github.merged = {
            asked: merged.model_copy(update={"landing_commit": landings[asked[0]]})
            for asked, merged in self.github.merged.items()
        }
        self.check = FinishedCheck(
            self.github, a_person, merged_together=self.github.several
        )

    def path(self, name: str) -> Path:
        return self.directory / name

    def list(
        self,
        *,
        scan: ProcessScan | None = None,
        protected: Sequence[Path] = (),
        anchors: Sequence[Path] | None = None,
    ) -> FinishedWorktreeList:
        return list_finished_worktrees(
            anchors if anchors is not None else [self.root],
            finished=self.check,
            lookup=LIVE,
            scan=scan or scan_of(),
            protected=protected,
        )

    def remove(
        self,
        confirmed: Sequence[FinishedWorktree],
        *,
        scan: ProcessScan | None = None,
        stopping: Callable[[], bool] = lambda: False,
        progress: Callable[[WorktreeRemoval], None] = lambda _removal: None,
        vacated: Vacate = nullcontext,
    ) -> tuple[WorktreeRemoval, ...]:
        return remove_finished_worktrees(
            confirmed,
            finished=self.check,
            lookup=LIVE,
            scan=scan or scan_of(),
            stopping=stopping,
            progress=progress,
            vacated=vacated,
        )


@pytest.fixture
def three(tmp_path: Path) -> Finished:
    return Finished(tmp_path, "one", "two", "zed")


def listed(found: FinishedWorktreeList) -> list[str]:
    return [Path(one.path).name for one in found.worktrees]


def left_out(found: FinishedWorktreeList) -> dict[str, tuple[str, ...]]:
    return {Path(one.path).name: one.reasons for one in found.left_out}


def came_to(removals: Sequence[WorktreeRemoval]) -> list[tuple[str, str]]:
    return [(Path(one.path).name, one.outcome) for one in removals]


# --- The list -----------------------------------------------------------------


def test_every_finished_worktree_is_listed_with_one_request(three: Finished) -> None:
    before = refs(three.root)

    found = three.list()

    assert listed(found) == ["one", "two", "zed"]
    assert found.left_out == ()
    assert found.notes == ()
    assert found.unfetched == 0
    # Each starts with its Worktree and the Branch a Cleanup of it alone would.
    assert [one.selected for one in found.worktrees] == [
        (f"worktree:{three.path(name)}", f"local:refs/heads/{name}")
        for name in three.names
    ]
    assert [len(asked) for asked in three.github.together] == [3]
    assert three.github.asked == 0
    # Listing changes nothing.
    assert refs(three.root) == before
    assert all(three.path(name).is_dir() for name in three.names)


def test_the_list_needs_no_sub_agent_to_be_listed_and_no_absence_of_one(
    three: Finished,
) -> None:
    list_agents(three.root, AGENT)

    found = three.list()

    assert listed(found) == ["one", "two", "zed"]
    assert all(one.preview.sub_agent_warnings for one in found.worktrees)


def test_ignored_content_and_branches_follow_a_single_cleanup(
    tmp_path: Path, three: Finished
) -> None:
    serve(tmp_path, three.root, "one")
    track(three.root, "one", "one")
    (three.path("two") / ".venv").mkdir()
    (three.path("two") / ".venv" / "file").write_text("x\n")

    one, two, _zed = three.list().worktrees

    alone = inspect_cleanup(one.request, lookup=LIVE, scan=scan_of())
    assert one.preview.targets == alone.targets
    assert "remote:origin:refs/heads/one" in one.selected
    assert one.preview.ignored == ()
    assert two.preview.ignored == (".venv/",)


def _dirty(three: Finished) -> None:
    (three.path("two") / "draft").write_text("unsaved\n")


def _locked(three: Finished) -> None:
    git(three.root, "worktree", "lock", str(three.path("two")))


def _nested(three: Finished) -> None:
    inner = three.path("two") / ".dashpot" / "inner"
    git(three.root, "worktree", "add", "-q", "--detach", str(inner), "main")


def _session(three: Finished) -> None:
    publish_subagent(
        session_directory(three.path("two")),
        three.path("two"),
        "SubagentStart",
        "aother",
        session="77777777-aaaa-4bbb-8ccc-222222222222",
    )


def _run(three: Finished) -> None:
    bind_lead(three.path("two"))


def _assigned(three: Finished) -> None:
    bind_lead(three.root, assignment("aworker", 471, three.path("two")))


def _detached(three: Finished) -> None:
    git(three.path("two"), "checkout", "-q", "--detach")


def _later_work(three: Finished) -> None:
    commit(three.path("two"), "later", path="later.txt")


def _never_merged(three: Finished) -> None:
    three.github.merged = {
        asked: merged
        for asked, merged in three.github.merged.items()
        if asked[0] != "two"
    }


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (_dirty, "dirty: "),
        (_locked, "locked: "),
        (_nested, "nested-worktree: "),
        (_session, "agent-session: "),
        (_run, "agent-run: "),
        (_assigned, "1 Worker assigned to this Worktree, on "),
        (_detached, "it has no Branch checked out"),
        (_later_work, "GitHub has no merged Pull Request of the Branch two"),
        (_never_merged, "GitHub has no merged Pull Request of the Branch two"),
    ],
)
def test_what_is_not_finished_is_left_out_with_its_reason(
    three: Finished, change: Callable[[Finished], None], reason: str
) -> None:
    change(three)

    found = three.list()

    assert listed(found) == ["one", "zed"]
    assert any(said.startswith(reason) for said in left_out(found)["two"])
    assert found.notes == ()


def test_the_main_worktree_is_never_listed_nor_explained(three: Finished) -> None:
    # Its Branch has a merged Pull Request too, so only its role keeps it out.
    main = git(three.root, "rev-parse", "main")
    three.github.merged["main", "main", main] = next(
        iter(three.github.merged.values())
    ).model_copy(update={"head_commit": main})

    found = three.list()

    assert "repo" not in {*listed(found), *left_out(found)}


def test_the_checkout_of_a_separate_git_directory_is_never_listed_nor_explained(
    three: Finished, tmp_path: Path
) -> None:
    keep_git_directory_apart(three.root, tmp_path / "apart.git")
    # Each linked Worktree still names the Git directory where it was.
    git(three.root, "worktree", "repair", *(str(three.path(n)) for n in three.names))

    # Dashpot may run in the checkout, or know it only as a later anchor.
    for anchors in ([three.root], [three.path("zed"), three.root], [three.path("zed")]):
        found = three.list(anchors=anchors, protected=[three.path("zed"), three.root])

        assert listed(found) == ["one", "two"]
        assert set(left_out(found)) == {"zed"}
        assert found.notes == ()


def test_an_unknown_separate_checkout_leaves_every_worktree_out_and_is_said_once(
    three: Finished, tmp_path: Path
) -> None:
    keep_git_directory_apart(three.root, tmp_path / "apart.git")
    git(three.root, "worktree", "repair", *(str(three.path(n)) for n in three.names))
    here = [three.path("zed")]

    found = three.list(anchors=here, protected=here)

    assert found.worktrees == ()
    (note,) = found.notes
    assert note.startswith(
        "No Worktree of this Repository is known to be finished: the records of "
        "Agent Sessions, sub-agents and Worker Assignments at the main checkout"
    )
    assert "run Dashpot there, or list it as a Repository Anchor" in note
    assert left_out(found)["one"] == left_out(found)["two"] == ()
    assert three.github.together == []


def test_a_checkout_unknown_since_the_list_leaves_each_worktree_in_place(
    three: Finished, tmp_path: Path
) -> None:
    keep_git_directory_apart(three.root, tmp_path / "apart.git")
    git(three.root, "worktree", "repair", *(str(three.path(n)) for n in three.names))
    # Listed where the checkout is known, and confirmed where it no longer is.
    found = three.list(anchors=[three.path("zed")], protected=[three.root])

    removals = three.remove(found.worktrees)

    assert came_to(removals) == [(name, "skipped") for name in three.names]
    assert all(one.detail.startswith("checkout-unknown: ") for one in removals)
    assert all(three.path(name).is_dir() for name in three.names)


def test_an_assignment_at_a_separate_checkout_leaves_a_worktree_out_unasked(
    three: Finished, tmp_path: Path
) -> None:
    keep_git_directory_apart(three.root, tmp_path / "apart.git")
    git(three.root, "worktree", "repair", *(str(three.path(n)) for n in three.names))
    bind_lead(three.root, assignment("alate", 472, three.path("two")))

    found = three.list(
        anchors=[three.path("zed")], protected=[three.path("zed"), three.root]
    )

    assert listed(found) == ["one"]
    assert left_out(found)["two"][0].startswith("1 Worker assigned to this Worktree")
    assert [[one.branch for one in asked] for asked in three.github.together] == [
        ["one"]
    ]


def test_a_protected_checkout_is_never_listed(three: Finished) -> None:
    found = three.list(protected=[three.path("two")])

    assert listed(found) == ["one", "zed"]
    assert left_out(found)["two"][0].startswith("protected: ")


def test_a_worktree_holding_a_protected_checkout_is_left_out(
    three: Finished, tmp_path: Path
) -> None:
    with (three.root / ".git" / "info" / "exclude").open("a") as rules:
        rules.write(".venv/\n")
    clone = clone_inside(tmp_path, three.path("two"))

    found = three.list(protected=[clone])

    assert listed(found) == ["one", "zed"]
    assert left_out(found)["two"][0].startswith(
        f"protected: {clone} is inside this Worktree"
    )
    assert three.github.together[0][0].branch == "one"
    assert "two" not in [one.branch for one in three.github.together[0]]


def test_a_checkout_protected_inside_since_the_list_leaves_its_worktree_in_place(
    three: Finished, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "dashpot.sessions.working_directories.host_working_directories", scan_of()
    )
    with (three.root / ".git" / "info" / "exclude").open("a") as rules:
        rules.write(".venv/\n")
    clone = clone_inside(tmp_path, three.path("two"))
    dashboard = GitFinishedCleanupAdapter(10, three.check)
    found = dashboard.list([three.root], protected=[])

    removals = dashboard.remove(
        found.worktrees,
        protected=[clone],
        stopping=lambda: False,
        progress=lambda _removal: None,
    )

    assert came_to(removals) == [
        ("one", "removed"),
        ("two", "skipped"),
        ("zed", "removed"),
    ]
    assert removals[1].detail.startswith(f"protected: {clone} is inside")
    assert (clone / "uncommitted.txt").exists()


def test_a_terminal_inside_keeps_a_worktree_out(three: Finished) -> None:
    shell = ProcessDirectory(4242, 1, "bash", three.path("two") / "src")

    found = three.list(scan=scan_of(shell))

    assert listed(found) == ["one", "zed"]
    assert "pid 4242 (bash)" in left_out(found)["two"][0]


def test_one_reading_of_the_processes_serves_the_whole_list(three: Finished) -> None:
    read: list[None] = []

    def scan() -> WorkingDirectories:
        read.append(None)
        return WorkingDirectories()

    assert len(three.list(scan=scan).worktrees) == 3
    assert len(read) == 1


def test_processes_that_cannot_be_checked_are_said_once(three: Finished) -> None:
    found = three.list(scan=scan_of(incomplete="lsof-unavailable"))

    assert found.worktrees == ()
    assert set(left_out(found).values()) == {()}
    (note,) = found.notes
    assert note.startswith("No Worktree of this Repository is known to be finished: ")
    assert three.github.together == []


def test_an_assignment_to_a_moved_worktree_is_said_once(
    tmp_path: Path, three: Finished
) -> None:
    bind_lead(three.root, assignment("aworker", 471, tmp_path / "gone"))

    found = three.list()

    assert found.worktrees == ()
    (note,) = found.notes
    assert "no longer a Worktree of this Repository" in note
    assert "dashpot work unassign" in note
    assert left_out(found) == {"one": (), "two": (), "zed": ()}


def test_an_unread_agent_run_is_said_once(three: Finished) -> None:
    store = WorkStore(three.root).directory
    store.mkdir(parents=True)
    (store / "broken.json").write_text("{")

    found = three.list()

    assert found.worktrees == ()
    (note,) = found.notes
    assert "could not be read" in note


def test_a_merge_that_is_not_fetched_is_counted(three: Finished) -> None:
    track(three.root, "main", "main~1")

    found = three.list()

    assert listed(found) == ["one", "two"]
    assert found.unfetched == 1
    assert "fetch and check again" in left_out(found)["zed"][0]


def test_nothing_is_listed_while_github_cannot_be_asked(three: Finished) -> None:
    three.github.offline = {0}
    _dirty(three)

    found = three.list()

    assert found.worktrees == ()
    assert found.notes == (
        "Whether their Pull Requests merged could not be read, so 2 Worktrees "
        f"that may be finished are not listed: {UNREACHABLE}.",
    )
    # Neither is said to be unfinished: that is what is not known.
    assert list(left_out(found)) == ["two"]


def test_an_agent_is_refused_the_list_before_anything_is_read(three: Finished) -> None:
    three.check = replace(three.check, doubt=an_agent)

    found = three.list(scan=lambda: pytest.fail("the host was read"))

    assert found.worktrees == ()
    (note,) = found.notes
    assert note.startswith("Only a person may remove finished Worktrees together")
    assert DOUBT in note
    assert three.github.together == []


def test_two_anchors_of_one_repository_list_it_once(three: Finished) -> None:
    found = three.list(anchors=[three.root, three.path("one")])

    assert listed(found) == ["one", "two", "zed"]
    assert len(three.github.together) == 1


def test_an_anchor_that_cannot_be_read_does_not_hide_the_others(
    tmp_path: Path, three: Finished
) -> None:
    (tmp_path / "plain").mkdir()

    found = three.list(anchors=[tmp_path / "plain", three.root])

    assert listed(found) == ["one", "two", "zed"]
    (note,) = found.notes
    assert note.startswith(f"The Worktrees at {tmp_path / 'plain'} could not be listed")


def test_a_project_without_worktrees_lists_none_and_asks_nothing(
    tmp_path: Path,
) -> None:
    alone = Finished(tmp_path)

    assert alone.list() == FinishedWorktreeList()
    assert alone.github.together == []


def test_a_worktree_that_goes_while_the_list_is_made_is_left_out(
    three: Finished,
) -> None:
    several = three.github.several

    def meanwhile(
        root: Path, questions: Sequence[MergeQuestion], /
    ) -> Mapping[MergeQuestion, MergeAnswer]:
        git(three.root, "worktree", "remove", str(three.path("one")))
        _dirty(three)
        return several(root, questions)

    three.check = replace(three.check, merged_together=meanwhile)

    found = three.list()

    assert listed(found) == ["zed"]
    assert "is not a Worktree" in left_out(found)["one"][0]
    assert left_out(found)["two"][0].startswith("dirty: ")


def test_a_worktree_git_cannot_answer_for_is_left_out(three: Finished) -> None:
    real = module.assess_worktree

    def assess(located: Any, **options: Any) -> Any:
        if located.path == three.path("two"):
            raise GitError(["status"], three.root, detail="timed out")
        return real(located, **options)

    with mock.patch.object(module, "assess_worktree", assess):
        found = three.list()

    assert listed(found) == ["one", "zed"]
    assert "timed out" in left_out(found)["two"][0]


def test_the_production_check_asks_about_several_together(tmp_path: Path) -> None:
    check = FinishedCheck.asking_github(7)
    question = MergeQuestion("feat", "main", "a" * 40)

    # Nothing is configured there, so GitHub is not reached and that is said.
    (answer,) = module.answer_together(check, tmp_path, [question]).values()

    assert isinstance(answer, MergeLookupError)
    assert "repository could not be read" in answer.reason


def asking(three: Finished, github: FakeGitHub) -> None:
    """Have the list and the removals ask ``github`` as the shipped check asks ``gh``."""
    three.check = FinishedCheck(
        github_merged_pull_requests(5, runner=github),
        a_person,
        merged_together=partial(read_merged_pull_requests, timeout=5, runner=github),
    )


def test_a_local_markdown_project_lists_and_removes_by_the_repository_it_names(
    three: Finished,
) -> None:
    write_project_config(
        three.root, pull_request_source={"kind": "github", "repositoryId": DECLARED}
    )
    merged = {
        name: node(headRefName=name, headRefOid=git(three.root, "rev-parse", name))
        for name in three.names
    }
    # "zed" is a fork's Branch of the same name, at the same commit.
    merged["zed"]["isCrossRepository"] = True
    together = pages(
        b0=connection(merged["one"]),
        b1=connection(merged["two"]),
        b2=connection(merged["zed"]),
        repository=DECLARED,
    )
    alone = [page(merged[name], repository=DECLARED) for name in ("one", "two")]
    # Each Worktree is asked about once more before its removal, then GitHub is gone.
    offline = completed("", returncode=1, stderr="error connecting to api.github.com")
    github = FakeGitHub(together, alone[0], offline)
    asking(three, github)

    found = three.list()
    assert listed(found) == ["one", "two"]
    assert "no merged Pull Request of the Branch zed" in left_out(found)["zed"][0]

    removed = three.remove(found.worktrees)
    assert came_to(removed) == [("one", "removed"), ("two", "not-attempted")]
    assert not three.path("one").exists()
    assert three.path("two").exists()
    assert all(f"repositoryId={DECLARED}" in asked for asked in github.asked)


def test_a_local_markdown_project_naming_no_repository_lists_nothing_unasked(
    three: Finished,
) -> None:
    write_project_config(three.root)
    github = FakeGitHub()
    asking(three, github)

    found = three.list()

    assert listed(found) == []
    assert "no pullRequestSource has no Pull Requests to read" in str(found)
    assert github.asked == []


# --- Removing the confirmed ones ----------------------------------------------


def test_the_confirmed_worktrees_go_with_their_branches(three: Finished) -> None:
    found = three.list()
    told: list[WorktreeRemoval] = []

    removals = three.remove(found.worktrees, progress=told.append)

    assert came_to(removals) == [
        ("one", "removed"),
        ("two", "removed"),
        ("zed", "removed"),
    ]
    assert tuple(told) == removals
    assert worktree_paths(three.root) == {str(three.root)}
    assert {ref for ref in refs(three.root) if ref.startswith("refs/heads/")} == {
        "refs/heads/main"
    }
    # One read for each, before its first step.
    assert three.github.asked == 3
    said = describe_removals(removals)
    assert said[0] == "Removed 3 of 3 Worktrees."
    assert f"removed  {three.path('one')}" in said
    assert sum("recover:" in line for line in said) == 6


def test_only_what_was_confirmed_goes(three: Finished) -> None:
    one, _two, zed = three.list().worktrees

    assert came_to(three.remove([zed])) == [("zed", "removed")]
    kept = replace(one, selected=one.selected[:1])
    assert came_to(three.remove([kept])) == [("one", "removed")]

    # A Branch that was not confirmed stays, and so does the third Worktree.
    assert "refs/heads/one" in refs(three.root)
    assert three.path("two").is_dir()


def test_one_that_becomes_finished_after_the_list_is_not_added(
    three: Finished,
) -> None:
    _dirty(three)
    found = three.list()
    (three.path("two") / "draft").unlink()

    three.remove(found.worktrees)

    assert three.path("two").is_dir()
    assert not three.path("one").exists()


def _ignored(three: Finished) -> None:
    (three.path("two") / ".venv").mkdir()
    (three.path("two") / ".venv" / "file").write_text("x\n")


def _switched(three: Finished) -> None:
    git(three.path("two"), "checkout", "-q", "-b", "other")
    tip = git(three.path("two"), "rev-parse", "HEAD")
    merged = next(iter(three.github.merged.values()))
    three.github.merged["other", "main", tip] = merged.model_copy(
        update={"head_commit": tip}
    )


def _gone(three: Finished) -> None:
    git(three.root, "worktree", "remove", str(three.path("two")))


def _doubted(three: Finished) -> None:
    three.check = replace(three.check, doubt=an_agent)


def _new_remote_branch(three: Finished) -> None:
    track(three.root, "two", "two")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (_dirty, "dirty: "),
        (_locked, "locked: "),
        (_nested, "nested-worktree: "),
        (_session, "agent-session: "),
        (_assigned, "1 Worker assigned to this Worktree"),
        (_never_merged, "GitHub has no merged Pull Request of the Branch two"),
        (_later_work, "GitHub has no merged Pull Request of the Branch two"),
        (_ignored, "1 ignored path inside it that the list did not show: .venv/"),
        (_switched, "another commit or Branch is checked out in it"),
        (_gone, "is not a Worktree of the Repository"),
        (_new_remote_branch, "what can be deleted of its Branches differs"),
    ],
)
def test_one_that_changed_is_skipped_with_its_reason_and_the_others_go(
    three: Finished, change: Callable[[Finished], None], reason: str
) -> None:
    found = three.list()
    change(three)

    removals = three.remove(found.worktrees)

    assert came_to(removals) == [
        ("one", "removed"),
        ("two", "skipped"),
        ("zed", "removed"),
    ]
    assert reason in removals[1].detail
    assert "refs/heads/two" in refs(three.root)
    assert three.path("two").exists() is (change is not _gone)
    assert describe_removals(removals)[0] == "Removed 2 of 3 Worktrees, 1 skipped."


def test_ignored_content_that_went_meanwhile_is_a_change_too(three: Finished) -> None:
    _ignored(three)
    found = three.list()
    shutil.rmtree(three.path("two") / ".venv")

    removals = three.remove(found.worktrees)

    assert removals[1].outcome == "skipped"
    assert removals[1].detail == "some of the ignored paths listed with it are gone"


def test_listed_ignored_content_goes_with_its_worktree(three: Finished) -> None:
    _ignored(three)

    assert came_to(three.remove(three.list().worktrees))[1] == ("two", "removed")


def test_only_a_worktree_about_to_be_removed_is_vacated(three: Finished) -> None:
    found = three.list()
    _dirty(three)
    told: list[tuple[str, bool]] = []

    @contextmanager
    def vacate(path: Path) -> Generator[None]:
        told.append((path.name, path.is_dir()))
        try:
            yield
        finally:
            told.append((path.name, path.is_dir()))

    three.remove(found.worktrees, vacated=vacate)

    # The dirty one is refused before its turn to be removed.
    assert told == [("one", True), ("one", False), ("zed", True), ("zed", False)]


def test_an_agent_may_not_confirm_what_a_person_listed(three: Finished) -> None:
    found = three.list()
    _doubted(three)

    removals = three.remove(found.worktrees)

    assert {one.outcome for one in removals} == {"skipped"}
    assert DOUBT in removals[0].detail
    assert three.path("one").is_dir()


def test_a_change_between_the_check_and_the_step_refuses_the_step(
    three: Finished,
) -> None:
    # No sub-agent is listed, so only the held condition can see it.
    found = three.list()
    three.github.before[2] = lambda: _dirty(three)

    removals = three.remove(found.worktrees)

    assert came_to(removals)[1] == ("two", "skipped")
    assert "no longer known to be finished" in removals[1].detail
    assert (three.path("two") / "draft").is_file()
    assert not three.path("zed").exists()


def test_a_branch_already_gone_does_not_make_a_refused_removal_partial(
    three: Finished, tmp_path: Path
) -> None:
    bare = serve(tmp_path, three.root, "one")
    track(three.root, "one", "one")
    found = three.list()
    # The forge deleted the merged Branch, and nothing has fetched since.
    git(bare, "update-ref", "-d", "refs/heads/one")
    absent = perform_module._delete_remote_branch

    def then_changed(*args: Any) -> Any:
        result = absent(*args)
        (three.path("one") / "draft").write_text("unsaved\n")
        return result

    with mock.patch.object(perform_module, "_delete_remote_branch", then_changed):
        removals = three.remove(found.worktrees[:1])

    assert removals[0].report is not None
    assert [one.outcome for one in removals[0].report.results][:2] == [
        "already-absent",
        "refused",
    ]
    assert came_to(removals) == [("one", "skipped")]
    assert three.path("one").is_dir()


def test_a_sub_agent_that_starts_after_the_list_is_named_not_refused(
    three: Finished,
) -> None:
    found = three.list()
    list_agents(three.root, AGENT)

    removals = three.remove(found.worktrees[:1])

    assert came_to(removals) == [("one", "removed")]
    said = "\n".join(describe_removals(removals))
    assert "listed at the last check, in session" in said
    assert AGENT in said


@pytest.mark.parametrize("first", [1, 2])
def test_once_github_cannot_be_asked_the_rest_stay(three: Finished, first: int) -> None:
    found = three.list()
    three.github.offline = {first}

    removals = three.remove(found.worktrees)

    assert [one.outcome for one in removals] == [
        *["removed"] * (first - 1),
        *["not-attempted"] * (4 - first),
    ]
    assert all(UNREACHABLE in one.detail for one in removals[first - 1 :])
    # It is not asked again for the ones after.
    assert three.github.asked == first
    assert three.path("zed").is_dir()


def test_stopping_leaves_the_rest_in_place_and_says_so(three: Finished) -> None:
    found = three.list()
    told: list[WorktreeRemoval] = []

    removals = three.remove(
        found.worktrees, progress=told.append, stopping=lambda: bool(told)
    )

    assert came_to(removals) == [
        ("one", "removed"),
        ("two", "not-attempted"),
        ("zed", "not-attempted"),
    ]
    assert "stopped before its turn" in removals[1].detail
    assert removal_summary(removals) == "Removed 1 of 3 Worktrees, 2 not attempted"
    assert three.path("two").is_dir()


def test_a_failure_nothing_reports_ends_the_removals_with_every_outcome(
    three: Finished,
) -> None:
    found = three.list()
    real = module.perform_cleanup

    def perform(confirmation: Any, **options: Any) -> Any:
        if confirmation.request.path == three.path("two"):
            raise RuntimeError("disk on fire")
        return real(confirmation, **options)

    with mock.patch.object(module, "perform_cleanup", perform):
        removals = three.remove(found.worktrees)

    assert came_to(removals) == [
        ("one", "removed"),
        ("two", "incomplete"),
        ("zed", "not-attempted"),
    ]
    assert "disk on fire" in removals[1].detail
    assert "git worktree list" in removals[1].detail


def test_a_worktree_whose_branch_git_keeps_is_reported_in_part(
    three: Finished,
) -> None:
    found = three.list()
    # Another Git command holds the ref, so only the Branch's own step fails.
    (three.root / ".git" / "refs" / "heads" / "two.lock").touch()

    removals = three.remove(found.worktrees)

    assert came_to(removals) == [
        ("one", "removed"),
        ("two", "incomplete"),
        ("zed", "removed"),
    ]
    assert not three.path("two").exists()
    assert "refs/heads/two" in refs(three.root)
    said = describe_removals(removals)
    assert said[0] == "Removed 2 of 3 Worktrees, 1 only in part."
    assert "recover:" in "\n".join(said)


# --- Two Worktrees at once ----------------------------------------------------


def test_twins_on_one_branch_never_take_it_from_each_other(three: Finished) -> None:
    twin = three.directory / "twin"
    git(three.root, "worktree", "add", "-q", "--force", str(twin), "one")
    found = three.list()
    both = [one for one in found.worktrees if Path(one.path).name in {"one", "twin"}]
    # Neither may delete the Branch the other has checked out.
    assert [len(one.selected) for one in both] == [1, 1]

    removals = three.remove(both)

    # Once the first is gone the Branch could go with the second, which is
    # not what was listed; listing again offers both.
    assert came_to(removals) == [("one", "removed"), ("twin", "skipped")]
    assert "what can be deleted of its Branches differs" in removals[1].detail
    (again,) = [one for one in three.list().worktrees if one.path == str(twin)]
    assert again.selected == (f"worktree:{twin}", "local:refs/heads/one")


def test_two_clones_sharing_a_remote_branch_both_go(
    tmp_path: Path, three: Finished
) -> None:
    bare = serve(tmp_path, three.root, "one")
    track(three.root, "one", "one")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(bare), str(clone))
    git(clone, "worktree", "add", "-q", str(tmp_path / "cloned"), "one")
    found = three.list(anchors=[three.root, clone])
    sharing = [
        one for one in found.worktrees if "remote:origin:refs/heads/one" in one.selected
    ]
    assert [Path(one.path).name for one in sharing] == ["one", "cloned"]

    removals = three.remove(sharing)

    assert [one.outcome for one in removals] == ["removed", "removed"]
    report = removals[1].report
    assert report is not None
    assert "already-absent" in {result.outcome for result in report.results}
    assert "refs/heads/one" not in refs(bare)


def test_a_nested_worktree_goes_and_the_one_holding_it_stays(three: Finished) -> None:
    inner = three.path("two") / ".dashpot" / "inner"
    inner.parent.mkdir()
    git(three.root, "worktree", "move", str(three.path("one")), str(inner))

    found = three.list()

    assert listed(found) == ["inner", "zed"]
    assert came_to(three.remove(found.worktrees)) == [
        ("inner", "removed"),
        ("zed", "removed"),
    ]
    assert three.path("two").is_dir()


# --- What the dashboard is given ----------------------------------------------


def test_the_dashboards_adapter_lists_and_removes(
    three: Finished, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "dashpot.sessions.working_directories.host_working_directories", scan_of()
    )
    dashboard = GitFinishedCleanupAdapter(10, three.check)

    found = dashboard.list([three.root], protected=[three.path("two")])
    assert listed(found) == ["one", "zed"]
    removals = dashboard.remove(
        found.worktrees,
        protected=[three.path("zed")],
        stopping=lambda: False,
        progress=lambda _removal: None,
    )

    assert came_to(removals) == [("one", "removed"), ("zed", "skipped")]
    assert removals[1].detail.startswith("protected: ")


def test_the_scope_of_a_reason_is_never_published(three: Finished) -> None:
    preview = inspect_cleanup(
        WorktreeCleanupRequest(three.root, three.path("one")),
        lookup=LIVE,
        scan=scan_of(incomplete="lsof-unavailable"),
        finished=replace(three.check, required=True),
    )

    assert preview.finished is not None
    assert preview.finished.unmet[0].everywhere is True
    assert "everywhere" not in json.dumps(preview.model_dump(mode="json"))

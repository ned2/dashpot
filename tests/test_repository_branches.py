from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from dashpot import cli
from dashpot.core.commands import (
    CommandError,
    CommandResult,
    CommandRunner,
    run_command,
)
from dashpot.core.git import Git
from dashpot.core.model import LastFetch
from dashpot.observation.collect import create_project_collector
from dashpot.project.workspace import ResolvedProject
from dashpot.repository.observe import (
    IntegrationCache,
    observe_branches,
    observe_observation_targets,
)
from dashpot.repository.refs import RefIndex
from factories import (
    SequenceRunner,
    add_submodule,
    completed,
    git,
    init_repository,
    keep_git_directory_apart,
    ref_stream,
    replays_from_a_named_base,
    write_project_config,
)


def over(runner: SequenceRunner) -> Git:
    """A Git adapter over ``runner``; the observer retargets it per anchor."""
    return Git(Path("/unused"), runner=runner)


def ref(
    refname: str,
    head: str = "abc123",
    upstream: str = "",
    track: str = "",
    committed_at: str = "2026-08-27T13:00:00+10:00",
    worktree: str = "",
    symref: str = "",
) -> tuple[str, ...]:
    return (refname, head, upstream, track, committed_at, worktree, symref)


def test_observes_local_and_remote_tracking_branches_without_fetching(
    tmp_path: Path,
) -> None:
    anchor = tmp_path / "repo"
    common_dir = anchor / ".git"
    common_dir.mkdir(parents=True)
    (common_dir / "FETCH_HEAD").write_text("aaa\t\tbranch 'main' of origin\n")
    listing = ref_stream(
        ref("refs/heads/main", "aaa", "origin/main", "", worktree=str(anchor)),
        ref("refs/heads/feature", "bbb", "origin/feature", "[ahead 2, behind 1]"),
        ref("refs/heads/local-only", "ccc"),
        ref("refs/heads/orphan", "ddd", "origin/orphan", "[gone]"),
        ref("refs/remotes/origin/HEAD", "aaa", symref="refs/remotes/origin/main"),
        ref("refs/remotes/origin/main", "aaa"),
        ref("refs/remotes/origin/feature", "eee"),
        ref("refs/remotes/upstream/main", "fff"),
        ref("refs/tags/not-a-branch", "999"),
    )
    runner = SequenceRunner(
        completed(listing),
        completed("origin\nupstream\n"),
        completed(".git\n"),
        completed(
            ref_stream(
                ("aaa",),
                ("ccc",),
                ("aaa",),
                ("eee",),
                ("fff",),
            )
        ),
        # feature: two retained commits whose merge leaves main's tree as is.
        completed("2\n"),
        completed("tree-main\n"),
        completed("base\n"),
        completed("tree-main\n"),
        completed("src/feature.py\0"),
        # Its squash commit is on main: merging it onto that commit's parent
        # gives that commit's own tree.
        completed("/" + "d" * 40 + "\0\nsrc/feature.py\0"),
        completed("tree-squash\n"),
        completed("tree-squash\n"),
        # orphan: one retained commit, a conflicting merge, and no squash
        # commit on main touching what it changed.
        completed("1\n"),
        completed("tree-main\n"),
        completed("base\n"),
        completed("tree-conflict\n", returncode=1),
        completed("src/orphan.py\0"),
        completed("/" + "c" * 40 + "\0\nsrc/other.py\0"),
    )

    observation = observe_branches([anchor], git=over(runner))

    assert observation.diagnostics == []
    assert observation.anchor == str(anchor)
    # The adapter owns the exact argv; the seam asserts the verbs and the
    # operands that carry the observation's meaning.
    assert [call[0][1] for call in runner.calls] == [
        "for-each-ref",
        "remote",
        "rev-parse",
        "for-each-ref",
        "rev-list",
        "rev-parse",
        "merge-base",
        "merge-tree",
        "diff",
        "log",
        "merge-tree",
        "rev-parse",
        "rev-list",
        "rev-parse",
        "merge-base",
        "merge-tree",
        "diff",
        "log",
    ]
    assert runner.calls[0][0][-2:] == ["refs/heads", "refs/remotes"]
    assert runner.calls[3][0][-2:] == ["refs/heads", "refs/remotes"]
    assert "--merged=aaa" in runner.calls[3][0]
    assert "aaa..bbb" in runner.calls[4][0]
    assert runner.calls[6][0][-2:] == ["aaa", "bbb"]
    assert "aaa..ddd" in runner.calls[12][0]
    assert runner.calls[17][0][1:3] == ["log", "--first-parent"]
    assert "base..aaa" in runner.calls[17][0]
    assert "--git-common-dir" in runner.calls[2][0]
    # Every git call that is made is a listing: nothing fetches.
    assert not any("fetch" in call[0] for call in runner.calls)
    by_ref = {branch.refname: branch for branch in observation.branches}
    assert list(by_ref) == [
        "refs/heads/main",
        "refs/heads/feature",
        "refs/heads/local-only",
        "refs/heads/orphan",
        "refs/remotes/origin/main",
        "refs/remotes/origin/feature",
        "refs/remotes/upstream/main",
    ]
    main = by_ref["refs/heads/main"]
    assert (main.name, main.remote, main.upstream) == ("main", None, "origin/main")
    assert (main.ahead, main.behind, main.upstream_gone) == (0, 0, False)
    assert main.unintegrated_commits == 0
    assert main.checked_out_at == str(anchor)
    assert main.committed_at == "2026-08-27T03:00:00Z"
    feature = by_ref["refs/heads/feature"]
    assert (feature.ahead, feature.behind, feature.upstream_gone) == (2, 1, False)
    assert feature.unintegrated_commits == 2
    assert feature.content_integrated is True
    local_only = by_ref["refs/heads/local-only"]
    assert (local_only.upstream, local_only.ahead, local_only.behind) == (
        None,
        None,
        None,
    )
    assert local_only.unintegrated_commits == 0
    assert by_ref["refs/heads/orphan"].upstream_gone is True
    assert by_ref["refs/heads/orphan"].unintegrated_commits == 1
    assert by_ref["refs/heads/orphan"].content_integrated is False
    assert main.content_integrated is None
    assert local_only.content_integrated is None
    upstream_main = by_ref["refs/remotes/upstream/main"]
    assert (upstream_main.name, upstream_main.remote) == ("main", "upstream")
    assert upstream_main.upstream is None
    assert upstream_main.unintegrated_commits == 0
    assert by_ref["refs/remotes/origin/feature"].unintegrated_commits == 0
    assert observation.integration_ref == "refs/remotes/origin/main"
    assert observation.last_fetch.at is not None
    assert observation.last_fetch.at.endswith("Z")


def test_first_answering_anchor_is_authoritative_and_failures_are_diagnosed(
    tmp_path: Path,
) -> None:
    broken = tmp_path / "broken"
    working = tmp_path / "working"
    runner = SequenceRunner(
        completed("", stderr="fatal: not a git repository", returncode=128),
        completed(ref_stream(ref("refs/heads/main", "aaa"))),
        OSError("git missing"),
        completed(ref_stream(("aaa",))),
    )

    observation = observe_branches([broken, working], git=over(runner))

    assert [branch.refname for branch in observation.branches] == ["refs/heads/main"]
    # The clone that answered is the one an explicit fetch may mutate.
    assert observation.anchor == str(working)
    # Without the common directory no fetch record can be read, which is not
    # the same as a Repository that never fetched.
    assert observation.last_fetch == LastFetch(unknown=True)
    assert observation.integration_ref == "refs/heads/main"
    assert observation.branches[0].unintegrated_commits == 0
    # The answering anchor stays authoritative, but the broken one is still
    # surfaced as a warning (issue #77 owner decision).
    assert [
        (item.source, item.code, item.severity) for item in observation.diagnostics
    ] == [(f"anchor:{broken}", "branch-discovery", "warning")]
    assert [call[1] for call in runner.calls] == [
        broken,
        working,
        working,
        working,
    ]


def test_every_anchor_failing_reports_each_one() -> None:
    runner = SequenceRunner(OSError("no git"), completed("", "boom", 1))

    observation = observe_branches([Path("/a"), Path("/b")], git=over(runner))

    assert observation.branches == []
    assert observation.last_fetch == LastFetch(unknown=True)
    assert observation.integration_ref is None
    assert observation.anchor is None
    assert [(item.source, item.code) for item in observation.diagnostics] == [
        ("anchor:/a", "branch-discovery"),
        ("anchor:/b", "branch-discovery"),
    ]
    assert observation.diagnostics[1].message == "Cannot list Branches: boom"


def test_ambiguous_local_defaults_leave_integration_unavailable() -> None:
    listing = ref_stream(ref("refs/heads/main", "aaa"), ref("refs/heads/master", "bbb"))
    runner = SequenceRunner(completed(listing), completed(".git\n"))

    observation = observe_branches([Path("/repo")], git=over(runner))

    assert observation.integration_ref is None
    assert all(branch.unintegrated_commits is None for branch in observation.branches)
    assert [call[0][1] for call in runner.calls] == ["for-each-ref", "rev-parse"]


def test_a_failing_integration_listing_is_a_diagnostic_not_an_absence() -> None:
    listing = ref_stream(
        ref("refs/heads/main", "aaa"),
        ref("refs/remotes/origin/HEAD", "aaa", symref="refs/remotes/origin/main"),
        ref("refs/remotes/origin/main", "aaa"),
    )
    runner = SequenceRunner(
        completed(listing),
        completed("origin\n"),
        completed(".git\n"),
        completed("", stderr="fatal: bad object", returncode=128),
    )

    observation = observe_branches([Path("/repo")], git=over(runner))

    assert observation.integration_ref == "refs/remotes/origin/main"
    by_ref = {branch.refname: branch for branch in observation.branches}
    assert by_ref["refs/heads/main"].unintegrated_commits is None
    assert [(item.code, item.severity) for item in observation.diagnostics] == [
        ("branch-integration", "warning")
    ]
    assert "fatal: bad object" in observation.diagnostics[0].message


def test_a_failing_commit_count_is_a_diagnostic_not_an_absence() -> None:
    listing = ref_stream(
        ref("refs/heads/main", "aaa"),
        ref("refs/heads/feature", "bbb"),
        ref("refs/remotes/origin/HEAD", "aaa", symref="refs/remotes/origin/main"),
        ref("refs/remotes/origin/main", "aaa"),
    )
    runner = SequenceRunner(
        completed(listing),
        completed("origin\n"),
        completed(".git\n"),
        completed(ref_stream(("aaa",), ("aaa",))),
        completed("", stderr="fatal: bad revision", returncode=128),
    )

    observation = observe_branches([Path("/repo")], git=over(runner))

    by_ref = {branch.refname: branch for branch in observation.branches}
    assert by_ref["refs/heads/main"].unintegrated_commits == 0
    assert by_ref["refs/heads/feature"].unintegrated_commits is None
    assert [item.code for item in observation.diagnostics] == ["branch-integration"]
    assert "refs/heads/feature" in observation.diagnostics[0].message


# --- Remote-Tracking Branches lie under a configured remote (#604) -----------


def remotes_repository(tmp_path: Path, *remotes: str) -> Path:
    """``main`` with one commit in a repository configuring ``remotes``."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    _commit(root, "app.py", "one\n", "seed")
    for remote in remotes:
        # ``git remote add`` refuses a name inside another's; configuration
        # written by hand, or by an older Git, does not.
        git(root, "config", f"remote.{remote}.url", str(tmp_path / "never-fetched"))
    return root


def remote_branches(root: Path) -> list[tuple[str, str | None, str]]:
    observation = observe_branches([root])
    assert observation.diagnostics == []
    return [
        (branch.refname, branch.remote, branch.name)
        for branch in observation.branches
        if branch.refname.startswith("refs/remotes/")
    ]


def test_a_ref_of_no_configured_remote_is_not_a_branch(tmp_path: Path) -> None:
    root = remotes_repository(tmp_path, "origin")
    git(root, "update-ref", "refs/remotes/origin/feat", "main")
    git(root, "update-ref", "refs/remotes/pr/511", "main")
    # A remote's name is matched whole, not as a prefix of a longer segment.
    git(root, "update-ref", "refs/remotes/origin-old/feat", "main")

    assert remote_branches(root) == [("refs/remotes/origin/feat", "origin", "feat")]


def test_a_configured_remote_whose_name_contains_a_slash_is_named_whole(
    tmp_path: Path,
) -> None:
    root = remotes_repository(tmp_path, "team/fork")
    git(root, "update-ref", "refs/remotes/team/fork/fix/typo", "main")
    git(root, "update-ref", "refs/remotes/team/other", "main")

    assert remote_branches(root) == [
        ("refs/remotes/team/fork/fix/typo", "team/fork", "fix/typo")
    ]


def test_the_longest_of_overlapping_remote_names_wins(tmp_path: Path) -> None:
    root = remotes_repository(tmp_path, "team", "team/fork")
    git(root, "update-ref", "refs/remotes/team/feat", "main")
    git(root, "update-ref", "refs/remotes/team/fork/feat", "main")

    assert remote_branches(root) == [
        ("refs/remotes/team/feat", "team", "feat"),
        ("refs/remotes/team/fork/feat", "team/fork", "feat"),
    ]


def test_origin_head_of_no_configured_origin_is_not_the_integration_branch(
    tmp_path: Path,
) -> None:
    root = remotes_repository(tmp_path)
    git(root, "update-ref", "refs/remotes/origin/main", "main")
    git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")

    assert observe_branches([root]).integration_ref == "refs/heads/main"
    assert RefIndex.read(Git(root)).integration_ref() == "refs/heads/main"


def test_the_remotes_are_listed_once_however_many_refs_there_are(
    tmp_path: Path,
) -> None:
    root = remotes_repository(tmp_path, "origin", "upstream")
    for remote in ("origin", "upstream", "pr"):
        for number in range(4):
            git(root, "update-ref", f"refs/remotes/{remote}/{number}", "main")
    calls: list[str] = []

    def recording(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        calls.append(args[1])
        return run_command(args, cwd, timeout)

    observation = observe_branches([root], git=Git(root, runner=recording))

    assert len(observation.branches) == 9
    assert calls.count("remote") == 1


def test_an_unreadable_remote_list_is_a_failed_observation_not_an_absence() -> None:
    listing = ref_stream(
        ref("refs/heads/main", "aaa"), ref("refs/remotes/origin/main", "aaa")
    )
    runner = SequenceRunner(
        completed(listing),
        completed("", stderr="fatal: bad config line 1", returncode=128),
        completed(listing),
        completed("origin\n"),
        completed(".git\n"),
        completed(ref_stream(("aaa",), ("aaa",))),
    )

    observation = observe_branches([Path("/a"), Path("/b")], git=over(runner))

    # The anchor that could not name its remotes did not answer, so the next
    # one is tried, as when the refs themselves cannot be listed.
    assert observation.anchor == "/b"
    assert [branch.refname for branch in observation.branches] == [
        "refs/heads/main",
        "refs/remotes/origin/main",
    ]
    assert [
        (item.source, item.code, item.message) for item in observation.diagnostics
    ] == [
        (
            "anchor:/a",
            "branch-discovery",
            "Cannot list Branches: fatal: bad config line 1",
        )
    ]


# --- Content integration against real Git (ADR 0017) -------------------------


def _commit(root: Path, path: str, text: str, message: str) -> None:
    (root / path).write_text(text)
    git(root, "add", path)
    git(root, "commit", "-q", "-m", message)


def squash_repository(tmp_path: Path) -> Path:
    """``main`` with a squash-merged ``done``, a live ``pending``, and a ``kept``.

    ``done`` is squash-merged and its file is then edited again on ``main``, so
    merging its tip conflicts and only the squash scan can recognise it.
    ``pending`` is squash-merged with nothing on ``main`` since, so merging
    its tip changes nothing. ``kept`` holds work that never landed. An
    ``origin`` it never fetches is configured.
    """
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "remote", "add", "origin", str(tmp_path / "never-fetched.git"))
    _commit(root, "app.py", "one\n", "seed")
    git(root, "branch", "done")
    git(root, "branch", "kept")
    git(root, "checkout", "-q", "done")
    _commit(root, "app.py", "one\ntwo\n", "add two")
    _commit(root, "app.py", "one\ntwo\nthree\n", "add three")
    git(root, "checkout", "-q", "kept")
    _commit(root, "kept.py", "kept\n", "kept work")
    git(root, "checkout", "-q", "main")
    git(root, "merge", "--squash", "-q", "done")
    git(
        root,
        "commit",
        "-q",
        "-m",
        "add two and three (#1)",
    )
    _commit(root, "app.py", "one\ntwo\nthree\nfour\n", "add four")
    git(root, "checkout", "-q", "-b", "pending")
    _commit(root, "app.py", "one\ntwo\nthree\nfour\nfive\n", "add five")
    git(root, "checkout", "-q", "main")
    git(root, "merge", "--squash", "-q", "pending")
    git(
        root,
        "commit",
        "-q",
        "-m",
        "add five (#2)",
    )
    return root


def test_squash_merged_branches_are_integrated_by_content(tmp_path: Path) -> None:
    root = squash_repository(tmp_path)

    observation = observe_branches([root])

    assert observation.diagnostics == []
    by_name = {branch.name: branch for branch in observation.branches}
    assert by_name["main"].unintegrated_commits == 0
    assert by_name["main"].content_integrated is None
    # Merging the tip changes nothing, and its squash commit is main's tip.
    assert by_name["pending"].unintegrated_commits == 1
    assert by_name["pending"].content_integrated is True
    # Merging the tip conflicts; the squash commit is found on main.
    assert by_name["done"].unintegrated_commits == 2
    assert by_name["done"].content_integrated is True
    # Work that never landed is retained work.
    assert by_name["kept"].unintegrated_commits == 1
    assert by_name["kept"].content_integrated is False


# Far enough apart that Git merges a change to one without the other.
LINES = [str(number) for number in range(1, 31)]


def _lines(**changed: str) -> str:
    """The seed file with the lines named ``_<number>`` replaced."""
    lines = list(LINES)
    for name, text in changed.items():
        lines[int(name.removeprefix("_")) - 1] = text
    return "\n".join(lines) + "\n"


class LandingRepository:
    """``main`` and a ``feat`` of two commits: one to ``a``, one to ``b``."""

    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "landing"
        self.root.mkdir()
        self.git("init", "-q", "-b", "main")
        self.commit("a", _lines(), "seed a")
        self.commit("b", _lines(), "seed b")
        self.git("switch", "-q", "-c", "feat")
        self.commit("a", _lines(_1="A"), "change a")
        self.commit("b", _lines(_1="B", _25="C"), "change b twice")

    def git(self, *args: str) -> str:
        return git(self.root, *args)

    def commit(self, name: str, content: str, message: str) -> None:
        _commit(self.root, name, content, message)

    def on(self, branch: str) -> None:
        self.git("switch", "-q", branch)

    def squash(self, branch: str = "feat") -> None:
        """Land ``branch`` on ``main`` as one commit, and stay on ``main``."""
        self.on("main")
        self.git("merge", "-q", "--squash", branch)
        self.git("commit", "-q", "-m", f"{branch} (#1)")

    def rebase_merge(self) -> None:
        """Land ``feat`` on a ``main`` that moved, commit by commit."""
        self.on("main")
        self.commit("other", "other\n", "move main")
        self.git("cherry-pick", "feat~1", "feat")

    def undo(self, content: str | None = None) -> None:
        """Put ``b`` back on ``feat``, wholly or to ``content``."""
        self.on("feat")
        self.commit("b", _lines() if content is None else content, "undo b")

    def content_integrated(self, runner: CommandRunner | None = None) -> bool | None:
        adapter = Git(self.root) if runner is None else Git(self.root, runner=runner)
        observation = observe_branches([self.root], git=adapter)
        assert observation.diagnostics == []
        by_name = {branch.name: branch for branch in observation.branches}
        assert by_name["feat"].unintegrated_commits
        return by_name["feat"].content_integrated


def _plain_squash(repo: LandingRepository) -> None:
    repo.squash()


def _main_moved_on(repo: LandingRepository) -> None:
    repo.squash()
    repo.commit("a", _lines(_1="A", _15="M"), "move a elsewhere")


def _same_lines_changed_later(repo: LandingRepository) -> None:
    repo.squash()
    repo.commit("a", _lines(_1="N"), "change a again")


def _empty_commit_after(repo: LandingRepository) -> None:
    repo.squash()
    repo.on("feat")
    repo.git("commit", "-q", "--allow-empty", "-m", "nothing")


def _undid_its_own_work_first(repo: LandingRepository) -> None:
    # The dropped file reaches main by another commit, so replaying the drop
    # would change main; the squash commit shows that the whole Branch landed.
    repo.commit("dropped", "dropped\n", "add a file")
    repo.git("rm", "-q", "dropped")
    repo.git("commit", "-q", "-m", "drop it again")
    repo.on("main")
    repo.commit("dropped", "dropped\n", "add the file by itself")
    repo.squash()


def _rebase_merged(repo: LandingRepository) -> None:
    repo.rebase_merge()


def _landed_inside_another_branch(repo: LandingRepository) -> None:
    repo.git("switch", "-q", "-c", "top")
    repo.commit("a", _lines(_1="A", _20="T"), "build on feat")
    repo.squash("top")


def _unusual_path(repo: LandingRepository) -> None:
    # Git quotes these names in its line output. Main then changes the lines
    # again, so only the squash commit can show that the Branch landed.
    repo.commit('caf\u00e9 "x".txt', "one\n", "name a file oddly")
    repo.squash()
    repo.commit('caf\u00e9 "x".txt', "two\n", "change it again")


def _path_starting_with_a_space(repo: LandingRepository) -> None:
    repo.commit(" spaced", "one\n", "name a file oddly")
    repo.squash()
    repo.commit(" spaced", "two\n", "change it again")


def _signatures_shown(repo: LandingRepository) -> None:
    # Git then prints a line about the signature before each signed commit.
    # This one is not valid, which changes the line and not its place.
    repo.squash()
    signer = repo.root / ".git" / "signer"
    signer.write_text(
        "#!/bin/sh\ncat >/dev/null\n"
        "echo '[GNUPG:] SIG_CREATED D 1 8 00 0 0' >&2\n"
        "printf -- '-----BEGIN PGP SIGNATURE-----\\n\\nx\\n"
        "-----END PGP SIGNATURE-----\\n'\n"
    )
    signer.chmod(0o755)
    repo.git("config", "gpg.program", str(signer))
    repo.git("commit", "-q", "--amend", "--no-edit", "-S")
    repo.git("config", "log.showSignature", "true")
    repo.commit("a", _lines(_1="N"), "change a again")


@pytest.mark.parametrize(
    "land",
    [
        _plain_squash,
        _main_moved_on,
        _same_lines_changed_later,
        _empty_commit_after,
        _undid_its_own_work_first,
        _rebase_merged,
        _landed_inside_another_branch,
        _unusual_path,
        _path_starting_with_a_space,
        _signatures_shown,
    ],
)
def test_a_branch_whose_work_landed_is_integrated_by_content(
    tmp_path: Path, land: Callable[[LandingRepository], None]
) -> None:
    repo = LandingRepository(tmp_path)
    land(repo)
    assert repo.content_integrated() is True


def _undone_file(repo: LandingRepository) -> None:
    repo.squash()
    repo.undo()


def _undone_hunk(repo: LandingRepository) -> None:
    repo.squash()
    repo.undo(_lines(_1="B"))


def _undone_then_main_moved(repo: LandingRepository) -> None:
    repo.squash()
    repo.undo()
    repo.on("main")
    repo.commit("b", _lines(_1="N", _25="O"), "change b again")


def _undone_after_landing_inside_another(repo: LandingRepository) -> None:
    _landed_inside_another_branch(repo)
    repo.undo()


def _one_commit_undone(repo: LandingRepository) -> None:
    # Only a replay from the Branch's oldest commit shows it.
    repo.on("feat")
    repo.git("reset", "-q", "--soft", "main")
    repo.git("commit", "-q", "-m", "change a and b at once")
    repo.squash()
    repo.undo()


def _undone_before_another_commit_landed(repo: LandingRepository) -> None:
    # Only a replay from before the undo shows it: not one from the undo.
    repo.squash()
    repo.undo()
    repo.commit("late", "late\n", "add another file")
    repo.on("main")
    repo.commit("late", "late\n", "add the other file too")


def _undone_before_an_older_main_was_merged_in(repo: LandingRepository) -> None:
    # As when a person has not fetched the landing yet. The merge moves the
    # merge base past the undo.
    repo.on("main")
    repo.commit("other", "other\n", "move main")
    repo.git("branch", "older")
    repo.squash()
    repo.undo()
    repo.git("merge", "-q", "--no-edit", "older")


UNDONE = [
    _undone_file,
    _undone_hunk,
    _one_commit_undone,
    _undone_then_main_moved,
    _undone_after_landing_inside_another,
    _undone_before_another_commit_landed,
    _undone_before_an_older_main_was_merged_in,
]


@pytest.mark.parametrize("undo", UNDONE)
def test_a_landed_branch_with_a_later_undo_is_not_integrated_by_content(
    tmp_path: Path, undo: Callable[[LandingRepository], None]
) -> None:
    repo = LandingRepository(tmp_path)
    undo(repo)
    # Merging the tip would change nothing, yet the undo never landed. Git
    # 2.39 cannot tell, and keeps the answer the tip merge gives.
    assert repo.content_integrated() is (not replays_from_a_named_base(repo.root))


@pytest.mark.parametrize("change", [_rebase_merged, *UNDONE])
def test_without_a_named_merge_base_the_tip_merge_decides(
    tmp_path: Path, change: Callable[[LandingRepository], None]
) -> None:
    repo = LandingRepository(tmp_path)
    change(repo)

    def git_2_39(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if any(arg.startswith("--merge-base") for arg in args):
            return CommandResult(
                list(args), 129, "", "error: unknown option `merge-base'"
            )
        return run_command(args, cwd, timeout)

    assert repo.content_integrated(git_2_39) is True


@pytest.mark.parametrize("failing", ["diff", "log", "rev-list", "merge-tree"])
def test_a_failed_comparison_is_diagnosed_rather_than_read_as_landed(
    tmp_path: Path, failing: str
) -> None:
    repo = LandingRepository(tmp_path)
    _undone_file(repo)

    def broken(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        listing = args[1] == "rev-list" and "--count" not in args
        replaying = any(arg.startswith("--merge-base") for arg in args)
        if args[1] == failing and (listing or replaying or args[1] in {"diff", "log"}):
            return CommandResult(list(args), 128, "", "fatal: broken")
        return run_command(args, cwd, timeout)

    observation = observe_branches([repo.root], git=Git(repo.root, runner=broken))

    by_name = {branch.name: branch for branch in observation.branches}
    assert by_name["feat"].content_integrated is None
    assert [diagnostic.code for diagnostic in observation.diagnostics] == [
        "branch-integration"
    ]
    assert "fatal: broken" in observation.diagnostics[0].message


def test_remote_tracking_branches_are_assessed_for_integration(tmp_path: Path) -> None:
    root = squash_repository(tmp_path)
    for name in ("main", "done", "pending", "kept"):
        git(root, "update-ref", f"refs/remotes/origin/{name}", f"refs/heads/{name}")
    git(
        root,
        "symbolic-ref",
        "refs/remotes/origin/HEAD",
        "refs/remotes/origin/main",
    )
    git(root, "branch", "-D", "done", "pending", "kept")

    observation = observe_branches([root])

    assert observation.diagnostics == []
    by_name = {
        branch.name: branch
        for branch in observation.branches
        if branch.remote == "origin"
    }
    assert by_name["main"].unintegrated_commits == 0
    assert by_name["main"].content_integrated is None
    assert by_name["pending"].unintegrated_commits == 1
    assert by_name["pending"].content_integrated is True
    assert by_name["done"].unintegrated_commits == 2
    assert by_name["done"].content_integrated is True
    assert by_name["kept"].unintegrated_commits == 1
    assert by_name["kept"].content_integrated is False


def test_content_integration_never_fetches_or_mutates(tmp_path: Path) -> None:
    root = squash_repository(tmp_path)
    before = git(root, "for-each-ref")
    status = git(root, "status", "--porcelain")

    observe_branches([root])

    assert git(root, "for-each-ref") == before
    assert git(root, "status", "--porcelain") == status


def test_cached_observation_tracks_squash_rebase_and_force_push(tmp_path: Path) -> None:
    root = squash_repository(tmp_path)
    cache = IntegrationCache()
    calls: list[list[str]] = []

    def recording(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        calls.append(list(args))
        return run_command(args, cwd, timeout)

    adapter = Git(root, runner=recording)

    def observe_again() -> dict[str, tuple[int | None, bool | None]]:
        calls.clear()
        observed = observe_branches([root], git=adapter, cache=cache)
        assert not observed.diagnostics
        answers = {
            branch.refname: (branch.unintegrated_commits, branch.content_integrated)
            for branch in observed.branches
        }
        fresh = observe_branches([root])
        assert answers == {
            branch.refname: (branch.unintegrated_commits, branch.content_integrated)
            for branch in fresh.branches
        }
        return answers

    assert observe_again()["refs/heads/done"] == (2, True)
    cold_count = len(calls)
    observe_again()
    assert [call[1] for call in calls] == ["for-each-ref", "rev-parse", "for-each-ref"]
    assert cold_count > len(calls)

    # Advancing main invalidates every pair, including an older squash whose
    # content now conflicts at the tip but is still found in first-parent history.
    _commit(root, "app.py", "changed after both squashes\n", "advance main")
    assert observe_again()["refs/heads/pending"] == (1, True)
    assert any(call[1] == "merge-tree" for call in calls)

    # A rebase changes only kept's head. The other pairs stay warm.
    git(root, "checkout", "-q", "kept")
    git(root, "rebase", "main")
    assert observe_again()["refs/heads/kept"] == (1, False)
    assert sum(call[1] == "rev-list" for call in calls) == 1
    git(root, "checkout", "-q", "main")
    git(root, "update-ref", "refs/remotes/origin/kept", "kept")
    observe_again()
    assert not any(call[1] == "rev-list" for call in calls)

    # A force-push to a different head must not inherit the previous answer.
    git(root, "update-ref", "refs/remotes/origin/kept", "done")
    assert observe_again()["refs/remotes/origin/kept"] == (2, True)
    git(root, "branch", "-f", "kept", "main")
    assert observe_again()["refs/heads/kept"] == (0, None)


def test_a_branch_with_unrelated_history_changes_nothing_and_is_cached(
    tmp_path: Path,
) -> None:
    root = squash_repository(tmp_path)
    # An orphan Branch, as a project site's gh-pages is: it shares no commit
    # with main, so there is no merge base and no content to find.
    git(root, "checkout", "-q", "--orphan", "gh-pages")
    git(root, "rm", "-rqf", ".")
    _commit(root, "index.html", "<p>site</p>\n", "publish the site")
    git(root, "checkout", "-q", "main")
    git(root, "update-ref", "refs/remotes/origin/gh-pages", "gh-pages")
    cache = IntegrationCache()
    calls: list[str] = []

    def recording(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        calls.append(args[1])
        return run_command(args, cwd, timeout)

    adapter = Git(root, runner=recording)
    first = observe_branches([root], git=adapter, cache=cache)

    assert first.diagnostics == []
    pages = [branch for branch in first.branches if branch.name == "gh-pages"]
    assert [branch.refname for branch in pages] == [
        "refs/heads/gh-pages",
        "refs/remotes/origin/gh-pages",
    ]
    assert all(
        (branch.unintegrated_commits, branch.content_integrated) == (1, False)
        for branch in pages
    )
    # Both refs share the gh-pages head, which is now cached like any other.
    calls.clear()
    second = observe_branches([root], git=adapter, cache=cache)
    assert second.diagnostics == []
    assert second.branches == first.branches
    assert calls == ["for-each-ref", "remote", "rev-parse", "for-each-ref"]


def test_cache_keeps_live_ref_metadata_and_captured_commit_operands() -> None:
    listing = ref_stream(ref("refs/heads/main", "aaa"), ref("refs/heads/feat", "bbb"))
    moved_metadata = ref_stream(
        ref("refs/heads/main", "aaa"),
        ref("refs/heads/feat", "bbb", "origin/feat", "[gone]", worktree="/linked"),
    )
    runner = SequenceRunner(
        completed(listing),
        completed(".git"),
        completed(ref_stream(("aaa",))),
        completed("1"),
        completed("tree-a"),
        completed("base"),
        completed("tree-b"),
        completed(moved_metadata),
        completed(".git"),
        completed(ref_stream(("aaa",))),
    )
    cache = IntegrationCache()
    first = observe_branches([Path("/repo")], git=over(runner), cache=cache)
    second = observe_branches([Path("/repo")], git=over(runner), cache=cache)
    assert first.branches[1].content_integrated is False
    assert second.branches[1].content_integrated is False
    assert second.branches[1].upstream_gone
    assert second.branches[1].checked_out_at == "/linked"
    assert runner.calls[3][0][-1] == "aaa..bbb"
    assert runner.calls[5][0][-2:] == ["aaa", "bbb"]
    assert len(runner.calls) == 10


def test_configured_collector_owns_the_cache_across_local_refreshes(
    tmp_path: Path,
) -> None:
    root = squash_repository(tmp_path)
    write_project_config(root)
    (root / "issues").mkdir()
    project = ResolvedProject(
        "project:test", "Test", "repository:test", ("test",), (str(root),), str(root)
    )
    calls: list[str] = []

    def recording(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        calls.append(args[1])
        return run_command(args, cwd, timeout)

    collector = create_project_collector(project, git=Git(root, runner=recording))
    first = collector.observe_targets()
    assert not first.diagnostics
    assert "merge-tree" in calls
    calls.clear()
    second = collector.observe_targets()
    assert second.branches == first.branches
    assert not second.diagnostics
    assert calls == ["worktree", "status", "for-each-ref", "rev-parse", "for-each-ref"]
    # A new collector (or process) starts cold; there is no persisted cache.
    replacement = create_project_collector(project, git=Git(root, runner=recording))
    calls.clear()
    replacement.observe_targets()
    assert "merge-tree" in calls


@pytest.mark.parametrize(
    "failure", ["count", "merge-base", "content", "silent-content", "merged"]
)
def test_failures_are_retried_on_the_next_refresh(failure: str) -> None:
    listing = completed(
        ref_stream(ref("refs/heads/main", "aaa"), ref("refs/heads/feat", "bbb"))
    )
    merged = completed(ref_stream(("aaa",)))
    error = completed("", "fatal: temporary failure", 128)
    failing_analysis = {
        "count": [merged, error],
        "merge-base": [merged, completed("1"), completed("tree"), error],
        "content": [merged, completed("1"), completed("tree"), completed("b"), error],
        "silent-content": [merged, completed("1"), error],
        "merged": [error],
    }[failure]
    runner = SequenceRunner(
        listing,
        completed(".git"),
        *failing_analysis,
        listing,
        completed(".git"),
        merged,
        completed("1"),
        completed("tree-a"),
        completed("base"),
        completed("tree-b"),
    )
    cache = IntegrationCache()
    first = observe_branches([Path("/repo")], git=over(runner), cache=cache)
    second = observe_branches([Path("/repo")], git=over(runner), cache=cache)
    assert [item.code for item in first.diagnostics] == ["branch-integration"]
    assert not second.diagnostics
    assert second.branches[1].unintegrated_commits == 1
    assert second.branches[1].content_integrated is False


def test_cache_is_bounded_and_scoped_to_the_answering_anchor() -> None:
    cache = IntegrationCache(max_entries=1)
    listing = completed(
        ref_stream(ref("refs/heads/main", "aaa"), ref("refs/heads/feat", "bbb"))
    )
    merged = completed(ref_stream(("aaa",)))

    def refresh(anchor: Path, warm: bool) -> None:
        analysis = (
            []
            if warm
            else [
                completed("1"),
                completed("tree-a"),
                completed("base"),
                completed("tree-b"),
            ]
        )
        runner = SequenceRunner(listing, completed(".git"), merged, *analysis)
        result = observe_branches([anchor], git=over(runner), cache=cache)
        assert not result.diagnostics
        assert result.branches[1].content_integrated is False
        assert len(runner.calls) == (3 if warm else 7)

    refresh(Path("/a"), False)
    refresh(Path("/a"), True)
    refresh(Path("/b"), False)
    refresh(Path("/b"), True)
    refresh(Path("/a"), False)
    with pytest.raises(ValueError, match="at least one"):
        IntegrationCache(max_entries=0)


def test_ref_moving_between_listings_cannot_poison_the_captured_head() -> None:
    before_move = completed(
        ref_stream(
            ref("refs/heads/main", "aaa"),
            ref("refs/heads/feat", "bbb"),
            ref("refs/remotes/origin/feat", "bbb"),
        )
    )
    after_move = completed(
        ref_stream(
            ref("refs/heads/main", "aaa"),
            ref("refs/heads/feat", "aaa"),
            ref("refs/remotes/origin/feat", "bbb"),
        )
    )
    # feat moved to aaa before --merged ran; no merged object is bbb.
    merged = completed(ref_stream(("aaa",), ("aaa",)))
    remotes = completed("origin\n")
    runner = SequenceRunner(
        before_move,
        remotes,
        completed(".git"),
        merged,
        completed("1"),
        completed("tree-a"),
        completed("base"),
        completed("tree-b"),
        after_move,
        remotes,
        completed(".git"),
        merged,
    )
    cache = IntegrationCache()
    first = observe_branches([Path("/repo")], git=over(runner), cache=cache)
    second = observe_branches([Path("/repo")], git=over(runner), cache=cache)
    assert not first.diagnostics and not second.diagnostics
    assert [
        (branch.unintegrated_commits, branch.content_integrated)
        for branch in first.branches
    ] == [(0, None), (1, False), (1, False)]
    assert [
        (branch.unintegrated_commits, branch.content_integrated)
        for branch in second.branches
    ] == [(0, None), (0, None), (1, False)]
    assert runner.calls[4][0][-1] == "aaa..bbb"
    assert len(runner.calls) == 12


def test_failed_squash_candidate_tree_is_diagnosed_and_retried() -> None:
    listing = completed(
        ref_stream(ref("refs/heads/main", "aaa"), ref("refs/heads/feat", "bbb"))
    )
    merged = completed(ref_stream(("aaa",)))
    candidate = "c" * 40
    analysis = [
        completed("1"),
        completed("tree-main"),
        completed("base"),
        completed("tree-conflict", returncode=1),
        completed("app\0"),
        completed(f"/{candidate}\0\napp\0"),
        completed("tree-squash"),
    ]
    runner = SequenceRunner(
        listing,
        completed(".git"),
        merged,
        *analysis,
        completed("", "fatal: temporary failure", 128),
        listing,
        completed(".git"),
        merged,
        *analysis,
        completed("tree-squash"),
        listing,
        completed(".git"),
        merged,
    )
    cache = IntegrationCache()
    first = observe_branches([Path("/repo")], git=over(runner), cache=cache)
    assert first.branches[1].content_integrated is None
    assert [item.code for item in first.diagnostics] == ["branch-integration"]
    second = observe_branches([Path("/repo")], git=over(runner), cache=cache)
    assert not second.diagnostics
    assert second.branches[1].content_integrated is True
    before = len(runner.calls)
    third = observe_branches([Path("/repo")], git=over(runner), cache=cache)
    assert third.branches == second.branches
    assert len(runner.calls) - before == 3


def test_a_new_squash_replaces_a_cached_unintegrated_answer(tmp_path: Path) -> None:
    root = squash_repository(tmp_path)
    cache = IntegrationCache()
    before = {
        branch.name: branch for branch in observe_branches([root], cache=cache).branches
    }
    assert before["kept"].content_integrated is False
    git(root, "merge", "--squash", "-q", "kept")
    git(root, "commit", "-qm", "squash kept")
    observation = observe_branches([root], cache=cache)
    after = {branch.name: branch for branch in observation.branches}
    assert not observation.diagnostics
    assert after["kept"].head == before["kept"].head
    assert (
        after["kept"].unintegrated_commits == before["kept"].unintegrated_commits == 1
    )
    assert after["kept"].content_integrated is True


# --- A shallow clone's history can change under its commits (#1032) ----------


Answers = dict[str, tuple[int | None, bool | None]]


def shallow_origin(tmp_path: Path) -> Path:
    """An origin whose three Branches all part from ``main`` below its newest commits.

    ``topic`` is merged, ``squashed`` is squash-merged, and ``open`` holds three
    commits that never landed.
    """
    root = tmp_path / "origin"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    _commit(root, "app.py", "one\n", "seed")
    for name, commits in (("topic", 2), ("squashed", 2), ("open", 3)):
        git(root, "checkout", "-q", "-b", name, "main")
        for number in range(commits):
            _commit(root, f"{name}{number}.py", name, f"{name} {number}")
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--no-ff", "--no-edit", "topic")
    git(root, "merge", "--squash", "-q", "squashed")
    git(root, "commit", "-q", "-m", "squash squashed (#1)")
    for number in range(4):
        _commit(root, "app.py", f"{number}\n", f"move main {number}")
    return root


def shallow_clone(tmp_path: Path, *options: str) -> Path:
    """Clone :func:`shallow_origin` over a transport that honours a depth."""
    origin = shallow_origin(tmp_path)
    git(
        tmp_path, "clone", "-q", "--no-single-branch", *options, origin.as_uri(), "repo"
    )
    return tmp_path / "repo"


def integration_answers(root: Path, cache: IntegrationCache | None = None) -> Answers:
    observation = observe_branches([root], cache=cache)
    assert observation.diagnostics == []
    return {
        branch.name: (branch.unintegrated_commits, branch.content_integrated)
        for branch in observation.branches
        if branch.remote == "origin" and branch.name != "main"
    }


FULL_ANSWERS: Answers = {"topic": (0, None), "squashed": (2, True), "open": (3, False)}


def test_cached_answers_follow_a_shallow_clone_as_it_deepens(tmp_path: Path) -> None:
    root = shallow_clone(tmp_path, "--depth", "1")
    cache = IntegrationCache()
    tips = git(root, "for-each-ref")

    shallow = integration_answers(root, cache)
    assert shallow == integration_answers(root)
    assert shallow == dict.fromkeys(FULL_ANSWERS, (1, False))

    git(root, "fetch", "-q", "--depth", "3")
    deeper = integration_answers(root, cache)
    assert deeper == integration_answers(root)
    assert deeper != shallow

    git(root, "fetch", "-q", "--unshallow")
    assert integration_answers(root, cache) == integration_answers(root) == FULL_ANSWERS
    assert git(root, "for-each-ref") == tips


def test_cached_answers_follow_a_full_clone_made_shallow(tmp_path: Path) -> None:
    root = shallow_clone(tmp_path)
    cache = IntegrationCache()
    tips = git(root, "for-each-ref")
    assert integration_answers(root, cache) == FULL_ANSWERS

    git(root, "fetch", "-q", "--depth", "1")

    shallow = integration_answers(root, cache)
    assert shallow == integration_answers(root)
    assert shallow == dict.fromkeys(FULL_ANSWERS, (1, False))
    assert git(root, "for-each-ref") == tips


def test_an_unchanged_history_reuses_its_answers_shallow_or_full(
    tmp_path: Path,
) -> None:
    root = shallow_clone(tmp_path, "--depth", "1")
    cache = IntegrationCache()
    calls: list[str] = []

    def recording(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        calls.append(args[1])
        return run_command(args, cwd, timeout)

    for history in ("shallow", "full"):
        if history == "full":
            git(root, "fetch", "-q", "--unshallow")
        adapter = Git(root, runner=recording)
        first = observe_branches([root], git=adapter, cache=cache)
        calls.clear()
        again = observe_branches([root], git=adapter, cache=cache)
        assert again.branches == first.branches
        # The four commands a warm refresh ran before the boundary was read.
        assert calls == ["for-each-ref", "remote", "rev-parse", "for-each-ref"]


def test_an_answer_computed_while_the_history_changed_is_not_kept(
    tmp_path: Path,
) -> None:
    root = shallow_clone(tmp_path)
    cache = IntegrationCache()
    boundary = root / ".git" / "shallow"

    def made_shallow_meanwhile(
        args: Sequence[str], cwd: Path, timeout: float
    ) -> CommandResult:
        if args[1] == "rev-list" and not boundary.exists():
            git(root, "fetch", "-q", "--depth", "1")
        return run_command(args, cwd, timeout)

    adapter = Git(root, runner=made_shallow_meanwhile)
    observe_branches([root], git=adapter, cache=cache)
    assert boundary.exists()

    git(root, "fetch", "-q", "--unshallow")
    assert integration_answers(root, cache) == FULL_ANSWERS


@pytest.mark.parametrize("unknown", ["common directory", "boundary"])
def test_an_unknown_boundary_neither_reads_nor_writes_the_cache(
    tmp_path: Path, unknown: str
) -> None:
    root = squash_repository(tmp_path)
    cache = IntegrationCache()
    calls: list[str] = []

    def unreadable(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        calls.append(args[1])
        if args[1:] == ["rev-parse", "--git-common-dir"]:
            if unknown == "common directory":
                return CommandResult(list(args), 128, "", "fatal: broken")
            return CommandResult(list(args), 0, f"{apart}\n", "")
        return run_command(args, cwd, timeout)

    # A link to itself cannot be read, whoever runs the suite.
    apart = tmp_path / "apart"
    apart.mkdir()
    (apart / "shallow").symlink_to("shallow")
    adapter = Git(root, runner=unreadable)
    first = observe_branches([root], git=adapter, cache=cache)
    # A merge reads its objects through the common directory, so without one
    # there is no comparison either.
    compared = unknown == "boundary"
    assert {item.code for item in first.diagnostics} == (
        set() if compared else {"branch-integration"}
    )
    calls.clear()
    assert observe_branches([root], git=adapter, cache=cache).branches == first.branches
    assert "rev-list" in calls
    assert ("merge-tree" in calls) is compared


# --- Where a Branch is checked out, when Git names a Git directory (#872, #873)


def checked_out(anchors: Sequence[Path]) -> dict[str, str | None]:
    """Where each Branch is checked out, held to the Observation Targets' paths."""
    observation = observe_branches(anchors)
    assert observation.diagnostics == []
    named = {
        branch.name: branch.checked_out_at
        for branch in observation.branches
        if branch.remote is None
    }
    assert named == {
        target.branch: target.path
        for target in observe_observation_targets(anchors).targets
    }
    return named


def submodule_and_linked_worktree(tmp_path: Path) -> tuple[Path, Path]:
    source = remotes_repository(tmp_path)
    nested = add_submodule(init_repository(tmp_path / "outer"), source, "nested")
    linked = (tmp_path / "linked").resolve()
    git(nested, "worktree", "add", "-q", "-b", "topic", str(linked))
    return nested, linked


def test_a_branch_in_a_separate_git_directorys_checkout_names_the_checkout(
    tmp_path: Path,
) -> None:
    root = remotes_repository(tmp_path).resolve()
    apart = keep_git_directory_apart(root, tmp_path / "apart.git")
    linked = (tmp_path / "linked").resolve()
    git(root, "worktree", "add", "-q", "-b", "topic", str(linked))

    here = {"main": str(root), "topic": str(linked)}
    assert checked_out([root]) == checked_out([linked, root]) == here
    # No anchor is the checkout, so the Git directory stays as Git names it.
    assert checked_out([linked]) == {"main": str(apart), "topic": str(linked)}


@pytest.mark.parametrize("observed_from", ["the submodule", "its linked Worktree"])
def test_a_branch_in_a_submodule_names_the_submodules_checkout(
    tmp_path: Path, observed_from: str
) -> None:
    nested, linked = submodule_and_linked_worktree(tmp_path)
    anchor = nested if observed_from == "the submodule" else linked

    assert checked_out([anchor]) == {"main": str(nested), "topic": str(linked)}


@pytest.mark.parametrize(
    "observed_from",
    ["a submodule", "its linked Worktree", "a separate Git directory's checkout"],
)
def test_the_published_snapshot_names_the_checkout(
    tmp_path: Path, observed_from: str, capsys: pytest.CaptureFixture[str]
) -> None:
    if observed_from == "a separate Git directory's checkout":
        main = remotes_repository(tmp_path).resolve()
        keep_git_directory_apart(main, tmp_path / "apart.git")
        linked = (tmp_path / "linked").resolve()
        git(main, "worktree", "add", "-q", "-b", "topic", str(linked))
    else:
        main, linked = submodule_and_linked_worktree(tmp_path)
    anchor = linked if observed_from == "its linked Worktree" else main
    write_project_config(anchor)
    (anchor / "issues").mkdir()

    assert cli.main(["--workspace", str(anchor), "--json"]) == 0

    (project,) = json.loads(capsys.readouterr().out)["projects"]
    snapshot = project["snapshot"]
    assert {
        branch["name"]: branch["checkedOutAt"]
        for branch in snapshot["branches"]
        if branch["remote"] is None
    } == {"main": str(main), "topic": str(linked)}
    assert [
        (target["path"], target["role"], target["availability"])
        for target in snapshot["observationTargets"]
    ] == [(str(main), "main", "available"), (str(linked), "linked", "available")]


def test_a_checkout_git_cannot_be_asked_for_is_a_failed_observation(
    tmp_path: Path,
) -> None:
    root = remotes_repository(tmp_path).resolve()
    apart = keep_git_directory_apart(root, tmp_path / "apart.git")

    def timing_out(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        if cwd == apart:
            raise CommandError("git timed out")
        return run_command(args, cwd, timeout)

    observation = observe_branches([root], git=Git(root, runner=timing_out))

    assert observation.branches == []
    (diagnostic,) = observation.diagnostics
    assert (diagnostic.code, diagnostic.message) == (
        "branch-discovery",
        "Cannot list Branches: git timed out",
    )

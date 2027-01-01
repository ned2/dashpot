"""The last fetch, read from real ``FETCH_HEAD`` records in real checkouts (#1031)."""

from __future__ import annotations

import os
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dashpot.core.commands import CommandResult, run_command
from dashpot.core.git import Git
from dashpot.core.model import LastFetch
from dashpot.repository.cleanup import (
    BranchCleanupRequest,
    WorktreeCleanupRequest,
    describe_cleanup_preview,
    inspect_cleanup,
)
from dashpot.repository.fetch import remote_fetcher
from dashpot.repository.observe import last_fetch, observe_branches
from factories import git, init_repository

UNKNOWN = LastFetch(unknown=True)
NEVER = LastFetch()


class FetchingRepository:
    """A main checkout that never fetched, a linked Worktree, and their remotes.

    ``origin`` answers and holds ``main`` and the Worktree's ``topic``;
    ``origin-gone``, listed after it, does not exist.
    """

    def __init__(self, tmp_path: Path) -> None:
        bare = tmp_path / "origin.git"
        bare.mkdir()
        git(bare, "init", "-q", "--bare", "-b", "main")
        self.main = tmp_path / "main"
        init_repository(self.main)
        git(self.main, "commit", "-q", "--allow-empty", "-m", "seed")
        self.linked = tmp_path / "linked"
        git(self.main, "worktree", "add", "-q", "-b", "topic", str(self.linked))
        git(self.main, "remote", "add", "origin", str(bare))
        git(self.main, "push", "-q", "origin", "main", "topic")

    def record(self, checkout: Path) -> Path:
        """The checkout's own ``FETCH_HEAD``, as Git names it."""
        return checkout / git(checkout, "rev-parse", "--git-path", "FETCH_HEAD")

    def age(self, checkout: Path, days: int) -> str:
        """Date the checkout's record ``days`` ago, and give that time as observed."""
        moment = datetime.now(UTC).replace(microsecond=0) - timedelta(days=days)
        os.utime(self.record(checkout), (moment.timestamp(), moment.timestamp()))
        return moment.isoformat().replace("+00:00", "Z")

    def fetch(self, checkout: Path) -> tuple[bool, ...]:
        """Run the dashboard's own Remote Fetch: whether each remote answered."""
        return tuple(item.ok for item in remote_fetcher(10)(checkout).remotes)

    def break_origin(self) -> None:
        git(self.main, "remote", "set-url", "origin", str(self.main / "gone.git"))

    def observed(self) -> LastFetch:
        """The last fetch, held to one answer from either anchor and each preview."""
        answers = {
            observe_branches([anchor]).last_fetch for anchor in (self.main, self.linked)
        }
        for request in (
            BranchCleanupRequest(self.main, "topic"),
            BranchCleanupRequest(self.linked, "topic"),
            WorktreeCleanupRequest(self.main, self.linked),
        ):
            preview = inspect_cleanup(request)
            (remote,) = (item for item in preview.targets if item.remote)
            answers.add(LastFetch(remote.observed_at, remote.observed_at_unknown))
        (answer,) = answers
        return answer


@pytest.fixture
def repository(tmp_path: Path) -> FetchingRepository:
    return FetchingRepository(tmp_path)


def test_a_repository_with_no_record_never_fetched(
    repository: FetchingRepository,
) -> None:
    assert repository.observed() == NEVER


@pytest.mark.parametrize("main_fetched", [False, True])
def test_a_fetch_in_a_linked_worktree_is_the_last_fetch(
    repository: FetchingRepository, main_fetched: bool
) -> None:
    if main_fetched:
        assert repository.fetch(repository.main) == (True,)
        repository.age(repository.main, 3)
    assert repository.fetch(repository.linked) == (True,)
    newest = repository.age(repository.linked, 1)

    assert repository.observed() == LastFetch(newest)


def test_a_newer_fetch_in_the_main_checkout_is_the_last_fetch(
    repository: FetchingRepository,
) -> None:
    repository.fetch(repository.linked)
    repository.age(repository.linked, 3)
    repository.fetch(repository.main)
    newest = repository.age(repository.main, 1)

    assert repository.observed() == LastFetch(newest)


@pytest.mark.parametrize("failing", ["main", "linked"])
def test_a_failed_fetch_leaves_the_other_checkouts_time(
    repository: FetchingRepository, failing: str
) -> None:
    failed, other = repository.main, repository.linked
    if failing == "linked":
        failed, other = other, failed
    repository.fetch(other)
    earlier = repository.age(other, 3)
    repository.break_origin()
    assert repository.fetch(failed) == (False,)
    # The evidence the rule reads: Git emptied the record and dated it now.
    assert repository.record(failed).stat().st_size == 0

    assert repository.observed() == LastFetch(earlier)


def test_a_failed_fetch_with_no_other_record_leaves_the_time_unknown(
    repository: FetchingRepository,
) -> None:
    repository.fetch(repository.main)
    repository.break_origin()
    assert repository.fetch(repository.main) == (False,)

    assert repository.observed() == UNKNOWN
    preview = inspect_cleanup(BranchCleanupRequest(repository.main, "topic"))
    assert "      repository fetch timestamp: unknown" in describe_cleanup_preview(
        preview
    )


@pytest.mark.parametrize(
    ("missing", "answered", "reached_last"),
    [("a-gone", (False, True), True), ("origin-gone", (True, False), False)],
)
def test_a_partial_failure_counts_only_when_the_last_remote_was_reached(
    repository: FetchingRepository,
    missing: str,
    answered: tuple[bool, ...],
    reached_last: bool,
) -> None:
    repository.fetch(repository.linked)
    earlier = repository.age(repository.linked, 3)
    git(repository.main, "remote", "add", missing, str(repository.main / "gone.git"))
    assert repository.fetch(repository.main) == answered
    # A Remote Fetch runs Git once per remote, and each run starts the record
    # again: the last remote alone decides what it holds.
    newest = repository.age(repository.main, 1)

    assert repository.observed() == LastFetch(newest if reached_last else earlier)


def test_a_fetch_of_a_remote_with_no_branches_leaves_the_time_unknown(
    repository: FetchingRepository, tmp_path: Path
) -> None:
    empty = tmp_path / "empty.git"
    empty.mkdir()
    git(empty, "init", "-q", "--bare")
    git(repository.main, "remote", "set-url", "origin", str(empty))
    # Pruning would drop the Remote-Tracking Branch the previews date.
    git(repository.main, "fetch", "-q", "origin")

    assert repository.observed() == UNKNOWN


@pytest.mark.parametrize(
    "refspec", [("origin/main:moved",), ("main",), ("tag", "v1"), ()]
)
def test_a_fetch_from_the_repository_itself_is_not_a_fetch(
    repository: FetchingRepository, refspec: tuple[str, ...]
) -> None:
    git(repository.main, "tag", "v1")
    repository.fetch(repository.main)
    earlier = repository.age(repository.main, 3)
    git(repository.linked, "fetch", "-q", ".", *refspec)
    assert repository.record(repository.linked).stat().st_size > 0

    assert repository.observed() == LastFetch(earlier)

    # In the only checkout that fetched, it replaced the time it had.
    git(repository.main, "fetch", "-q", ".", *refspec)
    assert repository.observed() == UNKNOWN


@pytest.mark.parametrize("local_first", [False, True])
def test_a_record_of_the_repository_and_a_remote_is_a_fetch(
    repository: FetchingRepository, local_first: bool
) -> None:
    sources = (".", "origin") if local_first else ("origin", ".")
    git(repository.main, "fetch", "-q", sources[0], "main")
    git(repository.main, "fetch", "-q", "--append", sources[1], "main")
    fetched = repository.age(repository.main, 1)

    assert repository.observed() == LastFetch(fetched)


def test_a_removed_worktree_takes_its_record_with_it(
    repository: FetchingRepository,
) -> None:
    repository.fetch(repository.main)
    earlier = repository.age(repository.main, 3)
    repository.fetch(repository.linked)
    git(repository.main, "worktree", "remove", str(repository.linked))

    assert observe_branches([repository.main]).last_fetch == LastFetch(earlier)


def test_reading_the_last_fetch_runs_one_lookup_and_writes_nothing(
    repository: FetchingRepository,
) -> None:
    repository.fetch(repository.main)
    repository.fetch(repository.linked)
    common = repository.main / ".git"

    def state() -> dict[Path, tuple[int, int]]:
        return {
            path: (path.stat().st_mtime_ns, path.stat().st_size)
            for path in common.rglob("*")
        }

    before = state()
    calls: list[list[str]] = []

    def recording(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
        calls.append(list(args[1:]))
        return run_command(args, cwd, timeout)

    observe_branches([repository.main], git=Git(repository.main, runner=recording))

    assert state() == before
    assert not any(call[0] == "fetch" for call in calls)
    assert [call for call in calls if call[0] == "rev-parse"] == [
        ["rev-parse", "--git-common-dir"]
    ]


def test_a_record_that_cannot_be_read_is_unknown_not_never(tmp_path: Path) -> None:
    # A link to itself cannot be followed, whoever runs the suite.
    common = tmp_path / "common"
    common.mkdir()
    (common / "FETCH_HEAD").symlink_to("FETCH_HEAD")
    assert last_fetch(common) == UNKNOWN

    unlisted = tmp_path / "unlisted"
    unlisted.mkdir()
    (unlisted / "worktrees").symlink_to("worktrees")
    assert last_fetch(unlisted) == UNKNOWN

    # A stray file among the Worktrees' directories is no record at all.
    stray = tmp_path / "stray"
    (stray / "worktrees").mkdir(parents=True)
    (stray / "worktrees" / "file").write_text("")
    assert last_fetch(stray) == NEVER

    assert last_fetch(None) == UNKNOWN

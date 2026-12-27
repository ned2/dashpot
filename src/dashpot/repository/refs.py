"""Name a Repository's Branch refs and choose its Integration Branch among them."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from ..core.git import Git

LOCAL_REF_PREFIX = "refs/heads/"
REMOTE_REF_PREFIX = "refs/remotes/"
ORIGIN_HEAD_REF = "refs/remotes/origin/HEAD"
DEFAULT_BRANCHES = ("main", "master")


def choose_integration_ref(
    origin_head: str | None, available_refs: Iterable[str]
) -> str | None:
    """Choose origin/HEAD, else the unique available local main or master ref.

    This is the one Integration Branch rule
    ([ADR 0012](../../../docs/adr/0012-observe-branch-integration-by-reachability.md)):
    Branch observation applies it to its own ref listing, while the Cleanup
    preview and Worktree removability apply it through ``RefIndex``.
    """
    refnames = set(available_refs)
    if origin_head is not None and origin_head in refnames:
        return origin_head
    local_defaults = [
        f"{LOCAL_REF_PREFIX}{name}"
        for name in DEFAULT_BRANCHES
        if f"{LOCAL_REF_PREFIX}{name}" in refnames
    ]
    return local_defaults[0] if len(local_defaults) == 1 else None


@dataclass(frozen=True, slots=True)
class TrackedBranch:
    """The remote and the Branch name a Remote-Tracking Branch's ref stands for."""

    remote: str
    name: str


def configured_remotes(git: Git) -> tuple[str, ...]:
    """Every remote the Repository at ``git`` configures.

    A list Git cannot give raises :class:`~dashpot.core.git.GitError`: read
    as no remote, it would hide every Remote-Tracking Branch.
    """
    return tuple(name for name in git.text("remote").splitlines() if name.strip())


def remotes_for(git: Git, refnames: Iterable[str]) -> tuple[str, ...]:
    """The configured remotes, asked for only when ``refnames`` need them.

    One Git command however many refs there are, and none, with no remote
    named, when no ref lies under ``refs/remotes/``.
    """
    if not any(refname.startswith(REMOTE_REF_PREFIX) for refname in refnames):
        return ()
    return configured_remotes(git)


def tracked_branch(refname: str, remotes: Iterable[str]) -> TrackedBranch | None:
    """The Branch a ref tracks, or None for one of no configured remote.

    A remote's name may itself contain ``/``, and one name may lie inside
    another, so the longest of ``remotes`` that the ref lies under names it.
    """
    remote = max(
        (
            remote
            for remote in remotes
            if refname.startswith(f"{REMOTE_REF_PREFIX}{remote}/")
        ),
        key=len,
        default=None,
    )
    if remote is None:
        return None
    return TrackedBranch(remote, refname.removeprefix(f"{REMOTE_REF_PREFIX}{remote}/"))


def short_ref(refname: str) -> str:
    """A Branch ref as a person reads it: ``feat``, or ``origin/feat`` at a remote.

    For prose only; a command keeps the full ref, which a local Branch named
    like a Remote-Tracking Branch cannot shadow.
    """
    return refname.removeprefix(LOCAL_REF_PREFIX).removeprefix(REMOTE_REF_PREFIX)


@dataclass(frozen=True, slots=True)
class RefIndex:
    """Every Branch ref of a Repository: commit, commit time, and origin/HEAD.

    ``tracked`` names the remote and Branch of each Remote-Tracking Branch.
    ``unconfigured`` lists the refs under ``refs/remotes/`` that belong to no
    configured remote: they are no Branch, and are kept only so that a
    refusal can name them.
    """

    commits: Mapping[str, str]
    committed_at: Mapping[str, str]
    origin_head: str | None
    tracked: Mapping[str, TrackedBranch]
    unconfigured: tuple[str, ...]

    @classmethod
    def read(cls, git: Git) -> RefIndex:
        """Index the local and Remote-Tracking Branch refs at ``git``."""
        records = git.records(
            "refs/heads",
            "refs/remotes",
            fields=(
                "%(refname)",
                "%(objectname)",
                "%(committerdate:iso-strict)",
                "%(symref)",
            ),
        )
        remotes = remotes_for(git, (record[0] for record in records))
        commits: dict[str, str] = {}
        committed_at: dict[str, str] = {}
        origin_head: str | None = None
        tracked: dict[str, TrackedBranch] = {}
        unconfigured: list[str] = []
        for refname, commit, committed, symref in records:
            if refname == ORIGIN_HEAD_REF:
                origin_head = symref or None
                continue
            if symref:
                continue
            if refname.startswith(REMOTE_REF_PREFIX):
                branch = tracked_branch(refname, remotes)
                if branch is None:
                    unconfigured.append(refname)
                    continue
                tracked[refname] = branch
            commits[refname] = commit
            committed_at[refname] = committed
        return cls(commits, committed_at, origin_head, tracked, tuple(unconfigured))

    def integration_ref(self) -> str | None:
        """Choose the Integration Branch among the indexed refs."""
        return choose_integration_ref(self.origin_head, self.commits)

    def branch_name(self, refname: str) -> str:
        """The Branch name of an indexed local or Remote-Tracking ref."""
        tracked = self.tracked.get(refname)
        if tracked is not None:
            return tracked.name
        return refname.removeprefix(LOCAL_REF_PREFIX)

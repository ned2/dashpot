"""Tell whether a Worktree is a Finished Worktree, and name each condition it fails.

A listed sub-agent blocks every Worktree of its Repository, because no hook
says where it works (ADR 0066). For a Finished Worktree, Git and its merged
Pull Request show that removing it loses no uncommitted change and no commit,
so for a person the listed sub-agents warn instead of blocking (ADR 0213).
This is the one definition the Cleanup preview, ``worktree check`` and the
check before each step of a confirmed Cleanup share. Whatever cannot be told
is a condition that fails.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Literal, Protocol

from ...core.git import Git, GitError
from ...core.text import counted
from ...core.worktree_paths import same_path
from ...github.github import LatestRateLimit
from ...issues.merged_pull_requests import (
    MergeAnswer,
    MergedPullRequest,
    MergedPullRequestError,
    MergedPullRequestReader,
    MergedPullRequestsReader,
    MergeQuestion,
    github_merged_pull_requests,
    read_merged_pull_requests,
)
from ...sessions.hook_scan import reachable_hook_stores, scan_hook_stores
from ...sessions.liveness import LivenessProbe
from ...sessions.person import person_doubt
from ...sessions.processes import ProcessObservation, ProcessUnobservable
from ...sessions.work_store import WorkStore
from ..refs import LOCAL_REF_PREFIX, RefIndex, short_ref
from .obstacles import NO_INTEGRATION_BRANCH, LocatedWorktree, integration_fact
from .sub_agents import RecordedRuns
from .targets import (
    CleanupBlocker,
    FinishedCondition,
    FinishedVerdict,
    IntegrationFact,
    UnmetCondition,
)


@dataclass(frozen=True, slots=True)
class FinishedCheck:
    """What a Cleanup needs to let a person past listed sub-agents.

    ``merged`` asks for the Branch's merged Pull Request, and ``doubt`` says
    why the command may be an agent's. A Cleanup given none keeps the block.
    ``required`` holds the Worktree to being finished whether or not
    sub-agents are listed, as the Cleanup of every Finished Worktree does
    (ADR 0214). ``merged_together`` asks about several Branches in one
    request, which that Cleanup's preview does.
    """

    merged: MergedPullRequestReader
    doubt: Callable[[], str | None] = person_doubt
    required: bool = False
    merged_together: MergedPullRequestsReader | None = None

    @classmethod
    def asking_github(
        cls, timeout: float, *, latest_rate_limit: LatestRateLimit | None = None
    ) -> FinishedCheck:
        """The production check, which holds to the Rate Limit Pause it is given."""
        shared = latest_rate_limit or LatestRateLimit()
        return cls(
            github_merged_pull_requests(timeout, latest_rate_limit=shared),
            merged_together=partial(
                read_merged_pull_requests, timeout=timeout, latest_rate_limit=shared
            ),
        )


def answer_together(
    finished: FinishedCheck, root: Path, questions: Sequence[MergeQuestion]
) -> Mapping[MergeQuestion, MergeAnswer]:
    """Ask GitHub about several Branches: together where ``finished`` can, else each."""
    if questions and finished.merged_together is not None:
        return finished.merged_together(root, questions)
    answers: dict[MergeQuestion, MergeAnswer] = {}
    for asked in questions:
        try:
            answers[asked] = finished.merged(
                root, branch=asked.branch, base=asked.base, head=asked.head
            )
        except MergedPullRequestError as exc:
            answers[asked] = exc
    return answers


def holding(answer: MergedPullRequest, branch: str) -> MergedPullRequestReader:
    """A reader with ``answer`` in hand, which stands for that merge of ``branch`` alone.

    GitHub is asked once more when a Cleanup is confirmed, and each step then
    checks the local conditions against that answer: a failed request between
    two steps would leave the Cleanup half done.
    """
    held = (branch, answer.base_branch, answer.head_commit)

    def read(_root: Path, *, branch: str, base: str, head: str) -> MergedPullRequest:
        if (branch, base, head) != held:
            raise MergedPullRequestError(
                f"Pull Request #{answer.number} did not merge {branch} at "
                f"{head[:7]} into {base}"
            )
        return answer

    return read


# Why no Worktree is known to be finished where the main checkout is unknown.
UNREAD_CHECKOUT = (
    "the records of Agent Sessions, sub-agents and Worker Assignments at the main "
    "checkout could not be read, since Git does not record where that checkout is: "
    "run Dashpot there, or list it as a Repository Anchor"
)


class _Fail(Protocol):
    """Record a condition that is not known to hold."""

    def __call__(
        self, condition: FinishedCondition, reason: str, *, everywhere: bool = False
    ) -> None: ...


def assess_finished(
    located: LocatedWorktree,
    blockers: Sequence[CleanupBlocker],
    *,
    unchecked_processes: str | None,
    merged: MergedPullRequestReader,
) -> FinishedVerdict:
    """Whether the Worktree is finished, with every condition not known to hold.

    ``blockers`` and ``unchecked_processes`` are what ``assess_worktree``
    found; its ``sub-agent`` blockers are the ones the verdict is for, so they
    fail nothing. ``merged`` is asked only when every condition but
    integration holds: a Worktree that is dirty, occupied or assigned is
    not finished whatever GitHub says. ``pull-request`` is then not named.
    """
    unmet: list[UnmetCondition] = []

    def fail(
        condition: FinishedCondition, reason: str, *, everywhere: bool = False
    ) -> None:
        unmet.append(
            UnmetCondition(condition=condition, reason=reason, everywhere=everywhere)
        )

    others = [blocker for blocker in blockers if blocker.kind != "sub-agent"]
    if others:
        kinds = ", ".join(dict.fromkeys(blocker.kind for blocker in others))
        fail("unobstructed", f"something else blocks it: {kinds}")
    if unchecked_processes is not None:
        fail("processes-checked", unchecked_processes.rstrip("."), everywhere=True)
    if any(blocker.kind == "checkout-unknown" for blocker in others):
        fail("assignments-read", UNREAD_CHECKOUT, everywhere=True)
        fail("sessions-read", UNREAD_CHECKOUT, everywhere=True)
    _assess_assignments(located, fail)
    _assess_sessions(located, fail)
    branch = located.branch
    if branch is None or not located.head:
        fail("branch", "it has no Branch checked out")
        return FinishedVerdict(unmet=tuple(unmet))
    try:
        refs = RefIndex.read(located.git)
    except GitError as exc:
        fail("branch", f"its refs could not be read: {exc.detail}")
        return FinishedVerdict(unmet=tuple(unmet))
    refname = f"{LOCAL_REF_PREFIX}{branch}"
    if refs.commits.get(refname) != located.head:
        fail("branch", f"Branch {branch} is not at the commit checked out here")
    integration_ref = refs.integration_ref()
    if integration_ref is None:
        fail("integrated", NO_INTEGRATION_BRANCH, everywhere=True)
    if unmet or integration_ref is None:
        return FinishedVerdict(unmet=tuple(unmet))

    pull_request: MergedPullRequest | None = None
    refusal: str | None = None
    try:
        pull_request = merged(
            located.anchor,
            branch=branch,
            base=refs.branch_name(integration_ref),
            head=located.head,
        )
    except MergedPullRequestError as exc:
        refusal = str(exc)
    missing = _not_integrated(
        located.git, integration_ref, refname, refs.committed_at.get(refname)
    )
    landing: Literal["missing", "present"] | None = None
    if missing is not None:
        if pull_request is not None:
            landing = _landing(located.git, integration_ref, pull_request)
            fetched = integration_ref in refs.tracked
            missing = _disagreement(
                pull_request, branch, missing, landing, integration_ref, fetched
            )
        fail("integrated", missing)
    if refusal is not None:
        fail("pull-request", refusal)
    return FinishedVerdict(
        unmet=tuple(unmet), pull_request=pull_request, landing=landing
    )


def _assess_assignments(located: LocatedWorktree, fail: _Fail) -> None:
    """Require that no Worker is assigned here, by records that were all read.

    An assignment says where a Lead sent a Worker, never where it is, so one
    to another Worktree clears nothing. One to this Worktree counts whether
    or not the Worker is listed, and whatever became of its Lead: a Claude
    Code Worker that waits is not listed (ADR 0188). One to what is no longer
    a Worktree of this Repository may be to this one, before it was moved,
    whatever is at the old path now.
    """
    recorded = RecordedRuns.read(located.worktrees)
    here = {
        (run.session_key, worker.worker_id): worker.issue_reference
        for run in recorded.runs
        for worker in run.workers
        if same_path(Path(worker.worktree), located.path)
    }
    if here:
        issues = ", ".join(dict.fromkeys(here.values()))
        fail(
            "unassigned",
            f"{counted(len(here), 'Worker')} assigned to this Worktree, on {issues}",
        )
    moved = [
        worker
        for run in recorded.runs
        for worker in run.workers
        if not any(
            same_path(Path(worker.worktree), registered)
            for registered in located.worktrees
        )
    ]
    if moved:
        paths = ", ".join(sorted({worker.worktree for worker in moved}))
        workers = ", ".join(sorted({worker.worker_id for worker in moved}))
        fail(
            "unassigned",
            f"{counted(len(moved), 'Worker')} ({workers}) assigned to {paths}, no "
            "longer a Worktree of this Repository, which may have been moved here: "
            "the Lead's dashpot work unassign, or its Agent Run's end, clears it",
            everywhere=True,
        )
    unread = _unread_stores(located)
    if unread or not recorded.complete:
        where = f" at {', '.join(map(str, unread))}" if unread else ""
        fail(
            "assignments-read",
            f"an Agent Run record{where} could not be read, and it may assign a "
            "Worker to this Worktree",
            everywhere=True,
        )


def _assess_sessions(located: LocatedWorktree, fail: _Fail) -> None:
    """Require every hook record that could place an Agent Session here to be read.

    Observation skips a record it cannot read, and drops a malformed field.
    Either may hide a session in this Worktree, or a sub-agent it lists.
    """
    unread: list[Path] = []
    stores: list[Path] = []
    for store in reachable_hook_stores(located.worktrees):
        try:
            with os.scandir(store):
                stores.append(store)
        except FileNotFoundError:
            continue
        except OSError:
            unread.append(store)
    # Only what a record says matters here, so no process is probed.
    unread.extend(
        scanned.path
        for scanned in scan_hook_stores(
            stores,
            LivenessProbe(_not_probed),
            on_unreadable=lambda path, _exc: unread.append(path),
        )
        if scanned.record.degraded
    )
    if unread:
        fail(
            "sessions-read",
            f"{', '.join(map(str, unread))} could not be read in full, and may place "
            "an Agent Session in this Worktree",
            everywhere=True,
        )


def _not_probed(pid: int) -> ProcessObservation:
    """Stand in for a process lookup where no process is asked about."""
    return ProcessUnobservable(pid, "not-probed")


def _unread_stores(located: LocatedWorktree) -> list[Path]:
    """The Worktrees whose Work Store cannot be listed, which reads as an empty one.

    A Worktree locked while its directory is away, as on a disk that is not
    mounted, may still have records there. One simply gone has none.
    """
    locked = [
        Path(record["worktree"]) for record in located.records if "locked" in record
    ]
    unread: list[Path] = []
    for worktree in located.worktrees:
        try:
            with os.scandir(WorkStore(worktree).directory):
                pass
        except FileNotFoundError:
            if not worktree.is_dir() and any(
                same_path(worktree, path) for path in locked
            ):
                unread.append(worktree)
        except OSError:
            unread.append(worktree)
    return unread


def _not_integrated(
    git: Git, integration_ref: str, refname: str, committed_at: str | None
) -> str | None:
    """Why the Integration Branch is not known to hold the Branch's work, if it is not."""
    base = short_ref(integration_ref)
    try:
        fact: IntegrationFact = integration_fact(
            git, integration_ref, refname, committed_at
        )
    except GitError as exc:
        return f"Git could not tell whether {base} holds its work: {exc.detail}"
    if fact.state in {"integrated", "content-integrated"}:
        return None
    if fact.unintegrated_commits is None or fact.content_integrated is None:
        return f"Git could not tell whether {base} holds its work"
    return f"Git does not find its work on {base}"


def _landing(
    git: Git, integration_ref: str, pull_request: MergedPullRequest
) -> Literal["missing", "present"] | None:
    """Whether the Integration Branch has the commit the merge put there, if told."""
    commit = pull_request.landing_commit
    if commit is None:
        return None
    try:
        # Git fails alike for a commit it does not have at all.
        held = git.maybe("merge-base", "--is-ancestor", commit, integration_ref)
    except GitError:
        return None
    return "missing" if held is None else "present"


def _disagreement(
    pull_request: MergedPullRequest,
    branch: str,
    missing: str,
    landing: Literal["missing", "present"] | None,
    integration_ref: str,
    fetched: bool,
) -> str:
    """Say that GitHub merged the work, and by its landing commit why Git differs."""
    base = short_ref(integration_ref)
    merged = (
        f"Pull Request #{pull_request.number} merged {branch} at "
        f"{pull_request.head_commit[:7]}"
    )
    landed = (pull_request.landing_commit or "")[:7]
    if landing == "missing":
        remedy = "fetch" if fetched else f"update {base}"
        return (
            f"{merged}, but {base} does not have the commit it landed as, "
            f"{landed}: {remedy} and check again"
        )
    if landing == "present":
        return (
            f"{merged} and landed on {base} as {landed}, but {missing} now, which "
            "a fetch does not change: compare the two"
        )
    return f"{merged}, but {missing}"


def finished_line(verdict: FinishedVerdict | None) -> str | None:
    """State what shows a Worktree is finished, or None when it is not."""
    if verdict is None or not verdict.finished or verdict.pull_request is None:
        return None
    merged = verdict.pull_request
    return (
        f"Finished: Pull Request #{merged.number} merged its Branch at "
        f"{merged.head_commit[:7]} into {merged.base_branch} ({merged.url})."
    )


def unmet_reasons(verdict: FinishedVerdict) -> str:
    """Every condition that does not hold, in one clause without a full stop."""
    # One cause can fail two conditions, and is said once.
    return "; ".join(
        dict.fromkeys(condition.reason.rstrip(".") for condition in verdict.unmet)
    )


# The obstacles only ``worktree check`` adds, which say what the ``integrated``
# condition does and so do not explain why a listed sub-agent still blocks.
_BRANCH_OBSTACLES = frozenset({"unpushed", "unmerged"})


def kept_block_note(
    blockers: Sequence[CleanupBlocker],
    verdict: FinishedVerdict | None,
    doubt: str | None,
) -> str | None:
    """Why listed sub-agents still block a Worktree nothing else holds, or None.

    Where something else blocks it too, that blocker says enough.
    """
    kinds = {blocker.kind for blocker in blockers} - _BRANCH_OBSTACLES
    if kinds != {"sub-agent"}:
        return None
    if doubt is not None:
        return (
            "Only a person may remove a finished Worktree while sub-agents are "
            f"listed, and this command may be an agent's: {doubt}."
        )
    if verdict is None or not verdict.unmet:
        return None
    return (
        "This Worktree is not known to be finished, so the listed sub-agents "
        f"block it: {unmet_reasons(verdict)}."
    )

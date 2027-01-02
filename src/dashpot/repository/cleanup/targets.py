"""Define Cleanup requests, targets, and preview evidence."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, computed_field

from ...core.errors import DashpotError
from ...core.harness_names import Harness
from ...core.model import (
    IntegrationState,
    integration_state,
)
from ...core.pydantic import LaxSequence, PublishedModel
from ...issues.merged_pull_requests import MergedPullRequest
from ...sessions.hook_scan import HookRecordOutcome
from ...sessions.session_exits import SubagentHostKind


# The RuntimeError base predates the DashpotError contract and stays for
# callers outside the package that catch the built-in type.
class CleanupError(DashpotError, RuntimeError):
    """A Cleanup command refused before previewing: a usage-shaped mistake."""


TargetKind = Literal["local-branch", "remote-branch", "worktree"]

BlockerKind = Literal[
    "integration-branch",
    "checked-out",
    "unintegrated",
    "unknown-integration",
    "remote-mapping",
    "push-url",
    "main-worktree",
    "checkout-unknown",
    "protected",
    "unavailable",
    "dirty",
    "ignored-content",
    "nested-worktree",
    "locked",
    "agent-session",
    "hook-store",
    "sub-agent",
    "process",
    "agent-run",
    "work-store",
    "unpushed",
    "unmerged",
    "detached",
]


class ListedWorker(PublishedModel):
    """An assigned Worker a ``sub-agent`` blocker lists, or lists sub-agents of.

    ``declared_worktree`` is where the Lead declared the Worker's commands
    run, never evidence that the Worker is there (ADR 0096). ``sub_agents``
    are the blocker's ``agents`` that work under the Worker, at any depth, and
    ``listed`` is false when they are all it lists of it (ADR 0209).
    """

    worker_id: str
    issue_id: str
    issue_reference_hint: str
    declared_worktree: str
    listed: bool = True
    sub_agents: LaxSequence[str] = ()


class SubagentListing(PublishedModel):
    """What Dashpot knows of the Agent Session a ``sub-agent`` blocker names.

    ``worktree`` is the session's own location, never its sub-agents', and
    ``liveness`` its hook record's outcome. ``issue_id`` is the session's
    Issue Binding, and ``workers`` the Workers its Agent Run assigns that are
    listed or have a listed sub-agent; the blocker's other ``agents`` are
    assigned to no Issue. ``unknown_parentage`` are those of the others that
    no parent traces to the session, so a Worker may have started them. All of
    it explains the block, and changes nothing about it (ADR 0209).
    ``run_known`` is false when some Agent Run may be the session's without
    Dashpot being able to tell, so a missing binding or assignment proves
    nothing. ``managed_daemon`` says the managed Codex daemon is known to
    host the session, so that the session's end alone does not end the
    listing. ``hosts`` is each kind of process that runs a listed sub-agent,
    and ``forget_by_name`` whether only ``work forget-subagents --agent``
    is sure to reach every record that lists one (ADR 0229).
    ``may_run_elsewhere`` says that one Host Process ended the session, and
    that the one running a listed sub-agent may still run it (ADR 0230).
    """

    worktree: str
    liveness: HookRecordOutcome
    issue_id: str | None
    issue_reference_hint: str | None
    workers: LaxSequence[ListedWorker] = ()
    unknown_parentage: LaxSequence[str] = ()
    run_known: bool = True
    managed_daemon: bool = False
    hosts: LaxSequence[SubagentHostKind] = ("session",)
    forget_by_name: bool = False
    may_run_elsewhere: bool = False


class UnlistedWorker(PublishedModel):
    """A Worker its Lead declared to work in this Worktree, not listed as working.

    It may have finished, or may be waiting on background work of its own,
    which its harness reports as a stop (ADR 0188). It is a warning and no
    blocker (ADR 0206). ``harness``, ``session_id`` and ``lead_worktree``
    name the Lead to ask, by its Agent Run.
    """

    worker_id: str
    issue_id: str
    issue_reference_hint: str
    harness: Harness
    session_id: str
    lead_worktree: str


class UnreadAssignments(PublishedModel):
    """A Work Store, or a record in it, that may assign a Worker to this Worktree.

    It could not be read, so an ``UnlistedWorker`` may be missing. Like one,
    it is a warning and no blocker. ``worktree`` is the one whose Work Store
    it is, and ``detail`` names the store or the record and says why.
    """

    worktree: str
    detail: str


class CleanupBlocker(PublishedModel):
    """One reason a Cleanup target is unavailable, with the command that acts on it.

    A ``sub-agent`` blocker also names its Agent Session and the agent IDs
    it lists as working, the set a person's override acknowledges
    (ADR 0112), with what explains them as ``listing``; every other blocker
    leaves them empty.
    """

    kind: BlockerKind
    detail: str
    command: str | None = None
    session_id: str | None = None
    harness: Harness | None = None
    agents: LaxSequence[str] = ()
    listing: SubagentListing | None = None


class SubagentWarning(PublishedModel):
    """The sub-agents one session lists, where they warn of a removal and block nothing.

    It names what a ``sub-agent`` blocker names, for a Finished Worktree a
    person may remove while they are listed (ADR 0213).
    """

    detail: str
    session_id: str
    harness: Harness
    agents: LaxSequence[str]
    listing: SubagentListing


# What must be known to hold for a Finished Worktree (ADR 0213):
# ``branch``: a Branch is checked out, and the Worktree is at its tip;
# ``unobstructed``: nothing but listed sub-agents blocks its removal;
# ``processes-checked``: the processes inside it were all checked;
# ``unassigned``: no Worker is assigned to it, listed or not;
# ``assignments-read``: every record that could hold an assignment was read;
# ``sessions-read``: every hook record that could place a session here was read;
# ``integrated``: Git finds its Branch's work on the Integration Branch;
# ``pull-request``: a Pull Request of the Branch's own merged that tip into it.
FinishedCondition = Literal[
    "branch",
    "unobstructed",
    "processes-checked",
    "unassigned",
    "assignments-read",
    "sessions-read",
    "integrated",
    "pull-request",
]


class UnmetCondition(PublishedModel):
    """One condition of a Finished Worktree that is not known to hold, and why.

    ``everywhere`` says the reason is about the Repository, so it keeps every
    Worktree there from being finished; a list of several says it once. It is
    for that list alone and is not published (ADR 0214).
    """

    condition: FinishedCondition
    reason: str
    everywhere: bool = Field(default=False, exclude=True)


class FinishedVerdict(PublishedModel):
    """Whether a Worktree is finished, with each condition not known to hold.

    ``pull_request`` is the one that merged its Branch at its tip. It can be
    known while another condition fails. ``landing`` is told only where it is
    known and Git does not find the work: whether the Integration Branch has
    the commit the merge put there, which a fetch brings when it is missing
    and does not help when it is present. None is not told.
    """

    unmet: LaxSequence[UnmetCondition] = ()
    pull_request: MergedPullRequest | None = None
    landing: Literal["missing", "present"] | None = None

    @computed_field
    @property
    def finished(self) -> bool:
        return not self.unmet and self.pull_request is not None


def held_by_blocked_worktree(worktree: str | Path, *, remote: bool) -> CleanupBlocker:
    """The blocker of a Branch a Worktree preview offers while that Worktree cannot go.

    It is the only ``checked-out`` blocker a Sub-agent Override lifts with
    the Worktree, so one function builds it for the preview and for the
    override's comparison: a Branch also in use in another Worktree carries
    another blocker and stays unavailable (ADR 0112, ADR 0129).
    """
    if remote:
        detail = (
            f"its local Branch is checked out at {worktree}, whose removal is blocked"
        )
    else:
        detail = f"checked out at {worktree}, whose removal is blocked"
    return CleanupBlocker(kind="checked-out", detail=detail)


class IntegrationFact(PublishedModel):
    """How one concrete ref stands against the Integration Branch.

    ``comparison_failure`` is Git's reason where the content could not be
    compared. It narrates the block as a blocker's ``detail`` does, which
    gives it to a person, so it is neither published here nor compared by a
    confirmation: it can name a temporary file, which differs each time.
    """

    integration_ref: str | None
    unintegrated_commits: int | None
    content_integrated: bool | None
    comparison_failure: str | None = Field(default=None, exclude=True)

    @computed_field
    @property
    def state(self) -> IntegrationState:
        return integration_state(self.unintegrated_commits, self.content_integrated)


class CleanupTarget(PublishedModel):
    """Describe one concrete Cleanup target and its deletion evidence.

    ``expected`` is the value confirmation must observe again — a ref's
    commit, or a Worktree's HEAD — before anything is performed. A target
    with ``requires`` can only be selected together with that other target:
    the attached Branch of a Worktree is deletable once the Worktree is gone.
    ``push_destination`` is the one URL the deletion of a Branch at a remote
    is pushed to, and ``fetched_from`` the URL its Remote-Tracking Branch is
    fetched from. Both are as Git rewrites them and hold no credential, so a
    changed credential alone changes neither (ADR 0281).
    """

    identity: str
    kind: TargetKind
    label: str
    expected: str
    ref: str | None = None
    remote: str | None = None
    push_destination: str | None = None
    fetched_from: str | None = None
    path: str | None = None
    integration: IntegrationFact | None = None
    # Repository FETCH_HEAD time does not prove success at any particular remote.
    # ``observed_at_unknown`` tells a fetch whose time is not known from none.
    observed_at: str | None = None
    observed_at_unknown: bool = False
    requires: str | None = None
    blockers: LaxSequence[CleanupBlocker] = ()
    consequences: LaxSequence[str] = ()

    @computed_field
    @property
    def available(self) -> bool:
        return not self.blockers

    @property
    def pushed_elsewhere(self) -> bool:
        """Whether the deletion goes to another URL than the Branch is fetched from.

        Two URLs may still name one repository, as HTTPS and SSH ones do.
        """
        return (
            self.push_destination is not None
            and self.fetched_from is not None
            and self.push_destination != self.fetched_from
        )


class CleanupPreview(PublishedModel):
    """What a Cleanup of one Branch or Worktree could remove, and why not.

    ``fingerprint`` summarises every observed fact the targets rest on;
    confirmation compares it with a fresh preview's and performs nothing when
    they differ. ``ignored`` lists the ignored paths a Worktree removal would
    delete, which a confirmation covers only with ``delete_ignored``.
    ``unchecked_processes`` says why the processes inside a Worktree could
    not all be checked, when they could not (ADR 0104). ``unlisted_workers``
    are the Workers a Lead declared to work in a Worktree and that are not
    listed as working, and ``unread_assignments`` the other Worktrees' Work
    Store records that may name one more and could not be read. Both warn and
    are left out of ``fingerprint`` (ADR 0206). ``sub_agent_warnings`` are the
    sub-agents a Finished Worktree is offered despite, left out of it too;
    ``finished`` is the verdict on that when sub-agents are listed, and
    ``person_doubt`` why it was withheld
    from a command that may be an agent's (ADR 0213).
    """

    kind: Literal["branch", "worktree"]
    subject: str
    anchor: str
    targets: LaxSequence[CleanupTarget] = ()
    ignored: LaxSequence[str] = ()
    refusals: LaxSequence[str] = ()
    unchecked_processes: str | None = None
    unlisted_workers: LaxSequence[UnlistedWorker] = ()
    unread_assignments: LaxSequence[UnreadAssignments] = ()
    sub_agent_warnings: LaxSequence[SubagentWarning] = ()
    finished: FinishedVerdict | None = None
    person_doubt: str | None = None
    fingerprint: str = ""

    @property
    def selectable(self) -> tuple[CleanupTarget, ...]:
        return tuple(target for target in self.targets if target.available)

    def target(self, identity: str) -> CleanupTarget | None:
        for target in self.targets:
            if target.identity == identity:
                return target
        return None


def disclosed_facts(target: CleanupTarget) -> dict[str, Any]:
    """Every fact a preview discloses about a target, as a confirmation compares it.

    Everything the target carries counts, a field added later included,
    save three exclusions. ``observed_at``, with ``observed_at_unknown``, is
    the Repository's last fetch time, which proves nothing about any one
    remote; what a fetch changed shows in ``expected``. A blocker's ``detail`` and ``command`` narrate
    the current evidence of a gate whose ``kind`` counts: a blocked target
    is never performed, so a count, a timestamp, or a pid in that
    narration changing cannot make a confirmation reach anything the
    person did not see, while the gate appearing or going does. The
    sub-agents a ``sub-agent`` blocker lists (its ``session_id``,
    ``harness``, and ``agents``) are the one gate a confirmation can lift,
    and the acknowledgement it lifts them with is compared with them
    instead, by a refusal that names both sets (ADR 0112). What explains
    them, its ``listing``, narrates as ``detail`` does: the session's
    liveness and Issue Binding, and each Worker's assignment, lift and hold
    nothing while the listed sub-agents stay the same. So does an
    integration's ``comparison_failure``, which its field leaves out of every
    dump and a blocker's ``detail`` gives.
    """
    facts = target.model_dump(
        mode="json", exclude={"observed_at", "observed_at_unknown"}
    )
    facts["blockers"] = [
        blocker.model_dump(
            mode="json",
            exclude={
                "detail",
                "command",
                "session_id",
                "harness",
                "agents",
                "listing",
            },
        )
        for blocker in target.blockers
    ]
    return facts


def fingerprint(preview: CleanupPreview) -> str:
    """Summarise what a preview discloses, which a confirmation must observe again.

    Every preview field counts — its targets by ``disclosed_facts``, its
    ignored paths, refusals, and whether the processes inside were all
    checked — so a confirmation and a retained choice agree on what
    changed (ADR 0019). The unlisted Workers are left out: they warn of what
    a Lead declared, and hold nothing, as a ``sub-agent`` blocker's
    assignments do not (ADR 0206). The assignments that could not be read
    are left out with them, and so are the sub-agents a Finished Worktree
    is offered despite, whether one starts or stops: a new one says nothing
    about this Worktree, and what it does there fails a condition when each
    step checks them again. Why a block was kept narrates the block (ADR 0213).
    """
    facts = preview.model_dump(
        mode="json",
        exclude={
            "fingerprint",
            "targets",
            "unlisted_workers",
            "unread_assignments",
            "sub_agent_warnings",
            "finished",
            "person_doubt",
        },
    )
    facts["targets"] = [disclosed_facts(target) for target in preview.targets]
    encoded = json.dumps(facts, sort_keys=True).encode()
    return hashlib.sha256(encoded).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class BranchCleanupRequest:
    """Preview deleting the Branch ``name`` at the Repository of ``anchor``."""

    anchor: Path
    name: str

    @property
    def starting_directory(self) -> Path:
        """Where the Cleanup's Git adapter is rooted: the Repository Anchor."""
        return self.anchor


@dataclass(frozen=True, slots=True)
class WorktreeCleanupRequest:
    """Preview removing the Worktree at ``path`` of the Repository ``current`` is in."""

    current: Path
    path: Path

    @property
    def starting_directory(self) -> Path:
        """Where the Cleanup's Git adapter is rooted: ``current``."""
        return self.current


CleanupRequest = BranchCleanupRequest | WorktreeCleanupRequest

"""Explain a ``sub-agent`` blocker by its session, its assigned Workers and the rest.

A live sub-agent blocks every Worktree of its Repository, because no hook
says where it works (ADR 0066). What blocks is decided in ``obstacles``;
this module only says what a person needs to judge it: which session lists
the sub-agents, which Issue and declared Worktree each assigned Worker has,
how many sub-agents work under it, and how many no Lead assigned. A declared
Worktree is quoted as the Lead's statement, never as where the Worker is (ADR
0096), and what started a sub-agent lifts no block (ADR 0209).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from ...core.harness_names import HARNESS_DISPLAY, Harness
from ...core.shell import shell_command, then
from ...core.text import counted
from ...core.worktree_paths import same_path
from ...sessions.hook_scan import (
    HookRecordClassification,
    HookRecordOutcome,
    SessionLocation,
)
from ...sessions.session_exits import (
    SubagentStanding,
    listed_subagents,
    subagent_standing,
    subagent_way_out,
    unknown_parentage,
)
from ...sessions.work_store import (
    ActiveWork,
    WorkerAssignment,
    WorkStore,
    unlistable_work_store,
)
from .targets import CleanupBlocker, ListedWorker, SubagentListing, SubagentWarning

# The one way past the block that ends no sub-agent. It is a person's
# assertion, so it is worded as what a person may do and names no flag:
# an agent reads these lines too (ADR 0112).
OVERRIDE_POINTER = (
    "Only a person who has checked that none of these sub-agents works in this "
    "Worktree may remove it despite them: its Cleanup preview (in the "
    "dashboard, or dashpot worktree remove with --dry-run) can offer that once "
    "nothing else blocks it."
)

# A session's state, for one that is not said to have ended with its sub-agents.
_SESSION_STATE: Mapping[HookRecordOutcome, str] = {
    "live": "live",
    "unknown": "liveness unknown",
    "gone": "its process gone",
}
# The state of one that a Host Process ended while another may still run it.
_ENDED_BY_ONE = "ended by one process, unknown whether another still runs it"


@dataclass(frozen=True, slots=True)
class UnreadRuns:
    """A record in a Worktree's Work Store, or the whole store, that was not read.

    ``reason`` names what it was and says why.
    """

    worktree: Path
    reason: str
    whole_store: bool


@dataclass(frozen=True, slots=True)
class RecordedRuns:
    """Every Agent Run the Repository's Work Stores record, and what was not read."""

    runs: tuple[ActiveWork, ...]
    unread: tuple[UnreadRuns, ...] = ()

    @property
    def complete(self) -> bool:
        """Whether every record was read.

        If not, a session or sub-agent with no run or assignment here may
        still have one.
        """
        return not self.unread

    @property
    def unlistable(self) -> tuple[Path, ...]:
        """The Worktrees whose whole Work Store could not be read."""
        return tuple(one.worktree for one in self.unread if one.whole_store)

    @classmethod
    def read(cls, worktrees: Iterable[Path]) -> RecordedRuns:
        """Read the Work Store of each of ``worktrees``."""
        runs: list[ActiveWork] = []
        unread: list[UnreadRuns] = []
        for worktree in worktrees:
            active, diagnostics = WorkStore(worktree).active()
            runs.extend(active)
            unlisted = unlistable_work_store(diagnostics)
            unread.extend(
                UnreadRuns(worktree, one.message, whole_store=one is unlisted)
                for one in diagnostics
            )
        return cls(tuple(runs), tuple(unread))

    def of(self, record: HookRecordClassification) -> tuple[list[ActiveWork], bool]:
        """The session's Agent Runs, and whether no other run may be its own.

        A run that names no session may be this one's, as `dashpot work`
        reads it too, unless it names another Host Process.
        """
        session = record.evidence
        own: list[ActiveWork] = []
        known = self.complete
        for run in self.runs:
            relation = session.match(run.evidence)
            if relation == "same":
                own.append(run)
            elif relation == "unresolved" and (
                session.process_key is None
                or run.evidence.process_key in (None, session.process_key)
            ):
                known = False
        return own, known


def sub_agent_blocker(
    location: SessionLocation, path: Path, recorded: RecordedRuns
) -> CleanupBlocker:
    """The ``sub-agent`` blocker of one session, on the Worktree at ``path``.

    A session that is over has no client left to end, so its command, where
    its way out names one, forgets its sub-agents instead (ADR 0095, ADR 0229).
    """
    record = location.record
    standing = subagent_standing(location)
    runs, known = recorded.of(record)
    # Runs of one session bound to two Issues conflict, which observation
    # reports, and neither binding can be called the session's.
    agreed = len({run.issue_id for run in runs}) == 1
    bound = runs[0] if agreed else None
    known = known and (agreed or not runs)
    assignments: dict[str, WorkerAssignment] = {
        worker.worker_id: worker for run in runs for worker in run.workers
    }
    groups = record.lineage.by_worker(assignments)
    listing = SubagentListing(
        worktree=str(record.worktree),
        liveness=record.outcome,
        issue_id=bound.issue_id if bound else None,
        issue_reference_hint=bound.issue_reference if bound else None,
        workers=tuple(
            ListedWorker(
                worker_id=worker,
                issue_id=assignment.issue_id,
                issue_reference_hint=assignment.issue_reference,
                declared_worktree=assignment.worktree,
                listed=worker in record.live_subagents,
                sub_agents=groups.under.get(worker, ()),
            )
            for worker, assignment in sorted(assignments.items())
            if worker in record.live_subagents or worker in groups.under
        ),
        unknown_parentage=groups.unknown,
        run_known=known,
        managed_daemon=standing.managed_daemon,
        hosts=standing.hosts,
        forget_by_name=standing.forget_by_name,
        may_run_elsewhere=standing.may_run_elsewhere,
    )
    explanation = _explain(
        listing, record.harness, record.session_id, record.live_subagents, path
    )
    command = subagent_way_out(standing).command
    return CleanupBlocker(
        kind="sub-agent",
        detail=explanation.paragraph,
        command=None if command is None else then(shell_command("cd", path), command),
        session_id=record.session_id,
        harness=record.harness,
        agents=record.live_subagents,
        listing=listing,
    )


# What a person risks by removing a Finished Worktree while they are listed.
WARNING_CAVEAT = (
    "Dashpot cannot tell which Worktree a sub-agent works in. One still working "
    "here would lose its checkout and the ignored files in it."
)


def sub_agent_warning(blocker: CleanupBlocker, path: Path) -> SubagentWarning:
    """The warning a ``sub-agent`` blocker of a Finished Worktree becomes (ADR 0213)."""
    if blocker.listing is None or blocker.harness is None or blocker.session_id is None:
        raise ValueError(f"a {blocker.kind} blocker lists no sub-agents")
    explanation = _explain(
        blocker.listing,
        blocker.harness,
        blocker.session_id,
        blocker.agents,
        path,
    )
    return SubagentWarning(
        detail=f"{explanation.opening}: {'; '.join(explanation.groups)}. "
        f"{WARNING_CAVEAT}",
        session_id=blocker.session_id,
        harness=blocker.harness,
        agents=blocker.agents,
        listing=blocker.listing,
    )


def explain_warning(
    warning: SubagentWarning, path: str | Path | None, *, brief: bool = False
) -> SubagentExplanation:
    """Explain a warning's sub-agents as their blocker would, but for how it ends."""
    explanation = _explain(
        warning.listing,
        warning.harness,
        warning.session_id,
        warning.agents,
        path,
        brief=brief,
    )
    return replace(explanation, caveat=WARNING_CAVEAT, way_out="")


def warning_lines(
    warnings: Iterable[SubagentWarning], path: str | None, indent: str
) -> list[str]:
    """Each warned session on a terminal: its opening, then its Workers and the rest."""
    lines: list[str] = []
    for warning in warnings:
        explanation = explain_warning(warning, path)
        lines.append(f"{indent}warning: {explanation.opening}:")
        lines.extend(explanation.lines(f"{indent}    ", offered=True))
    return lines


@dataclass(frozen=True, slots=True)
class SubagentExplanation:
    """What a ``sub-agent`` blocker says, in the parts each surface lays out.

    ``reason`` is the session and its count, for a refusal that is explained
    beneath; ``opening`` adds where the session is, its state and its Issue
    Binding. ``groups`` is each assigned Worker with the count of its
    sub-agents, then the counts of the rest.
    ``caveat`` says what Dashpot cannot tell and ``way_out`` how the block
    ends, which is empty for a warning.
    """

    reason: str
    opening: str
    groups: tuple[str, ...]
    caveat: str
    way_out: str

    @property
    def paragraph(self) -> str:
        """The whole explanation as the blocker's one-paragraph ``detail``."""
        return (
            f"{self.opening}: {'; '.join(self.groups)}. {self.caveat} "
            f"{self.way_out} {OVERRIDE_POINTER}"
        )

    def lines(self, indent: str, *, offered: bool) -> list[str]:
        """What follows the opening on a terminal, one group a line.

        ``offered`` leaves out the pointer to the override, for a preview
        that goes on to offer it.
        """
        body = [f"- {group}" for group in self.groups]
        body += [line for line in (self.caveat, self.way_out) if line]
        if not offered:
            body.append(OVERRIDE_POINTER)
        return [f"{indent}{line}" for line in body]


def blocker_lines(
    blocker: CleanupBlocker,
    path: str | None,
    *,
    head: str,
    indent: str,
    offered: bool = False,
) -> list[str]:
    """One blocker of the Worktree at ``path`` on a terminal, after ``head``.

    A ``sub-agent`` blocker is explained by its parts, a line each, and any
    other says its ``detail``. ``offered`` is as in ``SubagentExplanation.lines``.
    """
    explanation = explain_sub_agents(blocker, path)
    if explanation is None:
        return [f"{head}{blocker.kind}: {blocker.detail}"]
    return [
        f"{head}{blocker.kind}: {explanation.opening}:",
        *explanation.lines(indent, offered=offered),
    ]


def explain_sub_agents(
    blocker: CleanupBlocker, path: str | Path | None, *, brief: bool = False
) -> SubagentExplanation | None:
    """Explain a ``sub-agent`` blocker of the Worktree at ``path``; None for another.

    ``brief`` is the dashboard dialog's: Worktrees by directory name and the
    way out in a sentence, since the dialog's Details hold the whole.
    """
    if blocker.listing is None or blocker.harness is None or blocker.session_id is None:
        return None
    return _explain(
        blocker.listing,
        blocker.harness,
        blocker.session_id,
        blocker.agents,
        path,
        brief=brief,
    )


def _explain(
    listing: SubagentListing,
    harness: Harness,
    session_id: str,
    agents: Sequence[str],
    path: str | Path | None,
    *,
    brief: bool = False,
) -> SubagentExplanation:
    """Word one session's listing of ``agents`` for the Worktree at ``path``."""
    count = len(agents)
    subject = f"{HARNESS_DISPLAY[harness]} session {session_id}"
    place = Path(listing.worktree).name if brief else listing.worktree
    listed = listed_subagents(count)
    them = "it" if count == 1 else "them"
    exits = subagent_way_out(
        SubagentStanding(
            harness=harness,
            session_id=session_id,
            agents=tuple(agents),
            liveness=listing.liveness,
            managed_daemon=listing.managed_daemon,
            hosts=tuple(listing.hosts),
            forget_by_name=listing.forget_by_name,
            may_run_elsewhere=listing.may_run_elsewhere,
        )
    )
    if brief:
        stated = (
            ", and a declared Worktree is only what its Lead stated"
            if listing.workers
            else ""
        )
        caveat = (
            "One may be working here: Dashpot cannot tell where a sub-agent "
            f"works{stated}."
        )
        way_out = f"Wait for {them} to finish, or {exits.brief}"
    else:
        stated = (
            "A declared Worktree is what the Lead stated, not where Dashpot "
            "observed the Worker. "
            if listing.workers
            else ""
        )
        caveat = (
            f"{stated}Dashpot cannot tell which Worktree a sub-agent works in, "
            f"so one may be working here: wait for {them} to finish."
        )
        way_out = f"{exits.sentence}."
    return SubagentExplanation(
        reason=f"{subject} has {listed}",
        opening=f"{subject} at {place}{_standing(listing)} {listed}",
        groups=_groups(listing, count, path, brief=brief),
        caveat=caveat,
        way_out=way_out,
    )


def _standing(listing: SubagentListing) -> str:
    """The session's state and Issue Binding, up to the count of its sub-agents."""
    if listing.may_run_elsewhere:
        return f" ({_ENDED_BY_ONE}, {_binding(listing)}) has"
    if listing.liveness == "ended":
        # An ended session's run goes with it, save while its end is settled.
        run = (
            f" ({_binding(listing)})"
            if listing.issue_reference_hint is not None or not listing.run_known
            else ""
        )
        return f"{run} ended with"
    return f" ({_SESSION_STATE[listing.liveness]}, {_binding(listing)}) has"


def _binding(listing: SubagentListing) -> str:
    """The session's Issue Binding, that it has none, or that Dashpot cannot tell."""
    if listing.issue_reference_hint is not None:
        return f"bound to {listing.issue_reference_hint}"
    if not listing.run_known:
        return "Issue Binding unknown"
    return "bound to no Issue"


def _groups(
    listing: SubagentListing, count: int, path: str | Path | None, *, brief: bool
) -> tuple[str, ...]:
    """Each assigned Worker, one declared here first, then the rest as counts.

    A sub-agent of unknown parentage is counted apart only beside a Worker,
    which may have started it: without one it is assigned to no Issue
    whatever started it. Nor is it where an Agent Run is unknown, since an
    assignment of its own may be missing too.
    """
    here: list[str] = []
    elsewhere: list[str] = []
    for worker in listing.workers:
        declared = Path(worker.declared_worktree)
        assigned = f"a Worker assigned to {worker.issue_reference_hint}"
        under = len(worker.sub_agents)
        if not worker.listed:
            assigned = (
                f"{counted(under, 'sub-agent')} of {assigned} that is not itself listed"
            )
        elif under:
            assigned = f"{assigned} and {under} of its sub-agents"
        if path is not None and same_path(declared, Path(path)):
            here.append(f"{assigned}, declared Worktree: this one")
        else:
            shown = declared.name if brief else worker.declared_worktree
            elsewhere.append(f"{assigned}, declared Worktree: {shown}")
    apart = bool(listing.workers) and listing.run_known
    untraced = len(listing.unknown_parentage) if apart else 0
    grouped = sum(worker.listed + len(worker.sub_agents) for worker in listing.workers)
    unassigned = count - grouped - untraced
    rest: list[str] = []
    if unassigned:
        rest.append(f"{counted(unassigned, 'sub-agent')} {_unassigned(listing)}")
    if untraced:
        rest.append(unknown_parentage(untraced))
    return (*here, *elsewhere, *rest)


def _unassigned(listing: SubagentListing) -> str:
    """Why a listed sub-agent has no assignment, as far as Dashpot can tell."""
    if not listing.run_known:
        return (
            "with no assignment Dashpot could confirm: an Agent Run record in "
            "this Repository cannot be read, names no session, or conflicts with another"
        )
    if (
        listing.liveness == "ended"
        and not listing.may_run_elsewhere
        and listing.issue_reference_hint is None
    ):
        return "assigned to no Issue: an assignment ends with its Lead's Agent Run"
    return "assigned to no Issue"

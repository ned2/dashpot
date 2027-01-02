"""Perform confirmed Cleanup targets after rechecking their evidence."""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import computed_field

from ...core.errors import one_line
from ...core.event_log import current_event_log
from ...core.git import (
    Git,
    GitError,
    git_runner,
    last_stderr_line,
    mutation_timeout,
)
from ...core.pydantic import LaxSequence, PublishedModel
from ...core.runtime_events import (
    CleanupOutcome,
    SubagentsAcknowledged,
    fitting_identities,
)
from ...core.shell import shell_command
from ...core.text import counted
from ...core.urls import without_credentials
from ...sessions.processes import ProcessLookup, host_process_lookup
from ...sessions.working_directories import ProcessScan
from ..refs import LOCAL_REF_PREFIX, REMOTE_REF_PREFIX
from ..worktrees.records import registered_at
from .assessment import assess_worktree
from .destination import (
    ONE_BRANCH_ONLY,
    check_command,
    destination_note,
    recreate_command,
)
from .finished import FinishedCheck, assess_finished, holding, unmet_reasons
from .obstacles import (
    assess_processes_inside,
    assess_unknown_checkout,
    assess_worktree_occupancy,
    locate_worktree,
)
from .override import (
    NO_ACKNOWLEDGEMENT,
    Acknowledgement,
    described,
    lifted,
    listed_by,
    override_offer,
    override_refusal,
    worktree_target,
)
from .preview import (
    describe_cleanup_preview,
    inspect_cleanup,
    kept_block_lines,
    override_lines,
    sub_agent_scope,
    sub_agent_warning_lines,
    unchecked_processes_note,
    unlisted_worker_notes,
)
from .sub_agents import explain_sub_agents, sub_agent_warning
from .targets import (
    CleanupError,
    CleanupPreview,
    CleanupRequest,
    CleanupTarget,
    SubagentWarning,
    TargetKind,
    WorktreeCleanupRequest,
)

# Keeps what Dashpot itself runs in a Worktree out of it for a block, given its path.
type Vacate = Callable[[Path], AbstractContextManager[object]]

# What became of one target: the same four words its Runtime Event records.
Outcome = CleanupOutcome


CLEANUP_ENVIRONMENT: dict[str, str] = {"GIT_TERMINAL_PROMPT": "0"}


# Remote first, so a lease refusal can still revise the preview; the Worktree
# before the Branch it has checked out.
_ORDER: Mapping[TargetKind, int] = {
    "remote-branch": 0,
    "worktree": 1,
    "local-branch": 2,
}


CHANGED_SINCE_PREVIEW = (
    "the observed state changed since the preview; confirm again against the "
    "revised preview"
)


@dataclass(frozen=True, slots=True)
class CleanupConfirmation:
    """What a person confirmed: the previewed facts and the targets selected.

    ``fingerprint`` is the preview's, ``selected`` names targets by identity,
    and ``delete_ignored`` acknowledges that a Worktree's ignored content goes
    with it. ``despite_subagents`` is a person's assertion that none of the
    sub-agents the preview lists as working works in the Worktree, for
    exactly that set, and ``listed`` the set the confirmed preview listed,
    which tells a changed set from a mistyped one (ADR 0112).
    """

    request: CleanupRequest
    fingerprint: str
    selected: tuple[str, ...]
    delete_ignored: bool = False
    despite_subagents: Acknowledgement = NO_ACKNOWLEDGEMENT
    listed: Acknowledgement | None = None


class TargetResult(PublishedModel):
    """What one selected target came to."""

    identity: str
    kind: TargetKind
    label: str
    expected: str
    outcome: Outcome
    detail: str
    # The command that recreates a deleted target while Git still has the commit.
    recovery: str | None = None


class CleanupReport(PublishedModel):
    """What one confirmed Cleanup did, or why it did nothing.

    ``performed`` is false when the observed state changed since the preview
    (``changed``, with the fresh ``preview`` to confirm again), when the
    selection was refused (``refusals``), or on a dry run, which lists the
    targets it would have attempted, in order, as ``planned``.
    ``sub_agent_warnings`` are the sub-agents listed when the Worktree was
    removed, or at the last check before it was refused, for a Finished
    Worktree: the ones ``preview`` lists may have changed since (ADR 0213).
    """

    kind: Literal["branch", "worktree"]
    subject: str
    anchor: str
    dry_run: bool
    performed: bool
    preview: CleanupPreview
    changed: bool = False
    refusals: LaxSequence[str] = ()
    planned: LaxSequence[str] = ()
    results: LaxSequence[TargetResult] = ()
    sub_agent_warnings: LaxSequence[SubagentWarning] = ()

    @computed_field
    @property
    def succeeded(self) -> bool:
        """Every selected target was deleted or was already absent."""
        return self.performed and all(
            result.outcome in {"deleted", "already-absent"} for result in self.results
        )


def cleanup_git(
    request: CleanupRequest, timeout: float, *, preview: bool = False
) -> Git:
    """The production adapter for a Cleanup: non-interactive, under its own bound.

    A confirmed removal runs to completion: a dashboard exit interrupts
    observations, never a mutation half-way through a Worktree, and each
    command is given :func:`~dashpot.core.git.mutation_timeout` rather than
    the Git timeout ``timeout``. A preview only reads, so an adapter
    built for the preview alone is interruptible like any other observation
    and keeps ``timeout``. Either way its Git takes no optional lock, so the
    preview's ``git status`` in a Worktree an agent commits in never holds
    that Worktree's ``index.lock``. It is rooted at the ``request``'s
    starting directory, from which each command retargets, never at the
    working directory, which may be gone.
    """
    return cleanup_git_at(request.starting_directory, timeout, preview=preview)


def cleanup_git_at(directory: Path, timeout: float, *, preview: bool = False) -> Git:
    """The adapter ``cleanup_git`` gives, rooted at ``directory``."""
    return Git(
        directory,
        timeout if preview else mutation_timeout(timeout),
        git_runner(CLEANUP_ENVIRONMENT, non_interactive=True, interruptible=preview),
    )


def perform_cleanup(
    confirmation: CleanupConfirmation,
    *,
    lookup: ProcessLookup = host_process_lookup,
    protected: Sequence[Path] = (),
    timeout: float = 10,
    git: Git | None = None,
    dry_run: bool = False,
    scan: ProcessScan | None = None,
    finished: FinishedCheck | None = None,
    starting: Callable[[CleanupPreview], None] | None = None,
    vacated: Vacate = contextlib.nullcontext,
) -> CleanupReport:
    """Perform a confirmed Cleanup after re-inspecting it, or say why not.

    The preview is taken again and compared by fingerprint: anything observed
    differently since the person confirmed means nothing is performed and the
    revised preview is returned for another confirmation. A dry run stops
    after validating the selection. Targets run in order — remote, Worktree,
    local Branch — and after a refused or unknown outcome the rest are
    reported as not attempted rather than tried on changed ground.

    An acknowledgement of sub-agents is compared with the sub-agents the
    re-inspection lists, and a changed set performs nothing and returns the
    revised preview. Before each step it lets proceed, the Worktree is
    inspected again for occupants and processes, and anything but exactly the
    acknowledged sub-agents refuses that step (ADR 0112).

    A Finished Worktree offered while sub-agents are listed is held to
    ``finished`` again before each step up to its removal, and any condition
    that no longer holds refuses that step. GitHub is asked once, by the
    re-inspection. The listed sub-agents themselves are held to nothing: one
    that has started counts only by what it does to a condition (ADR 0213).
    A ``finished`` that is ``required`` holds the Worktree to it whether or
    not sub-agents are listed, and one that is not finished performs nothing
    (ADR 0214).

    ``starting`` is given the re-inspected preview just before the first step,
    and is not called when nothing is attempted. A Worktree is removed inside
    ``vacated``, entered once every check before that step has passed.
    """
    adapter = git if git is not None else cleanup_git(confirmation.request, timeout)
    preview = inspect_cleanup(
        confirmation.request,
        lookup=lookup,
        protected=protected,
        timeout=timeout,
        git=adapter,
        scan=scan,
        finished=finished,
    )
    required = finished is not None and finished.required
    if preview.fingerprint != confirmation.fingerprint or (
        required and (preview.finished is None or not preview.finished.finished)
    ):
        return _report(
            preview, dry_run, changed=True, refusals=(CHANGED_SINCE_PREVIEW,)
        )
    acknowledged = confirmation.despite_subagents
    refused = override_refusal(preview, acknowledged, confirmation.listed)
    if refused is not None:
        refusal, changed = refused
        return _report(preview, dry_run, changed=changed, refusals=(refusal,))
    refusals, ordered = _select(preview, confirmation)
    if refusals:
        return _report(preview, dry_run, refusals=tuple(refusals))
    if dry_run:
        return _report(
            preview, dry_run, planned=tuple(target.identity for target in ordered)
        )
    scoped = adapter.at(Path(preview.anchor))
    request = confirmation.request
    vouched_for = (
        request
        if acknowledged and isinstance(request, WorktreeCleanupRequest)
        else None
    )
    if starting is not None:
        starting(preview)
    results: list[TargetResult] = []
    halted: TargetResult | None = None
    # Once the Worktree is gone no sub-agent can work in it, so the steps
    # after its removal need no acknowledgement to stand.
    vouched = vouched_for
    held_finished = required or bool(preview.sub_agent_warnings)
    warnings = tuple(preview.sub_agent_warnings)
    for target in ordered:
        if halted is not None:
            results.append(
                _result(
                    target,
                    "refused",
                    f"not attempted: {halted.label} was {halted.outcome}",
                )
            )
            continue
        problem = (
            None
            if vouched is None
            else _acknowledged_occupancy(
                vouched,
                acknowledged,
                adapter,
                lookup=lookup,
                protected=protected,
                timeout=timeout,
                scan=scan,
            )
        )
        if problem is None and held_finished:
            problem, warnings = _still_finished(
                request,
                preview,
                adapter,
                lookup=lookup,
                protected=protected,
                timeout=timeout,
                scan=scan,
            )
        if problem is not None:
            result = _result(target, "refused", f"not attempted: {problem}")
        elif target.kind == "worktree" and target.path is not None:
            with vacated(Path(target.path)):
                result = _perform(scoped, target)
        else:
            result = _perform(scoped, target)
        results.append(result)
        if target.kind == "worktree":
            vouched = None
            held_finished = False
        if result.outcome in {"refused", "unknown"}:
            halted = result
    if vouched_for is not None:
        _record_acknowledgement(preview, results)
    return _report(
        preview,
        dry_run,
        performed=True,
        results=tuple(results),
        sub_agent_warnings=warnings,
    )


def _acknowledged_occupancy(
    request: WorktreeCleanupRequest,
    acknowledged: Acknowledgement,
    git: Git,
    *,
    lookup: ProcessLookup,
    protected: Sequence[Path],
    timeout: float,
    scan: ProcessScan | None,
) -> str | None:
    """Why the Worktree may no longer go despite its sub-agents, if it may not.

    Taken again before each step: any occupant but the acknowledged
    sub-agents, a changed set of them, a process inside the Worktree, or a
    scan that could not check every process refuses the step. The Worktree is
    located again too, since a main checkout that Git does not record may have
    moved, and its records with it (ADR 0235).
    """
    lost = "the Worktree cannot be checked again"
    try:
        located = locate_worktree(
            request.current,
            request.path,
            checkouts=protected,
            timeout=timeout,
            git=git,
        )
        unknown = assess_unknown_checkout(located)
    except CleanupError as exc:
        return f"{lost}: {exc}"
    except GitError as exc:
        return f"{lost}: {exc.detail}"
    occupants = assess_worktree_occupancy(located.path, located.worktrees, lookup)
    found, unchecked = assess_processes_inside(located, scan, lookup)
    others = [
        blocker
        for blocker in (*unknown, *occupants, *found)
        if blocker.kind != "sub-agent"
    ]
    if others:
        return f"{others[0].kind}: {others[0].detail}"
    listed = listed_by(occupants)
    if listed != acknowledged:
        return (
            f"the sub-agents listed as working changed to {described(listed)} "
            f"from the {described(acknowledged)} acknowledged"
        )
    if unchecked is not None:
        return unchecked
    return None


def _still_finished(
    request: CleanupRequest,
    preview: CleanupPreview,
    git: Git,
    *,
    lookup: ProcessLookup,
    protected: Sequence[Path],
    timeout: float,
    scan: ProcessScan | None,
) -> tuple[str | None, tuple[SubagentWarning, ...]]:
    """Why a Worktree offered as finished may no longer go, and who is listed now.

    Everything on this host is read again, against the answer GitHub gave the
    re-inspection. The Worktree is located again too, since its Branch or HEAD
    may have moved. A sub-agent listed only now refuses nothing by itself. An
    ignored path the preview did not list does: no condition sees it, and
    nobody was told that it goes too.
    """
    listed = tuple(preview.sub_agent_warnings)
    worktree = worktree_target(preview)
    offered = preview.finished.pull_request if preview.finished is not None else None
    if (
        worktree is None
        or worktree.ref is None
        or offered is None
        or not isinstance(request, WorktreeCleanupRequest)
    ):
        return "the Worktree cannot be checked again as finished", listed
    lost = "the Worktree is no longer known to be finished"
    try:
        located = locate_worktree(
            request.current,
            request.path,
            checkouts=protected,
            timeout=timeout,
            git=git,
        )
        assessment = assess_worktree(
            located, lookup=lookup, protected=protected, scan=scan
        )
        verdict = assess_finished(
            located,
            assessment.blockers,
            unchecked_processes=assessment.unchecked_processes,
            merged=holding(offered, worktree.ref.removeprefix(LOCAL_REF_PREFIX)),
        )
    except CleanupError as exc:
        return f"{lost}: {exc}", listed
    except GitError as exc:
        return f"{lost}: {exc.detail}", listed
    listed = tuple(
        sub_agent_warning(blocker, located.path)
        for blocker in assessment.blockers
        if blocker.kind == "sub-agent"
    )
    if not verdict.finished:
        return f"{lost}: {unmet_reasons(verdict)}", listed
    unlisted = [path for path in assessment.ignored if path not in preview.ignored]
    if unlisted:
        return (
            f"{counted(len(unlisted), 'ignored path')} inside it that the preview "
            f"did not list: {', '.join(unlisted)}",
            listed,
        )
    return None, listed


def _record_acknowledgement(
    preview: CleanupPreview, results: Sequence[TargetResult]
) -> None:
    """Record, per acknowledged session, the agents a person vouched for and the outcome.

    The acknowledgement is exactly the sub-agents the preview lists, so each
    ``sub-agent`` blocker names one session's share of it, with its harness.
    So does each warning of a Finished Worktree, which needed none.
    """
    log = current_event_log()
    worktree = next((result for result in results if result.kind == "worktree"), None)
    target = preview.target(worktree.identity) if worktree is not None else None
    if log is None or worktree is None or target is None:
        return
    listed = sorted(
        (
            *(blocker for blocker in target.blockers if blocker.kind == "sub-agent"),
            *preview.sub_agent_warnings,
        ),
        key=lambda blocker: (blocker.session_id or "", blocker.harness or ""),
    )
    for blocker in listed:
        log.record(
            SubagentsAcknowledged(
                agents=fitting_identities(sorted(blocker.agents)),
                outcome=worktree.outcome,
            ),
            about=log.about(
                harness=blocker.harness,
                session_id=blocker.session_id,
                worktree=target.path,
            ),
        )


def _report(
    preview: CleanupPreview,
    dry_run: bool,
    *,
    performed: bool = False,
    changed: bool = False,
    refusals: Sequence[str] = (),
    planned: Sequence[str] = (),
    results: Sequence[TargetResult] = (),
    sub_agent_warnings: Sequence[SubagentWarning] = (),
) -> CleanupReport:
    return CleanupReport(
        kind=preview.kind,
        subject=preview.subject,
        anchor=preview.anchor,
        dry_run=dry_run,
        performed=performed,
        preview=preview,
        changed=changed,
        refusals=tuple(refusals),
        planned=tuple(planned),
        results=tuple(results),
        sub_agent_warnings=tuple(sub_agent_warnings),
    )


def _select(
    preview: CleanupPreview, confirmation: CleanupConfirmation
) -> tuple[list[str], list[CleanupTarget]]:
    """The selected targets in performing order, or every reason to refuse them."""
    refusals = list(preview.refusals)
    if not confirmation.selected:
        refusals.append("no target is selected")
    acknowledged = lifted(preview, confirmation.despite_subagents)
    chosen: list[CleanupTarget] = []
    for identity in confirmation.selected:
        target = preview.target(identity)
        if target is None:
            refusals.append(f"{identity} is not a target of this preview")
            continue
        if not target.available and identity not in acknowledged:
            reasons = "; ".join(
                blocker.detail
                if (explanation := explain_sub_agents(blocker, target.path)) is None
                else explanation.reason
                for blocker in target.blockers
            )
            refusals.append(f"{target.label} is unavailable: {reasons}")
            continue
        if target.requires is not None and target.requires not in confirmation.selected:
            refusals.append(
                f"{target.label} can only be deleted together with {target.requires}"
            )
            continue
        chosen.append(target)
    if (
        preview.ignored
        and any(target.kind == "worktree" for target in chosen)
        and not confirmation.delete_ignored
    ):
        refusals.append(
            f"removing the Worktree deletes "
            f"{counted(len(preview.ignored), 'ignored path')} inside it, which must "
            f"be acknowledged"
        )
    chosen.sort(key=lambda target: _ORDER[target.kind])
    return refusals, chosen


def _perform(git: Git, target: CleanupTarget) -> TargetResult:
    if target.kind == "local-branch":
        return _delete_local_branch(git, target)
    if target.kind == "worktree":
        return _remove_worktree(git, target)
    return _delete_remote_branch(git, target)


def _delete_local_branch(git: Git, target: CleanupTarget) -> TargetResult:
    """Delete the ref only if it is still at the previewed commit."""
    refname = target.ref or ""
    name = refname.removeprefix(LOCAL_REF_PREFIX)
    recovery = shell_command("git", "branch", name, target.expected)
    try:
        result = git.run("update-ref", "-d", refname, target.expected)
    except GitError as exc:
        return _result(
            target,
            "unknown",
            f"git update-ref did not complete: {exc.detail}; check with: "
            f"{shell_command('git', 'rev-parse', '--verify', refname)}",
            recovery,
        )
    if result.returncode != 0:
        if not _ref_exists(git, refname):
            return _result(target, "already-absent", f"{refname} was already gone")
        return _result(
            target,
            "refused",
            last_stderr_line(result.stderr) or "git update-ref refused",
        )
    # The Branch's configuration goes with its ref; ``update-ref`` leaves it,
    # and a Branch that had none makes the removal a no-op.
    with contextlib.suppress(GitError):
        git.run("config", "--remove-section", f"branch.{name}")
    return _result(
        target, "deleted", f"deleted {refname} at {target.expected[:7]}", recovery
    )


def _delete_remote_branch(git: Git, target: CleanupTarget) -> TargetResult:
    """Delete at the remote only if it still holds the previewed commit.

    The lease is the Remote-Tracking Branch's tip as of the last fetch. Git
    rejects the push with ``stale info`` both when the remote advanced and
    when the Branch is already gone there, so that rejection is followed by
    one question that writes nothing to tell the two apart; nothing is
    fetched, and a stale Remote-Tracking Branch is left for the next Remote
    Fetch to prune. A successful delete push drops the Remote-Tracking Branch
    itself under the canonical mapping the preview required, also where the
    deletion was pushed elsewhere than the Branch is fetched from.
    """
    remote = target.remote or ""
    tracking = target.ref or ""
    name = tracking.removeprefix(f"{REMOTE_REF_PREFIX}{remote}/")
    refname = f"{LOCAL_REF_PREFIX}{name}"
    recovery = recreate_command(remote, name, target.expected)
    try:
        result = git.run(
            "push",
            *ONE_BRANCH_ONLY,
            f"--force-with-lease={refname}:{target.expected}",
            remote,
            f":{refname}",
        )
    except GitError as exc:
        if exc.failure == "command-not-started":
            return _result(target, "refused", exc.detail)
        return _result(
            target,
            "unknown",
            f"git push did not complete: {exc.detail}; check with: "
            f"{check_command(target, refname)}; "
            f"a surviving "
            f"{_prune_hint(remote, tracking)}",
            recovery,
        )
    if result.returncode == 0:
        return _result(
            target,
            "deleted",
            f"deleted {name} at {remote}, which was at {target.expected[:7]}; "
            f"Git dropped {tracking}"
            + (
                f", which the next Remote Fetch brings back if {target.fetched_from} still has "
                f"the Branch"
                if target.pushed_elsewhere
                else ""
            ),
            recovery,
        )
    reason = _push_reason(result.stderr)
    if "stale info" not in result.stderr:
        return _result(target, "refused", reason)
    presence = _remote_ref_presence(git, remote, refname)
    if target.pushed_elsewhere and presence != "unknown":
        return _rejected_elsewhere(target, name, presence, refname)
    if presence == "absent":
        return _result(
            target,
            "already-absent",
            f"{name} at {remote} was already gone; the stale "
            f"{_prune_hint(remote, tracking)}",
        )
    if presence == "present":
        return _result(
            target,
            "refused",
            f"{remote} no longer has {name} at the leased {target.expected[:7]}: "
            f"it moved since the last fetch; fetch in the dashboard (or "
            f"{shell_command('git', 'fetch', '--prune', remote)}), then confirm "
            f"against the revised preview",
        )
    return _result(target, "refused", reason)


def _rejected_elsewhere(
    target: CleanupTarget,
    name: str,
    presence: Literal["present", "absent"],
    refname: str,
) -> TargetResult:
    """Explain a refused lease where the Branch is fetched from another URL.

    What a fetch would show is then true of the destination only if both URLs
    name one repository, which Dashpot cannot tell.
    """
    destination, source = target.push_destination, target.fetched_from
    if presence == "absent":
        return _result(
            target,
            "already-absent",
            f"{destination} does not have {name}; {target.ref} is fetched from "
            f"{source}, and the next Remote Fetch prunes it only if the Branch is "
            f"gone there",
        )
    return _result(
        target,
        "refused",
        f"{destination} does not have {name} at the leased {target.expected[:7]}, "
        f"the commit last fetched from {source}; see what it has with: "
        f"{check_command(target, refname)}; if both are the same repository, fetch "
        f"in the dashboard (or "
        f"{shell_command('git', 'fetch', '--prune', target.remote or '')}), then "
        f"confirm against the revised preview",
    )


def _prune_hint(remote: str, tracking: str) -> str:
    """How a stale Remote-Tracking Branch goes: the next Remote Fetch, never Cleanup."""
    return (
        f"{tracking} is pruned by the next Remote Fetch, in the dashboard or by "
        f"{shell_command('git', 'fetch', '--prune', remote)}"
    )


def _push_reason(stderr: str) -> str:
    """Git's first rejection or fatal line: a push failure ends in advice.

    Git leaves the credential of most URLs out of its own words, but not of
    each, and a pre-push hook is given the whole URL.
    """
    stderr = without_credentials(stderr)
    for line in stderr.splitlines():
        if line.strip().startswith(("! [", "error:", "fatal:")):
            return line.strip()
    return last_stderr_line(stderr) or "git push refused"


def _remote_ref_presence(
    git: Git, remote: str, refname: str
) -> Literal["present", "absent", "unknown"]:
    """Ask where ``remote`` pushes, changing nothing, whether it has ``refname``.

    ``git ls-remote`` asks the URL a remote is fetched from, and giving it the
    push URL would put an embedded credential on a command line. A dry-run
    push asks the destination itself. Its lease expects no such ref, so Git
    accepts it only where there is none, and rejects it as stale where there
    is one.
    """
    try:
        result = git.run(
            "push",
            "--dry-run",
            # The person's hook has already run, for the push itself.
            "--no-verify",
            *ONE_BRANCH_ONLY,
            f"--force-with-lease={refname}:",
            remote,
            f":{refname}",
        )
    except GitError:
        return "unknown"
    if result.returncode == 0:
        return "absent"
    # Any other failure is the remote not answering, which is no presence.
    return "present" if "stale info" in result.stderr else "unknown"


def _remove_worktree(git: Git, target: CleanupTarget) -> TargetResult:
    """Remove the Worktree without force, so Git refuses what changed underneath."""
    path = target.path or ""
    recovery = (
        shell_command(
            "git", "worktree", "add", path, target.ref.removeprefix(LOCAL_REF_PREFIX)
        )
        if target.ref
        else shell_command("git", "worktree", "add", "--detach", path, target.expected)
    )
    try:
        result = git.run("worktree", "remove", "--", path)
    except GitError as exc:
        return _result(
            target,
            "unknown",
            f"git worktree remove did not complete: {exc.detail}; check with: "
            f"git worktree list",
            recovery,
        )
    if result.returncode != 0:
        if not Path(path).exists() and not _registered(git, path):
            return _result(target, "already-absent", f"{path} was already gone")
        return _result(
            target,
            "refused",
            last_stderr_line(result.stderr) or "git worktree remove refused",
        )
    return _result(target, "deleted", f"removed {path}", recovery)


def _ref_exists(git: Git, refname: str) -> bool:
    try:
        return git.maybe("rev-parse", "--verify", "--quiet", refname) is not None
    except GitError:
        # Not knowing is not absence: the target is reported refused, not gone.
        return True


def _registered(git: Git, path: str) -> bool:
    try:
        records = git.worktree_records()
    except GitError:
        return True
    return registered_at(records, Path(path)) is not None


def _result(
    target: CleanupTarget, outcome: Outcome, detail: str, recovery: str | None = None
) -> TargetResult:
    return TargetResult(
        identity=target.identity,
        kind=target.kind,
        label=target.label,
        expected=target.expected,
        outcome=outcome,
        detail=detail,
        recovery=recovery,
    )


def describe_cleanup_report(report: CleanupReport) -> list[str]:
    """Render a report as lines for a person: what happened to each target."""
    verb = "Delete Branch" if report.kind == "branch" else "Remove Worktree"
    lines = [f"{verb:<16}{report.subject}", f"{'Anchor':<16}{report.anchor}"]
    if report.changed:
        lines.extend(f"{'Changed':<16}{refusal}" for refusal in report.refusals)
        lines.extend(describe_cleanup_preview(report.preview)[2:])
        return lines
    lines.extend(f"{'Refused':<16}{refusal}" for refusal in report.refusals)
    if report.refusals:
        lines.extend(_refused_sub_agents(report, " " * 16))
        lines.extend(kept_block_lines(report.preview, " " * 16))
        lines.extend(override_lines(report.preview, " " * 16))
        lines.extend(sub_agent_warning_lines(report.preview, " " * 16))
        # The next command may be the removal itself, with a flag this names.
        lines.extend(
            f"{' ' * 16}{warning}" for warning in unlisted_worker_notes(report.preview)
        )
        return lines
    if report.dry_run:
        lines.append(f"{'Dry run':<16}would attempt, in order")
        for index, identity in enumerate(report.planned, 1):
            target = report.preview.target(identity)
            label = target.label if target is not None else identity
            lines.append(f"  {index}. {label} {_where(target)}".rstrip())
            if target is not None and (note := destination_note(target)):
                lines.append(f"     {note}")
            if (
                target is not None
                and target.kind == "worktree"
                and (scope := sub_agent_scope(report.preview))
            ):
                lines.extend(sub_agent_warning_lines(report.preview, "     "))
                lines.append(f"     {scope}")
                if unchecked := unchecked_processes_note(report.preview):
                    lines.append(f"     {unchecked}")
                lines.extend(
                    f"     {warning}"
                    for warning in unlisted_worker_notes(report.preview)
                )
        return lines
    return [*lines, "Results", *result_lines(report)]


def result_lines(report: CleanupReport) -> list[str]:
    """Render what happened to each target of a Cleanup that ran."""
    lines: list[str] = []
    for result in report.results:
        target = report.preview.target(result.identity)
        lines.append(
            f"  {result.outcome:<15}{result.label} {_where(target)} "
            f"@ {result.expected[:7]}"
        )
        if target is not None and (note := destination_note(target)):
            lines.append(f"      {note}")
        lines.append(f"      {result.detail}")
        if result.recovery and result.outcome == "deleted":
            lines.append(f"      recover: {result.recovery}")
        # A refused step already says why, and nothing went despite them.
        if result.kind == "worktree" and result.outcome != "refused":
            lines.extend(
                sub_agent_warning_lines(
                    report.preview, "      ", report.sub_agent_warnings
                )
            )
            # The warning counts them; what went on despite them names each one.
            lines.extend(
                f"      listed at the last check, in session {warning.session_id}: "
                f"{one_line(', '.join(warning.agents))}"
                for warning in report.sub_agent_warnings
            )
        # The check a removal went ahead on, said where its outcome is read.
        if result.kind == "worktree" and (
            unchecked := unchecked_processes_note(report.preview)
        ):
            lines.append(f"      {unchecked}")
    return lines


def _refused_sub_agents(report: CleanupReport, indent: str) -> list[str]:
    """Each session's listed sub-agents, explained beneath a refusal that names it."""
    worktree = worktree_target(report.preview)
    if worktree is None:
        return []
    offered = bool(override_offer(report.preview))
    return [
        line
        for blocker in worktree.blockers
        if (explanation := explain_sub_agents(blocker, worktree.path)) is not None
        and any(explanation.reason in refusal for refusal in report.refusals)
        for line in (
            f"{indent}{explanation.opening}:",
            *explanation.lines(f"{indent}  ", offered=offered),
        )
    ]


def _where(target: CleanupTarget | None) -> str:
    if target is None:
        return ""
    if target.kind == "worktree":
        return target.path or ""
    return target.ref or ""

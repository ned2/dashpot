"""Inspect Cleanup targets without mutating their Repository."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from ...core.git import Git
from ...core.model import IntegrationState, LastFetch
from ...core.shell import shell_command
from ...core.text import counted
from ...core.worktree_paths import worktree_root
from ...sessions.processes import ProcessLookup, host_process_lookup
from ...sessions.working_directories import ProcessScan
from ..observe import git_common_dir, last_fetch
from ..refs import (
    LOCAL_REF_PREFIX,
    REMOTE_REF_PREFIX,
    RefIndex,
    TrackedBranch,
    short_ref,
)
from ..worktrees.records import BranchInUse, branch_in_use
from .assessment import WorktreeAssessment, assess_worktree
from .destination import destination_note, fetch_url, push_urls, recreate_command
from .finished import FinishedCheck, finished_line, kept_block_note
from .obstacles import (
    NO_INTEGRATION_BRANCH,
    LocatedWorktree,
    integration_fact,
    locate_worktree,
)
from .override import DESPITE_SUBAGENTS_FLAG, override_offer, worktree_target
from .sub_agents import blocker_lines, warning_lines
from .targets import (
    BranchCleanupRequest,
    CleanupBlocker,
    CleanupPreview,
    CleanupRequest,
    CleanupTarget,
    IntegrationFact,
    SubagentWarning,
    WorktreeCleanupRequest,
    fingerprint,
    held_by_blocked_worktree,
)
from .unlisted_workers import unlisted_worker_warnings

CANONICAL_FETCH_REFSPEC = "+refs/heads/*:refs/remotes/{remote}/*"

# What a removal's sub-agent check leaves out: the sessions of other
# Repositories (ADR 0066), and a Claude Code sub-agent whose reported stop
# only began a wait (ADR 0188).
SUB_AGENT_SCOPE = (
    "Sub-agents of Agent Sessions outside this Repository, and Claude Code "
    "sub-agents waiting on background work of their own, are not checked."
)


def inspect_cleanup(
    request: CleanupRequest,
    *,
    lookup: ProcessLookup = host_process_lookup,
    protected: Sequence[Path] = (),
    timeout: float = 10,
    git: Git | None = None,
    scan: ProcessScan | None = None,
    finished: FinishedCheck | None = None,
) -> CleanupPreview:
    """Preview a Cleanup: every concrete target, its gate, and what would follow.

    ``protected`` names Worktrees that are never removable — the checkout
    Dashpot runs from and the configured Repository Anchors — since removing
    one takes the observer's own ground away. They are also the known paths
    that may be the main Worktree's checkout, where Git does not record it
    (ADR 0233). ``scan`` reads the host's process working directories, the host
    itself when omitted. ``lookup`` observes the processes that Agent Sessions
    and Worktree locks record.
    ``finished`` lets a person's preview offer a Finished Worktree while
    sub-agents are listed; without it they block every Worktree (ADR 0213).
    """
    adapter = git if git is not None else Git(request.starting_directory, timeout)
    if isinstance(request, BranchCleanupRequest):
        return _inspect_branch(request, adapter, protected)
    return _inspect_worktree(
        request, adapter, lookup, protected, timeout, scan, finished
    )


def _inspect_branch(
    request: BranchCleanupRequest, git: Git, checkouts: Sequence[Path]
) -> CleanupPreview:
    anchor = worktree_root(request.anchor, git)
    scoped = git.at(anchor)
    name = request.name
    refs = RefIndex.read(scoped)
    integration_ref = refs.integration_ref()
    targets: list[CleanupTarget] = []
    local_ref = f"{LOCAL_REF_PREFIX}{name}"
    if local_ref in refs.commits:
        targets.append(
            _local_branch_target(
                scoped,
                name,
                refs,
                integration_ref,
                in_use=branch_in_use(
                    scoped, scoped.worktree_records(anchor, *checkouts), local_ref
                ),
            )
        )
    fetched = last_fetch(git_common_dir(anchor, scoped))
    targets.extend(
        _remote_branch_target(
            scoped, name, tracked.remote, refs, integration_ref, fetched
        )
        for tracked in refs.tracked.values()
        if tracked.name == name
    )
    refusals = () if targets else _no_target_refusals(name, anchor, refs)
    return _preview("branch", name, anchor, targets, (), refusals)


def _no_target_refusals(name: str, anchor: Path, refs: RefIndex) -> tuple[str, ...]:
    """Why ``name`` has no target: the refs of no configured remote, else no Branch.

    Where the name of a remote that is not configured would end is unknown,
    so every such ref ending in ``name`` is a cause.
    """
    return tuple(
        f"{refname} belongs to no configured remote"
        for refname in refs.unconfigured
        if refname.endswith(f"/{name}")
    ) or (f"no Branch named {name} at {anchor}",)


def _local_branch_target(
    git: Git,
    name: str,
    refs: RefIndex,
    integration_ref: str | None,
    *,
    in_use: BranchInUse | None,
    blocked_worktree: Path | None = None,
    requires: str | None = None,
) -> CleanupTarget:
    refname = f"{LOCAL_REF_PREFIX}{name}"
    commit = refs.commits[refname]
    fact = integration_fact(
        git, integration_ref, refname, refs.committed_at.get(refname)
    )
    blockers = _integration_branch_blockers(refname, name, refs, integration_ref)
    if in_use is not None:
        # ``update-ref -d`` deletes a Branch in use, so the refusal Git's own
        # ``branch -d`` makes is Dashpot's to make (ADR 0019).
        blockers.append(_in_use_blocker(in_use))
    if blocked_worktree is not None:
        # From the Worktrees pane the Branch is a target only because the
        # Worktree goes first; a Worktree that cannot go keeps it checked out.
        blockers.append(held_by_blocked_worktree(blocked_worktree, remote=False))
    blockers.extend(_integration_blockers(fact, refname))
    recreate = shell_command("git", "branch", name, commit)
    consequences = [f"deletes {refname} at {commit[:7]}; recreate with: {recreate}"]
    if requires is not None:
        consequences[0] = "after the Worktree is removed, " + consequences[0]
    consequences.extend(_content_consequence(fact))
    return CleanupTarget(
        identity=f"local:{refname}",
        kind="local-branch",
        label="Local Branch",
        expected=commit,
        ref=refname,
        integration=fact,
        requires=requires,
        blockers=tuple(blockers),
        consequences=tuple(consequences),
    )


def _in_use_blocker(in_use: BranchInUse) -> CleanupBlocker:
    """The ``checked-out`` blocker of a Branch a Worktree uses, and how to free it."""
    worktree = in_use.worktree
    if in_use.use == "being rebased":
        return CleanupBlocker(
            kind="checked-out",
            detail=f"being rebased at {worktree}; finish or abort that rebase first",
            command=shell_command("git", "-C", worktree, "status"),
        )
    if in_use.use == "being bisected":
        return CleanupBlocker(
            kind="checked-out",
            detail=f"being bisected at {worktree}; end that bisect first",
            command=shell_command("git", "-C", worktree, "bisect", "reset"),
        )
    return CleanupBlocker(
        kind="checked-out",
        detail=f"checked out at {worktree}; remove that Worktree first",
    )


def _remote_branch_target(
    git: Git,
    name: str,
    remote: str,
    refs: RefIndex,
    integration_ref: str | None,
    fetched: LastFetch,
    *,
    requires: str | None = None,
    blocked_worktree: Path | None = None,
) -> CleanupTarget:
    tracking = f"{REMOTE_REF_PREFIX}{remote}/{name}"
    commit = refs.commits[tracking]
    fact = integration_fact(
        git, integration_ref, tracking, refs.committed_at.get(tracking)
    )
    blockers = _integration_branch_blockers(tracking, name, refs, integration_ref)
    if blocked_worktree is not None:
        # Offered from the Worktrees pane only as part of finishing the
        # Worktree, so it goes no further than a Worktree that cannot go.
        blockers.append(held_by_blocked_worktree(blocked_worktree, remote=True))
    urls = push_urls(git, remote)
    blockers.extend(_remote_blockers(git, remote, urls))
    blockers.extend(_integration_blockers(fact, tracking))
    recreate = recreate_command(remote, name, commit)
    target = CleanupTarget(
        identity=f"remote:{remote}:{LOCAL_REF_PREFIX}{name}",
        kind="remote-branch",
        label=f"Branch at {remote}",
        expected=commit,
        ref=tracking,
        remote=remote,
        push_destination=urls[0] if len(urls) == 1 else None,
        fetched_from=fetch_url(git, remote),
        integration=fact,
        observed_at=fetched.at,
        observed_at_unknown=fetched.unknown,
        requires=requires,
        blockers=tuple(blockers),
    )
    destination = destination_note(target)
    consequences = (
        f"deletes {name} at {remote}, leased on {tracking} at {commit[:7]}"
        f"; recreate with: {recreate}",
        *(() if destination is None else (destination,)),
        f"Git drops {tracking} itself once the deletion is accepted",
        *_content_consequence(fact),
    )
    return target.model_copy(update={"consequences": consequences})


def _remote_blockers(
    git: Git, remote: str, urls: Sequence[str]
) -> list[CleanupBlocker]:
    """The remote's configuration must map the Branch the canonical way."""
    blockers: list[CleanupBlocker] = []
    canonical = CANONICAL_FETCH_REFSPEC.format(remote=remote)
    listed = git.maybe("config", "--get-all", f"remote.{remote}.fetch")
    refspecs = [line.strip() for line in (listed or "").splitlines() if line.strip()]
    if refspecs != [canonical]:
        blockers.append(
            CleanupBlocker(
                kind="remote-mapping",
                detail=f"remote {remote} fetches "
                f"{', '.join(refspecs) if refspecs else 'nothing'} rather than the "
                f"canonical {canonical}, so its Remote-Tracking Branch does not "
                f"stand for the Branch at the remote",
            )
        )
    if len(urls) != 1:
        blockers.append(
            CleanupBlocker(
                kind="push-url",
                detail=f"remote {remote} has "
                f"{'no push URL' if not urls else f'{len(urls)} push URLs'}; "
                f"exactly one is needed to delete at one destination",
            )
        )
    return blockers


def _integration_branch_blockers(
    refname: str,
    name: str,
    refs: RefIndex,
    integration_ref: str | None,
) -> list[CleanupBlocker]:
    """The Integration Branch, and every ref carrying its name, is never a target.

    ``origin/main`` may be the Integration Branch while ``refs/heads/main``
    and ``upstream/main`` are other refs of the same line of development;
    deleting any of them is not cleanup, whatever it is compared against.
    """
    if integration_ref is None:
        return []
    if refname == integration_ref:
        return [
            CleanupBlocker(
                kind="integration-branch",
                detail=f"{short_ref(refname)} is the Integration Branch",
            )
        ]
    if name == refs.branch_name(integration_ref):
        return [
            CleanupBlocker(
                kind="integration-branch",
                detail=f"{short_ref(refname)} carries the Integration Branch's "
                f"name ({short_ref(integration_ref)})",
            )
        ]
    return []


def _integration_blockers(fact: IntegrationFact, refname: str) -> list[CleanupBlocker]:
    state = fact.state
    if state == "unknown":
        if fact.integration_ref is None:
            detail = NO_INTEGRATION_BRANCH
        elif fact.unintegrated_commits is None:
            detail = (
                f"commits of {short_ref(refname)} not reachable from "
                f"{short_ref(fact.integration_ref)} could not be counted"
            )
        else:
            detail = (
                f"{counted(fact.unintegrated_commits, 'commit')} not reachable from "
                f"{short_ref(fact.integration_ref)}, whose content could not be "
                f"compared with that of {short_ref(refname)}"
            )
        return [
            CleanupBlocker(
                kind="unknown-integration",
                detail=detail,
                command=shell_command("git", "log", "--oneline", refname),
            )
        ]
    if state == "unintegrated":
        return [
            CleanupBlocker(
                kind="unintegrated",
                detail=f"{counted(fact.unintegrated_commits or 0, 'commit')} not "
                f"reachable from {short_ref(fact.integration_ref or '')}",
                command=shell_command(
                    "git", "log", "--oneline", f"{fact.integration_ref}..{refname}"
                ),
            )
        ]
    return []


def _content_consequence(fact: IntegrationFact) -> list[str]:
    if fact.state != "content-integrated":
        return []
    return [
        f"content is integrated, but deleting it drops the last named ref to "
        f"{counted(fact.unintegrated_commits or 0, 'original commit')} not "
        f"reachable from {short_ref(fact.integration_ref or '')}"
    ]


def _push_remote(git: Git, name: str) -> str:
    """The name of the remote a plain ``git push`` of the Branch ``name`` reaches.

    Git's own order: the Branch's ``pushRemote``, the Repository's
    ``pushDefault``, the Branch's upstream remote, then ``origin``. It
    may not be a configured remote's — ``.`` for a local upstream — and then
    no Remote-Tracking Branch is at it.
    """
    for key in (
        f"branch.{name}.pushRemote",
        "remote.pushDefault",
        f"branch.{name}.remote",
    ):
        configured = (git.maybe("config", "--get", key) or "").strip()
        if configured:
            return configured
    return "origin"


def _inspect_worktree(
    request: WorktreeCleanupRequest,
    git: Git,
    lookup: ProcessLookup,
    protected: Sequence[Path],
    timeout: float,
    scan: ProcessScan | None,
    finished: FinishedCheck | None,
) -> CleanupPreview:
    located = locate_worktree(
        request.current, request.path, checkouts=protected, timeout=timeout, git=git
    )
    path = located.path
    assessment = assess_worktree(
        located, lookup=lookup, protected=protected, scan=scan, finished=finished
    )
    ignored = assessment.ignored
    identity = f"worktree:{path}"
    branch = located.branch
    consequences = [f"removes {path} with git worktree remove"]
    if ignored:
        consequences.append(ignored_consequence(len(ignored)))
    if branch is not None:
        consequences.append(
            f"the local Branch {branch} is retained unless selected as well"
        )
    targets = [
        CleanupTarget(
            identity=identity,
            kind="worktree",
            label="Worktree",
            expected=located.head,
            ref=f"{LOCAL_REF_PREFIX}{branch}" if branch is not None else None,
            path=str(path),
            blockers=assessment.blockers,
            consequences=tuple(consequences),
        )
    ]
    if branch is not None:
        targets.extend(
            _attached_branch_targets(
                located, branch, identity, blocked=bool(assessment.blockers)
            )
        )
    return _preview(
        "worktree",
        str(path),
        located.anchor,
        targets,
        ignored,
        (),
        assessment,
    )


def ignored_consequence(count: int) -> str:
    """What removing a Worktree does to the ignored paths inside it."""
    return (
        f"also deletes {counted(count, 'ignored path')} inside it, "
        f"including any Dashpot state, hook records, and Work Store there"
    )


def _attached_branch_targets(
    located: LocatedWorktree, branch: str, worktree: str, *, blocked: bool
) -> list[CleanupTarget]:
    """The Worktree's Branch, locally and at its push remote, each after the Worktree.

    Only the Branch of the same name at the remote a plain ``git push``
    reaches is offered: finishing a piece of work removes what was pushed
    for it, while a Branch at any other remote — or an upstream of another
    name, which may be shared — stays the Branches pane's to delete. The
    local Branch is checked against every other Worktree too, as Git's
    ``branch -d`` would be.
    """
    git = located.git
    refs = RefIndex.read(git)
    integration_ref = refs.integration_ref()
    targets: list[CleanupTarget] = []
    local_ref = f"{LOCAL_REF_PREFIX}{branch}"
    if local_ref in refs.commits:
        targets.append(
            _local_branch_target(
                git,
                branch,
                refs,
                integration_ref,
                in_use=branch_in_use(
                    git, located.records, local_ref, besides=located.path
                ),
                blocked_worktree=located.path if blocked else None,
                requires=worktree,
            )
        )
    remote = _push_remote(git, branch)
    if TrackedBranch(remote, branch) in refs.tracked.values():
        targets.append(
            _remote_branch_target(
                git,
                branch,
                remote,
                refs,
                integration_ref,
                last_fetch(git_common_dir(located.anchor, git)),
                requires=worktree,
                blocked_worktree=located.path if blocked else None,
            )
        )
    return targets


def _preview(
    kind: Literal["branch", "worktree"],
    subject: str,
    anchor: Path,
    targets: Sequence[CleanupTarget],
    ignored: Sequence[str],
    refusals: Sequence[str],
    assessment: WorktreeAssessment | None = None,
) -> CleanupPreview:
    preview = CleanupPreview(
        kind=kind,
        subject=subject,
        anchor=str(anchor),
        targets=tuple(targets),
        ignored=tuple(ignored),
        refusals=tuple(refusals),
    )
    if assessment is not None:
        preview = preview.model_copy(
            update={
                "unchecked_processes": assessment.unchecked_processes,
                "unlisted_workers": assessment.unlisted_workers,
                "sub_agent_warnings": assessment.sub_agent_warnings,
                "finished": assessment.finished,
                "person_doubt": assessment.person_doubt,
            }
        )
    return preview.model_copy(update={"fingerprint": fingerprint(preview)})


INTEGRATION_WORDS: Mapping[IntegrationState, str] = {
    "integrated": "⊆ every commit is reachable from the Integration Branch",
    "content-integrated": "≡ the Integration Branch holds the content; "
    "the commits are not reachable",
    "unintegrated": "↑ commits are not reachable from the Integration Branch",
    "unknown": "⊘ no Integration Branch comparison is available",
}


def sub_agent_scope(preview: CleanupPreview) -> str | None:
    """The occupancy gap a preview that would remove a Worktree states, or None.

    The ``sub-agent`` blocker counts only Agent Sessions a hook record places
    at a Worktree of the target's Repository, and no hook says where a
    sub-agent works, so a sub-agent of a session elsewhere can be working in
    a Worktree the preview offers for removal. #357 accepted that gap rather
    than block Cleanup across a Project or the machine (ADR 0066). A Claude
    Code sub-agent waiting on work of its own is not listed, so it is missed
    even in the target's Repository (ADR 0188). A blocked Worktree claims no
    absence of occupants, so it is said only of one the preview would remove,
    a person's acknowledgement of its listed sub-agents included (ADR 0112).
    """
    if preview.kind != "worktree" or preview.refusals:
        return None
    worktree = worktree_target(preview)
    removable = worktree is not None and (
        worktree.available or bool(override_offer(preview))
    )
    return SUB_AGENT_SCOPE if removable else None


def override_lines(preview: CleanupPreview, indent: str) -> list[str]:
    """How a person may remove the Worktree despite its listed sub-agents, if they may.

    The exact flag value is given, so a person acknowledges the set the
    preview names rather than one typed from memory (ADR 0112).
    """
    offer = override_offer(preview)
    if not offer:
        return []
    if not all(listed.spelled for listed in offer):
        return [
            f"{indent}only a person who has checked that none of these sub-agents "
            "works in this Worktree may remove it despite them, from the "
            f"dashboard's Cleanup dialog: {DESPITE_SUBAGENTS_FLAG} spells only "
            "IDs that are identifiers without :"
        ]
    arguments = " ".join(
        f"{DESPITE_SUBAGENTS_FLAG} {listed.argument}"
        for listed in sorted(offer, key=lambda one: one.session_id)
    )
    return [
        f"{indent}only a person who has checked that none of these sub-agents "
        "works in this Worktree may remove it despite them, with:",
        f"{indent}    {arguments}",
    ]


def unchecked_processes_note(preview: CleanupPreview) -> str | None:
    """The process check's gap a preview that would remove a Worktree states, or None.

    Like the sub-agent scope, it is said only of a Worktree the preview
    would remove: a blocked one claims no absence of occupants (ADR 0104).
    """
    if sub_agent_scope(preview) is None:
        return None
    return preview.unchecked_processes


def unlisted_worker_notes(preview: CleanupPreview) -> list[str]:
    """The unlisted Workers a preview that would remove a Worktree warns of.

    Like the sub-agent scope, they are said only of a Worktree the preview
    would remove, a person's acknowledgement included: a blocked one is not
    offered (ADR 0206).
    """
    if sub_agent_scope(preview) is None:
        return []
    return unlisted_worker_warnings(preview.unlisted_workers)


def sub_agent_warning_lines(
    preview: CleanupPreview,
    indent: str,
    listed: Sequence[SubagentWarning] | None = None,
) -> list[str]:
    """What a Finished Worktree is offered despite: its merge, then each session.

    Nothing for any other Worktree, whose listed sub-agents block it.
    ``listed`` stands for the preview's sub-agents where a later check read
    them again.
    """
    warnings = preview.sub_agent_warnings if listed is None else listed
    finished = finished_line(preview.finished)
    if finished is None or not warnings:
        return []
    return [
        f"{indent}{finished}",
        *warning_lines(warnings, preview.subject, indent),
    ]


def kept_block_lines(preview: CleanupPreview, indent: str) -> list[str]:
    """Why listed sub-agents still block the Worktree when they alone do."""
    worktree = worktree_target(preview)
    note = (
        kept_block_note(worktree.blockers, preview.finished, preview.person_doubt)
        if worktree is not None
        else None
    )
    return [] if note is None else [f"{indent}{note}"]


def describe_cleanup_preview(preview: CleanupPreview) -> list[str]:
    """Render a preview as lines for a person: each target, its gate, and what follows."""
    verb = "Delete Branch" if preview.kind == "branch" else "Remove Worktree"
    lines = [f"{verb:<16}{preview.subject}", f"{'Anchor':<16}{preview.anchor}"]
    for refusal in preview.refusals:
        lines.append(f"{'Refused':<16}{refusal}")
    if preview.targets:
        lines.append("Targets")
    for target in preview.targets:
        where = f" {target.ref}" if target.ref and target.kind != "worktree" else ""
        state = "available" if target.available else "unavailable"
        lines.append(f"  [ ] {target.label}{where} @ {target.expected[:7]} — {state}")
        if target.integration is not None:
            lines.append(f"      {INTEGRATION_WORDS[target.integration.state]}")
        if target.requires is not None:
            lines.append(f"      only together with {target.requires}")
        if target.observed_at:
            lines.append(
                f"      repository fetch timestamp: {target.observed_at} (not per-remote verification)"
            )
        elif target.observed_at_unknown:
            lines.append("      repository fetch timestamp: unknown")
        for blocker in target.blockers:
            lines.extend(
                blocker_lines(
                    blocker,
                    target.path,
                    head="      blocked: ",
                    indent=" " * 10,
                    offered=bool(override_offer(preview)),
                )
            )
            if blocker.command:
                lines.append(f"          run: {blocker.command}")
        if target.kind == "worktree":
            lines.extend(kept_block_lines(preview, "      "))
            lines.extend(override_lines(preview, "      "))
            lines.extend(sub_agent_warning_lines(preview, "      "))
        lines.extend(f"      → {consequence}" for consequence in target.consequences)
        if target.kind == "worktree" and (scope := sub_agent_scope(preview)):
            lines.append(f"      {scope}")
            if unchecked := unchecked_processes_note(preview):
                lines.append(f"      {unchecked}")
            lines.extend(
                f"      {warning}" for warning in unlisted_worker_notes(preview)
            )
    if preview.ignored:
        lines.append(
            "Ignored content (deleted with the Worktree, acknowledge to proceed)"
        )
        lines.extend(f"  {path}" for path in preview.ignored)
    return lines

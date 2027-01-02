"""Assess what obstructs removing a Worktree or deleting its Branch."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Literal

from ...core.git import Git, GitError, last_stderr_line
from ...core.given_paths import resolve_given_path
from ...core.harness_names import HARNESS_DISPLAY, Harness
from ...core.record_store import describe_unlistable
from ...core.shell import in_directory, shell_command, then
from ...core.text import counted
from ...core.urls import without_credentials
from ...core.worktree_paths import is_within, same_path, worktree_paths, worktree_root
from ...sessions.hook_scan import (
    HookRecordClassification,
    live_sessions_by_host,
    reachable_hook_stores,
    sessions_at_worktree,
    sessions_with_live_subagents,
    stored_session_records,
)
from ...sessions.liveness import LivenessProbe
from ...sessions.opencode_publisher_records import NO_LIVE_INSTANCE
from ...sessions.orphaned_runs import orphaned_process
from ...sessions.processes import (
    ProcessLookup,
    host_process_lookup,
    lock_holder_probe,
)
from ...sessions.record_places import state_directory
from ...sessions.session_exits import session_exit
from ...sessions.work_store import ActiveWork, WorkStore, unlistable_work_store
from ...sessions.working_directories import (
    ProcessDirectory,
    ProcessScan,
    ScanGap,
    processes_inside,
)
from ..observe import assess_content_integration, lock_holder
from ..refs import REMOTE_REF_PREFIX, RefIndex, remotes_for, short_ref, tracked_branch
from ..worktrees.records import INITIALIZING_LOCK, registered_at, short_branch
from .sub_agents import RecordedRuns, sub_agent_blocker
from .targets import CleanupBlocker, CleanupError, IntegrationFact

# Why a checkout a Cleanup protects is never removable.
PROTECTED_DETAIL = (
    "this is the checkout Dashpot runs from or a configured Repository Anchor, "
    "which observation cannot lose"
)


@dataclass(frozen=True, slots=True)
class LocatedWorktree:
    """One registered Worktree, as Git lists it, with the adapter at its anchor."""

    git: Git
    anchor: Path
    path: Path
    record: Mapping[str, str]
    role: Literal["main", "linked"]
    # Every Worktree of the Repository, resolved; bare entries are not Worktrees.
    worktrees: tuple[Path, ...]
    # Every record ``git worktree list`` gave, the main Worktree's first.
    records: tuple[Mapping[str, str], ...]

    @property
    def branch(self) -> str | None:
        return short_branch(self.record)

    @property
    def head(self) -> str:
        return self.record.get("HEAD", "")

    @property
    def detached(self) -> bool:
        return "detached" in self.record


def locate_worktree(
    current: Path,
    target: Path,
    *,
    checkouts: Sequence[Path] = (),
    timeout: float = 10,
    git: Git | None = None,
) -> LocatedWorktree:
    """Find ``target`` among the Worktrees of the Repository ``current`` is in.

    A path Git does not list is a ``CleanupError``: every assessment is about
    a registered Worktree, never about a directory that merely looks like one.
    So is a path that cannot be resolved.

    Where Git lists a Git directory kept apart in place of its checkout,
    ``target``, ``current`` or one of ``checkouts``, the others the caller
    knows, may be that checkout. What is recorded there, such as a sub-agent
    that may work in any Worktree, is found only when it is named.
    """
    path = resolve_given_path(target, "Worktree path", error=CleanupError)
    adapter = git if git is not None else Git(current, timeout)
    try:
        anchor = worktree_root(current, adapter)
    except GitError:
        anchor = worktree_root(path, adapter)
    scoped = adapter.at(anchor)
    records = scoped.worktree_records(path, anchor, *checkouts)
    registered = registered_at(records, path)
    if registered is None:
        raise CleanupError(f"{path} is not a Worktree of the Repository at {anchor}")
    role: Literal["main", "linked"] = (
        "main" if records and records[0] is registered else "linked"
    )
    return LocatedWorktree(
        scoped,
        anchor,
        path,
        registered,
        role,
        tuple(worktree_paths(records)),
        tuple(records),
    )


def assess_worktree_safety(
    located: LocatedWorktree, lookup: ProcessLookup = host_process_lookup
) -> list[CleanupBlocker]:
    """The obstacles Git itself raises: the main Worktree, a lock, a dirty tree."""
    path, registered = located.path, located.record
    obstacles: list[CleanupBlocker] = []
    if located.role == "main":
        obstacles.append(
            CleanupBlocker(
                kind="main-worktree",
                detail="the main Worktree cannot be removed with git worktree remove",
            )
        )
    lock = registered.get("locked")
    if lock is not None:
        reason = lock or "no reason reported"
        holder = lock_holder(reason, partial(lock_holder_probe, lookup=lookup))
        if INITIALIZING_LOCK in reason:
            command = shell_command("git", "worktree", "remove", "-f", "-f", path)
        else:
            command = shell_command("git", "worktree", "unlock", path)
        obstacles.append(
            CleanupBlocker(
                kind="locked",
                detail=f"locked: {reason} (holding process {holder})",
                command=command,
            )
        )
    if path.is_dir():
        status = located.git.at(path).run(
            "status", "--porcelain=v1", "--untracked-files=normal"
        )
        if status.returncode != 0:
            obstacles.append(
                CleanupBlocker(
                    kind="dirty",
                    detail=f"cannot inspect: "
                    f"{without_credentials(status.stderr.strip()) or 'git status failed'}",
                    command=shell_command("git", "-C", path, "status"),
                )
            )
        elif status.stdout:
            count = len(status.stdout.splitlines())
            obstacles.append(
                CleanupBlocker(
                    kind="dirty",
                    detail=counted(count, "changed or untracked path"),
                    command=shell_command("git", "-C", path, "status"),
                )
            )
    return obstacles


def assess_unknown_checkout(located: LocatedWorktree) -> list[CleanupBlocker]:
    """The ``checkout-unknown`` blocker where the main checkout cannot be looked at.

    ``git init --separate-git-dir`` leaves a Git directory that does not
    record its checkout, so what is recorded there is missed unless the caller
    names it (ADR 0233). A sub-agent there may work in any Worktree, so a
    linked one is not removed unseen, and no acknowledgement lifts this: it
    could name no sub-agent (ADR 0235). A bare Repository has no main checkout
    to miss, and a submodule's Git directory records its own.
    """
    main = located.records[0]
    if located.role == "main" or "bare" in main:
        return []
    listed = main["worktree"]
    if not located.git.records_no_checkout(listed):
        return []
    remove = shell_command("dashpot", "worktree", "remove", located.path)
    return [
        CleanupBlocker(
            kind="checkout-unknown",
            detail=f"the records at the main checkout could not be read: Git "
            f"lists the Git directory {listed} in its place and does not record "
            f"where it is. An Agent Session, a sub-agent or a Worker Assignment "
            f"recorded there may concern this Worktree. So that they are "
            f"checked, run the Cleanup from the main checkout, with {remove} or "
            f"in a dashboard started there, or list that checkout as a "
            f"Repository Anchor.",
        )
    ]


def session_blocker(record: HookRecordClassification) -> CleanupBlocker:
    """The ``agent-session`` blocker of a live or unknown session placed here.

    It names the session, says whether it is live here or of unknown
    liveness, and how to free the Worktree from it. Only verifying an
    unknown session's Host Process is a command a person runs.
    """
    session = f"{HARNESS_DISPLAY[record.harness]} session {record.session_id}"
    way = session_exit(record.harness)
    move = way.move.replace("{session_id}", record.session_id)
    end = way.end.replace("{session_id}", record.session_id)
    steps = f"{move}, or {end}"
    activity = f"last activity {record.last_activity_at}"
    if record.outcome == "live":
        return CleanupBlocker(
            kind="agent-session",
            detail=f"{session} is live here ({activity}). "
            f"To free this Worktree, {steps}.",
        )
    if record.process is None:
        return CleanupBlocker(
            kind="agent-session",
            detail=f"{session} may be live here: its liveness is unknown, as "
            f"its hook record names no Host Process ({activity}). If that "
            f"session is still open, free this Worktree: {steps}. If it has "
            f"ended, resume it and end it again so that it publishes its end.",
        )
    process = record.process
    if record.reason == NO_LIVE_INSTANCE:
        # The server is observed and runs; what is missing is a plugin
        # instance observing the session in it (ADR 0080, ADR 0090).
        return CleanupBlocker(
            kind="agent-session",
            detail=f"{session} may be live here: its liveness is unknown "
            f"({activity}). Its OpenCode server, pid {process.pid}, still "
            f"runs, but no Dashpot plugin instance has run in it since the "
            f"session was last published. To free this Worktree, {steps}.",
        )
    if record.reason == "isolated-namespace":
        verify = (
            f"Dashpot cannot see its Host Process, pid {process.pid}, from "
            f"inside this sandbox: check again from a shell outside it."
        )
    else:
        verify = (
            f"Dashpot could not observe its Host Process ({record.reason}): "
            f"check whether pid {process.pid}, started {process.started_at} "
            f"UTC, still runs."
        )
    return CleanupBlocker(
        kind="agent-session",
        detail=f"{session} may be live here: its liveness is unknown "
        f"({activity}). {verify} If it is live, free this Worktree: {steps}.",
        # The start time is recorded as ps renders it in the C locale and UTC.
        command=shell_command(
            "env", "LC_ALL=C", "TZ=UTC", "ps", "-p", process.pid, "-o", "lstart=,args="
        ),
    )


# How a store that cannot be listed is repaired, whatever stopped it.
REPAIR_STORE = (
    "To repair it, give your user read, write and search permission on that "
    "directory and search permission on each directory above it, or move away "
    "whatever stands there if it is not a directory. Then check again."
)


def _hook_store_blocker(store: Path, exc: OSError) -> CleanupBlocker:
    """The ``hook-store`` blocker of a store whose records could not be listed.

    Any of them may place an Agent Session in the Worktree, or list a
    sub-agent that works there (ADR 0282).
    """
    reach = (
        " Every Repository on this machine shares this store, so no Worktree "
        "can be removed until it is repaired."
        if same_path(store, state_directory())
        else ""
    )
    return CleanupBlocker(
        kind="hook-store",
        detail=f"{describe_unlistable('hook store', store, exc)}. An Agent "
        f"Session or a sub-agent recorded there may work in this "
        f"Worktree.{reach} {REPAIR_STORE}",
    )


def assess_worktree_occupancy(
    path: Path,
    worktrees: Sequence[Path],
    lookup: ProcessLookup = host_process_lookup,
) -> list[CleanupBlocker]:
    """The Agent Sessions, sub-agents, and Agent Runs that may occupy a Worktree.

    An unreadable Work Store record obstructs too, as a possible Agent Run,
    and so does a Work Store or a reachable hook store that cannot be listed.
    A live sub-agent obstructs every Worktree of the Repository: its hooks
    carry its session's location, never its own, so Dashpot cannot prove it
    is not working here (ADR 0066).
    """
    obstacles: list[CleanupBlocker] = []
    stores = reachable_hook_stores(worktrees)
    occupants: set[tuple[str, str]] = set()
    unlistable: dict[Path, OSError] = {}
    for location in sessions_at_worktree(
        path, stores, lookup, on_unlistable=unlistable.__setitem__
    ):
        record = location.record
        occupants.add((record.harness, record.session_id))
        obstacles.append(session_blocker(record))
    # A session here already blocks removal, its sub-agents with it.
    delegating = [
        location
        for location in sessions_with_live_subagents(
            worktrees, stores, lookup, on_unlistable=unlistable.__setitem__
        )
        if (location.record.harness, location.record.session_id) not in occupants
    ]
    obstacles.extend(
        _hook_store_blocker(store, exc) for store, exc in unlistable.items()
    )
    if delegating:
        recorded = RecordedRuns.read(worktrees)
        obstacles.extend(
            sub_agent_blocker(location, path, recorded) for location in delegating
        )
    active, work_diagnostics = WorkStore(path).active()
    # A record that cannot be read may still be a live Agent Run; removable
    # is never claimed on evidence that could not be examined.
    unlisted = unlistable_work_store(work_diagnostics)
    obstacles.extend(
        CleanupBlocker(
            kind="work-store",
            detail=diagnostic.message
            if diagnostic is not unlisted
            else f"{diagnostic.message}. An Agent Run recorded there may be "
            f"active. {REPAIR_STORE}",
        )
        for diagnostic in work_diagnostics
    )
    probe = LivenessProbe(lookup)
    for work in active:
        stop = in_directory(
            path, "dashpot", "work", "stop", "--session", work.session_key
        )
        liveness = (
            probe.observe(
                work.session_process.key,
                namespace=work.session_process.pid_namespace,
            ).liveness
            if work.session_process is not None
            else "unknown"
        )
        if work.relocation is not None:
            # Between the old client's exit and the resume its process is
            # gone, and the run is moving rather than orphaned: stopping it
            # would discard the Issue work being carried to the target.
            target = work.relocation.target_worktree
            detail = (
                f"{work.session_label} is relocating its Agent Run on "
                f"{work.issue_reference} to {target}: once its client exits, "
                f"resume that session there, which carries the run with it. If "
                f"the relocation was abandoned, end the run with: {stop}"
            )
            command = (
                shell_command("codex", "resume", work.session_id, "-C", target)
                if work.harness == "codex" and work.session_id is not None
                else None
            )
        elif orphaned_process(
            work,
            lambda process: probe.observe(process.key, namespace=process.pid_namespace),
        ):
            detail = (
                f"Orphaned Agent Run on {work.issue_reference} for {work.session_label}"
            )
            command = stop
        elif liveness == "live" and _unrecorded_opencode_session(work, stores):
            # A session's record is gone while its run stays only when its end
            # was not reconciled with it, and no command runs inside a session
            # that has none, so the run is ended from outside (ADR 0090).
            detail = (
                f"{work.session_label} is working on {work.issue_reference}, "
                "but no hook record of that session is left while the OpenCode "
                "server that served it still runs: end the run"
            )
            command = stop
        else:
            detail = (
                f"{work.session_label} is working on {work.issue_reference} "
                f"(session {liveness})"
            )
            command = "dashpot work stop (inside that session)"
        obstacles.append(
            CleanupBlocker(kind="agent-run", detail=detail, command=command)
        )
    return obstacles


# How many processes a ``process`` blocker names before it counts the rest.
NAMED_PROCESSES = 5

# Why a scan of process working directories could not cover every process,
# in the words a person reads beneath a removable Worktree.
UNCHECKED_PROCESSES: Mapping[ScanGap, str] = {
    "isolated-namespace": "Dashpot runs inside a sandbox's process namespace "
    "and cannot see the processes outside it; check again from a shell "
    "outside the sandbox",
    "proc-unreadable": "/proc could not be read",
    "lsof-unavailable": "this host has no /proc, and lsof could not be run",
    "lsof-timeout": "lsof did not answer in time",
    "lsof-failed": "lsof failed",
}


def unchecked_processes(gap: ScanGap) -> str:
    """Say which processes the occupancy check could not read, and why."""
    return (
        "Processes running inside this Worktree were not all checked: "
        f"{UNCHECKED_PROCESSES[gap]}."
    )


@dataclass(frozen=True, slots=True)
class _HostAttribution:
    """The live Agent Sessions a process inside a Worktree belongs to.

    ``host`` is the pid of their Host Process: the process itself when
    ``is_host``, else its nearest traced ancestor that is one.
    """

    host: int
    sessions: tuple[tuple[Harness, str], ...]
    is_host: bool

    def describe(self) -> str:
        """The clause that follows the process's pid, command and directory."""
        sessions = ", ".join(
            f"{HARNESS_DISPLAY[harness]} session {session}"
            for harness, session in self.sessions
        )
        if self.is_host:
            return f", the Host Process of {sessions}"
        return f", started under the Host Process (pid {self.host}) of {sessions}"


def _host_attribution(
    process: ProcessDirectory,
    hosts: Mapping[int, tuple[tuple[Harness, str], ...]],
) -> _HostAttribution | None:
    """The live sessions ``process`` is the Host Process of or descends from, if any."""
    if process.pid in hosts:
        return _HostAttribution(process.pid, hosts[process.pid], is_host=True)
    for ancestor in process.ancestry:
        if ancestor in hosts:
            return _HostAttribution(ancestor, hosts[ancestor], is_host=False)
    return None


def assess_processes_inside(
    located: LocatedWorktree,
    scan: ProcessScan | None = None,
    lookup: ProcessLookup = host_process_lookup,
) -> tuple[list[CleanupBlocker], str | None]:
    """The ``process`` blocker of a Worktree some process runs inside, and any gap.

    One blocker names every process whose working directory is inside the
    Worktree, so its count changing never changes the preview's blockers.
    The evidence is positive only: finding none clears no other blocker,
    and a scan that could not read every process says so in the returned
    sentence instead of a blocker (ADR 0104). The main Worktree is never
    removable, and its tree may hold linked Worktrees whose occupants are
    not its own, so it is not scanned. A process that is, or descends from,
    a live Agent Session's Host Process is named with that session, since a
    session can leave a process it started in a Worktree it has left
    (ADR 0160).
    """
    if located.role == "main":
        return [], None
    found = processes_inside(located.path, scan)
    unchecked = (
        unchecked_processes(found.incomplete) if found.incomplete is not None else None
    )
    if not found.processes:
        return [], unchecked
    hosts = live_sessions_by_host(reachable_hook_stores(located.worktrees), lookup)
    attributions = [_host_attribution(process, hosts) for process in found.processes]
    named = [
        f"pid {process.pid} ({process.command}) at {process.cwd}"
        f"{attribution.describe() if attribution is not None else ''}"
        for process, attribution in zip(
            found.processes[:NAMED_PROCESSES], attributions, strict=False
        )
    ]
    rest = len(found.processes) - len(named)
    if rest:
        named.append(f"and {rest} more")
    if len(found.processes) == 1:
        opening = "A process is running inside this Worktree"
        pronoun = "it"
    else:
        opening = f"{len(found.processes)} processes are running inside this Worktree"
        pronoun = "them"
    detail = (
        f"{opening}: {'; '.join(named)}. Removing the Worktree would delete the "
        f"directory it works in: end {pronoun} or move {pronoun} out of the Worktree."
    )
    # A process whose Host Process is itself inside was not left behind: its
    # session is still here, which the agent-session blocker reports.
    inside = {process.pid for process in found.processes}
    left = [
        (process.pid, attribution)
        for process, attribution in zip(found.processes, attributions, strict=True)
        if attribution is not None
        and not attribution.is_host
        and attribution.host not in inside
    ]
    if left:
        detail += " " + _left_behind(
            left, others=len(left) < len(inside), complete=found.incomplete is None
        )
    pids = ",".join(str(process.pid) for process in found.processes)
    blocker = CleanupBlocker(
        kind="process",
        detail=detail,
        command=shell_command("ps", "-ww", "-o", "pid=,args=", "-p", pids),
    )
    return [blocker], unchecked


def _left_behind(
    left: Sequence[tuple[int, _HostAttribution]], *, others: bool, complete: bool
) -> str:
    """Say that live sessions started these processes, and what ending them does.

    A session that leaves a Worktree does not always take what it started
    with it: Claude Code's ``ExitWorktree`` leaves its language server
    running where the session first edited Python (#695). Ending the
    processes frees the Worktree only when no ``others`` are inside and the
    scan was ``complete``, so nothing unseen may be; ending the session is
    not offered, since a harness need not end its children with it
    (ADR 0160).
    """
    pids = [str(pid) for pid, _attribution in left[:NAMED_PROCESSES]]
    if len(left) > NAMED_PROCESSES:
        # The comma keeps this "and" apart from the one that follows.
        pids.append(f"and {len(left) - NAMED_PROCESSES} more,")
    if len(left) == 1:
        subject, pronoun = f"pid {pids[0]}", "it"
        process, session = "that process", "its session"
    else:
        subject, pronoun = f"pids {', '.join(pids)}", "them"
        process, session = "those processes", "their sessions"
    claude_code = all(
        harness == "claude-code"
        for _pid, attribution in left
        for harness, _session in attribution.sessions
    )
    example = (
        ", as a Claude Code session leaves its language server behind"
        if claude_code
        else ""
    )
    if others:
        outcome = (
            f"leaves {session} running, while the other processes here still "
            "hold the Worktree"
        )
    elif complete:
        outcome = f"frees the Worktree and leaves {session} running"
    else:
        outcome = f"leaves {session} running"
    return (
        f"A live Agent Session started {subject} and may have left this Worktree "
        f"without {pronoun}{example}: ending {process} {outcome}."
    )


def _unrecorded_opencode_session(work: ActiveWork, stores: Sequence[Path]) -> bool:
    """Whether an OpenCode run's session has no hook record left in any store."""
    if work.harness != "opencode" or work.session_id is None:
        return False
    records, unreadable = stored_session_records(stores, "opencode", work.session_id)
    return not records and not unreadable


NO_INTEGRATION_BRANCH = (
    "no Integration Branch could be chosen: origin/HEAD names no observed Branch "
    "and there is no unique local main or master Branch"
)


def integration_fact(
    git: Git, integration_ref: str | None, refname: str, committed_at: str | None
) -> IntegrationFact:
    """How ``refname`` stands against the Integration Branch, by reachability then content."""
    if integration_ref is None:
        return IntegrationFact(
            integration_ref=None, unintegrated_commits=None, content_integrated=None
        )
    count = git.count("rev-list", "--count", f"{integration_ref}..{refname}")
    content: bool | None = None
    failure: str | None = None
    if count:
        try:
            content = assess_content_integration(
                git, integration_ref, refname, committed_at
            )
        except GitError as exc:
            failure = last_stderr_line(exc.detail)
    return IntegrationFact(
        integration_ref=integration_ref,
        unintegrated_commits=count,
        content_integrated=content,
        comparison_failure=failure,
    )


def uncompared_content(fact: IntegrationFact, refname: str) -> str:
    """Name the commits whose content could not be compared, and Git's reason."""
    reason = f": {fact.comparison_failure}" if fact.comparison_failure else ""
    return (
        f"{counted(fact.unintegrated_commits or 0, 'commit')} not reachable from "
        f"{short_ref(fact.integration_ref or '')}, whose content could not be "
        f"compared with that of {short_ref(refname)}{reason}"
    )


def assess_branch_preservation(
    git: Git, path: Path, branch: str
) -> tuple[list[CleanupBlocker], bool]:
    """The Branch's obstacles, and whether its content is already integrated.

    Retained commits whose content the Integration Branch already holds — a
    squash merge — obstruct nothing: neither unmerged nor unpushed, since the
    work is where it was meant to land ([ADR 0017](../../../../docs/adr/0017-observe-branch-integration-by-content-when-commits-are-unreachable.md)).
    """
    obstacles: list[CleanupBlocker] = []
    refname = f"refs/heads/{branch}"
    upstream = git.maybe(
        "rev-parse", "--abbrev-ref", "--symbolic-full-name", f"{branch}@{{upstream}}"
    )
    # The Integration Branch is chosen by the one rule the Cleanup preview of
    # this Worktree applies; when none can be, integration is unknown rather
    # than complete.
    refs = RefIndex.read(git)
    integration_ref = refs.integration_ref()
    fact = integration_fact(
        git, integration_ref, refname, refs.committed_at.get(refname)
    )
    unmerged = fact.unintegrated_commits
    content_integrated = fact.content_integrated is True
    if content_integrated:
        unmerged = 0
    if unmerged is None:
        reason = (
            NO_INTEGRATION_BRANCH
            if integration_ref is None
            else f"commits not reachable from {short_ref(integration_ref)} "
            f"could not be counted"
        )
        obstacles.append(
            CleanupBlocker(
                kind="unmerged",
                detail=f"cannot tell whether Branch {branch} is integrated: {reason}",
                command=shell_command("git", "log", "--oneline", branch),
            )
        )
    if upstream:
        ahead = git.count("rev-list", "--count", f"{upstream}..{refname}")
        if ahead:
            obstacles.append(
                CleanupBlocker(
                    kind="unpushed",
                    detail=f"{counted(ahead, 'commit')} not on {upstream}",
                    command=shell_command("git", "-C", path, "push"),
                )
            )
    elif unmerged:
        obstacles.append(
            CleanupBlocker(
                kind="unpushed",
                detail=f"Branch {branch} has no upstream and "
                f"{counted(unmerged, 'commit')} of its own",
                command=shell_command(
                    "git", "-C", path, "push", "-u", "origin", branch
                ),
            )
        )
    if unmerged:
        detail = (
            f"cannot tell whether Branch {branch} is integrated: "
            f"{uncompared_content(fact, refname)}"
            if fact.content_integrated is None
            else f"{counted(unmerged, 'commit')} not reachable from "
            f"{short_ref(integration_ref or '')}"
        )
        obstacles.append(
            CleanupBlocker(
                kind="unmerged",
                detail=detail,
                command=shell_command(
                    "git", "log", "--oneline", f"{integration_ref}..{branch}"
                ),
            )
        )
    return obstacles, content_integrated


def durable_refs_containing(git: Git, commit: str) -> list[str]:
    """Local, Remote-Tracking, and tag refs from which ``commit`` is reachable.

    A ref under ``refs/remotes/`` that belongs to no configured remote is not
    a Remote-Tracking Branch, so it is not counted.
    """
    records = git.records(
        "--contains",
        commit,
        "refs/heads",
        "refs/remotes",
        "refs/tags",
        fields=("%(refname)",),
    )
    refnames = [record[0] for record in records if record[0]]
    remotes = remotes_for(git, refnames)
    return [
        refname
        for refname in refnames
        if not refname.startswith(REMOTE_REF_PREFIX)
        or tracked_branch(refname, remotes) is not None
    ]


def assess_detached_head_preservation(git: Git, head: str) -> list[CleanupBlocker]:
    """A detached HEAD no durable ref reaches is lost with the Worktree."""
    if not head:
        return []
    try:
        if durable_refs_containing(git, head):
            return []
    except GitError as exc:
        detail = f"cannot tell whether commit {head[:7]} is reachable: {exc.detail}"
    else:
        detail = (
            f"detached at {head[:7]}, which no local Branch, Remote-Tracking "
            f"Branch, or tag reaches"
        )
    return [
        CleanupBlocker(
            kind="detached",
            detail=detail,
            command=shell_command("git", "branch", f"rescue/{head[:7]}", head),
        )
    ]


def assess_nested_worktrees(located: LocatedWorktree) -> list[CleanupBlocker]:
    """The ``nested-worktree`` blocker of each Worktree registered inside this one.

    An unforced ``git worktree remove`` checks only this Worktree's own
    status, where a Worktree inside it shows at most as an untracked or
    ignored directory, and then deletes the directory recursively: the
    Worktree inside goes too, its uncommitted work included, without any of
    its own checks running (ADR 0125). A stale record — its directory gone,
    or Git calling it prunable — loses nothing with this one, but removal
    does not decide that for the person: it blocks until ``git worktree
    prune`` clears it, after ``git worktree unlock`` when the record is
    locked, since prune leaves a locked record alone. The main Worktree is
    never removable, and its tree may hold linked Worktrees by design, so it
    is not assessed.
    """
    if located.role == "main":
        return []
    nested: list[tuple[Path, Mapping[str, str]]] = []
    for record in located.records:
        raw = record.get("worktree")
        if not raw or "bare" in record:
            continue
        path = Path(raw).resolve()
        if not same_path(path, located.path) and is_within(path, located.path):
            nested.append((path, record))
    blockers: list[CleanupBlocker] = []
    for path, record in sorted(nested, key=lambda one: one[0]):
        if "prunable" not in record and path.is_dir():
            blockers.append(
                CleanupBlocker(
                    kind="nested-worktree",
                    detail=f"the Worktree {path} is inside this one, and "
                    f"removing this Worktree would delete it without checking "
                    f"it: remove it first, or move it out with git worktree move",
                    command=shell_command("dashpot", "worktree", "remove", path),
                )
            )
            continue
        why = (
            "whose directory is gone"
            if not path.is_dir()
            else f"which Git reports prunable ({record['prunable'] or 'no reason reported'})"
        )
        prune = shell_command("git", "worktree", "prune")
        if "locked" in record:
            blockers.append(
                CleanupBlocker(
                    kind="nested-worktree",
                    detail=f"a stale, locked record of the Worktree {path}, {why}, "
                    f"is inside this one: unlock it, then prune it, since prune "
                    f"leaves a locked record alone",
                    command=then(
                        shell_command("git", "worktree", "unlock", path), prune
                    ),
                )
            )
        else:
            blockers.append(
                CleanupBlocker(
                    kind="nested-worktree",
                    detail=f"a stale record of the Worktree {path}, {why}, is "
                    f"inside this one: prune it first",
                    command=prune,
                )
            )
    return blockers


def ignored_content(git: Git, path: Path) -> tuple[list[str], list[CleanupBlocker]]:
    """The ignored paths in a Worktree, which unforced removal deletes too, or why not.

    Directories whose every entry is ignored are reported as one path with a
    trailing slash, as ``git status --ignored`` collapses them. Git lists
    ignored paths only while it collects untracked ones, so the collection is
    set explicitly rather than taken from ``status.showUntrackedFiles``:
    ``no`` would list nothing, and ``all`` every file inside an ignored
    directory. An inventory Git refuses is an ``ignored-content`` blocker,
    never an empty list (ADR 0125).
    """
    if not path.is_dir():
        return [], []
    listing = git.at(path).run(
        "status",
        "--porcelain=v1",
        "--ignored=traditional",
        "--untracked-files=normal",
        "-z",
    )
    if listing.returncode != 0:
        return [], [
            CleanupBlocker(
                kind="ignored-content",
                detail=f"cannot list the ignored content removing this Worktree "
                f"would delete: {without_credentials(listing.stderr.strip()) or 'git status failed'}",
                command=shell_command(
                    "git", "-C", path, "status", "--ignored", "--untracked-files=normal"
                ),
            )
        ]
    ignored: list[str] = []
    skip = False
    for entry in listing.stdout.split("\0"):
        if skip:
            # A rename or copy entry is followed by its source path as a
            # field of its own.
            skip = False
            continue
        if len(entry) < 4:
            continue
        code, name = entry[:2], entry[3:]
        if code[0] in "RC":
            skip = True
        if code == "!!":
            ignored.append(name)
    return ignored, []

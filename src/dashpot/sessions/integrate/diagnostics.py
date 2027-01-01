"""Report failed hook runs, the session record stores and the identity claimed here.

``--status`` closes each harness's report with these lines. None of them
is installation: they read the Event Logs and session records the hooks
write, and the Agent Session Identity this command's environment claims.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ...core.event_filter import EventFilter, settle_file_filter
from ...core.event_log import (
    EVENTS_DIRECTORY,
    SHARED_FILE_PREFIX,
    current_event_log,
)
from ...core.event_log_files import (
    EventSelection,
    files_from_day,
    read_event_lines,
)
from ...core.git import LOCAL_GIT_TIMEOUT, Git, GitError
from ...core.harness_names import HARNESS_DISPLAY, Harness
from ...core.runtime_events import HookOutcome
from ...core.state_paths import is_configured_checkout, project_state_directory
from ...core.text import counted
from ...core.timestamps import observed_instant
from ...core.working_directory import current_directory
from ...core.worktree_paths import repository_worktrees, same_path, worktree_root
from ..harnesses import (
    SESSION_OVERRIDE_VARIABLE,
    HarnessError,
    OpenCodeHostMode,
    adapter,
    opencode_host_mode,
    opencode_shell_refusal,
)
from ..hook_records import session_directory, state_directory
from ..hook_scan import (
    SessionRecordSummary,
    StaleSessionRecord,
    reachable_hook_stores,
    summarize_session_records,
)
from ..processes import (
    ProcessAbsent,
    ProcessKey,
    ProcessLookup,
    ProcessUnobservable,
    observe_agent_ancestry,
    one_process_observation,
)
from ..session_exits import forget_subagents_command, named_subagents
from ..session_identity import (
    enclosing_harness_mismatch,
    enclosing_host,
    judge_session_claims,
    session_claims,
)
from .registry import HarnessIntegration

# How far back ``--status`` looks for failed hook runs.
FAILED_HOOK_RUN_DAYS = 7
# What it counts. The command it names asks ``dashpot events`` for the same,
# and for no run of the machine-local fallback, which is not counted either.
FAILED_HOOK_RUNS = EventFilter(kind="hook.outcome", errors_only=True)


@dataclass(frozen=True, slots=True)
class FailedHookRun:
    """One hook run that failed, as its ``hook.outcome`` recorded it."""

    harness: Harness | None
    # The event's own UTC stamp, as ``dashpot events`` prints it.
    time: str
    hook_event: str | None
    error_type: str | None


def failed_hook_runs(current: Path | None) -> tuple[FailedHookRun, ...]:
    """Every harness's failed hook runs in this Repository lately, oldest first.

    It reads the Event Log of each Worktree of the Repository. The
    machine-local fallback is left out: it holds the runs no configured
    checkout encloses, whose outcomes name no Worktree, so one there may be
    of any directory on this machine. There is none to report while this
    command records nothing, since the hooks take their level from the same
    setting, and none from what cannot be read: ``dashpot events`` is where
    that is reported.
    """
    log = current_event_log()
    if log is None or log.level == "off":
        return ()
    try:
        git = Git(current or current_directory(), LOCAL_GIT_TIMEOUT)
        worktrees = repository_worktrees(worktree_root(git.root, git), git)
    except GitError:
        return ()
    selection = EventSelection(
        since=datetime.now(UTC) - timedelta(days=FAILED_HOOK_RUN_DAYS),
        matching=settle_file_filter(FAILED_HOOK_RUNS, level=log.level),
    )
    directories = [
        project_state_directory(worktree) / EVENTS_DIRECTORY for worktree in worktrees
    ]
    failed: list[FailedHookRun] = []
    for file in files_from_day(directories, selection.first_day, lambda _: None):
        # A dashboard's own files hold no hook's outcome.
        if not file.path.name.startswith(f"{SHARED_FILE_PREFIX}-"):
            continue
        with contextlib.suppress(OSError), file.path.open("rb") as stream:
            failed.extend(_failed_runs(stream, selection))
    return tuple(sorted(failed, key=lambda run: observed_instant(run.time)))


def _failed_runs(
    lines: Iterable[bytes], selection: EventSelection
) -> Iterator[FailedHookRun]:
    """The runs ``selection`` keeps of one file's lines, those that cannot be read left out."""
    for _number, _line, event in read_event_lines(_possible_failures(lines), selection):
        if event is None:
            continue
        body = event.body
        if isinstance(body, HookOutcome):
            yield FailedHookRun(
                event.process.harness, event.time, body.hook_event, body.error_type
            )


def _possible_failures(lines: Iterable[bytes]) -> Iterable[bytes]:
    """The lines that may hold a failed hook outcome, told without decoding them.

    ``--status`` runs at the start of every session's Issue work, and
    decoding each line of a large Event Log would take seconds.
    """
    return (line for line in lines if b'"hook.outcome"' in line and b'"failed"' in line)


def failed_hook_run_status(
    harness: Harness, failed: Iterable[FailedHookRun]
) -> list[str]:
    """One line on ``harness``'s runs among ``failed``, or none when it has none.

    It says what happened and not why: a failed run may be the doing of an
    unwritable state directory as much as of a harness release.
    """
    runs = [run for run in failed if run.harness == harness]
    if not runs:
        return []
    latest = runs[-1]
    return [
        f"{counted(len(runs), f'{HARNESS_DISPLAY[harness]} hook run')} failed in "
        f"this Repository in the last {FAILED_HOOK_RUN_DAYS} days, the latest at "
        f"{latest.time} ({latest.hook_event or 'unknown event'}, "
        f"{latest.error_type or 'unknown error'}); to list them, run: "
        f"dashpot events --harness {harness} --kind {FAILED_HOOK_RUNS.kind} "
        f"--errors-only --repository-only --since {FAILED_HOOK_RUN_DAYS}d"
    ]


def record_store_status(
    state_dir: Path | None, current: Path | None, lookup: ProcessLookup
) -> list[str]:
    """Report the session stores visible from here: Project-local and global.

    Each store's records are classified at this moment without being pruned,
    beside those of the Repository's other stores that decide what is kept;
    stale records name the session so undelivered SessionEnd hooks can be
    diagnosed here rather than on the workspace Diagnostics surface.
    """
    messages: list[str] = []
    git = Git(current or current_directory(), LOCAL_GIT_TIMEOUT)
    try:
        root = worktree_root(git.root, git)
    except GitError:
        root = None
    directory = state_dir or state_directory()
    stores: list[Path] | None = None
    if root is not None:
        # Unlisted Worktrees leave the other stores unknown.
        with contextlib.suppress(GitError):
            stores = reachable_hook_stores(repository_worktrees(root, git), directory)
    if root is not None and is_configured_checkout(root):
        local = session_directory(root)
        messages.extend(
            _describe_records(
                "for this Project",
                summarize_session_records(local, lookup, stores=stores),
            )
        )
    summary = summarize_session_records(directory, lookup, stores=stores)
    if summary.unlistable or directory.is_dir():
        messages.extend(_describe_records("outside configured Projects", summary))
    else:
        messages.append(
            f"session records outside configured Projects: none ({directory} "
            "does not exist yet)"
        )
    return messages


def claimed_identity_status(
    spec: HarnessIntegration,
    current: Path | None,
    lookup: ProcessLookup,
    environ: Mapping[str, str],
) -> list[str]:
    """Report the Agent Session Identity this command's environment claims.

    This is the identity a sandboxed ``dashpot work start`` would use, so
    whether it names a live hook record here is what to check when opt-in
    from a sandbox is refused. It reads as confirmed only where a
    ``work`` command goes by it: not where an override names another
    harness's session, where another harness's claim is live too, or where
    the claim is not of the harness enclosing this command.
    """
    # The ancestry and the claim are two readings of one Host Process.
    with one_process_observation():
        return _claimed_identity_status(spec, current, lookup, environ)


def _claimed_identity_status(
    spec: HarnessIntegration,
    current: Path | None,
    lookup: ProcessLookup,
    environ: Mapping[str, str],
) -> list[str]:
    try:
        claims = session_claims(environ)
    except HarnessError as exc:
        return [f"Agent Session identity claimed here: {exc}"]
    claim = next((item for item in claims if item.harness == spec.harness), None)
    if claim is None:
        unused = adapter(spec.harness).claim_session_identity(environ)
        if unused is not None:
            # Only an override, which stands alone, sets a native claim aside.
            [override] = claims
            return [
                f"Agent Session identity claimed here: {spec.display} session "
                f"{unused.session_id} (from {unused.source}), overridden: "
                f"{override.source} names {HARNESS_DISPLAY[override.harness]} "
                f"session {override.session_id}, and 'dashpot work' goes by that "
                f"alone (check 'dashpot integrate {override.harness} --status')"
            ]
    if claim is None and spec.harness == "opencode":
        # Asked as a refused ``work`` command asks it, so both say the same.
        ancestry = observe_agent_ancestry(lookup)
        refusal = opencode_shell_refusal(
            environ, in_opencode=ancestry.nearest_harness == "opencode"
        ) or (
            "only a shell OpenCode ran for its agent, prepared by the plugin, "
            "carries one"
        )
        return [
            f"Agent Session identity claimed here: none for {spec.display} ({refusal})"
        ]
    if claim is None:
        return [
            f"Agent Session identity claimed here: none for {spec.display} "
            f"(Issue opt-in from a sandbox needs one; {SESSION_OVERRIDE_VARIABLE}"
            f"={spec.harness}:<session id> states it explicitly)"
        ]
    prefix = (
        f"Agent Session identity claimed here: {spec.display} session "
        f"{claim.session_id} (from {claim.source})"
    )
    git = Git(current or current_directory(), LOCAL_GIT_TIMEOUT)
    try:
        root = worktree_root(git.root, git)
    except GitError:
        return [f"{prefix}, not validated: not inside a Git worktree"]
    judged = judge_session_claims(claims, root, lookup)
    if claim in judged.failures:
        return [f"{prefix}, rejected: {judged.failures[claim]}"]
    if judged.ambiguity is not None:
        return [f"{prefix}, ambiguous: {judged.ambiguity}"]
    [validated] = judged.validated
    ancestry = observe_agent_ancestry(lookup)
    mismatch = enclosing_harness_mismatch(validated, ancestry)
    if mismatch is not None:
        host = enclosing_host(ancestry)
        if host is not None:
            harness, process = host
            mismatch += f" ({HARNESS_DISPLAY[harness]} pid {process.pid})"
        return [f"{prefix}, rejected: {mismatch}"]
    # The freshest record may sit in another Worktree of the Repository, as
    # after a move whose record at the destination could not be written, and
    # then the session is not here, whatever directory this command runs in.
    location = validated.location
    if location is not None and not same_path(location.worktree, root):
        return [
            f"{prefix}, elsewhere: its freshest hook record, "
            f"{validated.record.outcome}, places it at {location.worktree}, "
            f"not here"
        ]
    confirmed = f"{prefix}, confirmed by its {validated.record.outcome} hook record"
    # Validation refuses an OpenCode claim without the plugin's pid, so every
    # confirmed OpenCode claim names its server.
    if claim.harness != "opencode" or claim.pid is None:
        return [confirmed]
    return [confirmed, _opencode_host_mode_status(claim.pid, lookup)]


def _opencode_host_mode_status(pid: int, lookup: ProcessLookup) -> str:
    """Report how the OpenCode server a confirmed session's claim names serves it.

    The server is the process ``DASHPOT_OPENCODE_PID`` names. A session moves
    itself, and leads Workers, only when this reads ``shared-service``: both
    are measured on the shared service alone (ADR 0108).
    """
    observed = lookup(pid)
    mode: OpenCodeHostMode
    if isinstance(observed, ProcessUnobservable):
        mode, detail = "unknown", f"pid {pid} could not be observed ({observed.reason})"
    elif isinstance(observed, ProcessAbsent):
        mode, detail = "unknown", f"pid {pid} has exited"
    else:
        mode = opencode_host_mode(observed.identity)
        detail = {
            "shared-service": f"pid {pid}, the shared 'opencode serve --service'",
            "standalone": (
                f"pid {pid}, a --standalone client's private 'opencode serve --stdio'"
            ),
            "unknown": (
                f"pid {pid} is neither 'opencode serve --service' nor "
                "'opencode serve --stdio'"
            ),
        }[mode]
    line = f"OpenCode Host Process mode: {mode} ({detail})"
    if mode == "shared-service":
        return line
    return (
        f"{line}; this session moves itself and leads Workers only on the "
        "shared service"
    )


def _describe_records(scope: str, summary: SessionRecordSummary) -> list[str]:
    if summary.unlistable:
        return [f"session records {scope}: unknown: cannot read {summary.directory}"]
    unknown = f"{summary.unknown} unknown"
    if summary.unknown_reasons:
        reasons = ", ".join(reason for reason, _count in summary.unknown_reasons)
        unknown += f" [{reasons}]"
    messages = [
        f"session records {scope}: {summary.total} in {summary.directory} "
        f"({summary.live} live, {unknown}, {len(summary.stale)} stale, "
        f"{summary.unreadable} unreadable)"
    ]
    messages.extend(f"  stale: {_describe_stale(record)}" for record in summary.stale)
    return messages


def _describe_stale(record: StaleSessionRecord) -> str:
    display = HARNESS_DISPLAY.get(record.harness, record.harness)
    text = (
        f"{display} session {record.session_id} last event "
        f"{record.event or 'unknown'} at {record.last_activity_at or 'unknown time'}, "
    )
    process = f"pid {record.pid}" if record.pid is not None else "process"
    ending = (
        "ended by SessionEnd"
        if record.outcome == "ended"
        else f"{process} gone (no SessionEnd delivered)"
    )
    reasons: list[str] = []
    if record.retained_subagents:
        reasons.append(f"for its {_named_with_hosts(record.retained_subagents)}")
    if record.superseded_subagents:
        reasons.append(
            "because it supersedes an older record of this session with "
            f"{_named_with_hosts(record.superseded_subagents)}"
        )
    if reasons:
        agents = [*record.retained_subagents, *record.superseded_subagents]
        kept = f"{ending}, kept {' and '.join(reasons)} until each stops"
        # Those whose Host Process is recorded unreadably (ADR 0225).
        unread = [agent for agent, host in agents if host is None]
        if len(unread) < len(agents):
            kept += " or its Host Process exits"
        if unread:
            command = forget_subagents_command(
                record.harness, record.session_id, list(dict.fromkeys(unread))
            )
            kept += (
                "; no process's exit clears one on an unknown Host Process, so a "
                "person who has checked that none of those is still working can "
                f"run {command}"
            )
        return text + kept
    supersedes = "it supersedes a record that lists a working sub-agent"
    unknown = record.supersession_unknown
    if record.outcome == "ended":
        fate = "pruned on next observation"
        if unknown is not None:
            fate += f" unless {supersedes}, which is unknown: {unknown}"
        return f"{text}{ending} ({fate})"
    if unknown is not None:
        ending += f"; whether it is kept because {supersedes} is unknown: {unknown}"
    return text + ending


def _named_with_hosts(
    subagents: Sequence[tuple[str, ProcessKey | None]],
) -> str:
    return named_subagents(
        [
            f"{agent} on pid {host[0]}"
            if host is not None
            else f"{agent} on an unknown Host Process"
            for agent, host in subagents
        ]
    )

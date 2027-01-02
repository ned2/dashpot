"""Observe the Observation Targets, Branches, and integration state of a Repository."""

from __future__ import annotations

import re
import stat
import time
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..core.commands import nonzero_exit_fails
from ..core.diagnostics import Diagnostic
from ..core.git import Git, GitError
from ..core.model import (
    Branch,
    LastFetch,
    ObservationTarget,
    RepositoryStateInventory,
    TargetRole,
)
from ..core.timestamps import utc_timestamp
from ..core.urls import without_credentials
from ..sessions.processes import ProcessLiveness
from .refs import (
    LOCAL_REF_PREFIX,
    ORIGIN_HEAD_REF,
    choose_integration_ref,
    remotes_for,
    tracked_branch,
)
from .scratch_objects import scratch_objects

# The fields `git for-each-ref` reports per ref; the Git adapter's records()
# separates them with NUL so a value can never be mistaken for a separator.
BRANCH_REF_FIELDS = (
    "%(refname)",
    "%(objectname)",
    "%(upstream:short)",
    "%(upstream:track)",
    "%(committerdate:iso-strict)",
    "%(worktreepath)",
    "%(symref)",
)


# Whether the process holding a Worktree lock is still running. Dashpot asks
# the process adapter through this seam, which answers with its liveness;
# observing processes is not this module's job, and a lock Git reports is only
# a fact about one.
LockHolderProbe = Callable[[int], ProcessLiveness]
# Every harness that locks a Worktree names the holding process the same way.
LOCK_HOLDER_PID = re.compile(r"\bpid (\d+)\b")


def lock_holder(reason: str, probe: LockHolderProbe | None) -> ProcessLiveness:
    """Whether the process a lock reason names is still running.

    Unknown where the reason names none, or a number too large to be a pid.
    """
    if probe is None:
        return "unknown"
    match = LOCK_HOLDER_PID.search(reason)
    if match is None:
        return "unknown"
    try:
        pid = int(match.group(1))
    except ValueError:
        # Python converts no number of more than 4,300 digits by default. A
        # shorter one beyond ``pid_t`` is the probe's to answer.
        return "unknown"
    return probe(pid)


def lock_diagnostic(
    path: str, reason: str, probe: LockHolderProbe | None
) -> Diagnostic | None:
    """Report a lock only once it stops explaining itself.

    A Worktree locked by a running session is that session working, which is
    the steady state and not worth a line. A lock whose holder has exited
    outlives the session and keeps the Worktree from being pruned, which is.
    """
    holder = lock_holder(reason, probe)
    if holder == "live":
        return None
    if holder == "gone":
        return Diagnostic(
            source=f"target:{path}",
            severity="warning",
            message=f"Observation Target is locked by a process that has exited: {reason}",
            code="target-locked-stale",
        )
    return Diagnostic(
        source=f"target:{path}",
        severity="info",
        message=f"Observation Target is locked: {reason}",
        code="target-locked",
    )


def observe_observation_targets(
    anchors: Sequence[Path],
    *,
    timeout: float = 5,
    git: Git | None = None,
    clock: Callable[[], float] = time.monotonic,
    process_lookup: LockHolderProbe | None = None,
) -> RepositoryStateInventory:
    """Discover and inspect executable Observation Targets for Repository Anchors.

    An injected ``git`` is retargeted at each anchor and Observation Target;
    without one, each command gets an adapter rooted where it runs.

    Where Git lists a Git directory in place of the main Worktree, an anchor
    that is its checkout is the main Worktree. With none, the Git directory
    stays listed, unavailable, with a Diagnostic that says what would name the
    checkout
    ([ADR 0233](../../../docs/adr/0233-name-the-checkout-of-a-separate-git-directory-only-from-a-path-dashpot-is-given.md)).
    """
    rooted = _rooted(git, timeout)
    discovery = _discover_target_records(anchors, rooted)
    targets: list[ObservationTarget] = []
    diagnostics = list(discovery.diagnostics)
    for record in discovery.records:
        path = record["worktree"]
        role: TargetRole = "main" if path in discovery.main_paths else "linked"
        if "bare" in record:
            diagnostics.append(
                Diagnostic(
                    source=f"target:{path}",
                    severity="info",
                    message=f"Git repository entry is bare and cannot be observed: {path}",
                    code="target-bare",
                )
            )
            continue
        targets.append(
            _observe_target(record, role, rooted(Path(path)), clock, process_lookup)
        )
    return RepositoryStateInventory(targets=targets, diagnostics=diagnostics)


@dataclass(frozen=True, slots=True)
class _TargetDiscovery:
    """The worktree records the Repository Anchors reach, deduplicated by path."""

    records: tuple[dict[str, str], ...]
    main_paths: frozenset[str]
    diagnostics: tuple[Diagnostic, ...]


def _rooted(git: Git | None, timeout: float) -> Callable[[Path], Git]:
    """Root an adapter at a path: ``git`` retargeted, or an observation adapter."""
    if git is not None:
        return git.at
    return lambda root: Git(root, timeout)


def _anchor_first(anchor: Path, anchors: Sequence[Path]) -> tuple[Path, ...]:
    """The paths that may be the main Worktree's checkout, as seen from an anchor.

    The anchor itself is first, so that each of two checkouts sharing one Git
    directory is observed as itself.
    """
    return (anchor, *anchors)


def _discover_target_records(
    anchors: Sequence[Path], rooted: Callable[[Path], Git]
) -> _TargetDiscovery:
    """Discover every worktree record the Repository Anchors reach."""
    records: list[dict[str, str]] = []
    diagnostics: list[Diagnostic] = []
    seen_paths: set[str] = set()
    # Every listing names the main working tree first; that ordering,
    # not the path's name, is the observed topology role.
    main_paths: set[str] = set()
    for anchor in anchors:
        try:
            anchor_records = rooted(anchor).worktree_records(
                *_anchor_first(anchor, anchors)
            )
        except GitError as exc:
            diagnostics.append(
                Diagnostic(
                    source=f"anchor:{anchor}",
                    severity="warning",
                    message=f"Cannot discover Observation Targets: {exc.detail}",
                    code="target-discovery",
                )
            )
            continue
        for index, record in enumerate(anchor_records):
            path = record.get("worktree")
            if path and index == 0:
                main_paths.add(path)
            if not path:
                diagnostics.append(
                    Diagnostic(
                        source=f"anchor:{anchor}",
                        severity="warning",
                        message="Git returned a malformed worktree record without a path",
                        code="target-malformed",
                    )
                )
                continue
            if path not in seen_paths:
                seen_paths.add(path)
                records.append(record)
    return _TargetDiscovery(tuple(records), frozenset(main_paths), tuple(diagnostics))


def _observe_target(
    record: dict[str, str],
    role: TargetRole,
    git: Git,
    clock: Callable[[], float],
    process_lookup: LockHolderProbe | None,
) -> ObservationTarget:
    """Inspect one discovered worktree record as an Observation Target.

    ``git`` is already rooted at the record's path.
    """
    path = record["worktree"]
    branch = record.get("branch")
    if branch and branch.startswith("refs/heads/"):
        branch = branch.removeprefix("refs/heads/")
    detached = "detached" in record
    diagnostics: list[Diagnostic] = []
    if "locked" in record:
        locked = lock_diagnostic(
            path, record["locked"] or "no reason reported", process_lookup
        )
        if locked is not None:
            diagnostics.append(locked)
    if "prunable" in record:
        reason = record["prunable"] or "no reason reported"
        return _unavailable(
            record,
            role,
            branch,
            detached,
            diagnostics,
            message=f"Observation Target is prunable: {reason}",
            code="target-prunable",
        )
    if not record.get("HEAD") or bool(branch) == detached:
        return _unavailable(
            record,
            role,
            branch,
            detached,
            diagnostics,
            message="Git returned a malformed worktree record",
            code="target-malformed",
        )
    try:
        path_mode = Path(path).stat().st_mode
    except FileNotFoundError:
        return _unavailable(
            record,
            role,
            branch,
            detached,
            diagnostics,
            message=f"Observation Target does not exist: {path}",
            code="target-missing",
        )
    except OSError as exc:
        return _unavailable(
            record,
            role,
            branch,
            detached,
            diagnostics,
            message=f"Cannot inspect Observation Target path: {exc}",
            code="target-inaccessible",
        )
    if not stat.S_ISDIR(path_mode):
        return _unavailable(
            record,
            role,
            branch,
            detached,
            diagnostics,
            message=f"Observation Target is not a directory: {path}",
            code="target-missing",
        )
    started = clock()
    try:
        result = git.run("status", "--porcelain=v1", "--untracked-files=normal")
    except GitError as exc:
        return _unavailable(
            record,
            role,
            branch,
            detached,
            diagnostics,
            message=f"Cannot inspect Observation Target: {exc.detail}",
            code="target-inaccessible",
            elapsed_ms=round((clock() - started) * 1000),
        )
    elapsed_ms = round((clock() - started) * 1000)
    if result.returncode != 0:
        if role == "main" and _checkout_unrecorded(git, path):
            return _unavailable(
                record,
                role,
                branch,
                detached,
                diagnostics,
                message=f"Git lists the Git directory {path} in place of the main "
                "Worktree and does not record where its checkout is; run Dashpot "
                "in that checkout, or list it as a Repository Anchor",
                code="target-checkout-unknown",
                elapsed_ms=elapsed_ms,
            )
        detail = (
            without_credentials(result.stderr.strip()) or f"exit {result.returncode}"
        )
        return _unavailable(
            record,
            role,
            branch,
            detached,
            diagnostics,
            message=f"Cannot inspect Observation Target: {detail}",
            code="target-inaccessible",
            elapsed_ms=elapsed_ms,
        )
    return ObservationTarget(
        path=path,
        head=record["HEAD"],
        branch=branch,
        detached=detached,
        dirty=bool(result.stdout),
        availability="available",
        elapsed_ms=elapsed_ms,
        diagnostics=diagnostics,
        role=role,
    )


def _checkout_unrecorded(git: Git, path: str) -> bool:
    """Whether Git could not inspect a path because it names no checkout for it.

    A Git that cannot be asked says nothing more than its first failure did.
    """
    try:
        return git.records_no_checkout(path)
    except GitError:
        return False


def _unavailable(
    record: dict[str, str],
    role: TargetRole,
    branch: str | None,
    detached: bool,
    diagnostics: list[Diagnostic],
    *,
    message: str,
    code: str,
    elapsed_ms: int = 0,
) -> ObservationTarget:
    """Shape one failed record as an unavailable target carrying its diagnostic."""
    path = record["worktree"]
    return ObservationTarget(
        path=path,
        head=record.get("HEAD", ""),
        branch=branch,
        detached=detached,
        dirty=None,
        availability="unavailable",
        elapsed_ms=elapsed_ms,
        diagnostics=[
            *diagnostics,
            Diagnostic(
                source=f"target:{path}",
                severity="warning",
                message=message,
                code=code,
            ),
        ],
        role=role,
    )


@dataclass(frozen=True, slots=True)
class BranchObservation:
    """Every Branch of a repository plus the age of its remote facts."""

    branches: list[Branch]
    last_fetch: LastFetch
    diagnostics: list[Diagnostic]
    integration_ref: str | None = None
    # The Repository Anchor whose refs answered: the one place an explicit
    # fetch may mutate. None when no anchor could be listed.
    anchor: str | None = None


class IntegrationCache:
    """Bounded, in-memory integration answers for one collector's lifetime.

    Anchor scope keeps independent clones apart. Only complete answers enter.
    Both commits are immutable, but the history behind them is not in a shallow
    clone, so ``history``, its :func:`shallow_boundary`, is part of the key. Ref
    metadata is always observed afresh.
    """

    def __init__(self, max_entries: int = 512) -> None:
        if max_entries < 1:
            raise ValueError("Integration cache must hold at least one answer")
        self._max_entries = max_entries
        self._answers: OrderedDict[
            tuple[Path, bytes, str, str], tuple[int, bool | None]
        ] = OrderedDict()

    def get(
        self, anchor: Path, history: bytes, integration_head: str, head: str
    ) -> tuple[int, bool | None] | None:
        """The last complete answer for these commits, if still retained."""
        key = (anchor, history, integration_head, head)
        answer = self._answers.get(key)
        if answer is not None:
            self._answers.move_to_end(key)
        return answer

    def put(
        self,
        anchor: Path,
        history: bytes,
        integration_head: str,
        head: str,
        count: int,
        content: bool | None,
    ) -> None:
        """Retain a complete answer, evicting the least recently used if full."""
        key = (anchor, history, integration_head, head)
        self._answers[key] = (count, content)
        self._answers.move_to_end(key)
        if len(self._answers) > self._max_entries:
            self._answers.popitem(last=False)


def observe_branches(
    anchors: Sequence[Path],
    *,
    timeout: float = 5,
    git: Git | None = None,
    cache: IntegrationCache | None = None,
) -> BranchObservation:
    """List every local and Remote-Tracking Branch without fetching.

    Independent clones of one repository have their own refs, so the first
    Repository Anchor that answers is authoritative; the others are only
    tried when it cannot be listed. An anchor that failed before the
    authoritative one answered is still surfaced as a warning Diagnostic
    (issue #77 owner decision).

    A Branch checked out in the main Worktree names the path its Observation
    Target has, from the same anchors.
    """
    rooted = _rooted(git, timeout)
    diagnostics: list[Diagnostic] = []
    for anchor in anchors:
        scoped = rooted(anchor)
        known = _anchor_first(anchor, anchors)
        try:
            listed = scoped.records(
                "refs/heads", "refs/remotes", fields=BRANCH_REF_FIELDS
            )
            remotes = remotes_for(scoped, (record[0] for record in listed))
            branches = [
                _at_its_checkout(branch, scoped, known)
                for record in listed
                if (branch := _parse_branch_record(record, remotes)) is not None
            ]
        except GitError as exc:
            diagnostics.append(_branch_diagnostic(anchor, exc.detail))
            continue
        integration_ref = _integration_ref(listed, branches)
        common_dir = git_common_dir(anchor, scoped)
        if integration_ref is not None:
            branches = _observe_integration(
                branches,
                integration_ref,
                anchor,
                scoped,
                diagnostics,
                cache,
                common_dir,
            )
        # ``diagnostics`` keeps the earlier anchors' failures: the answering
        # anchor stays authoritative, but a broken one is worth a warning.
        return BranchObservation(
            branches,
            last_fetch(common_dir),
            diagnostics,
            integration_ref,
            anchor=str(anchor),
        )
    return BranchObservation([], LastFetch(unknown=True), diagnostics)


def _branch_diagnostic(anchor: Path, detail: str) -> Diagnostic:
    return Diagnostic(
        source=f"anchor:{anchor}",
        severity="warning",
        message=f"Cannot list Branches: {detail}",
        code="branch-discovery",
    )


def _at_its_checkout(branch: Branch, git: Git, checkouts: Sequence[Path]) -> Branch:
    """The Branch naming a checkout where Git named a Git directory in its place."""
    listed = branch.checked_out_at
    if listed is None:
        return branch
    checkout = git.main_checkout(listed, *checkouts)
    if checkout == listed:
        return branch
    return branch.model_copy(update={"checked_out_at": checkout})


def _parse_branch_record(
    record: tuple[str, ...], remotes: Sequence[str]
) -> Branch | None:
    """One `for-each-ref` record, or None when it is not a Branch.

    A symbolic alias like origin/HEAD is not one, nor is a ref under
    ``refs/remotes/`` that belongs to none of the configured ``remotes``.
    """
    refname, head, upstream, track, committed_at, worktree_path, symref = record
    if symref:
        return None
    if refname.startswith(LOCAL_REF_PREFIX):
        name = refname.removeprefix(LOCAL_REF_PREFIX)
        remote = None
    else:
        tracked = tracked_branch(refname, remotes)
        if tracked is None:
            return None
        remote, name = tracked.remote, tracked.name
    ahead, behind, gone = (
        _parse_upstream_track(track) if upstream else (None, None, False)
    )
    return Branch(
        refname=refname,
        name=name,
        remote=remote,
        head=head,
        committed_at=utc_timestamp(committed_at),
        upstream=upstream or None,
        ahead=ahead,
        behind=behind,
        upstream_gone=gone,
        checked_out_at=worktree_path or None,
    )


def _integration_ref(
    records: Sequence[tuple[str, ...]], branches: Sequence[Branch]
) -> str | None:
    """Choose origin/HEAD, else the unique local main or master Branch."""
    refnames = {branch.refname for branch in branches}
    origin_head: str | None = None
    for record in records:
        refname, *_other, symref = record
        if refname == ORIGIN_HEAD_REF:
            origin_head = symref or None
            break
    return choose_integration_ref(origin_head, refnames)


def _observe_integration(
    branches: Sequence[Branch],
    integration_ref: str,
    anchor: Path,
    git: Git,
    diagnostics: list[Diagnostic],
    cache: IntegrationCache | None,
    common_dir: Path | None,
) -> list[Branch]:
    """Count each Branch ref's commits not reachable from the integration ref.

    A Git failure here is diagnosed rather than swallowed: a Branch whose
    ``unintegrated_commits`` stays None because Git could not answer must be
    distinguishable from a repository with no Integration Branch at all.
    """
    # Without the history's boundary an answer cannot be told from a stale one,
    # so the cache is neither read nor written.
    history = shallow_boundary(common_dir) if common_dir is not None else None
    integration_head = next(
        branch.head for branch in branches if branch.refname == integration_ref
    )
    try:
        merged = git.records(
            f"--merged={integration_head}",
            "refs/heads",
            "refs/remotes",
            fields=("%(objectname)",),
        )
    except GitError as exc:
        diagnostics.append(
            _integration_diagnostic(
                anchor,
                f"Cannot list Branches merged into {integration_ref}: {exc.detail}",
            )
        )
        return list(branches)
    integrated = {record[0] for record in merged}
    observed: list[Branch] = []
    facts_by_head: dict[str, tuple[int | None, bool | None]] = {}
    for branch in branches:
        if branch.head in integrated:
            facts_by_head[branch.head] = (0, None)
        elif (
            cache is not None
            and history is not None
            and branch.head not in facts_by_head
        ):
            cached = cache.get(anchor, history, integration_head, branch.head)
            if cached is not None:
                facts_by_head[branch.head] = cached
        if branch.head in facts_by_head:
            count, content = facts_by_head[branch.head]
            observed.append(
                branch.model_copy(
                    update={
                        "unintegrated_commits": count,
                        "content_integrated": content,
                    }
                )
            )
            continue
        diagnostic_count = len(diagnostics)
        count = _unintegrated_commit_count(
            anchor,
            integration_head,
            branch.head,
            git,
            diagnostics,
            integration_ref,
            branch.refname,
        )
        # Reachability answers the common case exactly; only retained commits
        # raise the content question ([ADR 0017](../../../docs/adr/0017-observe-branch-integration-by-content-when-commits-are-unreachable.md)).
        content: bool | None = None
        if count:
            try:
                content = assess_content_integration(
                    git,
                    integration_head,
                    branch.head,
                    branch.committed_at,
                    common_dir=common_dir,
                )
            except GitError as exc:
                diagnostics.append(
                    _integration_diagnostic(
                        anchor,
                        f"Cannot compare the content of {branch.refname} with "
                        f"{integration_ref}: {exc.detail}",
                    )
                )
        facts_by_head[branch.head] = (count, content)
        if (
            cache is not None
            and common_dir is not None
            and history is not None
            and count is not None
            and len(diagnostics) == diagnostic_count
            # A fetch may have moved the boundary while Git was answering.
            and shallow_boundary(common_dir) == history
        ):
            cache.put(anchor, history, integration_head, branch.head, count, content)
        observed.append(
            branch.model_copy(
                update={"unintegrated_commits": count, "content_integrated": content}
            )
        )
    return observed


# A squash commit is committed after the Branch's last commit; the slack
# absorbs clock skew between the committing hosts.
SQUASH_SCAN_SLACK = timedelta(days=1)


def assess_content_integration(
    git: Git,
    integration_ref: str,
    branch_ref: str,
    committed_at: str | None,
    *,
    common_dir: Path | None = None,
) -> bool:
    """Tell whether the Integration Branch already holds the Branch's content.

    Git answers from what it holds, without a fetch. A clean merge of the Branch into
    the Integration Branch's tip that would change its tree is work that never
    landed. Otherwise the squash commit is looked for: a first-parent commit
    of the Integration Branch, committed after the Branch's last commit and
    touching every path the Branch changed, whose tree is exactly what merging
    the Branch onto its parent produces. Where none is found, a tip merge that
    changes nothing is not enough, since the Branch may have undone some of
    what landed: replaying the Branch from each of its own commits must change
    nothing either. The undos this still misses are listed in
    [ADR 0222](../../../docs/adr/0222-read-a-landed-branch-that-later-undid-work-as-unintegrated.md).

    A Branch that changes nothing against its merge base, or shares no history
    with the Integration Branch and so has no merge base, such as
    ``gh-pages``, has no content to find and is ``False``, as is content these
    facts cannot find; none of them means it is absent from history. Where Git
    cannot answer, as when a partial clone lacks an object, this raises.

    ``common_dir`` is the Repository's :func:`git_common_dir`. Git is asked for
    it where the caller does not know it.
    """
    integration_tree = git.text("rev-parse", f"{integration_ref}^{{tree}}")
    # Asked first because ``merge-tree`` refuses unrelated histories, which
    # would read as Git failing to answer for a Branch that simply has none.
    base = merge_base(git, integration_ref, branch_ref)
    if base is None:
        return False
    if common_dir is None:
        common_dir = git.root / git.text("rev-parse", "--git-common-dir")
    merged_tree = _merge_tree(git, common_dir, integration_ref, branch_ref)
    if merged_tree is not None and merged_tree != integration_tree:
        return False
    # Not ``text``, which would strip a space that starts the first path.
    args = ("diff", "--name-only", "--no-renames", "-z", base, branch_ref)
    with nonzero_exit_fails(GitError):
        changed = git.run(*args)
    if changed.returncode != 0:
        raise GitError(
            args,
            git.root,
            returncode=changed.returncode,
            detail=changed.stderr.strip() or "diff failed",
        )
    paths = {path for path in changed.stdout.split("\0") if path}
    if not paths:
        return False
    if _squash_commit_exists(
        git, common_dir, integration_ref, branch_ref, base, paths, committed_at
    ):
        return True
    if merged_tree is None:
        return False
    return _replays_unchanged(
        git, common_dir, integration_ref, branch_ref, integration_tree
    )


def merge_base(git: Git, integration_ref: str, branch_ref: str) -> str | None:
    """The best common ancestor of the two refs; None when they share no history.

    ``merge-base`` answers that there is no common ancestor with exit 1 and
    no output; any other non-zero exit is Git failing to answer and raises.
    """
    args = ("merge-base", integration_ref, branch_ref)
    with nonzero_exit_fails(GitError, answers=(1,)):
        result = git.run(*args)
    base = result.stdout.strip()
    if result.returncode == 0 and base:
        return base
    if result.returncode == 1 and not base:
        return None
    raise GitError(args, git.root, detail=result.stderr.strip() or "merge-base failed")


# Git's exit for a usage error, an option it does not know included.
_USAGE_ERROR = 129


def _merge_tree(
    git: Git, common_dir: Path, onto: str, branch_ref: str, *, base: str | None = None
) -> str | None:
    """The tree merging ``branch_ref`` onto ``onto`` yields; None on conflict.

    The tree itself is not kept: Git writes the merge's objects to a temporary
    directory, never to the Repository, and a merge that has nowhere else to
    write them raises
    ([ADR 0285](../../../docs/adr/0285-write-a-comparison-merges-objects-to-a-temporary-directory.md)).

    ``merge-tree`` answers a conflict with exit 1 and the tree it got to. It
    also exits 1, with no tree, where it cannot read a commit it was given.
    That and any other non-zero exit raises, though the command's span, which
    sees only the exit, takes every 1 for an answer. ``base`` replaces the merge base
    Git would find, which needs Git 2.40. An older one refuses the option with a
    usage error, which raises too, for the caller to tell apart by its exit, but
    is not counted as a failed command.
    """
    named = () if base is None else (f"--merge-base={base}",)
    args = ("merge-tree", "--write-tree", "--no-messages", *named, onto, branch_ref)
    answers = (1,) if base is None else (1, _USAGE_ERROR)
    with nonzero_exit_fails(GitError, answers=answers):
        try:
            with scratch_objects(common_dir) as environment:
                result = git.run(*args, environment=environment)
        except OSError as exc:
            raise GitError(args, git.root, detail=str(exc)) from exc
    tree = result.stdout.split("\n", 1)[0].strip()
    if tree and result.returncode == 0:
        return tree
    if tree and result.returncode == 1:
        return None
    raise GitError(
        args,
        git.root,
        returncode=result.returncode,
        detail=result.stderr.strip() or "merge-tree failed",
    )


def _replays_unchanged(
    git: Git,
    common_dir: Path,
    integration_ref: str,
    branch_ref: str,
    integration_tree: str,
) -> bool:
    """Whether what the Branch did after each of its own commits has landed.

    The tip merge compares the Branch with its merge base, so it cannot see a
    commit that put something back as it was there. Merging from an earlier
    commit of the Branch instead replays what came after that commit, an undo
    included. A conflict is not known to be landed, so it answers ``False``.

    Before Git 2.40 no merge can start from a named commit, and the tip merge
    that brought the question here stands: ``True``.
    """
    listed = git.text("rev-list", f"{integration_ref}..{branch_ref}")
    # The tip is listed first, and replays nothing.
    for commit in listed.split()[1:]:
        try:
            replayed = _merge_tree(
                git, common_dir, integration_ref, branch_ref, base=commit
            )
        except GitError as exc:
            if exc.returncode == _USAGE_ERROR:
                return True
            raise
        if replayed != integration_tree:
            return False
    return True


def _squash_commit_exists(
    git: Git,
    common_dir: Path,
    integration_ref: str,
    branch_ref: str,
    base: str,
    paths: set[str],
    committed_at: str | None,
) -> bool:
    since = _since_argument(committed_at)
    listing = git.text(
        "log",
        "--first-parent",
        # A squash commit has a parent to merge onto. A root commit, or one
        # where a shallow clone's history stops, has none.
        "--min-parents=1",
        # ``log.showSignature`` would print a line before a signed commit's.
        "--no-show-signature",
        # A path never starts with "/", so that marks a commit.
        "--format=/%H",
        "--name-only",
        "--no-renames",
        "-z",
        *since,
        f"{base}..{integration_ref}",
    )
    for commit, touched in _commits_with_paths(listing):
        if not paths <= touched:
            continue
        squashed = _merge_tree(git, common_dir, f"{commit}^", branch_ref)
        if squashed is None:
            continue
        if squashed == git.text("rev-parse", f"{commit}^{{tree}}"):
            return True
    return False


def _since_argument(committed_at: str | None) -> tuple[str, ...]:
    if not committed_at:
        return ()
    try:
        moment = datetime.fromisoformat(committed_at.replace("Z", "+00:00"))
    except ValueError:
        return ()
    return (f"--since={(moment - SQUASH_SCAN_SLACK).isoformat()}",)


def _commits_with_paths(listing: str) -> list[tuple[str, set[str]]]:
    """Parse ``log -z --format=/%H --name-only`` into (commit, touched paths)."""
    commits: list[tuple[str, set[str]]] = []
    for entry in listing.split("\0"):
        if entry.startswith("/"):
            commits.append((entry[1:], set()))
        elif entry and commits:
            touched = commits[-1][1]
            # Git puts one newline between a commit and its first path.
            touched.add(entry if touched else entry.removeprefix("\n"))
    return commits


def _integration_diagnostic(anchor: Path, message: str) -> Diagnostic:
    return Diagnostic(
        source=f"anchor:{anchor}",
        severity="warning",
        message=message,
        code="branch-integration",
    )


def _unintegrated_commit_count(
    anchor: Path,
    integration_ref: str,
    branch_ref: str,
    git: Git,
    diagnostics: list[Diagnostic],
    integration_label: str,
    branch_label: str,
) -> int | None:
    message = f"Cannot count commits of {branch_label} not on {integration_label}"
    try:
        count = git.count("rev-list", "--count", f"{integration_ref}..{branch_ref}")
    except GitError as exc:
        diagnostics.append(_integration_diagnostic(anchor, f"{message}: {exc.detail}"))
        return None
    if count is None:
        diagnostics.append(_integration_diagnostic(anchor, message))
    return count


def _parse_upstream_track(track: str) -> tuple[int | None, int | None, bool]:
    """``[ahead 1, behind 2]`` → counts; ``[gone]`` → gone; blank → in sync."""
    if "gone" in track:
        return None, None, True
    ahead_match = re.search(r"ahead (\d+)", track)
    behind_match = re.search(r"behind (\d+)", track)
    return (
        int(ahead_match.group(1)) if ahead_match else 0,
        int(behind_match.group(1)) if behind_match else 0,
        False,
    )


def git_common_dir(anchor: Path, git: Git) -> Path | None:
    """The Git directory every Worktree of the Repository shares; None if unknown."""
    try:
        raw = git.maybe("rev-parse", "--git-common-dir")
    except GitError:
        return None
    return anchor / raw if raw else None


def shallow_boundary(common_dir: Path) -> bytes | None:
    """Where a shallow clone's history stops; empty for a full one, None if unknown.

    Git keeps the commits whose parents it lacks in ``shallow``, and removes
    the file when the history is complete.
    """
    try:
        return (common_dir / "shallow").read_bytes()
    except FileNotFoundError:
        return b""
    except OSError:
        return None


def _names_a_source(record: bytes) -> bool:
    """Whether any line of a ``FETCH_HEAD`` names a source other than ``.``.

    A line ends with its source: ``branch 'main' of .``, or the source alone
    after the tabs where ``HEAD`` was fetched. ``git fetch .`` contacts nothing.
    """
    return any(not line.endswith((b" of .", b"\t.")) for line in record.splitlines())


def last_fetch(common_dir: Path | None) -> LastFetch:
    """When the Repository last fetched, by its newest ``FETCH_HEAD`` that has content.

    Each checkout has its own record, though all share the Remote-Tracking
    Branches. Git empties a checkout's record when a fetch starts there and
    writes what arrived, so an empty one is most often a fetch that failed.
    One that names no source but the Repository itself fetched nothing either.
    The time of neither is the answer, and the time it replaced is gone
    ([ADR 0284](../../../docs/adr/0284-date-the-last-fetch-by-the-newest-record-with-content-in-any-checkout.md)).
    """
    if common_dir is None:
        return LastFetch(unknown=True)
    unknown = False
    linked: list[Path] = []
    try:
        linked = list((common_dir / "worktrees").iterdir())
    except FileNotFoundError:
        pass
    except OSError:
        unknown = True
    newest: float | None = None
    for git_dir in (common_dir, *linked):
        try:
            path = git_dir / "FETCH_HEAD"
            # Dated before it is read: a fetch that starts in between empties it.
            modified = path.stat().st_mtime
            record = path.read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            unknown = True
            continue
        if not _names_a_source(record):
            unknown = True
        elif newest is None or modified > newest:
            newest = modified
    if newest is None:
        return LastFetch(unknown=unknown)
    return LastFetch(
        datetime.fromtimestamp(newest, tz=UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )

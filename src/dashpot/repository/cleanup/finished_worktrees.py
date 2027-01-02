"""List the Finished Worktrees of a Project, and remove the confirmed ones in turn.

A Finished Worktree is told by ``finished.py`` alone; nothing here defines
one or loosens a condition. The list is one preview over ordinary Worktree
Cleanup previews, and each removal is an ordinary Cleanup of one Worktree,
held to being finished before each step. So one confirmation reaches exactly
what was listed, a Worktree that changed is left in place, and the others go
on (ADR 0214).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, NoReturn

from ...core.errors import failure_text
from ...core.git import Git, GitError
from ...core.text import counted
from ...core.worktree_paths import worktree_paths, worktree_root
from ...issues.merged_pull_requests import (
    MergedPullRequest,
    MergedPullRequestError,
    MergeLookupError,
    MergeQuestion,
)
from ...sessions import working_directories
from ...sessions.processes import ProcessLookup, host_process_lookup
from ...sessions.working_directories import ProcessScan
from .assessment import assess_worktree
from .finished import FinishedCheck, answer_together, holding, unmet_reasons
from .obstacles import locate_worktree
from .override import worktree_target
from .perform import (
    CHANGED_SINCE_PREVIEW,
    CleanupConfirmation,
    CleanupReport,
    Vacate,
    perform_cleanup,
    result_lines,
)
from .preview import inspect_cleanup
from .selection import default_choices
from .targets import (
    CleanupBlocker,
    CleanupError,
    CleanupPreview,
    FinishedVerdict,
    WorktreeCleanupRequest,
)


@dataclass(frozen=True, slots=True)
class FinishedWorktree:
    """One Finished Worktree on the list, with exactly what confirming it covers.

    ``selected`` is the Worktree and the Branches a Cleanup of it alone starts
    with (ADR 0054). ``preview`` holds its ignored paths, which go with it.
    """

    request: WorktreeCleanupRequest
    preview: CleanupPreview
    selected: tuple[str, ...]

    @property
    def path(self) -> str:
        return self.preview.subject


@dataclass(frozen=True, slots=True)
class UnfinishedWorktree:
    """A linked Worktree the list leaves out, and what is not known to hold of it.

    ``reasons`` leaves out what keeps every Worktree of its Repository from
    being finished, which the list says once in its ``notes``.
    """

    path: str
    reasons: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FinishedWorktreeList:
    """The Finished Worktrees of one Project, and why any other is not among them.

    ``notes`` is what holds of the whole list, such as why it is empty.
    ``unfetched`` counts the Worktrees left out only until the merge of their
    Pull Request is fetched.
    """

    worktrees: tuple[FinishedWorktree, ...] = ()
    left_out: tuple[UnfinishedWorktree, ...] = ()
    notes: tuple[str, ...] = ()
    unfetched: int = 0


# ``removed``: the Worktree and every Branch confirmed with it are gone;
# ``incomplete``: some of them went, or Git did not say whether they did;
# ``skipped``: it changed or was refused, and nothing of it was removed;
# ``not-attempted``: the removals ended before its turn.
RemovalOutcome = Literal["removed", "incomplete", "skipped", "not-attempted"]


@dataclass(frozen=True, slots=True)
class WorktreeRemoval:
    """What became of one confirmed Worktree, with its Cleanup's report if it ran."""

    path: str
    outcome: RemovalOutcome
    detail: str = ""
    report: CleanupReport | None = None


def list_finished_worktrees(
    anchors: Sequence[Path],
    *,
    finished: FinishedCheck,
    lookup: ProcessLookup = host_process_lookup,
    protected: Sequence[Path] = (),
    timeout: float = 10,
    git: Git | None = None,
    scan: ProcessScan | None = None,
) -> FinishedWorktreeList:
    """Preview removing every Finished Worktree of the Repositories at ``anchors``.

    Every linked Worktree is held to each condition on this host first, and
    GitHub is asked once, about all of those that pass. Each is then previewed
    as a Cleanup of it alone would be, so one that changed meanwhile is left
    out. Nothing is asked for a command that may be an agent's.
    """
    doubt = finished.doubt()
    if doubt is not None:
        return FinishedWorktreeList(
            notes=(
                "Only a person may remove finished Worktrees together, and this "
                f"dashboard may be an agent's: {doubt}.",
            )
        )
    # One reading of the host serves the whole list; a removal reads it again.
    observed = (scan or working_directories.host_working_directories)()
    listing = _Listing(
        finished=finished,
        lookup=lookup,
        protected=tuple(protected),
        timeout=timeout,
        scan=lambda: observed,
    )
    adapter = git if git is not None or not anchors else Git(anchors[0], timeout)
    if adapter is not None:
        for anchor, linked in listing.repositories(anchors, adapter):
            listing.add(anchor, linked, adapter.at(anchor))
    return listing.result()


class _Listing:
    """Collect the list of one Project, one Repository at a time."""

    def __init__(
        self,
        *,
        finished: FinishedCheck,
        lookup: ProcessLookup,
        protected: tuple[Path, ...],
        timeout: float,
        scan: ProcessScan,
    ) -> None:
        self.finished = finished
        self.lookup = lookup
        self.protected = protected
        self.timeout = timeout
        self.scan = scan
        self.worktrees: list[FinishedWorktree] = []
        self.left_out: list[UnfinishedWorktree] = []
        # Ordered, and each said once however many Worktrees it holds of.
        self.notes: dict[str, None] = {}
        self.unfetched = 0

    def result(self) -> FinishedWorktreeList:
        return FinishedWorktreeList(
            tuple(self.worktrees),
            tuple(sorted(self.left_out, key=lambda one: one.path)),
            tuple(self.notes),
            self.unfetched,
        )

    def repositories(
        self, anchors: Sequence[Path], git: Git
    ) -> Iterator[tuple[Path, list[Path]]]:
        """Each Repository once, by an anchor in it, with its linked Worktrees."""
        seen: set[Path] = set()
        for anchor in anchors:
            try:
                root = worktree_root(anchor, git)
                worktrees = worktree_paths(
                    git.at(root).worktree_records(root, *self.protected)
                )
            except GitError as exc:
                self.notes[
                    f"The Worktrees at {anchor} could not be listed: {exc.detail}."
                ] = None
                continue
            if seen.isdisjoint(worktrees):
                yield root, worktrees
            seen.update(worktrees)

    def add(self, anchor: Path, worktrees: Sequence[Path], git: Git) -> None:
        """Hold each linked Worktree to every condition, asking GitHub once."""
        asked: list[tuple[WorktreeCleanupRequest, MergeQuestion]] = []
        for path in worktrees:
            request = WorktreeCleanupRequest(anchor, path)
            try:
                question = self.question(request, git)
            except (CleanupError, GitError) as exc:
                self.leave_out(path, _told(exc))
                continue
            if question is not None:
                asked.append((request, question))
        answers = answer_together(
            self.finished, anchor, [question for _request, question in asked]
        )
        unanswered: list[str] = []
        for request, question in asked:
            answer = answers[question]
            if isinstance(answer, MergedPullRequest):
                self.preview(request, question, answer, git)
            elif isinstance(answer, MergeLookupError):
                unanswered.append(answer.reason)
            else:
                self.leave_out(request.path, str(answer))
        if unanswered:
            self.notes[
                "Whether their Pull Requests merged could not be read, so "
                f"{counted(len(unanswered), 'Worktree')} that may be finished "
                f"{'is' if len(unanswered) == 1 else 'are'} not listed: "
                f"{unanswered[0].rstrip('.')}."
            ] = None

    def question(
        self, request: WorktreeCleanupRequest, git: Git
    ) -> MergeQuestion | None:
        """What to ask GitHub about a Worktree, or None when it is left out unasked.

        The definition asks only once every condition on this host holds, so
        what it asks is kept for one request about every such Worktree.
        """
        asked: list[MergeQuestion] = []

        def keep(_root: Path, *, branch: str, base: str, head: str) -> NoReturn:
            asked.append(MergeQuestion(branch, base, head))
            raise MergedPullRequestError("GitHub is asked about them all together")

        located = locate_worktree(
            request.current,
            request.path,
            checkouts=self.protected,
            timeout=self.timeout,
            git=git,
        )
        if located.role == "main":
            return None
        assessment = assess_worktree(
            located,
            lookup=self.lookup,
            protected=self.protected,
            scan=self.scan,
            finished=FinishedCheck(keep, _a_person, required=True),
        )
        if asked:
            return asked[0]
        if assessment.finished is not None:
            self.leave_out_unmet(request.path, assessment.finished, assessment.blockers)
        return None

    def preview(
        self,
        request: WorktreeCleanupRequest,
        question: MergeQuestion,
        answer: MergedPullRequest,
        git: Git,
    ) -> None:
        """Preview a Worktree whose Pull Request merged, and list it if it is finished."""
        try:
            preview = inspect_cleanup(
                request,
                lookup=self.lookup,
                protected=self.protected,
                timeout=self.timeout,
                git=git,
                scan=self.scan,
                finished=FinishedCheck(
                    holding(answer, question.branch), _a_person, required=True
                ),
            )
        except (CleanupError, GitError) as exc:
            self.leave_out(request.path, _told(exc))
            return
        verdict, worktree = preview.finished, worktree_target(preview)
        if verdict is None or worktree is None:  # pragma: no cover - always given.
            return
        if verdict.finished and worktree.available:
            self.worktrees.append(
                FinishedWorktree(
                    request, preview, (worktree.identity, *default_choices(preview))
                )
            )
            return
        self.unfetched += verdict.landing == "missing"
        self.leave_out_unmet(request.path, verdict, worktree.blockers)

    def leave_out_unmet(
        self,
        path: Path,
        verdict: FinishedVerdict,
        blockers: Sequence[CleanupBlocker],
    ) -> None:
        """Leave a Worktree out for what is its own, and say the rest once."""
        for unmet in verdict.unmet:
            if unmet.everywhere:
                self.notes[
                    "No Worktree of this Repository is known to be finished: "
                    f"{unmet.reason.rstrip('.')}."
                ] = None
        self.leave_out(
            path,
            # An unknown main checkout, or a hook store that cannot be listed,
            # holds the whole Repository, and is said above. The Worktree's
            # own check gives the repair.
            *_obstacles(
                [
                    one
                    for one in blockers
                    if one.kind not in {"checkout-unknown", "hook-store"}
                ]
            ),
            # Its reason only names the kinds of the obstacles above.
            *(
                one.reason
                for one in verdict.unmet
                if not one.everywhere and one.condition != "unobstructed"
            ),
        )

    def leave_out(self, path: Path, *reasons: str) -> None:
        self.left_out.append(UnfinishedWorktree(str(path), reasons))


def _a_person() -> None:
    """Doubt nobody: who asks was settled before the first Worktree was looked at."""


def _obstacles(blockers: Sequence[CleanupBlocker]) -> list[str]:
    """What blocks a Worktree besides listed sub-agents, which never do here."""
    return [
        f"{blocker.kind}: {blocker.detail}"
        for blocker in blockers
        if blocker.kind != "sub-agent"
    ]


def _told(exc: CleanupError | GitError) -> str:
    return exc.detail if isinstance(exc, GitError) else str(exc)


def remove_finished_worktrees(
    confirmed: Sequence[FinishedWorktree],
    *,
    finished: FinishedCheck,
    lookup: ProcessLookup = host_process_lookup,
    protected: Sequence[Path] = (),
    timeout: float = 10,
    git: Git | None = None,
    scan: ProcessScan | None = None,
    stopping: Callable[[], bool] = lambda: False,
    progress: Callable[[WorktreeRemoval], None] = lambda _removal: None,
    vacated: Vacate = nullcontext,
) -> tuple[WorktreeRemoval, ...]:
    """Remove each confirmed Worktree in turn, and say what became of every one.

    Each is a Cleanup of its own: it is inspected again, GitHub is asked once
    more, and anything that differs from what was listed leaves it in place.
    Being finished is checked again before each step up to its removal. The
    others go on, except once GitHub cannot be asked, ``stopping`` says to
    end, or a removal fails in a way no Cleanup reports: the rest are then
    left in place. A Worktree is never left between two of its steps for
    ``stopping``. ``progress`` is given each outcome as it is known, and each
    Worktree is removed inside ``vacated``, as a single Cleanup removes it.
    """
    removals: list[WorktreeRemoval] = []
    halted: str | None = None
    for worktree in confirmed:
        if halted is None and stopping():
            halted = "the removals were stopped before its turn"
        if halted is not None:
            removal = WorktreeRemoval(worktree.path, "not-attempted", halted)
        else:
            removal, halted = _remove(
                worktree,
                finished=finished,
                lookup=lookup,
                protected=protected,
                timeout=timeout,
                git=git,
                scan=scan,
                vacated=vacated,
            )
        removals.append(removal)
        progress(removal)
    return tuple(removals)


def _remove(
    worktree: FinishedWorktree,
    *,
    finished: FinishedCheck,
    lookup: ProcessLookup,
    protected: Sequence[Path],
    timeout: float,
    git: Git | None,
    scan: ProcessScan | None,
    vacated: Vacate,
) -> tuple[WorktreeRemoval, str | None]:
    """Remove one Worktree; the second value is why the rest must not be tried."""
    unasked: list[MergeLookupError] = []

    def merged(
        root: Path, /, *, branch: str, base: str, head: str
    ) -> MergedPullRequest:
        try:
            return finished.merged(root, branch=branch, base=base, head=head)
        except MergeLookupError as exc:
            unasked.append(exc)
            raise

    path = worktree.path
    try:
        report = perform_cleanup(
            CleanupConfirmation(
                worktree.request,
                worktree.preview.fingerprint,
                worktree.selected,
                # The list shows each Worktree's ignored paths, so confirming
                # it acknowledges them as a single Cleanup does (ADR 0054).
                delete_ignored=True,
            ),
            lookup=lookup,
            protected=protected,
            timeout=timeout,
            git=git,
            scan=scan,
            finished=replace(finished, merged=merged, required=True),
            vacated=vacated,
        )
    except (CleanupError, GitError) as exc:
        return WorktreeRemoval(path, "skipped", _told(exc)), None
    except Exception as exc:  # Whatever fails, the outcomes so far are reported.
        failure = failure_text(exc)
        return (
            WorktreeRemoval(
                path,
                "incomplete",
                f"its removal failed: {failure}; check with: git worktree list",
            ),
            "the removal before it failed",
        )
    if unasked:
        reason = f"GitHub could not be asked again: {unasked[0].reason}"
        return WorktreeRemoval(path, "not-attempted", reason, report), reason
    if not report.performed:
        detail = (
            _change(worktree.preview, report.preview)
            if report.changed
            else "; ".join(report.refusals)
        )
        return WorktreeRemoval(path, "skipped", detail, report), None
    if report.succeeded:
        return WorktreeRemoval(path, "removed", "", report), None
    # A Branch already absent before its step was not removed by this.
    touched = any(result.outcome in {"deleted", "unknown"} for result in report.results)
    held = next(
        result for result in report.results if result.outcome in {"refused", "unknown"}
    )
    return (
        WorktreeRemoval(
            path,
            "incomplete" if touched else "skipped",
            f"{held.label}: {held.detail}",
            report,
        ),
        None,
    )


def _change(listed: CleanupPreview, now: CleanupPreview) -> str:
    """Say what differs between a Worktree as listed and as it is now."""
    if now.person_doubt is not None:
        return f"this dashboard may be an agent's: {now.person_doubt}"
    before, after = worktree_target(listed), worktree_target(now)
    if (
        before is None or after is None
    ):  # pragma: no cover - a Worktree's always has one.
        return CHANGED_SINCE_PREVIEW
    if held := _obstacles(after.blockers):
        return "; ".join(held)
    if now.finished is not None and not now.finished.finished:
        return unmet_reasons(now.finished)
    if (before.expected, before.ref) != (after.expected, after.ref):
        return "another commit or Branch is checked out in it than was listed"
    added = [path for path in now.ignored if path not in listed.ignored]
    if added:
        return (
            f"{counted(len(added), 'ignored path')} inside it that the list did "
            f"not show: {', '.join(added)}"
        )
    if now.ignored != listed.ignored:
        return "some of the ignored paths listed with it are gone"
    return "what can be deleted of its Branches differs from what was listed"


def removal_summary(removals: Sequence[WorktreeRemoval]) -> str:
    """Count the outcomes in one line."""
    count = {
        outcome: sum(one.outcome == outcome for one in removals)
        for outcome in ("removed", "incomplete", "skipped", "not-attempted")
    }
    parts = [f"Removed {count['removed']} of {counted(len(removals), 'Worktree')}"]
    if count["incomplete"]:
        parts.append(f"{count['incomplete']} only in part")
    if count["skipped"]:
        parts.append(f"{count['skipped']} skipped")
    if count["not-attempted"]:
        parts.append(f"{count['not-attempted']} not attempted")
    return ", ".join(parts)


_OUTCOME_WORDS: dict[RemovalOutcome, str] = {
    "removed": "removed",
    "incomplete": "in part",
    "skipped": "skipped",
    "not-attempted": "left",
}


def describe_removal(removal: WorktreeRemoval) -> list[str]:
    """Render what became of one Worktree as lines for a person."""
    lines = [f"{_OUTCOME_WORDS[removal.outcome]:<9}{removal.path}"]
    if removal.detail:
        lines.append(f"    {removal.detail}")
    report = removal.report
    if report is None or not report.performed:
        return lines
    lines.extend(result_lines(report))
    return lines


def describe_removals(removals: Sequence[WorktreeRemoval]) -> list[str]:
    """Render every outcome as lines for a person: the counts, then each Worktree."""
    return [
        f"{removal_summary(removals)}.",
        *(line for removal in removals for line in describe_removal(removal)),
    ]

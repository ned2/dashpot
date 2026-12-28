"""Validate the Issue Bindings of observed Agent Runs against the Issues."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from ..core.diagnostics import Diagnostic
from ..core.issue_profile import IssueProfile
from ..core.model import AgentRun, ProjectObservation


@dataclass(frozen=True, slots=True)
class IssueBindingResult:
    """Validated Issue Bindings; the caller keeps its own Agent Runs."""

    issue_runs: Mapping[str, tuple[str, ...]]
    diagnostics: tuple[Diagnostic, ...]


def bind_issue_runs(
    projects: Sequence[ProjectObservation],
    runs: Sequence[AgentRun],
) -> IssueBindingResult:
    """Validate Work Store Issue Bindings against the observed Issue universe.

    Dashpot observes one Project at a time (ADR 0004), so the observed
    Issues hold each Issue Identity at most once; duplicates are not checked.
    """
    issues_by_id: dict[str, IssueProfile] = {}
    status_by_project: dict[str, str] = {}
    for project in projects:
        status_by_project[project.project_id] = project.status
        if project.snapshot is None:
            continue
        for issue in project.snapshot.issues:
            issues_by_id[issue.id] = issue

    issue_runs: dict[str, list[str]] = {issue_id: [] for issue_id in issues_by_id}
    diagnostics: list[Diagnostic] = []
    for run in runs:
        if not run.issue_id:
            continue
        issue = issues_by_id.get(run.issue_id)
        if issue is not None:
            issue_runs[run.issue_id].append(run.id)
            if run.issue_reference_hint and issue.reference != run.issue_reference_hint:
                diagnostics.append(
                    Diagnostic(
                        source=run.id,
                        severity="warning",
                        message=f"Issue reference hint {run.issue_reference_hint!r} "
                        "no longer matches the bound Issue's current Reference",
                        code="agent-issue-hint-stale",
                    )
                )
        elif _resolution_deferred(run, status_by_project):
            diagnostics.append(
                Diagnostic(
                    source=run.id,
                    severity="warning",
                    message=f"Cannot validate bound Issue Identity {run.issue_id} "
                    "while the Project's Issue Source is not fresh",
                    code="agent-issue-resolution-deferred",
                )
            )
        else:
            diagnostics.append(
                Diagnostic(
                    source=run.id,
                    severity="warning",
                    message=f"Bound Issue Identity {run.issue_id} was not observed",
                    code="agent-issue-binding-unobserved",
                )
            )
    return IssueBindingResult(
        issue_runs={
            issue_id: tuple(run_ids) for issue_id, run_ids in issue_runs.items()
        },
        diagnostics=tuple(diagnostics),
    )


def _resolution_deferred(run: AgentRun, status_by_project: dict[str, str]) -> bool:
    """Whether the run's own Project cannot yet vouch for its Issue Binding.

    An Issue Binding names an Issue in the Project the run is observed under,
    so only that Project's Issue Source needs to be fresh before its absence
    means anything. A run observed under no known Project falls back to the
    freshness of every source.
    """
    status = status_by_project.get(run.observation_project_id)
    if status is None:
        return any(status != "fresh" for status in status_by_project.values())
    return status != "fresh"

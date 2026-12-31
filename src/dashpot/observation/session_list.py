"""The Sessions pane read model: every active Agent Session, once.

An Agent Session is observed as one `AgentRun` record whether it came from a
hook record, a Work Store record, or both correlated by process; the
observer has already made that join, so each record here is one row. The
optional active Issue work is a relationship on the row (the Work Store is
the sole authority for it), never a second row.

A Lead's row carries a Worker's row for each Worker its Agent Run assigned to
an Issue. That row is no Agent Session: it claims no Agent Run, no Issue
Binding and no observed Location, and nothing counts it as a session.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..core.assigned_worker import AssignedWorker
from ..core.issue_profile import IssueProfile
from ..core.model import (
    AgentRun,
    LinkedPullRequest,
    ProjectObservation,
    SessionActivity,
)
from ..sessions.harnesses import adapter
from ..sessions.session_exits import resume_template
from .issue_list import row_key
from .list_result import ListResult

SESSION_STATE_ORDER: dict[SessionActivity, int] = {
    # An asking session is as much at work as a running one, and it alone needs
    # a person before it can go on (ADR 0219).
    "asking": 0,
    "running": 1,
    "waiting": 2,
    "orphaned": 3,
    "unknown": 4,
}
OUTSIDE_PROJECT_TEXT = "outside Project"
UNBOUND_ISSUE_TEXT = "no active Issue work"


@dataclass(frozen=True, slots=True)
class WorkerListRow:
    """One Worker a Lead assigned to an Issue, listed under its Lead's row.

    It lasts as long as the Worker Assignment, whatever the Worker is doing.
    ``lead_key`` is the Lead's row and ``project`` the Lead's Project;
    ``last`` says no other Worker of that Lead follows. ``pull_request`` is
    the one to show of those linked to the Issue, which need not be the
    Worker's own. ``asks_reported`` says whether the harness would tell that
    this Worker asks a person (ADR 0249).
    """

    key: str
    lead_key: str
    worker: AssignedWorker
    project: ProjectObservation | None
    issue: IssueProfile | None
    pull_request: LinkedPullRequest | None
    asks_reported: bool
    last: bool

    @property
    def asking(self) -> bool:
        """Whether the Worker is known to wait on a person."""
        return self.worker.state == "asking"

    @property
    def asking_unknown(self) -> bool:
        """Whether the Worker may be waiting on a person and nothing says so.

        A Worker nothing lists is not known to work, so it is not one.
        """
        return self.worker.state == "unknown" or (
            self.worker.state == "running" and not self.asks_reported
        )


@dataclass(frozen=True, slots=True)
class SessionListRow:
    """One active Agent Session with its Project and any bound Issue joined.

    ``workers`` are the rows of the Workers its Agent Run assigned, in the
    order they were assigned.
    """

    key: str
    session: AgentRun
    project: ProjectObservation | None
    issue: IssueProfile | None = None
    workers: tuple[WorkerListRow, ...] = ()

    @property
    def bound_issue_id(self) -> str | None:
        if self.issue is not None:
            return self.issue.id
        return self.session.issue_id


def query_indexed_session_list(
    *,
    projects: Mapping[str, ProjectObservation],
    issues: Mapping[tuple[str, str], IssueProfile],
    agent_runs: Mapping[str, AgentRun],
    issue_runs: Mapping[str, Sequence[str]],
    linked_pull_requests: Mapping[tuple[str, str], Sequence[LinkedPullRequest]],
) -> ListResult[SessionListRow]:
    """Join each Agent Session to its Project, its Issue and its Workers."""
    # Accepted bindings win over the record's own hint so the pane agrees
    # with the Issue table about which Issue a session is working on.
    bound_issue_by_run = {
        run_id: issue_id
        for issue_id, run_ids in issue_runs.items()
        for run_id in run_ids
    }
    identities = Counter(
        (run.harness, run.session_id)
        for run in agent_runs.values()
        if run.session_id is not None
    )
    rows = []
    for run in agent_runs.values():
        project = projects.get(run.observation_project_id)
        issue_id = bound_issue_by_run.get(run.id, run.issue_id)
        issue = (
            issues.get((run.observation_project_id, issue_id))
            if issue_id is not None
            else None
        )
        # Agent Runs change on Issue work switches; the enclosing conversation
        # keeps its cursor. Conflicting records still need separately visible rows.
        key = (
            row_key("session", run.harness, run.session_id)
            if run.session_id is not None
            and identities[run.harness, run.session_id] == 1
            else row_key("session", run.id)
        )
        workers = tuple(
            WorkerListRow(
                key=row_key("worker", key, worker.worker_id),
                lead_key=key,
                worker=worker,
                project=project,
                issue=issues.get((run.observation_project_id, worker.issue_id)),
                pull_request=shown_pull_request(
                    linked_pull_requests.get(
                        (run.observation_project_id, worker.issue_id), ()
                    )
                ),
                asks_reported=adapter(run.harness).tells_worker_asks,
                last=position == len(run.workers),
            )
            for position, worker in enumerate(run.workers, start=1)
        )
        rows.append(SessionListRow(key, run, project, issue, workers))
    rows.sort(key=_sort_key)
    return ListResult(rows=tuple(rows), summary=None)


def listed_rows(
    result: ListResult[SessionListRow],
) -> Iterator[SessionListRow | WorkerListRow]:
    """Each session's row, followed by its Workers' rows."""
    for row in result.rows:
        yield row
        yield from row.workers


def shown_pull_request(
    linked: Sequence[LinkedPullRequest],
) -> LinkedPullRequest | None:
    """The Pull Request a Worker's row shows of those linked to its Issue.

    The newest open one, else the newest merged one. One closed without
    merging is no longer the Issue's work, so it is never shown.
    """
    for state in ("open", "merged"):
        found = [pull for pull in linked if pull.state == state]
        if found:
            return max(found, key=lambda pull: pull.number)
    return None


def _sort_key(row: SessionListRow) -> tuple[int, int, str, str]:
    """State first, then the most recent activity, never a bare identity."""
    session = row.session
    activity = session.last_activity_at
    return (
        SESSION_STATE_ORDER[session.activity],
        0 if activity else 1,
        _descending(activity or ""),
        session.id,
    )


def resume_command(session: AgentRun) -> str | None:
    """The shell command that resumes an Orphaned Agent Run's session, if any.

    The command resumes at the Worktree the run is recorded at, by its
    harness's resume template; a harness without one has no command.
    """
    directory = session.observation_target or session.working_directory
    if not session.orphaned or session.session_id is None or directory is None:
        return None
    template = resume_template(session.harness)
    if template is None:
        return None
    return template.render(session.session_id, directory)


def _descending(value: str) -> str:
    """Invert an ISO-8601 timestamp so an ascending sort lists newest first."""
    return "".join(chr(0x10FFFF - ord(character)) for character in value)


def shows_target(result: ListResult[SessionListRow]) -> bool:
    """Whether TARGET tells the rows apart, or repeats one checkout on each.

    A Project is usually one Worktree, and then the column is the same path
    on every row; it earns its width once the sessions are spread across
    linked Worktrees or independent clones, or once one of them is outside
    the Project, which is a fact and not a path. A Worker's row names its
    declared Worktree there alone.
    """
    if not result.rows:
        return True
    if any(row.project is None or row.workers for row in result.rows):
        return True
    return len({row.session.observation_target for row in result.rows}) > 1


def directory_within_target(
    directory: str | None, target: str | None, *, home: Path | None = None
) -> str:
    """A working directory relative to its Observation Target, or in full."""
    if not directory:
        return "-"
    if target:
        try:
            relative = Path(directory).relative_to(target)
        except ValueError:
            pass
        else:
            return str(relative)
    return abbreviate_path(directory, home=home)


def abbreviate_path(path: str | None, *, home: Path | None = None) -> str:
    """Shorten a path under the home directory to its ``~`` form."""
    if not path:
        return "-"
    root = home if home is not None else Path.home()
    try:
        relative = Path(path).relative_to(root)
    except ValueError:
        return path
    return f"~/{relative}" if str(relative) != "." else "~"

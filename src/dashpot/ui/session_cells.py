"""The Sessions pane's rendered values: its columns, state Glyphs, cells and title.

Everything here turns a queried `SessionListRow`, or the `WorkerListRow` of a
Worker listed under its Lead, into what the pane shows; the query itself lives
in ``session_list``. Each column carries its own Column Description, from which
its header tooltip and Legend section are built.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from rich.text import Text

from ..core.ages import relative_age
from ..core.harness_names import HARNESS_DISPLAY, harness_alternatives
from ..core.model import AgentRun
from ..core.text import counted
from ..observation.list_result import ListResult
from ..observation.session_list import (
    OUTSIDE_PROJECT_TEXT,
    UNBOUND_ISSUE_TEXT,
    SessionListRow,
    WorkerListRow,
    abbreviate_path,
    directory_within_target,
    shows_target,
)
from .glyphs import (
    ACTIVITY_COLUMN_GLYPH,
    ACTIVITY_LEGEND,
    ACTIVITY_WIDTH,
    Glyph,
    activity_glyph_cell,
)
from .list_rows import (
    ListCell,
    ListColumn,
    truncate_end,
    truncate_start,
)

# Long values are clipped so a row stays scannable; the scan-level fact is
# the tail of a path and the head of a branch or title. ISSUE leaves ACTIVITY
# the room to read "waiting on 2 commands 5m" whole on an 80-column terminal.
PATH_LIMIT = 28
BRANCH_LIMIT = 24
ISSUE_LIMIT = 32

WORKER_TEXT = "Worker"
NOT_LISTED_TEXT = "not listed"
WORKER_GLYPH = Glyph("├", "a Worker of the Lead listed above it")
LAST_WORKER_GLYPH = Glyph("└", "the last Worker of the Lead listed above it")
DECLARED_GLYPH = Glyph(
    "⇢", "the Worktree a Lead declared for a Worker, which nothing observed"
)

# What each column shows, said once for the header tooltip and the Legend.
# The pane lists Agent Sessions, so its activity column is the session's own
# state, or on a Worker's row the Worker's, unlike the Worktrees and Branches
# columns that summarize the sessions located on a row and the Issues column
# that summarizes the Agent Runs bound to one.
STATE_DESCRIPTION = (
    "this Agent Session's own state, or a Worker's, observed at turn boundaries "
    "and as a permission ask opens and ends: "
    "asking while a tool call waits for a person to grant it permission, "
    "where its harness reports that, running while a turn is in progress, "
    "waiting while idle between turns, whether for a person or for a "
    "background command, which ACTIVITY tells apart, "
    "unknown when no lifecycle hook has reported it or its liveness "
    "cannot be confirmed, and orphaned when its process is gone without a "
    "graceful end while its Agent Run is still held, which resuming a Claude "
    "Code session continues and work stop --session ends; the pane lists "
    "asking sessions first, then running, then waiting, then orphaned, then "
    "unknown, each by most recent activity; blank for a Worker "
    "not listed"
)
HARNESS_DESCRIPTION = (
    "the harness whose conversation this Agent Session is: "
    f"{harness_alternatives()}; or {WORKER_TEXT} on the row of a Worker that "
    "the session above assigned to an Issue with work assign, which is no "
    "Agent Session of its own, is not counted as one and offers no keys; the "
    "row stays until the assignment ends, and a Sub-agent no Lead assigned "
    "has none"
)
TARGET_DESCRIPTION = (
    "the Observation Target the session is located at, ~-abbreviated and "
    f"clipped from the left past {PATH_LIMIT} characters, or "
    f"{OUTSIDE_PROJECT_TEXT} when the observed Project owns no such Worktree; "
    "the column is dropped while every listed session shares one Target, "
    "none is outside the Project and no Worker is listed, and DIRECTORY then "
    "carries the whole path; on a Worker's row, "
    f"{DECLARED_GLYPH.symbol} and the Worktree its Lead declared for it"
)
BRANCH_DESCRIPTION = (
    "the Branch checked out where the session is located, clipped past "
    f"{BRANCH_LIMIT} characters, or detached when no Branch is; - on a "
    "Worker's row, whose location is not observed"
)
ISSUE_DESCRIPTION = (
    "the Issue the session's active Agent Run is bound to by the Work Store's "
    "accepted Issue Binding, with the number and title the Issue Source "
    "shows for it, or its reference or identity alone while the Issue Source "
    "has not shown that Issue; "
    f"{UNBOUND_ISSUE_TEXT} when the session has not opted in; clipped past "
    f"{ISSUE_LIMIT} characters. A Worktree or Branch named for an Issue is an "
    "Issue Hint, not a binding. On a Worker's row, the Issue its Lead assigned "
    "it to, with the newest open Pull Request linked to that Issue, or the "
    "newest merged one when none is open, whoever opened it"
)
DIRECTORY_DESCRIPTION = (
    "the session's working directory relative to its Observation Target, or "
    "the whole ~-abbreviated path while TARGET is dropped or the directory "
    "lies outside the Target; - when the harness reported none, and on a "
    f"Worker's row; clipped from the left past {PATH_LIMIT} characters"
)
ACTIVITY_DESCRIPTION = (
    "how long the session has been doing what it is doing, observed at turn "
    "boundaries rather than within a turn: running 14m is the current turn's "
    "duration so far, or running alone when the turn's start is unknown, "
    "idle 14m how long it has been quiet since its last observed event, "
    "waiting on command 14m the same for a Claude Code session whose last turn "
    "left a background command running, whose end wakes it with no answer from "
    "a person, and "
    "started 3d ago an Agent Run no hook has observed yet, dated from its "
    "Work Store start; last seen 2h ago when an Orphaned Agent Run's session "
    "was last observed, followed by host restarted when the host has booted "
    "since that session's process started; - when none of those is known. A "
    "Worker's row reads asking 3m while it waits for a person to grant it "
    "permission, working while it or a Sub-agent of its own is at work, with "
    "asks ? where its harness does not say whether it is the one asking, "
    "unknown while the process of the session that lists it cannot be "
    "observed, or only the record of an ended session lists it, and "
    f"{NOT_LISTED_TEXT} while no hook reports it at work, which does not say "
    "that it is done"
)

SESSION_COLUMNS: tuple[ListColumn, ...] = (
    ListColumn(
        "state",
        ACTIVITY_COLUMN_GLYPH.symbol,
        width=ACTIVITY_WIDTH,
        frozen=True,
        description=STATE_DESCRIPTION,
        glyphs=ACTIVITY_LEGEND,
    ),
    ListColumn(
        "harness",
        "HARNESS",
        description=HARNESS_DESCRIPTION,
        glyphs=(WORKER_GLYPH, LAST_WORKER_GLYPH),
    ),
    # What a row works on and how it goes stay in view on a narrow terminal;
    # where it runs is what scrolls out.
    ListColumn("issue", "ISSUE", description=ISSUE_DESCRIPTION),
    ListColumn("activity", "ACTIVITY", description=ACTIVITY_DESCRIPTION),
    ListColumn(
        "target",
        "TARGET",
        description=TARGET_DESCRIPTION,
        glyphs=(DECLARED_GLYPH,),
    ),
    ListColumn("branch", "BRANCH", description=BRANCH_DESCRIPTION),
    ListColumn("directory", "DIRECTORY", description=DIRECTORY_DESCRIPTION),
)


def session_columns(result: ListResult[SessionListRow]) -> tuple[ListColumn, ...]:
    """The pane's columns for this result, without the ones it cannot vary."""
    if shows_target(result):
        return SESSION_COLUMNS
    return tuple(column for column in SESSION_COLUMNS if column.key != "target")


def sessions_summary(rows: Sequence[SessionListRow]) -> str:
    """Count the sessions, their Workers, and the Workers waiting on a person.

    A Worker that may be waiting with nothing to say so counts as unknown,
    so the count of those asking is never read as complete when it is not.
    """
    workers = [worker for row in rows for worker in row.workers]
    counts = [str(len(rows))]
    if workers:
        counts.append(counted(len(workers), WORKER_TEXT))
    asking = sum(worker.asking for worker in workers)
    unknown = sum(worker.asking_unknown for worker in workers)
    waits = [
        f"{count} {word}"
        for count, word in ((asking, "asking"), (unknown, "unknown"))
        if count
    ]
    if waits:
        counts.append(", ".join(waits))
    return " · ".join(counts)


def session_cells(
    row: SessionListRow,
    *,
    dark: bool,
    now: datetime,
    home: Path | None = None,
    target: bool = True,
) -> tuple[ListCell, ...]:
    session = row.session
    return (
        activity_glyph_cell(session.activity, dark=dark),
        HARNESS_DISPLAY[session.harness],
        session_issue_cell(row),
        activity_text(session, now),
        *((session_target_cell(row, home=home),) if target else ()),
        truncate_end(session.branch or "detached", BRANCH_LIMIT),
        # Exactly one column names the Observation Target: with TARGET
        # dropped the directory has to locate itself in full.
        truncate_start(
            directory_within_target(
                session.working_directory, session.observation_target, home=home
            )
            if target
            else abbreviate_path(session.working_directory, home=home),
            PATH_LIMIT,
        ),
    )


def worker_cells(
    row: WorkerListRow, *, dark: bool, now: datetime, home: Path | None = None
) -> tuple[ListCell, ...]:
    """A Worker's row, which claims no Branch and no working directory."""
    glyph = LAST_WORKER_GLYPH if row.last else WORKER_GLYPH
    mark = f"{DECLARED_GLYPH.symbol} "
    return (
        activity_glyph_cell(row.worker.state, dark=dark),
        f"{glyph.symbol} {WORKER_TEXT}",
        worker_issue_text(row),
        worker_activity_text(row, now),
        mark
        + truncate_start(
            abbreviate_path(row.worker.worktree, home=home), PATH_LIMIT - len(mark)
        ),
        "-",
        "-",
    )


def worker_issue_text(row: WorkerListRow) -> str:
    """The assigned Issue and the Pull Request linked to it, by number, then its title."""
    if row.issue is None:
        # Not resolved yet, or not an Issue of this Project's source.
        return truncate_end(row.worker.issue_reference_hint, ISSUE_LIMIT)
    pull = f" PR #{row.pull_request.number}" if row.pull_request else ""
    return truncate_end(f"#{row.issue.number}{pull} {row.issue.title}", ISSUE_LIMIT)


def worker_activity_text(row: WorkerListRow, now: datetime) -> str:
    """What the Lead's hooks report of a Worker, and whether they would report an ask."""
    match row.worker.state:
        case "asking":
            return _asking_text(row.worker.asked_at, now)
        case "running":
            return "working" if row.asks_reported else "working, asks ?"
        case "unknown":
            return "unknown"
        case None:
            return NOT_LISTED_TEXT


def activity_text(session: AgentRun, now: datetime) -> str:
    """How long the run has been doing what it is doing, and which that is.

    A permission ask's age, a running turn's age and an idle session's age are
    different facts that read alike as a bare age, so the cell says which one
    it is. A session that a Background Command's end will wake says that it
    waits on that, not on a person (ADR 0227). A run nothing has observed
    reports when its work began rather than borrowing that timestamp as an
    activity it never saw. An Orphaned Agent Run is not idle: nothing is
    running it, so the cell says when it was last seen.
    """
    if session.orphaned:
        seen = relative_age(session.last_activity_at, now)
        text = f"last seen {seen}" if seen else "ended unobserved"
        return f"{text}, host restarted" if session.host_restarted else text
    if session.state == "asking":
        return _asking_text(session.asked_at, now)
    if session.state == "running":
        elapsed = _elapsed(session.turn_started_at or session.last_activity_at, now)
        return f"running {elapsed}" if elapsed else "running"
    elapsed = _elapsed(session.last_activity_at, now)
    if session.background_commands:
        count = session.background_commands
        waited = "command" if count == 1 else f"{count} commands"
        return f"waiting on {waited}" + (f" {elapsed}" if elapsed else "")
    if elapsed:
        return f"idle {elapsed}"
    started = relative_age(session.started_at, now)
    return f"started {started}" if started else "-"


def _asking_text(asked_at: str | None, now: datetime) -> str:
    """How long an ask has been open, or that one is when its start is unknown."""
    elapsed = _elapsed(asked_at, now)
    return f"asking {elapsed}" if elapsed else "asking"


def _elapsed(timestamp: str | None, now: datetime) -> str | None:
    """An age as a duration: how long it has been, not when it was."""
    age = relative_age(timestamp, now)
    if age is None:
        return None
    return "<1m" if age == "just now" else age.removesuffix(" ago")


def session_target_cell(row: SessionListRow, *, home: Path | None = None) -> ListCell:
    """Where the session is, or an honest marker when that is not the Project."""
    if row.project is None:
        return Text(OUTSIDE_PROJECT_TEXT, style="dim italic")
    return truncate_start(
        abbreviate_path(row.session.observation_target, home=home), PATH_LIMIT
    )


def session_issue_cell(row: SessionListRow) -> ListCell:
    """The bound Issue by number and title, or an intentional unbound value."""
    if row.issue is not None:
        return truncate_end(f"#{row.issue.number} {row.issue.title}", ISSUE_LIMIT)
    if row.bound_issue_id is not None:
        # Bound to an Issue this Project's source has not shown yet.
        return truncate_end(
            row.session.issue_reference_hint or row.bound_issue_id, ISSUE_LIMIT
        )
    return Text(UNBOUND_ISSUE_TEXT, style="dim italic")

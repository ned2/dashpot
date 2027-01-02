"""Each assigned Worker has a row under its Lead in the Sessions pane.

Everything here but the read model's own rules drives the shipped dashboard.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import override
from unittest.mock import Mock

import pytest

import factories
from app_harness import (
    NOW,
    PROJECT_ID,
    SequenceCollector,
    SnapshotQuerySource,
    await_resolved_identities,
    dashboard_app,
    first_load_landed,
    footer_showing,
    issue,
    observation_landed,
    pane_title,
    serve_snapshot,
    settle_screen,
    toasts,
    with_first_project_snapshot,
    workspace_snapshot,
)
from dashpot.core.ages import relative_age
from dashpot.core.assigned_worker import AssignedWorker, WorkerState
from dashpot.core.harness_names import Harness
from dashpot.core.issue_profile import IssueProfile
from dashpot.core.model import (
    AgentRun,
    IssueActivity,
    LinkedPullRequest,
    PullRequestState,
    RunState,
    WorkspaceSnapshot,
)
from dashpot.observation.issue_list import row_key
from dashpot.observation.keys import (
    ObservationKey,
    ObservationOutcome,
    ObservationTicket,
)
from dashpot.observation.observation_store import WorkspaceObservationStore
from dashpot.observation.session_list import (
    WorkerListRow,
    listed_rows,
    shown_pull_request,
)
from dashpot.queries.pages import ResolvedIssue
from dashpot.sessions.harnesses import CLAUDE_CODE, CODEX, OPENCODE
from dashpot.ui.app import DashpotApp
from dashpot.ui.list_pane import ListPane
from dashpot.ui.messages import ObservationFinished
from dashpot.ui.session_cells import sessions_summary, worker_cells
from helpers import required, wait_until

ASKED_AT = "2026-08-25T00:57:00Z"


def worker(
    number: int,
    state: WorkerState | None = "running",
    *,
    name: str | None = None,
    worktree: str | None = None,
    descendants: int = 0,
) -> AssignedWorker:
    """A Worker assigned to Issue ``number``, as its Lead's hooks report it."""
    return AssignedWorker(
        worker_id=name or f"worker-{number}",
        issue_id=f"I_test/repo#{number}",
        issue_reference_hint=f"test/repo#{number}",
        worktree=worktree or f"/wt/issue-{number}",
        assigned_at=NOW,
        state=state,
        asked_at=ASKED_AT if state == "asking" else None,
        listed=state is not None and not descendants,
        descendants=descendants,
    )


def lead(
    run_id: str,
    *workers: AssignedWorker,
    harness: Harness = "opencode",
    state: RunState = "running",
    number: int | None = None,
) -> AgentRun:
    """An Agent Run that leads ``workers``, bound to Issue ``number`` if one is named."""
    run = factories.agent_run(
        run_id,
        PROJECT_ID,
        harness=harness,
        state=state,
        issue_id=None if number is None else f"I_test/repo#{number}",
        target_path="/repo",
        last_activity_at=NOW,
    )
    return run.model_copy(
        update={
            "workers": workers,
            "asked_at": ASKED_AT if state == "asking" else None,
        }
    )


def observed(
    *runs: AgentRun,
    issues: Sequence[IssueProfile] = (),
    pulls: Mapping[int, Sequence[tuple[int, PullRequestState]]] | None = None,
) -> WorkspaceSnapshot:
    """A Workspace holding ``runs``, its Issues linked to Pull Requests by number."""
    return with_first_project_snapshot(
        workspace_snapshot(*issues, runs=list(runs)),
        issue_activity={
            f"I_test/repo#{number}": IssueActivity(
                comment_count=0,
                linked_pull_requests=tuple(
                    LinkedPullRequest(
                        number=pull, url=f"https://example.test/{pull}", state=state
                    )
                    for pull, state in linked
                ),
            )
            for number, linked in (pulls or {}).items()
        },
    )


ISSUES = (
    issue("test/repo#400", "Arc: worker safety"),
    issue("test/repo#427", "Stale blockers after moving Issues"),
    issue("test/repo#436", "Keep blockers after a merge"),
    issue("test/repo#458", "Carry the listing on /clear"),
    issue("test/repo#500", "Arc: release notes"),
    issue("test/repo#512", "Draft the changelog"),
)
ISSUE_IDS = tuple(each.id for each in ISSUES)


def two_leads(*first_workers: AssignedWorker) -> WorkspaceSnapshot:
    """An asking OpenCode Lead, a running Claude Code Lead and a session with no Worker."""
    return observed(
        lead(
            "codex:alone",
            harness="codex",
            state="waiting",
        ),
        lead(
            "claude:lead",
            worker(512),
            harness="claude-code",
            state="running",
            number=500,
        ),
        lead(
            "opencode:lead",
            *(first_workers or (worker(436, "asking"), worker(458), worker(427, None))),
            state="asking",
            number=400,
        ),
        issues=ISSUES,
        pulls={436: [(441, "open")], 427: [(430, "merged")]},
    )


def sessions(app: DashpotApp) -> ListPane:
    return app.dashboard.sessions_pane()


def visible_lines(app: DashpotApp) -> list[str]:
    """What the Sessions table draws on the terminal, header first."""
    table = sessions(app).table
    return [table.render_line(y).text.rstrip() for y in range(table.size.height)]


def listed_harnesses(app: DashpotApp) -> list[str]:
    table = sessions(app).table
    return [str(table.get_row_at(index)[1]) for index in range(table.row_count)]


def cells(app: DashpotApp, key: str) -> dict[str, str]:
    """One row's cells by column key."""
    pane = sessions(app)
    row = required(pane.row(key))
    return {
        column.key: str(cell)
        for column, cell in zip(pane.columns, row.cells, strict=True)
    }


def session_key(run_id: str) -> str:
    return row_key("session", run_id)


def worker_key(run_id: str, number: int) -> str:
    return row_key("worker", session_key(run_id), f"worker-{number}")


def asked_ago() -> str:
    return required(relative_age(ASKED_AT, datetime.now().astimezone())).removesuffix(
        " ago"
    )


@pytest.mark.asyncio
async def test_two_leads_each_list_their_own_workers_in_view_at_80_columns() -> None:
    app = dashboard_app(SequenceCollector(two_leads()))

    async with app.run_test(size=(80, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await await_resolved_identities(app, *ISSUE_IDS)
        await settle_screen(app, pilot, "the resolved Workers' rows")

        # The Workers are counted beside the sessions, never among them, and
        # so are those waiting on a person and those nothing can tell of.
        assert pane_title(app, "#sessions-pane") == (
            "SESSIONS · 3 · 4 Workers · 1 asking, 1 unknown"
        )
        header, *lines = visible_lines(app)
        assert header.split()[:4] == ["◈", "HARNESS", "ISSUE", "ACTIVITY"]
        asked = asked_ago()
        # Everything up to ACTIVITY is on an 80-column terminal.
        expected = (
            f"▲ OpenCode #400 Arc: worker safety asking {asked}",
            f"▲ ├ Worker #436 PR #441 Keep blockers afte… asking {asked}",
            "● ├ Worker #458 Carry the listing on /clear working",
            "└ Worker #427 PR #430 Stale blockers aft… not listed",
            "● Claude Code #500 Arc: release notes running",
            "● └ Worker #512 Draft the changelog working, asks ?",
            "◐ Codex no active Issue work idle",
        )
        assert len(lines) >= len(expected)
        for line, start in zip(lines, expected, strict=False):
            assert " ".join(line.split()).startswith(start)


@pytest.mark.asyncio
async def test_a_command_note_is_whole_beside_a_clipped_issue_at_80_columns() -> None:
    long = issue("test/repo#1234", "A title that is much longer than its column")
    run = lead("claude:lead", worker(1234), harness="claude-code", number=1234)
    waited = (
        datetime.now().astimezone() - timedelta(minutes=59, seconds=5)
    ).isoformat()
    waiting = run.model_copy(
        update={
            "state": "waiting",
            "background_commands": 2,
            "last_activity_at": waited,
        }
    )
    app = dashboard_app(SequenceCollector(observed(waiting, issues=(long,))))

    async with app.run_test(size=(80, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await await_resolved_identities(app, long.id)
        await settle_screen(app, pilot, "the resolved session's row")

        line = visible_lines(app)[1]
        assert "#1234 A title that is much long… " in line
        assert "waiting on 2 commands 59m" in line


@pytest.mark.asyncio
async def test_a_worker_row_declares_its_worktree_and_observes_no_location() -> None:
    app = dashboard_app(SequenceCollector(two_leads()))

    async with app.run_test(size=(160, 40)):
        await wait_until(lambda: first_load_landed(app))
        await await_resolved_identities(app, *ISSUE_IDS)

        # Every session is at the one Worktree, and TARGET is shown all the
        # same: only it can name a Worker's.
        assert cells(app, worker_key("opencode:lead", 436)) == {
            "state": "▲",
            "harness": "├ Worker",
            "issue": "#436 PR #441 Keep blockers afte…",
            "activity": f"asking {asked_ago()}",
            "target": "⇢ /wt/issue-436",
            "branch": "-",
            "directory": "-",
        }
        assert cells(app, session_key("opencode:lead"))["target"] == "/repo"


@pytest.mark.asyncio
async def test_a_worker_that_goes_leaves_the_cursor_on_its_lead() -> None:
    before = two_leads()
    after = two_leads(worker(436, "asking"), worker(458))
    app = dashboard_app(SequenceCollector(before, after, after))

    async with app.run_test(size=(80, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        pane = sessions(app)
        pane.table.focus()
        gone, stays = (
            worker_key("opencode:lead", 427),
            worker_key("opencode:lead", 458),
        )
        pane.table.move_cursor(row=pane.table.get_row_index(gone))
        await wait_until(lambda: pane.highlighted()[0] == gone)

        serve_snapshot(app, after)
        await pilot.press("r")
        await wait_until(lambda: observation_landed(app, 2))
        await wait_until(lambda: pane.row(gone) is None)

        # By position the cursor would now be on the next Lead.
        assert pane.highlighted()[0] == session_key("opencode:lead")
        assert pane_title(app, "#sessions-pane") == (
            "SESSIONS · 3 · 3 Workers · 1 asking, 1 unknown"
        )
        assert listed_harnesses(app) == [
            "OpenCode",
            "├ Worker",
            "└ Worker",
            "Claude Code",
            "└ Worker",
            "Codex",
        ]

        # A Worker that stays keeps the cursor.
        pane.table.move_cursor(row=pane.table.get_row_index(stays))
        await pilot.press("r")
        await wait_until(lambda: observation_landed(app, 3))
        assert pane.highlighted()[0] == stays


@pytest.mark.asyncio
async def test_a_refresh_changes_what_a_worker_row_and_the_title_say() -> None:
    app = dashboard_app(
        SequenceCollector(
            observed(lead("opencode:lead", worker(436))),
            observed(lead("opencode:lead", worker(436, "asking"), state="asking")),
        )
    )

    async with app.run_test(size=(120, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        key = worker_key("opencode:lead", 436)
        assert cells(app, key)["activity"] == "working"
        assert pane_title(app, "#sessions-pane") == "SESSIONS · 1 · 1 Worker"

        await pilot.press("r")
        await wait_until(lambda: observation_landed(app, 2))

        assert cells(app, key)["state"] == "▲"
        assert cells(app, key)["activity"] == f"asking {asked_ago()}"
        assert pane_title(app, "#sessions-pane") == (
            "SESSIONS · 1 · 1 Worker · 1 asking"
        )


@pytest.mark.asyncio
async def test_target_comes_with_the_first_worker_and_goes_with_the_last() -> None:
    alone = observed(lead("opencode:lead"))
    leading = observed(lead("opencode:lead", worker(436)))
    app = dashboard_app(SequenceCollector(alone, leading, alone))

    def shows_target() -> bool:
        return "target" in {column.key for column in sessions(app).columns}

    async with app.run_test(size=(120, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        assert not shows_target()
        assert listed_harnesses(app) == ["OpenCode"]

        await pilot.press("r")
        await wait_until(lambda: observation_landed(app, 2))
        assert shows_target()
        assert listed_harnesses(app) == ["OpenCode", "└ Worker"]

        await pilot.press("r")
        await wait_until(lambda: observation_landed(app, 3))
        assert not shows_target()
        assert listed_harnesses(app) == ["OpenCode"]
        assert pane_title(app, "#sessions-pane") == "SESSIONS · 1"


@pytest.mark.asyncio
async def test_a_lead_that_goes_with_its_workers_leaves_the_cursor_by_position() -> (
    None
):
    before = observed(
        lead("busy", worker(1), state="asking"),
        lead("next", state="running"),
        lead("quiet", state="waiting"),
    )
    after = observed(lead("next", state="running"), lead("quiet", state="waiting"))
    app = dashboard_app(SequenceCollector(before, after))

    async with app.run_test(size=(120, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        pane = sessions(app)
        pane.table.focus()
        await pilot.press("down")
        await wait_until(lambda: pane.highlighted() == (worker_key("busy", 1), 1))

        await pilot.press("r")
        await wait_until(lambda: observation_landed(app, 2))

        assert pane.highlighted() == (session_key("quiet"), 1)


@pytest.mark.asyncio
async def test_a_worker_assigned_mid_session_has_its_issue_resolved() -> None:
    before = observed(lead("opencode:lead"), issues=ISSUES)
    after = observed(lead("opencode:lead", worker(458)), issues=ISSUES)
    app = dashboard_app(SequenceCollector(before, after))

    async with app.run_test(size=(120, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.press("r")
        await wait_until(lambda: observation_landed(app, 2))
        key = worker_key("opencode:lead", 458)
        assert cells(app, key)["issue"] == "test/repo#458"

        # The local period observes Agent Runs on their own key.
        ticket = ObservationTicket(ObservationKey("agent-runs", PROJECT_ID), 1)
        app.on_observation_finished(
            ObservationFinished(
                ticket, "timer", outcome=ObservationOutcome(ticket, accepted=True)
            )
        )

        await wait_until(
            lambda: cells(app, key)["issue"] == "#458 Carry the listing on /clear"
        )


@pytest.mark.asyncio
async def test_a_key_queued_behind_the_move_leaves_the_footer_right() -> None:
    app = dashboard_app(SequenceCollector(two_leads()))

    async with app.run_test(size=(120, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        pane = sessions(app)
        pane.table.focus()
        await footer_showing(app, {"enter", "d"})
        # The first rows and the focus each rebuild the Footer too.
        await settle_screen(app, pilot, "the focused Sessions table")

        # A key already waiting when the cursor moves has its action checked
        # before the table is told which row is highlighted. ``pilot.press``
        # waits between keys, so the two are run back to back here.
        pane.table.action_cursor_down()
        assert pane.table.check_action("review_changes", ()) is False

        await wait_until(
            lambda: pane.highlighted()[0] == worker_key("opencode:lead", 436)
        )
        await footer_showing(app, {"r"}, without={"enter", "d", "m", "y"})


@pytest.mark.asyncio
async def test_a_worker_row_offers_no_keys_and_emphasises_no_other_row() -> None:
    shower, reviewer = Mock(), Mock()
    app = dashboard_app(
        SequenceCollector(two_leads()), pane_shower=shower, reviewer=reviewer
    )
    offered = {"enter", "d", "m"}

    async with app.run_test(size=(120, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        pane = sessions(app)
        worktrees = app.dashboard.worktrees_pane().table
        pane.table.focus()
        await footer_showing(app, offered)
        await wait_until(lambda: bool(worktrees.related_rows))

        # Down onto the Worker's row under the Lead.
        await pilot.press("down")
        await wait_until(
            lambda: pane.highlighted()[0] == worker_key("opencode:lead", 436)
        )
        # ``r`` is the screen's own, so the Footer has recomposed around it.
        await footer_showing(app, {"r"}, without={*offered, "y"})
        assert not worktrees.related_rows
        assert not app.dashboard.branches_pane().table.related_rows
        notified = toasts(app)
        await pilot.press("enter", "d", "m", "y")
        await pilot.pause()
        shower.assert_not_called()
        reviewer.assert_not_called()
        assert toasts(app) == notified
        # Nor does it claim an Issue Binding to navigate by.
        assert required(pane.row(required(pane.highlighted()[0]))).issue_id is None
        # The Events filter and the status bar still know the Lead's Project.
        assert app.dashboard.selected_project_id() == PROJECT_ID

        # Back on the Lead, its keys and its relationships return.
        await pilot.press("up")
        await footer_showing(app, offered)
        await wait_until(lambda: bool(worktrees.related_rows))


@pytest.mark.asyncio
async def test_no_worktree_or_branch_emphasises_a_worker_row() -> None:
    snapshot = two_leads(worker(436, worktree="/repo"))
    app = dashboard_app(SequenceCollector(snapshot))

    async with app.run_test(size=(120, 40)):
        await wait_until(lambda: first_load_landed(app))
        app.dashboard.worktrees_pane().table.focus()
        table = sessions(app).table

        await wait_until(lambda: bool(table.related_rows))
        assert table.related_rows == {
            session_key("opencode:lead"),
            session_key("claude:lead"),
            session_key("codex:alone"),
        }


@pytest.mark.asyncio
async def test_ten_workers_in_a_short_terminal_scroll_under_the_whole_count() -> None:
    numbers = range(1, 11)
    issues = tuple(issue(f"test/repo#{number}", "Work") for number in numbers)
    snapshot = observed(
        lead(
            "opencode:lead",
            *(
                worker(number, "asking" if number == 10 else "running")
                for number in numbers
            ),
            state="asking",
        ),
        issues=issues,
    )
    app = dashboard_app(SequenceCollector(snapshot))

    async with app.run_test(size=(80, 24)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await settle_screen(app, pilot, "the short Dashboard")
        pane = sessions(app)
        pane.table.focus()

        assert pane.count == 11
        assert 1 < pane.table.size.height < 11
        # The asking Worker is below the fold, and the title still counts it.
        assert not any("#10" in line for line in visible_lines(app))
        assert pane_title(app, "#sessions-pane") == (
            "SESSIONS · 1 · 10 Workers · 1 asking"
        )
        last = worker_key("opencode:lead", 10)
        for _ in range(10):
            await pilot.press("down")
        await wait_until(lambda: pane.highlighted()[0] == last)
        await wait_until(lambda: any("#10" in line for line in visible_lines(app)))

        # Too short for any row, the title is all that is left of the pane.
        await pilot.resize_terminal(80, 16)
        await wait_until(lambda: pane.table.size.height == 0)
        assert pane_title(app, "#sessions-pane") == (
            "SESSIONS · 1 · 10 Workers · 1 asking"
        )


@pytest.mark.asyncio
async def test_workers_issues_join_the_one_identity_query() -> None:
    asked: list[tuple[str, ...]] = []

    class RecordingSource(SnapshotQuerySource):
        @override
        def resolve_identities(
            self, identities: Sequence[str]
        ) -> tuple[ResolvedIssue, ...]:
            asked.append(tuple(identities))
            return super().resolve_identities(identities)

    snapshot = two_leads()
    app = dashboard_app(SequenceCollector(snapshot))
    app.queries.sources["identities"] = RecordingSource(snapshot)

    async with app.run_test(size=(120, 40)):
        await wait_until(lambda: first_load_landed(app))
        asked.clear()
        await await_resolved_identities(app, *ISSUE_IDS)

        assert len(asked) == 1
        assert set(asked[0]) == set(ISSUE_IDS)
        assert len(asked[0]) == len(set(asked[0]))


@pytest.mark.asyncio
async def test_an_issue_the_source_does_not_show_reads_by_its_reference() -> None:
    """A Worker whose Issue is not resolved keeps its row."""
    snapshot = observed(lead("opencode:lead", worker(77)), issues=ISSUES)
    app = dashboard_app(SequenceCollector(snapshot))

    async with app.run_test(size=(120, 40)):
        await wait_until(lambda: first_load_landed(app))
        key = worker_key("opencode:lead", 77)
        assert cells(app, key)["issue"] == "test/repo#77"

        await await_resolved_identities(app, "I_test/repo#77")

        assert app.store.resolved["I_test/repo#77"].outcome == "not-resolved"
        assert cells(app, key)["issue"] == "test/repo#77"


def worker_rows(snapshot: WorkspaceSnapshot) -> list[WorkerListRow]:
    result = WorkspaceObservationStore(snapshot).query_sessions()
    return [row for row in listed_rows(result) if isinstance(row, WorkerListRow)]


@pytest.mark.parametrize(
    ("harness", "state", "glyph", "text", "counts"),
    [
        ("opencode", "asking", "▲", "asking 3m", " · 1 asking"),
        ("opencode", "running", "●", "working", ""),
        ("claude-code", "running", "●", "working, asks ?", " · 1 unknown"),
        ("codex", "running", "●", "working, asks ?", " · 1 unknown"),
        ("opencode", "unknown", "○", "unknown", " · 1 unknown"),
        ("codex", "unknown", "○", "unknown", " · 1 unknown"),
        ("claude-code", None, "", "not listed", ""),
        ("opencode", None, "", "not listed", ""),
    ],
)
def test_a_worker_row_says_only_what_its_leads_hooks_report(
    harness: Harness,
    state: WorkerState | None,
    glyph: str,
    text: str,
    counts: str,
) -> None:
    snapshot = observed(lead("lead", worker(1, state), harness=harness))
    result = WorkspaceObservationStore(snapshot).query_sessions()
    (row,) = result.rows[0].workers
    shown = worker_cells(row, dark=True, now=datetime.fromisoformat(NOW))

    assert (str(shown[0]), str(shown[3])) == (glyph, text)
    assert sessions_summary(result.rows) == f"1 · 1 Worker{counts}"


def test_a_worker_row_joins_its_issue_and_pull_request_from_a_snapshot() -> None:
    (asking, *_) = worker_rows(two_leads())

    assert required(asking.issue).number == 436
    assert required(asking.pull_request).number == 441


def test_a_worker_whose_own_sub_agent_works_reads_working() -> None:
    (row,) = worker_rows(observed(lead("lead", worker(1, descendants=1))))

    assert str(worker_cells(row, dark=True, now=datetime.now())[3]) == "working"


def test_the_title_counts_sessions_alone_while_no_worker_is_assigned() -> None:
    store = WorkspaceObservationStore(observed(lead("one"), lead("two")))

    assert sessions_summary(store.query_sessions().rows) == "2"


def test_workers_keep_their_assignment_order_and_leads_keep_theirs() -> None:
    snapshot = observed(
        lead("quiet", worker(3, "running"), state="waiting"),
        lead("busy", worker(2, None), worker(1, "asking"), state="running"),
    )

    rows = listed_rows(WorkspaceObservationStore(snapshot).query_sessions())

    assert [row.key for row in rows] == [
        session_key("busy"),
        worker_key("busy", 2),
        worker_key("busy", 1),
        session_key("quiet"),
        worker_key("quiet", 3),
    ]


def test_one_worker_id_under_two_leads_is_two_rows() -> None:
    snapshot = observed(
        lead("one", worker(1, name="same")), lead("two", worker(2, name="same"))
    )

    assert len({row.key for row in worker_rows(snapshot)}) == 2


@pytest.mark.parametrize(
    ("linked", "shown"),
    [
        ([], None),
        ([(5, "closed")], None),
        ([(4, "merged"), (6, "merged"), (9, "closed")], 6),
        ([(4, "open"), (7, "open"), (9, "merged")], 7),
    ],
)
def test_the_pull_request_shown_is_the_newest_open_then_merged(
    linked: list[tuple[int, PullRequestState]], shown: int | None
) -> None:
    pulls = [
        LinkedPullRequest(
            number=number, url=f"https://example.test/{number}", state=state
        )
        for number, state in linked
    ]

    found = shown_pull_request(pulls)

    assert (None if found is None else found.number) == shown


def test_only_opencode_tells_which_worker_asks() -> None:
    assert OPENCODE.tells_worker_asks
    assert not CLAUDE_CODE.tells_worker_asks
    assert not CODEX.tells_worker_asks
    # What the hooks read of an ask is unchanged: Codex, which reports none,
    # still answers as a harness that names its askers.
    assert [each.names_asker for each in (OPENCODE, CLAUDE_CODE, CODEX)] == [
        True,
        False,
        True,
    ]

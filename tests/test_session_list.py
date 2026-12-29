from __future__ import annotations

import tempfile
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import pydantic
import pytest
from rich.text import Text

import factories
from app_harness import issue_rows
from dashpot.core.harness_names import Harness
from dashpot.core.issue_profile import IssueProfile
from dashpot.core.model import (
    AgentRun,
    ObservationTarget,
    ProjectObservation,
    RunState,
)
from dashpot.observation.issue_list import row_key
from dashpot.observation.list_result import ListResult
from dashpot.observation.observation_store import WorkspaceObservationStore
from dashpot.observation.session_list import (
    OUTSIDE_PROJECT_TEXT,
    UNBOUND_ISSUE_TEXT,
    SessionListRow,
    resume_command,
    shows_target,
)
from dashpot.sessions import session_exits
from dashpot.sessions.agent_runs import observe_agent_runs
from dashpot.sessions.hook_records import HookRecord, HookRecordStore
from dashpot.sessions.processes import ProcessIdentity
from dashpot.sessions.work_store import ActiveWork, SessionProcess, WorkStore
from dashpot.ui.list_rows import ListRow, build_list_rows, truncate_end, truncate_start
from dashpot.ui.session_cells import (
    SESSION_COLUMNS,
    session_cells,
    session_columns,
)
from factories import workspace
from helpers import make_issue, present, required

CURRENT = datetime(2026, 8, 27, 3, 5, tzinfo=UTC)


def session_rows(
    result: ListResult[SessionListRow],
    *,
    dark: bool,
    home: Path | None = None,
) -> tuple[ListRow, ...]:
    """The pane rows for ``result`` at ``CURRENT``, as the Sessions pane builds them."""
    return build_list_rows(
        result.rows,
        partial(
            session_cells,
            dark=dark,
            now=CURRENT,
            home=home,
            target=shows_target(result),
        ),
        issue_id=lambda row: row.bound_issue_id,
    )


def issue(issue_id: str, number: int, title: str) -> IssueProfile:
    return make_issue(id=issue_id, number=number, state="open", title=title)


def target(path: str, branch: str | None = "main") -> ObservationTarget:
    return factories.target(path, branch=branch)


def project(
    project_id: str,
    *issues: IssueProfile,
    targets: list[ObservationTarget] | None = None,
) -> ProjectObservation:
    return factories.project(
        project_id, *issues, targets=targets or [target(f"/{project_id}")]
    )


def session(
    run_id: str,
    project_id: str = "project:alpha",
    *,
    harness: Harness = "codex",
    state: RunState = "waiting",
    issue_id: str | None = None,
    hint: str | None = None,
    branch: str | None = "main",
    target_path: str | None = None,
    working_directory: str | None = None,
    last_activity_at: str | None = "2026-08-27T03:00:00Z",
) -> AgentRun:
    return factories.agent_run(
        run_id,
        project_id,
        harness=harness,
        state=state,
        issue_id=issue_id,
        hint=hint,
        branch=branch,
        target_path=target_path,
        working_directory=working_directory or target_path or f"/{project_id}",
        last_activity_at=last_activity_at,
    )


def test_store_lists_every_active_session_once_with_its_relationships() -> None:
    alpha = project("project:alpha", issue("I_alpha#7", 7, "Alpha work"))
    beta = project("project:beta", issue("I_beta#2", 2, "Beta work"))
    bound = session("work:codex:one", issue_id="I_alpha#7", hint="alpha#7")
    unbound = session("claude-code-session:two", harness="claude-code")
    elsewhere = session(
        "work:codex:three", "project:beta", issue_id="I_beta#2", hint="beta#2"
    )
    store = WorkspaceObservationStore(
        workspace(
            alpha,
            beta,
            runs=[bound, unbound, elsewhere],
            issue_runs={"I_alpha#7": [bound.id], "I_beta#2": [elsewhere.id]},
        )
    )

    result = store.query_sessions()

    assert store.revision == 1
    assert result.count == 3
    assert [row.key for row in result.rows] == [
        row_key("session", "claude-code-session:two"),
        row_key("session", "work:codex:one"),
        row_key("session", "work:codex:three"),
    ]
    by_id = {row.session.id: row for row in result.rows}
    assert required(by_id[bound.id].issue).title == "Alpha work"
    assert by_id[bound.id].bound_issue_id == "I_alpha#7"
    assert required(by_id[bound.id].project).display_label == "Alpha"
    assert by_id[unbound.id].issue is None
    assert by_id[unbound.id].bound_issue_id is None
    assert required(by_id[elsewhere.id].project).display_label == "Beta"
    assert required(by_id[elsewhere.id].issue).number == 2
    # The rows are a frozen projection: the store's observations stay put.
    with pytest.raises(pydantic.ValidationError):
        result.rows[0].session.state = "running"  # ty: ignore[invalid-assignment]
    assert store.query_sessions().rows[0].session.state == "waiting"


def test_sessions_sort_by_state_then_most_recent_activity_then_identity() -> None:
    runs = [
        session("waiting-old", state="waiting", last_activity_at="2026-08-27T01:00Z"),
        session("unknown", state="unknown", last_activity_at=None),
        session("running-b", state="running", last_activity_at="2026-08-27T02:00Z"),
        session("running-a", state="running", last_activity_at="2026-08-27T02:00Z"),
        session("running-new", state="running", last_activity_at="2026-08-27T02:30Z"),
        session("asking-old", state="asking", last_activity_at="2026-08-27T00:30Z"),
        session("waiting-quiet", state="waiting", last_activity_at=None),
        session("waiting-new", state="waiting", last_activity_at="2026-08-27T02:59Z"),
    ]

    result = WorkspaceObservationStore(
        workspace(project("project:alpha"), runs=runs)
    ).query_sessions()

    assert [row.session.id for row in result.rows] == [
        "asking-old",
        "running-new",
        "running-a",
        "running-b",
        "waiting-new",
        "waiting-old",
        "waiting-quiet",
        "unknown",
    ]


def test_accepted_binding_wins_over_the_record_hint_and_unknown_issues_keep_it() -> (
    None
):
    alpha = project("project:alpha", issue("I_alpha#7", 7, "Alpha work"))
    transferred = session("work:one", issue_id="I_alpha#1", hint="alpha#1")
    unlisted = session("work:two", issue_id="I_alpha#99", hint="alpha#99")
    store = WorkspaceObservationStore(
        workspace(
            alpha, runs=[transferred, unlisted], issue_runs={"I_alpha#7": ["work:one"]}
        )
    )

    rows = {row.session.id: row for row in store.query_sessions().rows}

    assert required(rows["work:one"].issue).id == "I_alpha#7"
    assert rows["work:two"].issue is None
    assert rows["work:two"].bound_issue_id == "I_alpha#99"
    cells = session_cells(rows["work:two"], dark=True, now=CURRENT)
    assert cells[4] == "alpha#99"


def test_a_session_without_a_project_observation_still_lists() -> None:
    orphan = session("work:one", "project:missing")

    result = WorkspaceObservationStore(
        workspace(project("project:alpha"), runs=[orphan])
    ).query_sessions()

    assert result.count == 1
    assert result.rows[0].project is None
    cells = session_cells(result.rows[0], dark=True, now=CURRENT)
    target_cell = cells[2]
    assert isinstance(target_cell, Text)
    assert target_cell.plain == OUTSIDE_PROJECT_TEXT


def test_correlated_hook_and_work_records_are_one_session_row() -> None:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        hooks = root / "hooks"
        hooks.mkdir()
        worktree = root / "repo"
        (worktree / "src").mkdir(parents=True)
        process = ProcessIdentity(42, 1, "codex", "Tue Aug 25 01:00:00 2026")
        WorkStore(worktree).start(
            ActiveWork(
                session_key="codex-42-abcd1234",
                session_id="session-a",
                harness="codex",
                session_label="codex pid 42",
                session_process=SessionProcess(
                    pid=process.pid, started_at=process.started_at
                ),
                issue_id="I_alpha#7",
                issue_reference="alpha#7",
                binding_provenance="explicit-reference",
                started_at="2026-08-24T14:00:00Z",
                working_directory=str(worktree / "src"),
                branch="feature",
            )
        )
        HookRecordStore(hooks).write(
            HookRecord.model_validate(
                {
                    "version": 2,
                    "sessionId": "session-a",
                    "harness": "codex",
                    "state": "running",
                    "cwd": str(worktree / "src"),
                    "repositoryRoot": str(worktree),
                    "branch": "feature",
                    "event": "PreToolUse",
                    "lastActivityAt": "2026-08-27T03:00:00Z",
                    "sessionProcess": process.as_record(),
                }
            )
        )
        targets = {"project:alpha": [target(str(worktree), "feature")]}
        runs, diagnostics = observe_agent_runs(targets, hooks, lookup=present(process))
        alpha = project(
            "project:alpha",
            issue("I_alpha#7", 7, "Alpha work").model_copy(
                update={"project_id": "project:alpha"}
            ),
            targets=targets["project:alpha"],
        )
        store = WorkspaceObservationStore(workspace(alpha))
        store.replace_agent_runs(
            runs, {"I_alpha#7": [run.id for run in runs]}, diagnostics
        )

        result = store.query_sessions()

        assert diagnostics == []
        assert result.count == 1
        row = result.rows[0]
        assert row.session.state == "running"
        host = required(row.session.host_process)
        assert (host.pid, host.started_at) == process.key
        assert "hostProcess" not in row.session.model_dump(by_alias=True)
        assert required(row.issue).number == 7
        cells = session_cells(row, dark=True, now=CURRENT, home=root)
        assert cells[3] == "feature"
        assert cells[4] == "#7 Alpha work"
        assert cells[5] == "src"


def test_session_cells_carry_every_scan_level_fact_and_truncate_honestly() -> None:
    home = Path("/home/agent")
    alpha = project("project:alpha", issue("I_alpha#7", 7, "A" * 60))
    long_path = "/home/agent/projects/very/deeply/nested/linked/worktree/checkout"
    run = session(
        "work:one",
        harness="claude-code",
        state="running",
        issue_id="I_alpha#7",
        branch="feature/" + "b" * 40,
        target_path=long_path,
        working_directory="/elsewhere/on/disk",
        last_activity_at="2026-08-27T02:00:00Z",
    )
    elsewhere = session("work:two", target_path="/projects/other/worktree")
    result = WorkspaceObservationStore(
        workspace(alpha, runs=[run, elsewhere], issue_runs={"I_alpha#7": ["work:one"]})
    ).query_sessions()

    rows = session_rows(result, dark=True, home=home)
    row = next(item for item in rows if item.key == row_key("session", "work:one"))

    assert row.key == row_key("session", "work:one")
    assert row.issue_id == "I_alpha#7"
    assert len(row.cells) == len(SESSION_COLUMNS)
    state, harness, target_cell, branch, issue_cell, directory, age = row.cells
    assert isinstance(state, Text)
    assert state.plain == "●"
    assert isinstance(target_cell, str)
    assert isinstance(branch, str)
    assert harness == "Claude Code"
    assert target_cell == truncate_start(
        "~/projects/very/deeply/nested/linked/worktree/checkout", 28
    )
    assert target_cell.startswith("…") and target_cell.endswith("worktree/checkout")
    assert branch == truncate_end("feature/" + "b" * 40, 24)
    assert branch.endswith("…") and len(branch) == 24
    assert issue_cell == truncate_end("#7 " + "A" * 60, 36)
    assert directory == "/elsewhere/on/disk"
    # A running run has no observed turn start here, so its last activity
    # stands in for one; either way the cell says which age it is showing.
    assert age == "running 1h"


def test_unbound_detached_and_quiet_sessions_render_intentional_values() -> None:
    run = session(
        "claude-code-session:two",
        harness="claude-code",
        state="unknown",
        branch=None,
        last_activity_at=None,
    ).model_copy(update={"working_directory": None})
    result = WorkspaceObservationStore(
        workspace(project("project:alpha"), runs=[run])
    ).query_sessions()

    (row,) = session_rows(result, dark=False, home=Path("/nowhere"))

    state, _harness, branch, issue_cell, directory, age = row.cells
    assert isinstance(state, Text)
    assert state.plain == "○"
    assert branch == "detached"
    assert isinstance(issue_cell, Text)
    assert issue_cell.plain == UNBOUND_ISSUE_TEXT
    assert directory == "-"
    assert age == "-"
    assert row.issue_id is None


def test_state_glyphs_are_distinct_and_themed() -> None:
    rows = {
        state: session_rows(
            WorkspaceObservationStore(
                workspace(project("project:alpha"), runs=[session("s", state=state)])
            ).query_sessions(),
            dark=dark,
        )[0].cells[0]
        for state in ("asking", "running", "waiting", "unknown")
        for dark in (True, False)
    }
    glyphs = {str(cell)[0] for cell in rows.values()}
    assert len(glyphs) == 4
    assert all(isinstance(cell, Text) and cell.style for cell in rows.values())


def test_session_row_is_a_single_projection_of_the_agent_run() -> None:
    row = SessionListRow(row_key("session", "s"), session("s"), None)
    assert row.issue is None
    assert row.bound_issue_id is None


def test_target_collapses_when_every_session_shares_one_worktree() -> None:
    alpha = project("project:alpha")
    here = session("work:one")
    elsewhere = session("work:two", target_path="/project:alpha/wt/issue-42")
    outside = session("work:three", "project:missing")

    one_worktree = WorkspaceObservationStore(
        workspace(alpha, runs=[here])
    ).query_sessions()
    assert [column.key for column in session_columns(one_worktree)] == [
        "state",
        "harness",
        "branch",
        "issue",
        "directory",
        "activity",
    ]
    (row,) = session_rows(one_worktree, dark=True)
    assert len(row.cells) == len(SESSION_COLUMNS) - 1

    # Nothing else names the Worktree now, so DIRECTORY carries the whole
    # path rather than the bare "." it would be relative to its target.
    at_root = session("work:root", target_path="/home/example/projects/alpha")
    deeper = session(
        "work:deep",
        target_path="/home/example/projects/alpha",
        working_directory="/home/example/projects/alpha/src/dashpot",
    )
    collapsed = WorkspaceObservationStore(
        workspace(alpha, runs=[at_root, deeper])
    ).query_sessions()
    directories = {
        str(row.cells[4])
        for row in session_rows(collapsed, dark=True, home=Path("/home/example"))
    }
    assert directories == {"~/projects/alpha", "~/projects/alpha/src/dashpot"}

    # A linked Worktree, or a session that is not in the Project at all, is
    # what the column exists to tell apart.
    for runs in ([here, elsewhere], [here, outside]):
        result = WorkspaceObservationStore(
            workspace(alpha, runs=list(runs))
        ).query_sessions()
        assert session_columns(result) == SESSION_COLUMNS
        assert all(
            len(row.cells) == len(SESSION_COLUMNS)
            for row in session_rows(result, dark=True)
        )

    # An empty pane keeps its full header rather than guessing.
    assert (
        session_columns(WorkspaceObservationStore(workspace(alpha)).query_sessions())
        == SESSION_COLUMNS
    )


def test_activity_says_which_age_it_is_showing() -> None:
    started = "2026-08-27T00:00:00Z"
    turn = "2026-08-27T02:30:00Z"
    activity = "2026-08-27T03:00:00Z"

    def cell(run: AgentRun) -> str:
        result = WorkspaceObservationStore(
            workspace(project("project:alpha"), runs=[run])
        ).query_sessions()
        (row,) = session_rows(result, dark=True)
        return str(row.cells[5])

    running = session(
        "work:running", state="running", last_activity_at=activity
    ).model_copy(update={"turn_started_at": turn})
    assert cell(running) == "running 35m"

    # An ask's age is its own, not its turn's or its session's.
    asking = session(
        "work:asking", state="asking", last_activity_at=activity
    ).model_copy(update={"turn_started_at": turn, "asked_at": "2026-08-27T02:53:00Z"})
    assert cell(asking) == "asking 12m"
    assert cell(asking.model_copy(update={"asked_at": None})) == "asking"

    waiting = session("work:waiting", state="waiting", last_activity_at=activity)
    assert cell(waiting) == "idle 5m"

    # A command's end wakes the session, so it does not wait for a person.
    on_one = waiting.model_copy(update={"background_commands": 1})
    assert cell(on_one) == "waiting on command 5m"
    on_two = waiting.model_copy(update={"background_commands": 2})
    assert cell(on_two) == "waiting on 2 commands 5m"
    unstamped = on_one.model_copy(update={"last_activity_at": None})
    assert cell(unstamped) == "waiting on command"

    # A turn that started moments ago is a duration, never a point in time.
    fresh = session(
        "work:fresh", state="running", last_activity_at=CURRENT.isoformat()
    ).model_copy(update={"turn_started_at": "2026-08-27T03:04:30Z"})
    assert cell(fresh) == "running <1m"

    # Nothing has observed this run; when its work began is a different fact
    # and is labelled as one.
    unobserved = session(
        "work:unobserved", state="unknown", last_activity_at=None
    ).model_copy(update={"started_at": started})
    assert cell(unobserved) == "started 3h ago"

    blind = session("work:blind", state="unknown", last_activity_at=None)
    assert cell(blind) == "-"


def test_an_orphaned_run_ranks_after_waiting_and_says_when_it_was_last_seen() -> None:
    def orphan(run_id: str, *, host_restarted: bool | None) -> AgentRun:
        return session(
            run_id, state="unknown", last_activity_at="2026-08-27T01:00:00Z"
        ).model_copy(update={"orphaned": True, "host_restarted": host_restarted})

    runs = [
        session("work:unknown", state="unknown", last_activity_at=None),
        orphan("work:crashed", host_restarted=True),
        session("work:waiting", state="waiting"),
        orphan("work:exited", host_restarted=None),
    ]
    result = WorkspaceObservationStore(
        workspace(project("project:alpha"), runs=runs)
    ).query_sessions()

    assert [row.session.id for row in result.rows] == [
        "work:waiting",
        "work:crashed",
        "work:exited",
        "work:unknown",
    ]
    cells = [row.cells for row in session_rows(result, dark=True)]
    assert str(cells[1][5]) == "last seen 2h ago, host restarted"
    assert str(cells[2][5]) == "last seen 2h ago"
    assert str(cells[1][0]) == "◌"
    assert str(cells[1][0]) != str(cells[3][0])


def test_only_an_orphaned_session_with_an_identity_has_a_resume_command() -> None:
    def run(harness: Harness, **update: object) -> AgentRun:
        return session(
            "work:one",
            harness=harness,
            target_path="/w/it's here",
            working_directory="/w/it's here/src",
        ).model_copy(update={"session_id": "thread-1", "orphaned": True, **update})

    assert (
        resume_command(run("codex")) == "codex resume thread-1 -C '/w/it'\"'\"'s here'"
    )
    assert (
        resume_command(run("claude-code"))
        == "cd '/w/it'\"'\"'s here' && claude --resume thread-1"
    )
    assert (
        resume_command(run("opencode"))
        == "opencode '/w/it'\"'\"'s here' --session thread-1"
    )
    assert resume_command(run("codex", orphaned=False)) is None
    assert resume_command(run("codex", session_id=None)) is None


def test_a_harness_without_a_resume_template_has_no_resume_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A harness without a template is offered no command, never Claude Code's."""
    orphaned = session("work:one", harness="codex", target_path="/w/it").model_copy(
        update={"session_id": "thread-1", "orphaned": True}
    )
    assert session_exits.ANY_SESSION_EXIT.resume is None
    monkeypatch.delitem(session_exits.SESSION_EXITS, "codex")

    assert resume_command(orphaned) is None


def test_sandboxed_bindings_of_both_harnesses_reach_the_sessions_and_issues_read_models() -> (
    None
):
    """A Work Store record joined by Agent Session Identity binds the Issue."""
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        hooks = root / "hooks"
        hooks.mkdir()
        worktree = root / "repo"
        worktree.mkdir()
        codex = ProcessIdentity(42, 1, "codex", "Tue Aug 25 01:00:00 2026")
        claude = ProcessIdentity(43, 1, "claude", "Tue Aug 25 01:30:00 2026")
        for harness, session_id, process, state in (
            ("codex", "codex-thread", codex, "running"),
            ("claude-code", "claude-session", claude, "waiting"),
        ):
            # Opt-in from an isolated sandbox records the identity the hook
            # published, without a process of its own to observe.
            WorkStore(worktree).start(
                ActiveWork(
                    session_key=f"{harness}-session-{session_id}",
                    harness=harness,
                    session_label=f"{harness} session {session_id}",
                    session_process=None,
                    issue_id="I_alpha#7",
                    issue_reference="alpha#7",
                    binding_provenance="explicit-reference",
                    started_at="2026-08-24T14:00:00Z",
                    working_directory=str(worktree),
                    branch="feature",
                    session_id=session_id,
                )
            )
            HookRecordStore(hooks).write(
                HookRecord.model_validate(
                    {
                        "version": 2,
                        "sessionId": session_id,
                        "harness": harness,
                        "state": state,
                        "cwd": str(worktree),
                        "repositoryRoot": str(worktree),
                        "branch": "feature",
                        "event": "UserPromptSubmit" if state == "running" else "Stop",
                        "lastActivityAt": "2026-08-27T03:00:00Z",
                        "sessionProcess": process.as_record(),
                    }
                )
            )
        targets = {"project:alpha": [target(str(worktree), "feature")]}
        runs, diagnostics = observe_agent_runs(
            targets,
            hooks,
            lookup=lambda pid: present(codex if pid == 42 else claude)(pid),
        )
        alpha = project(
            "project:alpha",
            issue("I_alpha#7", 7, "Alpha work").model_copy(
                update={"project_id": "project:alpha"}
            ),
            targets=targets["project:alpha"],
        )
        store = WorkspaceObservationStore(workspace(alpha))
        store.replace_agent_runs(
            runs, {"I_alpha#7": [run.id for run in runs]}, diagnostics
        )

        sessions = store.query_sessions()
        issues = issue_rows(store.checkpoint())

        assert diagnostics == []
        assert sessions.count == 2
        by_harness = {row.session.harness: row for row in sessions.rows}
        assert by_harness["codex"].session.state == "running"
        assert by_harness["claude-code"].session.state == "waiting"
        for row in sessions.rows:
            assert required(row.issue).number == 7
            assert session_cells(row, dark=True, now=CURRENT, home=root)[4] == (
                "#7 Alpha work"
            )
        assert len(issues.rows) == 1
        assert sorted(issues.rows[0].session_states) == ["running", "waiting"]

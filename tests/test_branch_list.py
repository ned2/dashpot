from __future__ import annotations

from datetime import UTC, datetime
from functools import partial

from rich.text import Text

import factories
from dashpot.core.model import (
    Branch,
    LastFetch,
    ObservationTarget,
    ProjectObservation,
)
from dashpot.observation.branch_list import integration_summary
from dashpot.observation.issue_list import row_key
from dashpot.observation.observation_store import WorkspaceObservationStore
from dashpot.ui.branch_cells import (
    BRANCH_COLUMNS,
    branch_cells,
    branch_note,
    fetch_age_text,
)
from dashpot.ui.list_rows import build_list_rows
from factories import NOW, session, target, workspace
from helpers import snapshot_of

CLOCK = datetime(2026, 8, 27, 3, 0, 0, tzinfo=UTC)


def local(
    name: str,
    *,
    head: str = "abcdef1234567",
    upstream: str | None = None,
    ahead: int | None = None,
    behind: int | None = None,
    gone: bool = False,
    committed_at: str = "2026-08-27T02:00:00Z",
    checked_out_at: str | None = None,
    unintegrated_commits: int | None = None,
    content_integrated: bool | None = None,
) -> Branch:
    if upstream is not None and ahead is None and not gone:
        ahead, behind = 0, 0
    return Branch(
        refname=f"refs/heads/{name}",
        name=name,
        remote=None,
        head=head,
        committed_at=committed_at,
        upstream=upstream,
        ahead=ahead,
        behind=behind,
        upstream_gone=gone,
        checked_out_at=checked_out_at,
        unintegrated_commits=unintegrated_commits,
        content_integrated=content_integrated,
    )


def remote(
    name: str,
    *,
    remote: str = "origin",
    head: str = "fedcba7654321",
    committed_at: str = "2026-08-27T02:00:00Z",
    unintegrated_commits: int | None = None,
    content_integrated: bool | None = None,
) -> Branch:
    return Branch(
        refname=f"refs/remotes/{remote}/{name}",
        name=name,
        remote=remote,
        head=head,
        committed_at=committed_at,
        unintegrated_commits=unintegrated_commits,
        content_integrated=content_integrated,
    )


def branchy_project(
    project_id: str,
    *branches: Branch,
    fetched_at: str | None = NOW,
    fetched_at_unknown: bool = False,
    integration_ref: str | None = "refs/remotes/origin/main",
    targets: list[ObservationTarget] | None = None,
) -> ProjectObservation:
    observation = factories.project(
        project_id,
        targets=(
            targets if targets is not None else [target(f"/{project_id}", role="main")]
        ),
        branches=branches,
    )
    snapshot = snapshot_of(observation).model_copy(
        update={
            "fetched_at": fetched_at,
            "fetched_at_unknown": fetched_at_unknown,
            "integration_ref": integration_ref,
        }
    )
    return observation.model_copy(update={"snapshot": snapshot})


def test_local_and_remote_refs_of_one_name_are_one_row() -> None:
    observation = branchy_project(
        "project:one",
        local("main", upstream="origin/main", checked_out_at="/project:one"),
        remote("main"),
        remote("main", remote="upstream", head="111111"),
        local("feature", upstream="origin/feature", ahead=2, behind=1),
        remote("feature"),
        local("scratch"),
        remote("elsewhere"),
    )

    result = WorkspaceObservationStore(workspace(observation)).query_branches()

    assert result.count == 4
    assert result.summary.last_fetch == LastFetch(NOW)
    assert result.summary.integration_refs == ("refs/remotes/origin/main",)
    by_name = {row.name: row for row in result.rows}
    assert set(by_name) == {"main", "feature", "scratch", "elsewhere"}
    main = by_name["main"]
    assert main.key == row_key("branch", "project:one", "main")
    assert main.local is not None and main.local.upstream == "origin/main"
    assert [ref.remote for ref in main.remotes] == ["origin", "upstream"]
    assert [target.path for target in main.worktrees] == ["/project:one"]
    assert by_name["scratch"].remotes == ()
    assert by_name["elsewhere"].local is None


def test_checked_out_branches_lead_then_the_most_recent_commit() -> None:
    observation = branchy_project(
        "project:one",
        local("old-but-checked-out", committed_at="2026-08-01T00:00:00Z"),
        local("newest", committed_at="2026-08-27T02:59:00Z"),
        local("older", committed_at="2026-08-26T00:00:00Z"),
        remote("zeta", committed_at="2026-08-26T00:00:00Z"),
        remote("alpha", committed_at="2026-08-26T00:00:00Z"),
        targets=[target("/project:one", role="main", branch="old-but-checked-out")],
    )

    result = WorkspaceObservationStore(workspace(observation)).query_branches()

    assert [row.name for row in result.rows] == [
        "old-but-checked-out",
        "newest",
        "alpha",
        "older",
        "zeta",
    ]


def test_integration_branch_is_pinned_before_the_existing_order() -> None:
    observation = branchy_project(
        "project:one",
        local("main", committed_at="2026-08-01T00:00:00Z"),
        remote("main", committed_at="2026-08-01T00:00:00Z"),
        local("checked-out", committed_at="2026-08-02T00:00:00Z"),
        local("newest", committed_at="2026-08-27T02:59:00Z"),
        local("older", committed_at="2026-08-26T00:00:00Z"),
        targets=[target("/project:one", role="main", branch="checked-out")],
    )

    result = WorkspaceObservationStore(workspace(observation)).query_branches()

    assert [row.name for row in result.rows] == [
        "main",
        "checked-out",
        "newest",
        "older",
    ]


def test_sessions_join_the_branch_they_are_on_and_the_store_serves_the_query() -> None:
    observation = branchy_project(
        "project:one", local("issue/1", upstream="origin/issue/1"), remote("issue/1")
    )
    on_branch = session(
        "codex:1", "project:one", "/project:one", state="running"
    ).model_copy(update={"branch": "issue/1"})
    elsewhere = session("codex:2", "project:one", "/project:one")
    store = WorkspaceObservationStore(
        workspace(observation, runs=[on_branch, elsewhere])
    )

    result = store.query_branches()

    assert [row.name for row in result.rows] == ["issue/1"]
    assert [run.id for run in result.rows[0].sessions] == ["codex:1"]


def test_branch_cells_carry_every_scan_level_fact() -> None:
    long_name = "feature/" + "x" * 60
    observation = branchy_project(
        "project:one",
        local(
            "main",
            upstream="origin/main",
            checked_out_at="/home/example/project:one",
            unintegrated_commits=0,
        ),
        remote("main", unintegrated_commits=0),
        local(
            "ahead-behind",
            upstream="origin/ahead-behind",
            ahead=3,
            behind=2,
            unintegrated_commits=3,
            content_integrated=False,
        ),
        local("gone", upstream="origin/gone", gone=True),
        local(long_name, unintegrated_commits=0),
        remote("remote-only", unintegrated_commits=1, content_integrated=True),
        targets=[target("/home/example/project:one", role="main", branch="main")],
    )
    on_main = session("codex:1", "project:one", "/home/example/project:one").model_copy(
        update={"branch": "main"}
    )
    result = WorkspaceObservationStore(
        workspace(observation, runs=[on_main])
    ).query_branches()
    by_name = {row.name: row for row in result.rows}

    def plain(cells: tuple[str | Text, ...]) -> list[str]:
        return [str(cell) for cell in cells]

    main = branch_cells(by_name["main"], dark=True, now=CLOCK)
    assert plain(main) == [
        "◐",
        "1",
        "main",
        "✓",
        "✓",
        "=",
        "⊆",
        "1h ago",
    ]
    drifted = branch_cells(by_name["ahead-behind"], dark=True, now=CLOCK)
    assert isinstance(drifted[5], Text)
    assert drifted[5].plain == "↑3 ↓2"
    assert str(drifted[5].style) == "#d29922"
    assert isinstance(drifted[6], Text)
    assert drifted[6].plain == "↑"
    assert str(drifted[6].style) == "#d29922"
    gone = branch_cells(by_name["gone"], dark=False, now=CLOCK)
    assert isinstance(gone[5], Text)
    assert (gone[5].plain, str(gone[5].style)) == ("✗", "#cf222e")
    assert isinstance(gone[6], Text)
    assert (gone[6].plain, str(gone[6].style)) == ("⊘", "#cf222e")
    no_upstream = branch_cells(by_name[long_name], dark=True, now=CLOCK)
    assert str(no_upstream[2]) == "feature/" + "x" * 39 + "…"
    assert isinstance(no_upstream[5], Text)
    assert no_upstream[5].plain == "∅"
    assert no_upstream[6] == "⊆"
    assert str(no_upstream[1]) == "-"
    remote_only = branch_cells(by_name["remote-only"], dark=True, now=CLOCK)
    assert plain(remote_only[2:7]) == ["remote-only", "", "✓", "-", "≡"]
    assert plain(remote_only[:2]) == ["", "-"]
    assert plain(remote_only[7:]) == ["1h ago"]

    rows = build_list_rows(result.rows, partial(branch_cells, dark=True, now=CLOCK))
    assert [row.key for row in rows] == [row.key for row in result.rows]
    assert len(rows[0].cells) == len(BRANCH_COLUMNS)
    assert [column.label for column in BRANCH_COLUMNS] == [
        "◈",
        "SESSIONS",
        "BRANCH",
        "LOCAL",
        "REMOTE",
        "UPSTREAM",
        "INTEGRATED",
        "LAST COMMIT",
    ]
    assert [column.justify for column in BRANCH_COLUMNS] == [
        None,
        "center",
        None,
        "center",
        "center",
        "center",
        "center",
        None,
    ]


def row_cells(*refs: Branch) -> list[str]:
    """The cells of the one row ``refs`` join into."""
    observation = branchy_project("project:one", *refs)
    (row,) = WorkspaceObservationStore(workspace(observation)).query_branches().rows
    return [str(cell) for cell in branch_cells(row, dark=True, now=CLOCK)]


def integrated_cell(*refs: Branch) -> str:
    """The INTEGRATED cell of the one row ``refs`` join into."""
    return row_cells(*refs)[6]


def test_integration_summarizes_every_ref_the_row_represents() -> None:
    """The row is integrated only when its local and every same-name remote ref is."""
    # The regression: a squash-merged local Branch four commits behind an
    # upstream whose extra commits never landed read ≡ beside ↓4; the row
    # must not read as integrated, while UPSTREAM keeps saying ↓4.
    stale_local = local(
        "feat",
        upstream="origin/feat",
        ahead=0,
        behind=4,
        unintegrated_commits=3,
        content_integrated=True,
    )
    cells = row_cells(
        stale_local, remote("feat", unintegrated_commits=4, content_integrated=False)
    )
    assert cells[5] == "↓4"
    assert cells[6] == "↑"
    # Reversing which ref is integrated has the same aggregate outcome.
    assert (
        integrated_cell(
            local("feat", unintegrated_commits=2, content_integrated=False),
            remote("feat", unintegrated_commits=0),
        )
        == "↑"
    )
    # Every ref reachable, even at different tips, is ⊆; one squash-merged ref
    # among reachable ones is ≡.
    assert (
        integrated_cell(
            local("feat", head="aaa", unintegrated_commits=0),
            remote("feat", head="bbb", unintegrated_commits=0),
        )
        == "⊆"
    )
    assert (
        integrated_cell(
            local("feat", unintegrated_commits=0),
            remote("feat", unintegrated_commits=2, content_integrated=True),
        )
        == "≡"
    )
    # Known unintegrated work outranks an unavailable comparison, which in
    # turn outranks integrated refs: missing evidence never reads as landed.
    assert (
        integrated_cell(
            local("feat", unintegrated_commits=0),
            remote("feat", unintegrated_commits=None),
        )
        == "⊘"
    )
    assert (
        integrated_cell(
            local("feat", unintegrated_commits=None),
            remote("feat", unintegrated_commits=3, content_integrated=False),
        )
        == "↑"
    )
    assert integrated_cell(local("feat"), remote("feat")) == "⊘"


def test_integration_follows_the_table_for_local_only_and_remote_only_rows() -> None:
    assert integrated_cell(local("feat", unintegrated_commits=0)) == "⊆"
    assert (
        integrated_cell(local("feat", unintegrated_commits=3, content_integrated=False))
        == "↑"
    )
    # Counted, but Git could not compare the content, as in a partial clone.
    assert integrated_cell(local("feat", unintegrated_commits=3)) == "⊘"
    assert integrated_cell(local("feat")) == "⊘"
    assert integrated_cell(remote("feat", unintegrated_commits=0)) == "⊆"
    assert (
        integrated_cell(remote("feat", unintegrated_commits=2, content_integrated=True))
        == "≡"
    )
    assert (
        integrated_cell(
            remote("feat", unintegrated_commits=3, content_integrated=False)
        )
        == "↑"
    )
    assert integrated_cell(remote("feat")) == "⊘"
    # Remotes at one tip and result, or at different tips that all landed.
    assert (
        integrated_cell(
            remote("feat", head="same", unintegrated_commits=0),
            remote("feat", remote="upstream", head="same", unintegrated_commits=0),
        )
        == "⊆"
    )
    assert (
        integrated_cell(
            remote("feat", head="one", unintegrated_commits=0),
            remote(
                "feat",
                remote="upstream",
                head="two",
                unintegrated_commits=1,
                content_integrated=True,
            ),
        )
        == "≡"
    )
    # One unintegrated remote is not hidden by another integrated one, and
    # an unknown remote cannot make the pair ⊆ or ≡.
    assert (
        integrated_cell(
            remote("feat", unintegrated_commits=0),
            remote(
                "feat",
                remote="upstream",
                unintegrated_commits=1,
                content_integrated=False,
            ),
        )
        == "↑"
    )
    assert (
        integrated_cell(
            remote("feat", unintegrated_commits=2, content_integrated=True),
            remote("feat", remote="upstream"),
        )
        == "⊘"
    )


def test_integration_summary_ignores_ref_order_counts_and_the_upstream() -> None:
    refs = (
        local(
            "feat", upstream="origin/other", ahead=1, behind=0, unintegrated_commits=0
        ),
        remote("feat", unintegrated_commits=1, content_integrated=False),
        remote(
            "feat", remote="upstream", unintegrated_commits=5, content_integrated=False
        ),
    )
    observation = branchy_project("project:one", *refs)
    reversed_observation = branchy_project("project:one", *reversed(refs))

    (row,) = WorkspaceObservationStore(workspace(observation)).query_branches().rows
    (reversed_row,) = (
        WorkspaceObservationStore(workspace(reversed_observation)).query_branches().rows
    )

    assert integration_summary(row) == integration_summary(reversed_row)
    cells = branch_cells(row, dark=True, now=CLOCK)
    # The aggregate is unnumbered: overlapping per-ref counts are neither
    # added nor reduced to the local one. UPSTREAM keeps the local ref's
    # relation to its differently named upstream, which is not in the
    # integration scope.
    assert str(cells[6]) == "↑"
    assert str(cells[5]) == "↑1"
    assert (
        integrated_cell(
            local("feat", upstream="origin/other", ahead=1, unintegrated_commits=0)
        )
        == "⊆"
    )


def test_fetch_age_is_honest() -> None:
    observation = branchy_project("project:one", local("main"), fetched_at=None)
    observation = observation.model_copy(
        update={
            "snapshot": snapshot_of(observation).model_copy(
                update={"target_status": "stale"}
            )
        }
    )

    result = WorkspaceObservationStore(workspace(observation)).query_branches()

    assert result.summary.last_fetch == LastFetch()
    assert fetch_age_text(LastFetch(), CLOCK) == "remote never fetched"
    fetched = LastFetch("2026-08-27T00:00:00Z")
    assert fetch_age_text(fetched, CLOCK) == "remote last fetched 3h ago"
    assert branch_note((), LastFetch(), CLOCK) == (
        "integration unavailable · remote never fetched"
    )
    assert (
        branch_note(("refs/remotes/origin/main",), fetched, CLOCK)
        == "integration origin/main · remote last fetched 3h ago"
    )


def test_a_fetch_whose_time_is_unknown_is_not_read_as_never() -> None:
    unknown = branchy_project(
        "project:one", local("main"), fetched_at=None, fetched_at_unknown=True
    )
    never = branchy_project("project:two", local("main"), fetched_at=None)
    dated = branchy_project("project:three", local("main"))

    def last_fetch(*projects: ProjectObservation) -> LastFetch:
        store = WorkspaceObservationStore(workspace(*projects))
        return store.query_branches().summary.last_fetch

    assert fetch_age_text(last_fetch(unknown), CLOCK) == "remote fetch time unknown"
    assert fetch_age_text(last_fetch(unknown, never), CLOCK) == (
        "remote fetch time unknown"
    )
    assert last_fetch(unknown, never, dated).at == NOW

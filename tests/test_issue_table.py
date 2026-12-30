"""The Issue table's rows, columns and cells, without an App."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
from rich.text import Text

from app_harness import (
    NOW,
    issue,
    issue_metadata_text,
    issue_rows,
    with_first_project_snapshot,
    workspace_snapshot,
)
from dashpot.core.model import (
    AgentRun,
    IssueActivity,
    LinkedPullRequest,
    OpenBlocker,
)
from dashpot.issues.local_markdown_issues import parse_local_markdown_issue
from dashpot.observation.issue_list import IssueListQuery, IssueListSummary, row_key
from dashpot.observation.list_result import ListResult
from dashpot.queries.pages import AuxiliaryObservation
from dashpot.ui.glyphs import ACTIVITY_COLUMN_GLYPH, ACTIVITY_LEGEND, MUTED_COLORS
from dashpot.ui.issue_cells import (
    ISSUE_STATE_COLUMN_GLYPH,
    LEGEND_ISSUE_STATE,
    TableCell,
    agent_state_cell,
    cells_match,
    date_cell,
    issue_number_cell,
    issue_state_cell,
)
from dashpot.ui.issue_table import (
    COLUMN_SPECS,
    COLUMNS_BY_KEY,
    DEFAULT_COLUMNS,
    TITLE_LIMIT,
    IssueTableViewState,
    build_rows,
    shown_columns,
)
from dashpot.ui.key_actions import DEFAULT_KEYS
from dashpot.ui.list_rows import column_help
from helpers import required

ROOT = Path(__file__).resolve().parents[1]
# The default columns while no row waits on a blocker.
READY_COLUMNS = tuple(key for key in DEFAULT_COLUMNS if key != "waiting_on")


def test_row_projection_respects_visible_column_order() -> None:
    selected_issue = issue(
        "test/repo#1",
        "First",
        assignees=["ned2"],
    )

    contexts, cells = build_rows(
        issue_rows(workspace_snapshot(selected_issue)),
        columns=("title", "assignees", "project"),
    )

    selected_key = row_key("issue", selected_issue.id)
    assert set(contexts) == {selected_key}
    assert cells[selected_key] == ("First", "ned2", "Test Repository")


def test_a_long_title_is_clipped_with_an_ellipsis_at_the_limit() -> None:
    long_title = "A title " + "x" * TITLE_LIMIT
    exact = issue("test/repo#1", "y" * TITLE_LIMIT)
    overlong = issue("test/repo#2", long_title)

    contexts, cells = build_rows(
        issue_rows(workspace_snapshot(exact, overlong)),
        columns=("title",),
    )

    assert cells[row_key("issue", exact.id)] == ("y" * TITLE_LIMIT,)
    (clipped,) = cells[row_key("issue", overlong.id)]
    assert len(clipped) == TITLE_LIMIT
    assert clipped == long_title[: TITLE_LIMIT - 1] + "…"
    # The row still carries the whole title for the Issue view and search.
    assert contexts[row_key("issue", overlong.id)].issue.title == long_title


def test_author_column_is_hidden_by_default_and_marks_a_missing_author() -> None:
    authored = issue("test/repo#1", "Authored")
    anonymous = issue(
        "test/repo#2",
        "Anonymous",
        author=None,
    )

    _contexts, cells = build_rows(
        issue_rows(workspace_snapshot(authored, anonymous)),
        columns=("author",),
    )

    assert "author" not in DEFAULT_COLUMNS
    assert cells[row_key("issue", authored.id)] == ("ned2",)
    assert cells[row_key("issue", anonymous.id)] == ("-",)


def test_milestone_and_type_columns_are_hidden_by_default_and_optional() -> None:
    classified = issue("test/repo#1", "Classified")
    plain = issue(
        "test/repo#2",
        "Plain",
        milestone=None,
        issueType=None,
    )

    _contexts, cells = build_rows(
        issue_rows(workspace_snapshot(classified, plain)),
        columns=("milestone", "type"),
    )

    assert "milestone" not in DEFAULT_COLUMNS
    assert "type" not in DEFAULT_COLUMNS
    assert cells[row_key("issue", classified.id)] == ("v1", "Feature")
    assert cells[row_key("issue", plain.id)] == ("-", "-")


def test_comments_column_shows_engagement_only_when_present() -> None:
    discussed = issue("test/repo#1", "Discussed")
    quiet = issue("test/repo#2", "Quiet")
    snapshot = with_first_project_snapshot(
        workspace_snapshot(discussed, quiet),
        issue_activity={
            discussed.id: IssueActivity(
                comment_count=4,
                linked_pull_requests=[
                    LinkedPullRequest(
                        number=12,
                        url="https://github.com/test/repo/pull/12",
                        state="open",
                    ),
                    LinkedPullRequest(
                        number=41,
                        url="https://github.com/test/repo/pull/41",
                        state="merged",
                    ),
                ],
            ),
            quiet.id: IssueActivity(),
        },
    )

    contexts, cells = build_rows(issue_rows(snapshot), columns=("comments",))

    assert "comments" not in DEFAULT_COLUMNS
    assert cells[row_key("issue", discussed.id)] == ("4",)
    assert cells[row_key("issue", quiet.id)] == ("-",)

    detail = issue_metadata_text(contexts[row_key("issue", discussed.id)])
    assert "Comments: 4\n" in detail
    assert (
        "Pull requests:\n"
        "  #12 open https://github.com/test/repo/pull/12\n"
        "  #41 merged https://github.com/test/repo/pull/41\n"
        "Relationships:"
    ) in detail

    quiet_detail = issue_metadata_text(contexts[row_key("issue", quiet.id)])
    assert "Comments: 0\n" in quiet_detail
    assert "Pull requests:\n  -\n" in quiet_detail


def test_issue_number_column_uses_the_bare_project_local_number() -> None:
    selected_issue = issue("test/repo#17", "Reference test")

    _contexts, cells = build_rows(
        issue_rows(workspace_snapshot(selected_issue)),
        columns=("number",),
    )

    number = cells[row_key("issue", selected_issue.id)][0]
    assert isinstance(number, Text)
    assert str(number) == "17"
    assert number.justify == "right"


def test_cells_match_only_when_they_render_alike() -> None:
    assert cells_match("Title", "Title")
    assert not cells_match("Title", "Retitled")
    assert cells_match(issue_number_cell(17), issue_number_cell(17))
    # Rich calls these Texts equal; the table would paint them differently.
    assert Text("■", style="green") == Text("■", style="red")
    assert not cells_match(Text("■", style="green"), Text("■", style="red"))
    assert not cells_match(Text("17"), Text("17", justify="right"))
    assert not cells_match(Text("17"), issue_number_cell(17))
    assert not cells_match("17", Text("17"))
    open_issue = issue("test/repo#17", "Open")
    assert not cells_match(
        issue_state_cell(open_issue, dark=True),
        issue_state_cell(open_issue, dark=False),
    )


def test_issue_date_columns_render_iso_dates() -> None:
    selected_issue = issue(
        "test/repo#17",
        "Timestamp test",
        createdAt="2026-08-25T23:30:00Z",
        updatedAt="2026-08-27T01:15:00Z",
    )

    _contexts, cells = build_rows(
        issue_rows(workspace_snapshot(selected_issue)),
        columns=("created", "last_action"),
    )

    assert cells[row_key("issue", selected_issue.id)] == (
        "2026-08-25",
        "2026-08-27",
    )
    assert date_cell(None) == "-"


def test_labels_column_renders_tracker_coloured_chips_and_carries_names() -> None:
    labelled = issue(
        "test/repo#1",
        "Labelled",
        labels=["bug", "enhancement", "zeta"],
    )
    bare = issue(
        "test/repo#2",
        "Bare",
        labels=[],
    )
    snapshot = with_first_project_snapshot(
        workspace_snapshot(labelled, bare),
        label_colors={"bug": "d73a4a", "enhancement": "a2eeef"},
    )

    _contexts, cells = build_rows(issue_rows(snapshot), columns=("labels",))

    chips = cells[row_key("issue", labelled.id)][0]
    assert isinstance(chips, Text)
    assert chips.no_wrap
    assert chips.plain == " bug   enhancement   zeta "
    styles = [str(span.style) for span in chips.spans]
    assert styles == [
        "#ffffff on #d73a4a",
        "#000000 on #a2eeef",
        "#ffffff on #6e7781",
    ]
    empty = cells[row_key("issue", bare.id)][0]
    assert isinstance(empty, Text)
    assert empty.plain == "-"


def test_priority_column_is_a_chip_in_its_source_label_colour() -> None:
    # The most urgent recognized label sets the priority and lends its colour.
    urgent = issue(
        "test/repo#1", "Urgent", labels=["bug", "priority/p3", "priority/P0"]
    )
    routine = issue(
        "test/repo#2",
        "Routine",
        labels=["low"],
    )
    snapshot = with_first_project_snapshot(
        workspace_snapshot(urgent, routine),
        label_colors={
            "bug": "d73a4a",
            "priority/P0": "b60205",
            "priority/p3": "0e8a16",
        },
    )
    result = issue_rows(snapshot)

    assert "priority" in DEFAULT_COLUMNS
    assert shown_columns(DEFAULT_COLUMNS, result.rows) == READY_COLUMNS
    for dark in (True, False):
        _contexts, cells = build_rows(result, columns=("priority", "labels"), dark=dark)

        priority, labels = cells[row_key("issue", urgent.id)]
        assert isinstance(priority, Text)
        assert priority.no_wrap
        assert priority.plain == " P0 "
        assert [str(span.style) for span in priority.spans] == ["#ffffff on #b60205"]
        # The priority labels leave the LABELS chips rather than render twice.
        assert isinstance(labels, Text)
        assert labels.plain == " bug "
        low, bare = cells[row_key("issue", routine.id)]
        assert isinstance(low, Text)
        assert low.plain == " P3 "
        assert [str(span.style) for span in low.spans] == ["#ffffff on #6e7781"]
        assert isinstance(bare, Text)
        assert bare.plain == "-"


def test_priority_column_shows_only_while_some_issue_carries_a_priority_label() -> None:
    prioritised = issue("test/repo#1", "Prioritised", "P1")
    unlabelled = issue(
        "test/repo#2",
        "Unlabelled",
        labels=["bug"],
    )
    without_priority = tuple(key for key in READY_COLUMNS if key != "priority")

    mixed = issue_rows(workspace_snapshot(prioritised, unlabelled))
    assert shown_columns(DEFAULT_COLUMNS, mixed.rows) == READY_COLUMNS
    _contexts, cells = build_rows(mixed, columns=("priority",))
    # An Issue without a priority label shows nothing: no default is
    # invented.
    absent = cells[row_key("issue", unlabelled.id)][0]
    assert isinstance(absent, Text)
    assert absent.plain == ""
    # The rows keep the order the source gave them.
    assert list(cells) == [
        row_key("issue", prioritised.id),
        row_key("issue", unlabelled.id),
    ]

    plain = issue_rows(workspace_snapshot(unlabelled))
    assert shown_columns(DEFAULT_COLUMNS, plain.rows) == without_priority
    assert shown_columns(DEFAULT_COLUMNS, ()) == without_priority
    assert shown_columns(("title", "labels"), plain.rows) == ("title", "labels")


def test_local_markdown_number_is_the_table_id() -> None:
    document = (
        ROOT / "tests" / "fixtures" / "local-markdown" / "ISSUES.md"
    ).read_text()
    document = (
        document.replace('"id": "I_kwDOUEerrs8AAAABOSTptQ"', '"id": "I_local_17"')
        .replace('"number": 9', '"number": 17')
        .replace('"reference": "ned2/dashpot#9"', '"reference": "local-17"')
        .replace('"blockedBy": ["I_blocker_1", "I_blocker_2"]', '"blockedBy": []')
    )
    local_issue = parse_local_markdown_issue(
        document,
        project_id="project:test-repo",
        path="issues/local-17.md",
    )

    _contexts, cells = build_rows(
        issue_rows(workspace_snapshot(local_issue)),
        columns=("number",),
    )

    number = cells[row_key("issue", "I_local_17")][0]
    assert isinstance(number, Text)
    assert str(number) == "17"
    assert number.justify == "right"


def test_icon_and_title_columns_are_not_sortable() -> None:
    assert not COLUMNS_BY_KEY["issue_state"].sortable
    assert not COLUMNS_BY_KEY["agent_state"].sortable
    assert not COLUMNS_BY_KEY["title"].sortable
    assert COLUMNS_BY_KEY["priority"].sortable


def test_table_view_rejects_empty_or_duplicate_column_layouts() -> None:
    view = IssueTableViewState()

    assert view.with_columns(()).columns == ("agent_state",)
    with pytest.raises(ValueError, match="duplicates"):
        view.with_columns(("title", "title"))


def test_cells_render_their_values() -> None:
    # The most active bound Agent Run sets the Glyph; no run shows nothing.
    assert str(agent_state_cell(())) == ""
    assert str(agent_state_cell(("unknown",))) == "○"
    assert str(agent_state_cell(("waiting",))) == "◐"
    assert str(agent_state_cell(("running",))) == "●"
    assert str(agent_state_cell(("running", "running"))) == "●"
    assert str(agent_state_cell(("waiting", "running", "unknown"))) == "●"
    assert str(agent_state_cell(("unknown", "waiting"))) == "◐"
    assert all(issue_number_cell(number).justify == "right" for number in (2, 10))


def test_correlated_run_state_is_visible_in_issues_and_detail() -> None:
    selected_issue = issue(
        "test/repo#1",
        "First",
        assignees=["ned2"],
    )
    run = AgentRun(
        id="codex-session:42",
        harness="codex",
        process_or_session="42",
        state="waiting",
        observation_target="/repo",
        observation_project_id="project:test-repo",
        branch="issue/1",
        issue_id=selected_issue.id,
        issue_reference_hint=selected_issue.reference,
    )
    snapshot = workspace_snapshot(selected_issue, runs=[run])
    snapshot = snapshot.model_copy(
        update={"issue_runs": {**snapshot.issue_runs, selected_issue.id: (run.id,)}}
    )

    contexts, cells = build_rows(issue_rows(snapshot))

    selected_key = row_key("issue", selected_issue.id)
    assert len(cells[selected_key]) == len(DEFAULT_COLUMNS) == 8
    number_cell = cells[selected_key][DEFAULT_COLUMNS.index("number")]
    assert str(number_cell) == "1"
    assert isinstance(number_cell, Text)
    assert number_cell.justify == "right"
    assert str(cells[selected_key][DEFAULT_COLUMNS.index("agent_state")]) == "◐"
    detail = issue_metadata_text(contexts[selected_key])
    assert "Assignees: ned2" in detail
    assert "codex-session:42 (waiting, issue/1)" in detail


def test_default_issue_filter_shows_only_open_issues() -> None:
    open_issue = issue("test/repo#1", "Open")
    closed_issue = issue(
        "test/repo#2",
        "Closed",
        state="closed",
        stateReason="completed",
        closedAt="2026-08-27T01:00:00Z",
    )

    contexts, cells = build_rows(
        issue_rows(workspace_snapshot(open_issue, closed_issue))
    )

    assert set(contexts) == set(cells) == {row_key("issue", open_issue.id)}
    assert (
        cells[row_key("issue", open_issue.id)][DEFAULT_COLUMNS.index("title")] == "Open"
    )


def test_project_with_only_closed_issues_has_no_open_issues_row() -> None:
    closed_issue = issue(
        "test/repo#2",
        "Closed",
        state="closed",
        stateReason="completed",
        closedAt="2026-08-27T01:00:00Z",
    )

    contexts, cells = build_rows(issue_rows(workspace_snapshot(closed_issue)))

    assert contexts == {}
    assert cells == {}


def test_every_column_help_is_its_description_and_the_legend_glyphs() -> None:
    """A header tooltip is the column's own definition, Glyph columns included."""
    for spec in COLUMN_SPECS:
        help_text = column_help(spec)
        assert help_text is not None
        assert help_text.startswith(DEFAULT_KEYS.fill(spec.description)), spec.key
    assert {spec.key for spec in COLUMN_SPECS if spec.glyphs} == {
        "issue_state",
        "agent_state",
    }
    assert COLUMNS_BY_KEY["issue_state"].glyphs == LEGEND_ISSUE_STATE
    assert COLUMNS_BY_KEY["agent_state"].glyphs == ACTIVITY_LEGEND
    agent_help = required(column_help(COLUMNS_BY_KEY["agent_state"]))
    assert ISSUE_STATE_COLUMN_GLYPH.meaning in required(
        column_help(COLUMNS_BY_KEY["issue_state"])
    )
    assert ACTIVITY_COLUMN_GLYPH.meaning in agent_help
    # The Issue column summarizes bound Agent Runs, which its help says.
    assert "Issue Binding" in agent_help
    assert f"clipped past {TITLE_LIMIT}" in COLUMNS_BY_KEY["title"].description


def blocked_by(*ids: str) -> dict[str, object]:
    return {"parent": None, "subIssues": [], "blockedBy": list(ids), "blocking": []}


def test_waiting_on_names_open_blockers_and_dims_the_rows_that_wait() -> None:
    ready = issue("test/repo#1", "Ready", labels=["bug"])
    other = issue("test/repo#2", "Other", labels=["bug"])
    done = issue(
        "test/repo#3",
        "Done",
        labels=["bug"],
        state="closed",
        stateReason="completed",
        closedAt="2026-08-27T00:00:00Z",
    )
    waiting = issue(
        "test/repo#4",
        "Waiting",
        labels=["bug"],
        relationships=blocked_by(ready.id, done.id, "I_elsewhere"),
    )
    crowded = issue(
        "test/repo#5",
        "Crowded",
        labels=["bug"],
        relationships=blocked_by(ready.id, other.id, waiting.id, "I_elsewhere"),
    )
    finished = issue(
        "test/repo#6",
        "Finished early",
        labels=["bug"],
        state="closed",
        stateReason="completed",
        closedAt="2026-08-27T00:00:00Z",
        relationships=blocked_by(ready.id),
    )
    snapshot = workspace_snapshot(ready, other, done, waiting, crowded, finished)
    result = issue_rows(snapshot, IssueListQuery(lifecycle="all"))

    assert shown_columns(DEFAULT_COLUMNS, result.rows) == tuple(
        key for key in DEFAULT_COLUMNS if key != "priority"
    )
    for dark in (True, False):
        _contexts, cells = build_rows(
            result, columns=("number", "title", "waiting_on", "labels"), dark=dark
        )
        muted = MUTED_COLORS[dark]

        # A Ready row names nothing and keeps its own colours.
        number, title, waiting_on, labels = cells[row_key("issue", ready.id)]
        assert isinstance(number, Text)
        assert (title, waiting_on) == ("Ready", "")
        # A closed blocker is not one; a blocker the Project does not hold
        # counts as open and is named by its identity.
        number, title, waiting_on, labels = cells[row_key("issue", waiting.id)]
        assert isinstance(waiting_on, Text)
        assert waiting_on.plain == "I_elsewhere #1"
        for cell in (number, title, waiting_on):
            assert isinstance(cell, Text)
            assert [str(span.style) for span in cell.spans] == [muted]
        # Chips keep the colours that carry their meaning.
        assert isinstance(labels, Text)
        assert muted not in {str(span.style) for span in labels.spans}
        # The first three blockers are named and the rest counted.
        crowded_on = cells[row_key("issue", crowded.id)][2]
        assert isinstance(crowded_on, Text)
        assert crowded_on.plain == "I_elsewhere #1 #2 +1"
        # A closed Issue waits on nothing, whatever blockers it still names.
        finished_on = cells[row_key("issue", finished.id)][1:3]
        assert finished_on == ("Finished early", "")


def test_waiting_on_names_a_blocker_that_only_the_blocking_issue_names() -> None:
    blocked = issue("test/repo#2", "Blocked", relationships=blocked_by())
    blocker = issue(
        "test/repo#1",
        "Blocker",
        relationships={**blocked_by(), "blocking": [blocked.id]},
    )
    snapshot = workspace_snapshot(blocker, blocked)
    result = issue_rows(snapshot, IssueListQuery(lifecycle="all"))

    _contexts, cells = build_rows(result, columns=("waiting_on",), dark=True)
    [waiting_on] = cells[row_key("issue", blocked.id)]
    assert isinstance(waiting_on, Text)
    assert waiting_on.plain == "#1"
    assert cells[row_key("issue", blocker.id)] == ("",)

    ready = issue_rows(snapshot, IssueListQuery(lifecycle="ready"))
    assert [row.issue.id for row in ready.rows] == [blocker.id]


def test_waiting_on_is_hidden_while_no_listed_issue_waits() -> None:
    ready = issue("test/repo#1", "Ready")
    finished = issue(
        "test/repo#2",
        "Finished early",
        state="closed",
        stateReason="completed",
        closedAt="2026-08-27T00:00:00Z",
        relationships=blocked_by("I_elsewhere"),
    )
    result = issue_rows(
        workspace_snapshot(ready, finished), IssueListQuery(lifecycle="all")
    )

    assert "waiting_on" in DEFAULT_COLUMNS
    assert shown_columns(DEFAULT_COLUMNS, result.rows) == READY_COLUMNS
    assert "waiting_on" not in shown_columns(DEFAULT_COLUMNS, ())
    assert not COLUMNS_BY_KEY["waiting_on"].sortable


def test_a_local_issues_comments_read_as_not_kept_whatever_was_observed() -> None:
    subject = issue(
        "test/repo#1",
        "Local",
        origin={"kind": "markdown"},
        location={"kind": "markdown", "path": "issues/1.md", "line": 1},
    )
    [row] = issue_rows(workspace_snapshot(subject)).rows
    fresh = AuxiliaryObservation(status="fresh", attempted_at=NOW, last_good_at=NOW)
    failed = AuxiliaryObservation(
        status="unavailable", attempted_at=NOW, last_good_at=None
    )

    for auxiliary in (None, fresh, failed):
        _contexts, cells = build_rows(
            ListResult(
                rows=(replace(row, auxiliary=auxiliary),),
                summary=IssueListSummary(1, 1, 1),
            ),
            columns=("comments",),
        )
        assert cells[row.key] == ("not kept",)


def test_the_column_descriptions_are_true_of_both_issue_sources() -> None:
    comments = COLUMNS_BY_KEY["comments"].description
    assert "not kept for a Local Issue" in comments
    assert "not fetched while" in comments and "unavailable when" in comments

    last_action = COLUMNS_BY_KEY["last_action"].description
    assert "on GitHub any edit, comment, or state change moves it" in last_action
    assert "a Local Issue's is the updatedAt written in its file" in last_action


def test_rows_read_open_blockers_from_their_auxiliary_facts() -> None:
    subject = issue("test/repo#1", "Subject", relationships=blocked_by("I_x"))
    [row] = issue_rows(workspace_snapshot(subject)).rows

    def waiting_on(auxiliary: AuxiliaryObservation | None) -> TableCell:
        observed = replace(row, auxiliary=auxiliary)
        _contexts, cells = build_rows(
            ListResult(rows=(observed,), summary=IssueListSummary(1, 1, 1)),
            columns=("waiting_on",),
        )
        return cells[row.key][0]

    elsewhere = OpenBlocker(id="I_x", reference="other/repo#12", number=12)
    observed = waiting_on(
        AuxiliaryObservation(
            status="fresh",
            attempted_at=NOW,
            last_good_at=NOW,
            open_blockers=(elsewhere,),
        )
    )
    # A blocker in another Repository is named by its whole Reference.
    assert isinstance(observed, Text)
    assert observed.plain == "other/repo#12"
    assert waiting_on(None) == "not fetched"
    unavailable = AuxiliaryObservation(
        status="unavailable", attempted_at=NOW, last_good_at=None
    )
    assert waiting_on(unavailable) == "unavailable"
    # A page whose source reported no blockers says nothing either way.
    silent = AuxiliaryObservation(status="fresh", attempted_at=NOW, last_good_at=NOW)
    assert waiting_on(silent) == "not fetched"

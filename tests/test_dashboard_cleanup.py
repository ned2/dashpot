"""The ``x`` key: preview, select, confirm, and report a Cleanup on the dashboard.

Observation stays passive; a Cleanup runs only on the key, only after a
person selects targets from the preview and confirms, and its result is
observed the passive way afterwards ([ADR 0019]).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from typing import Literal

import pytest
from textual.containers import VerticalScroll
from textual.pilot import Pilot
from textual.widgets import Button, Collapsible, Static

import factories
from app_harness import (
    RELEASE_TIMEOUT,
    SequenceCollector,
    await_screen,
    dashboard_app,
    first_load_landed,
    footer_showing,
    issue,
    legend_keys_text,
    mounted_screen,
    settle_screen,
    toast_titles,
    toasts,
    with_first_project,
    with_first_project_snapshot,
    workspace_snapshot,
)
from dashpot.core.model import Branch, LastFetch, WorkspaceSnapshot
from dashpot.core.runtime_events import SubagentsAcknowledged
from dashpot.observation.issue_list import row_key
from dashpot.repository.cleanup import (
    SUB_AGENT_SCOPE,
    BranchCleanupRequest,
    CleanupBlocker,
    CleanupConfirmation,
    CleanupError,
    CleanupPreview,
    CleanupReport,
    CleanupRequest,
    CleanupTarget,
    FinishedCheck,
    IntegrationFact,
    TargetKind,
    TargetResult,
    Vacate,
    WorktreeCleanupRequest,
    inspect_cleanup,
    perform_cleanup,
    sub_agent_scope,
)
from dashpot.repository.fetch import FetchReport
from dashpot.sessions.hook_records import session_directory, state_directory
from dashpot.sessions.processes import ProcessLookup
from dashpot.ui.app import DashpotApp, current_screen
from dashpot.ui.cleanup_view import (
    FETCH_HINT,
    CleanupChoice,
    CleanupReportScreen,
    CleanupScreen,
    CleanupTargetView,
    blocker_summary,
    confirmation_lines,
    elsewhere_warning,
    freshness_line,
    target_facts,
    target_summary,
)
from dashpot.ui.key_actions import DEFAULT_KEYS
from dashpot.ui.legend import LegendScreen
from dashpot.ui.list_pane import ListPane
from dashpot.ui.marked_widgets import MarkedCheckbox
from helpers import required, reread, table_lookup, wait_until
from test_cleanup import (
    CLAUDE,
    CLAUDE_CODE_STEPS,
    PARENT,
    PARENT_SESSION,
    SESSION,
    occupied_worktree,
    publish_subagent,
    sub_agent_worktrees,
)
from test_subagent_override import acknowledgements, memory_log

ANCHOR = "/repo"
WORKTREE = "/repo.worktrees/feat"
PROJECT = "project:test-repo"
TIP = "8836fb3000000000000000000000000000000000"


def local(name: str) -> Branch:
    return Branch(
        refname=f"refs/heads/{name}",
        name=name,
        remote=None,
        head=TIP,
        committed_at="2026-08-25T00:00:00Z",
        upstream=f"origin/{name}",
    )


def remote(name: str) -> Branch:
    return Branch(
        refname=f"refs/remotes/origin/{name}",
        name=name,
        remote="origin",
        head=TIP,
        committed_at="2026-08-25T00:00:00Z",
    )


def observed(
    *branches: Branch,
    linked: bool = True,
    anchor: str = ANCHOR,
    worktree: str = WORKTREE,
) -> WorkspaceSnapshot:
    targets = [factories.target(anchor)]
    if linked:
        targets.append(factories.target(worktree, role="linked", branch="feat"))
    snapshot = with_first_project_snapshot(
        workspace_snapshot(issue("test/repo#1", "First")),
        branches=list(branches),
        observation_targets=tuple(targets),
        integration_ref="refs/remotes/origin/main",
        branch_anchor=anchor,
    )
    return with_first_project(snapshot, anchors=(anchor,), primary_anchor=anchor)


BEFORE = observed(local("main"), remote("main"), local("feat"), remote("feat"))
AFTER = observed(local("main"), remote("main"), linked=False)

BRANCH_REQUEST = BranchCleanupRequest(Path(ANCHOR), "feat")
WORKTREE_REQUEST = WorktreeCleanupRequest(Path(ANCHOR), Path(WORKTREE))
INTEGRATED = IntegrationFact(
    integration_ref="refs/remotes/origin/main",
    unintegrated_commits=0,
    content_integrated=None,
)


def target(
    kind: TargetKind,
    identity: str,
    label: str,
    *,
    ref: str | None = None,
    path: str | None = None,
    remote_name: str | None = None,
    requires: str | None = None,
    blockers: tuple[CleanupBlocker, ...] = (),
    consequences: tuple[str, ...] = (),
) -> CleanupTarget:
    return CleanupTarget(
        identity=identity,
        kind=kind,
        label=label,
        expected=TIP,
        ref=ref,
        remote=remote_name,
        path=path,
        integration=INTEGRATED if kind != "worktree" else None,
        observed_at=None,
        requires=requires,
        blockers=blockers,
        consequences=consequences,
    )


LOCAL = target(
    "local-branch",
    "local:refs/heads/feat",
    "Local Branch",
    ref="refs/heads/feat",
    consequences=(f"deletes refs/heads/feat at {TIP[:7]}",),
)
REMOTE = target(
    "remote-branch",
    "remote:origin:refs/heads/feat",
    "Branch at origin",
    ref="refs/remotes/origin/feat",
    remote_name="origin",
    blockers=(
        CleanupBlocker(
            kind="unintegrated",
            detail="2 commits not reachable from origin/main",
        ),
    ),
)
TREE = target(
    "worktree",
    f"worktree:{WORKTREE}",
    "Worktree",
    path=WORKTREE,
    consequences=(f"removes {WORKTREE} with git worktree remove",),
)
ATTACHED = target(
    "local-branch",
    "local:refs/heads/feat",
    "Local Branch",
    ref="refs/heads/feat",
    requires=TREE.identity,
)


def preview(
    kind: Literal["branch", "worktree"],
    subject: str,
    *targets: CleanupTarget,
    ignored: tuple[str, ...] = (),
    fingerprint: str = "0123456789abcdef",
) -> CleanupPreview:
    return CleanupPreview(
        kind=kind,
        subject=subject,
        anchor=ANCHOR,
        targets=targets,
        ignored=ignored,
        refusals=(),
        fingerprint=fingerprint,
    )


BRANCH_PREVIEW = preview("branch", "feat", LOCAL, REMOTE)
WORKTREE_PREVIEW = preview(
    "worktree", WORKTREE, TREE, ATTACHED, ignored=(".venv/", ".dashpot/state/")
)


def report(
    shown: CleanupPreview,
    *results: TargetResult,
    changed: bool = False,
    refusals: tuple[str, ...] = (),
) -> CleanupReport:
    return CleanupReport(
        kind=shown.kind,
        subject=shown.subject,
        anchor=shown.anchor,
        dry_run=False,
        performed=not changed and not refusals,
        preview=shown,
        changed=changed,
        refusals=refusals,
        results=results,
    )


def deleted(one: CleanupTarget) -> TargetResult:
    return TargetResult(
        identity=one.identity,
        kind=one.kind,
        label=one.label,
        expected=one.expected,
        outcome="deleted",
        detail=f"deleted {one.label}",
        recovery=f"git branch feat {TIP}",
    )


def refused(one: CleanupTarget) -> TargetResult:
    return TargetResult(
        identity=one.identity,
        kind=one.kind,
        label=one.label,
        expected=one.expected,
        outcome="refused",
        detail=f"{one.label} moved after the preview",
    )


class FakeCleaner:
    """An adapter that answers scripted previews and reports, recording each call."""

    def __init__(
        self, *previews: CleanupPreview | Exception, reports: Sequence[object] = ()
    ) -> None:
        self.previews = list(previews)
        self.reports = list(reports)
        self.requests: list[CleanupRequest] = []
        self.protected: list[tuple[Path, ...]] = []
        self.confirmations: list[CleanupConfirmation] = []
        self.vacated: Vacate | None = None
        self.release = Event()
        self.release.set()

    def inspect(
        self, request: CleanupRequest, *, protected: Sequence[Path]
    ) -> CleanupPreview:
        self.requests.append(request)
        self.protected.append(tuple(protected))
        answer = self.previews.pop(0) if self.previews else BRANCH_PREVIEW
        if isinstance(answer, Exception):
            raise answer
        return answer

    def perform(
        self,
        confirmation: CleanupConfirmation,
        *,
        protected: Sequence[Path],
        vacated: Vacate,
    ) -> CleanupReport:
        self.confirmations.append(confirmation)
        self.vacated = vacated
        self.release.wait(timeout=RELEASE_TIMEOUT)
        answer = self.reports.pop(0)
        if isinstance(answer, Exception):
            raise answer
        assert isinstance(answer, CleanupReport)
        return answer


async def focus_row(
    app: DashpotApp, pilot: Pilot[None], pane_id: str, key: str
) -> None:
    """Focus a list pane and put its cursor on the row with ``key``."""
    pane = app.query_one(f"#{pane_id}", ListPane)
    pane.table.focus()
    await pilot.pause()
    pane.table.move_cursor(row=pane.table.get_row_index(key), animate=False)
    await app.workers.wait_for_complete()


def cleanup_screen(app: DashpotApp) -> CleanupScreen:
    return required(mounted_screen(app, CleanupScreen))


def confirm_button(app: DashpotApp) -> Button:
    return cleanup_screen(app).query_one("#cleanup-confirm", Button)


def choices(app) -> dict[str, CleanupChoice | None]:
    return {one.target.identity: one.choice() for one in cleanup_screen(app).targets()}


def marks(targets) -> list[str]:
    return [one.render().plain[:3] for one in targets.values()]


def details(app) -> str:
    return "\n".join(
        str(one.render())
        for one in cleanup_screen(app).query("#cleanup-targets Static")
    )


def problem_text(app: DashpotApp) -> str:
    return str(cleanup_screen(app).query_one("#cleanup-problem", Static).render())


def callout_text(app: DashpotApp) -> str:
    """The confirmation callout as a person reads it, or "" while it is hidden."""
    callout = cleanup_screen(app).query_one("#cleanup-callout")
    if not callout.display:
        return ""
    return "\n".join(str(one.render()) for one in callout.query(Static))


BRANCH_KEY = row_key("branch", PROJECT, "feat")
WORKTREE_KEY = row_key("worktree", PROJECT, WORKTREE)


@pytest.mark.asyncio
async def test_x_on_a_branch_row_previews_selects_performs_and_notifies() -> None:
    cleaner = FakeCleaner(
        BRANCH_PREVIEW, reports=[report(BRANCH_PREVIEW, deleted(LOCAL))]
    )
    collector = SequenceCollector(BEFORE, AFTER)
    app = dashboard_app(collector, refresh_seconds=0, cleaner=cleaner)

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.pause()
        await focus_row(app, pilot, "branches-pane", BRANCH_KEY)

        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        await pilot.pause()

        assert cleaner.requests == [BRANCH_REQUEST]
        assert cleaner.protected == [(Path.cwd().resolve(), Path(ANCHOR))]
        assert app.cleanups.cleaning == {PROJECT: "feat"}
        assert str(screen.query_one("#cleanup-title", Static).render()) == (
            "Delete Branch"
        )
        targets = choices(app)
        assert targets[LOCAL.identity] is None
        assert required(targets[REMOTE.identity]).disabled is True
        assert screen.selected() == (LOCAL.identity,)
        assert confirm_button(app).variant == "error"
        assert problem_text(app) == ""
        assert not screen.query("#cleanup-target-0")
        assert marks({REMOTE.identity: targets[REMOTE.identity]}) == ["▐ ▌"]
        # Deleting a Branch removes no Worktree a sub-agent could be in.
        assert not screen.query("#cleanup-scope")

        await pilot.click("#cleanup-confirm")
        await wait_until(lambda: app.store.revision == 2)

        assert cleaner.confirmations == [
            CleanupConfirmation(BRANCH_REQUEST, "0123456789abcdef", (LOCAL.identity,))
        ]
        assert cleaner.vacated == app.vacated
        assert toasts(app) == ["Deleted Local Branch"]
        assert toast_titles(app) == ["Test Repository cleanup"]
        assert app.cleanups.cleaning == {}
        assert not isinstance(current_screen(app), CleanupReportScreen)
        # What the deletion changed is observed passively afterwards.
        assert collector.calls == 2

        assert sorted(row.name for row in app.store.query_branches().rows) == ["main"]
        # The deleted row's neighbour holds the cursor, so the next x is one press away.
        pane = app.query_one("#branches-pane", ListPane)
        assert pane.highlighted() == (row_key("branch", PROJECT, "main"), 0)


@pytest.mark.asyncio
async def test_a_refused_cleanup_keeps_its_detailed_report() -> None:
    cleaner = FakeCleaner(
        BRANCH_PREVIEW, reports=[report(BRANCH_PREVIEW, refused(LOCAL))]
    )
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0, cleaner=cleaner)

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "branches-pane", BRANCH_KEY)
        await pilot.press("x")
        await await_screen(app, CleanupScreen)
        await pilot.press("space")
        await pilot.click("#cleanup-confirm")
        screen = await await_screen(app, CleanupReportScreen)

        report_text = str(screen.query_one("#cleanup-report", Static).render())
        assert "refused        Local Branch refs/heads/feat" in report_text
        assert "Local Branch moved after the preview" in report_text
        assert toasts(app) == ["Refused Local Branch"]
        assert toast_titles(app) == ["Test Repository cleanup"]


# Git's own words and paths a person chose, each of which reads as markup.
REJECTED = "! [remote rejected] feat -> feat (pre-receive hook declined)"
BRACKETED = "/src/proj[/old]/wt-[wip]"


@pytest.mark.asyncio
async def test_a_report_carrying_git_text_and_bracketed_paths_shows_them_verbatim() -> (
    None
):
    rejected = refused(LOCAL).model_copy(
        update={"detail": f"{REJECTED} at {BRACKETED}"}
    )
    cleaner = FakeCleaner(BRANCH_PREVIEW, reports=[report(BRANCH_PREVIEW, rejected)])
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0, cleaner=cleaner)

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "branches-pane", BRANCH_KEY)
        await pilot.press("x")
        await await_screen(app, CleanupScreen)
        await pilot.press("space")
        await pilot.click("#cleanup-confirm")
        screen = await await_screen(app, CleanupReportScreen)

        report_text = str(screen.query_one("#cleanup-report", Static).render())
        assert f"{REJECTED} at {BRACKETED}" in report_text


@pytest.mark.asyncio
async def test_a_preview_naming_bracketed_paths_shows_them_verbatim() -> None:
    worktree = TREE.model_copy(
        update={
            "path": BRACKETED,
            "blockers": (
                CleanupBlocker(
                    kind="nested-worktree",
                    detail=f"the Worktree {BRACKETED}/[inner] is inside this one",
                    command=f"dashpot worktree remove '{BRACKETED}/[inner]'",
                ),
            ),
        }
    )
    shown = preview("worktree", BRACKETED, worktree)
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0)
    async with app.run_test(size=(120, 40)) as pilot:
        await app.push_screen(CleanupScreen(WORKTREE_REQUEST, shown))
        await settle_screen(app, pilot, "the Cleanup preview")
        screen = cleanup_screen(app)
        subject = screen.query_one("#cleanup-subject", Static)
        assert str(subject.render()) == "wt-[wip]"
        assert str(subject.tooltip) == BRACKETED
        reasons = [str(one.render()) for one in screen.query(".cleanup-blocker")]
        assert f"the Worktree {BRACKETED}/[inner] is inside this one" in reasons
        await pilot.press("shift+tab", "enter")
        assert f"dashpot worktree remove '{BRACKETED}/[inner]'" in details(app)


@pytest.mark.asyncio
async def test_a_failed_inspection_is_notified_as_written() -> None:
    cleaner = FakeCleaner(CleanupError(f"cannot read {BRACKETED}: {REJECTED}"))
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0, cleaner=cleaner)

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "branches-pane", BRANCH_KEY)
        await pilot.press("x")
        await wait_until(lambda: bool(toasts(app)))

        (notification,) = app._notifications
        assert notification.message.endswith(f"cannot read {BRACKETED}: {REJECTED}")
        assert notification.markup is False


@pytest.mark.asyncio
async def test_an_unavailable_target_can_never_stay_selected() -> None:
    cleaner = FakeCleaner(BRANCH_PREVIEW)
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0, cleaner=cleaner)

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "branches-pane", BRANCH_KEY)
        await pilot.press("x")
        await await_screen(app, CleanupScreen)
        await pilot.pause()

        targets = choices(app)
        required(targets[REMOTE.identity]).value = True
        await pilot.pause()

        assert cleanup_screen(app).selected() == (LOCAL.identity,)
        assert confirm_button(app).variant == "error"


@pytest.mark.asyncio
async def test_escape_cancels_and_performs_nothing() -> None:
    cleaner = FakeCleaner(BRANCH_PREVIEW)
    collector = SequenceCollector(BEFORE)
    app = dashboard_app(collector, refresh_seconds=0, cleaner=cleaner)

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "branches-pane", BRANCH_KEY)
        await pilot.press("x")
        await await_screen(app, CleanupScreen)
        await pilot.press("space")
        await pilot.press("escape")
        await pilot.pause()

        assert not isinstance(current_screen(app), CleanupScreen)
        assert cleaner.confirmations == []
        assert app.cleanups.cleaning == {}
        assert collector.calls == 1
        assert toasts(app) == []


@pytest.mark.asyncio
async def test_a_changed_preview_reopens_for_another_confirmation() -> None:
    revised = preview("branch", "feat", LOCAL, fingerprint="fedcba9876543210")
    cleaner = FakeCleaner(
        BRANCH_PREVIEW,
        reports=[
            report(
                BRANCH_PREVIEW,
                changed=True,
                refusals=(
                    "the observed state changed since the preview; confirm again "
                    "against the revised preview",
                ),
            ).model_copy(update={"preview": revised}),
            report(revised, deleted(LOCAL)),
        ],
    )
    app = dashboard_app(
        SequenceCollector(BEFORE, AFTER), refresh_seconds=0, cleaner=cleaner
    )

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "branches-pane", BRANCH_KEY)
        await pilot.press("x")
        await await_screen(app, CleanupScreen)
        await pilot.press("space")
        await pilot.click("#cleanup-confirm")
        await wait_until(
            lambda: (
                (screen := mounted_screen(app, CleanupScreen)) is not None
                and screen.changed
            )
        )
        await pilot.pause()

        # Nothing was performed; the revised preview asks again, and the
        # Project stays held meanwhile.
        assert len(cleaner.confirmations) == 1
        assert app.cleanups.cleaning == {PROJECT: "feat"}
        help_text = str(cleanup_screen(app).query_one("#cleanup-help", Static).render())
        assert help_text.startswith("The observed state changed since the preview")
        assert cleanup_screen(app).preview.fingerprint == "fedcba9876543210"
        assert cleanup_screen(app).selected() == (LOCAL.identity,)
        assert toasts(app)[-1].startswith(
            "Test Repository: the observed state changed since the preview"
        )

        await pilot.press("space")
        await pilot.click("#cleanup-confirm")
        await wait_until(lambda: app.cleanups.cleaning == {})
        assert cleaner.confirmations[1].fingerprint == "fedcba9876543210"
        assert toasts(app)[-1] == "Deleted Local Branch"
        assert not isinstance(current_screen(app), CleanupReportScreen)


@pytest.mark.asyncio
async def test_a_worktree_starts_with_its_branch_and_discloses_ignored_content() -> (
    None
):
    cleaner = FakeCleaner(
        WORKTREE_PREVIEW,
        reports=[report(WORKTREE_PREVIEW, deleted(TREE), deleted(ATTACHED))],
    )
    app = dashboard_app(
        SequenceCollector(BEFORE, AFTER), refresh_seconds=0, cleaner=cleaner
    )

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "worktrees-pane", WORKTREE_KEY)
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        await pilot.pause()

        assert cleaner.requests == [WORKTREE_REQUEST]
        assert str(screen.query_one("#cleanup-title", Static).render()) == (
            "Remove Worktree"
        )
        targets = choices(app)
        shown = details(app)
        assert "Commits integrated into origin/main." in shown
        assert "Requires removing Worktree." in shown
        assert "Includes 2 ignored paths and their contents." in shown
        # No tick stands between a person and the ignored content: the
        # dialog discloses it instead.
        assert not screen.query("#cleanup-ignored")
        assert str(screen.query_one("#cleanup-scope", Static).render()) == (
            "Sub-agents of Agent Sessions outside this Repository, and Claude Code "
            "sub-agents waiting on background work of their own, are not checked."
        )

        # The Branch is additional to the fixed Worktree subject, and a
        # Worktree and its Branch are normally finished together.
        assert targets[TREE.identity] is None
        assert marks({ATTACHED.identity: targets[ATTACHED.identity]}) == ["▐X▌"]
        assert screen.selected() == (TREE.identity, ATTACHED.identity)
        assert problem_text(app) == ""
        assert confirm_button(app).variant == "error"
        assert str(confirm_button(app).label) == "Remove Worktree"
        assert callout_text(app) == (
            f"Confirming will:\nremove Worktree {WORKTREE}\n"
            "  with 2 ignored paths and their contents: .venv/, .dashpot/state/\n"
            "delete local Branch feat"
        )

        await pilot.click("#cleanup-confirm")
        await wait_until(lambda: app.cleanups.cleaning == {})
        assert cleaner.confirmations == [
            CleanupConfirmation(
                WORKTREE_REQUEST,
                "0123456789abcdef",
                (TREE.identity, ATTACHED.identity),
                delete_ignored=True,
            )
        ]
        assert toasts(app) == ["Removed Worktree\nDeleted Local Branch"]
        assert not isinstance(current_screen(app), CleanupReportScreen)


BLOCKED_TREE = target(
    "worktree",
    f"worktree:{WORKTREE}",
    "Worktree",
    path=WORKTREE,
    blockers=(CleanupBlocker(kind="dirty", detail="1 changed path"),),
)
HELD = target(
    "local-branch",
    "local:refs/heads/feat",
    "Local Branch",
    ref="refs/heads/feat",
    requires=BLOCKED_TREE.identity,
    blockers=(
        CleanupBlocker(
            kind="checked-out",
            detail=f"checked out at {WORKTREE}, whose removal is blocked",
        ),
    ),
)
BLOCKED_WORKTREE_PREVIEW = preview("worktree", WORKTREE, BLOCKED_TREE, HELD)


@pytest.mark.asyncio
async def test_a_target_wraps_its_reasons_beside_its_marker_never_beneath() -> None:
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0)
    async with app.run_test(size=(72, 40)) as pilot:
        await app.push_screen(CleanupScreen(WORKTREE_REQUEST, BLOCKED_WORKTREE_PREVIEW))
        await settle_screen(app, pilot, "the Cleanup preview")
        views = cleanup_screen(app).query(CleanupTargetView)
        assert len(views) == 2
        # The Worktree's reason is too long for one line here, so it wraps.
        reason = views.first().query(".cleanup-blocker").first(Static)
        assert reason.region.height > 1
        for view in views:
            marker = view.query_one(".cleanup-availability", Static)
            assert str(marker.render()) == "BLOCKED"
            assert marker.region.y == view.region.y
            for line in view.query_one(".cleanup-target-body").query(Static):
                assert line.region.right <= marker.region.x


@pytest.mark.asyncio
async def test_a_blocked_worktree_holds_its_branch_unavailable() -> None:
    cleaner = FakeCleaner(BLOCKED_WORKTREE_PREVIEW)
    app = dashboard_app(
        SequenceCollector(BEFORE, AFTER), refresh_seconds=0, cleaner=cleaner
    )

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "worktrees-pane", WORKTREE_KEY)
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")

        targets = choices(app)
        assert len(targets) == 2
        assert targets[BLOCKED_TREE.identity] is None
        assert required(targets[HELD.identity]).disabled is True
        shown = details(app)
        assert "1 changed path" in shown
        assert f"checked out at {WORKTREE}, whose removal is blocked" in shown
        unavailable = screen.query_one("#cleanup-unavailable", Static)
        assert str(unavailable.render()) == "Nothing here can be deleted."
        # It heads the targets rather than sitting by the buttons.
        assert unavailable.region.y < screen.query_one("#cleanup-targets").region.y
        assert problem_text(app) == ""
        assert not screen.query("#cleanup-confirm")
        # A blocked Worktree claims no absence of occupants to qualify.
        assert not screen.query("#cleanup-scope")
        assert app.focused is not None
        assert app.focused.id == "cleanup-cancel"
        assert marks({HELD.identity: targets[HELD.identity]}) == ["▐ ▌"]
        assert cleaner.confirmations == []
        await pilot.press("enter")
        await wait_until(lambda: not isinstance(current_screen(app), CleanupScreen))
        assert app.cleanups.cleaning == {}


UNCHECKED = "Processes running inside this Worktree were not all checked: lsof failed."


@pytest.mark.asyncio
async def test_a_removable_worktree_says_its_processes_went_unchecked() -> None:
    """The same sentence ``worktree check`` and ``worktree remove`` print (ADR 0104)."""
    shown = WORKTREE_PREVIEW.model_copy(update={"unchecked_processes": UNCHECKED})
    app = dashboard_app(
        SequenceCollector(BEFORE, AFTER),
        refresh_seconds=0,
        cleaner=FakeCleaner(shown),
    )

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "worktrees-pane", WORKTREE_KEY)
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")

        scope = screen.query_one("#cleanup-scope", Static)
        unchecked = screen.query_one("#cleanup-unchecked-processes", Static)
        assert str(unchecked.render()) == UNCHECKED
        assert scope.region.y < unchecked.region.y
        assert unchecked.region.y < screen.query_one("#cleanup-targets").region.y
        await pilot.press("escape")
        await wait_until(lambda: not isinstance(current_screen(app), CleanupScreen))


@pytest.mark.asyncio
async def test_a_process_inside_the_worktree_is_named_beside_it() -> None:
    process = CleanupBlocker(
        kind="process",
        detail=f"A process is running inside this Worktree: pid 4242 (node) "
        f"at {WORKTREE}/web. Removing the Worktree would delete the directory "
        "it works in: end it or move it out of the Worktree.",
        command="ps -ww -o pid=,args= -p 4242",
    )
    tree = TREE.model_copy(update={"blockers": (process,)})
    shown = preview("worktree", WORKTREE, tree, ATTACHED).model_copy(
        update={"unchecked_processes": UNCHECKED}
    )
    app = dashboard_app(
        SequenceCollector(BEFORE, AFTER),
        refresh_seconds=0,
        cleaner=FakeCleaner(shown),
    )

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "worktrees-pane", WORKTREE_KEY)
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")

        reason = (
            screen.query_one(CleanupTargetView).query(".cleanup-blocker").first(Static)
        )
        assert str(reason.render()) == (
            "A process is running inside this Worktree; end it or move it out "
            "before removal."
        )
        assert "pid 4242 (node)" in details(app)
        assert "ps -ww -o pid=,args= -p 4242" in details(app)
        # A blocked Worktree claims no absence of occupants to qualify.
        assert not screen.query("#cleanup-unchecked-processes")
        await pilot.press("escape")
        await wait_until(lambda: not isinstance(current_screen(app), CleanupScreen))


@dataclass(frozen=True, slots=True)
class InspectingCleaner:
    """The real Cleanup inspection and performance, over a fake process table."""

    lookup: ProcessLookup
    finished: FinishedCheck | None = None

    def inspect(
        self, request: CleanupRequest, *, protected: Sequence[Path]
    ) -> CleanupPreview:
        return inspect_cleanup(
            request, lookup=self.lookup, protected=protected, finished=self.finished
        )

    def perform(
        self,
        confirmation: CleanupConfirmation,
        *,
        protected: Sequence[Path],
        vacated: Vacate,
    ) -> CleanupReport:
        return perform_cleanup(
            confirmation,
            lookup=self.lookup,
            protected=protected,
            finished=self.finished,
            vacated=vacated,
        )


@pytest.mark.asyncio
async def test_a_live_sub_agent_blocks_the_worktree_until_a_person_vouches(
    tmp_path: Path,
) -> None:
    """Only the sub-agents hold the Worktree, so a person may acknowledge them.

    The dialog names each session and its count beside an explicit,
    never-focused toggle; confirming without the tick removes nothing, and
    with it the Worktree goes, and its Branch only when ticked (ADR 0112).
    """
    root, target_path, _sibling = sub_agent_worktrees(tmp_path)
    publish_subagent(session_directory(root), root, "SubagentStart", "a686b12")
    cleaner = InspectingCleaner(table_lookup({PARENT.pid: PARENT}))
    snapshot = observed(
        local("main"), local("feat"), anchor=str(root), worktree=str(target_path)
    )
    log = memory_log()
    app = dashboard_app(
        SequenceCollector(snapshot), refresh_seconds=0, cleaner=cleaner, event_log=log
    )

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(
            app, pilot, "worktrees-pane", row_key("worktree", PROJECT, str(target_path))
        )
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")

        shown = details(app)
        assert (
            "One may be working here: Dashpot cannot tell where a sub-agent works. "
            "Wait for it to finish, or end that session if none is still working."
            in shown
        )
        assert f"Claude Code session {PARENT_SESSION}" in shown
        assert "a686b12" in shown
        sessions = screen.query_one("#cleanup-despite-sessions", Static)
        assert str(sessions.render()) == (
            "Sub-agents listed as working, which Dashpot cannot place:\n"
            f"  Claude Code session {PARENT_SESSION}: 1 sub-agent"
        )
        toggle = screen.query_one("#cleanup-despite-subagents", MarkedCheckbox)
        assert toggle.value is False
        assert app.focused is not toggle
        assert not screen.query("#cleanup-unavailable")
        assert str(screen.query_one("#cleanup-scope", Static).render()) == (
            SUB_AGENT_SCOPE
        )
        assert problem_text(app) == (
            "Wait for the listed sub-agents to finish, or confirm that none of "
            "them works in this Worktree."
        )
        assert callout_text(app) == ""

        await pilot.click("#cleanup-confirm")
        await pilot.pause()
        assert isinstance(current_screen(app), CleanupScreen)
        assert toasts(app) == [
            "Wait for the listed sub-agents to finish, or confirm that none of "
            "them works in this Worktree."
        ]
        assert target_path.exists()

        await pilot.click("#cleanup-despite-subagents")
        await wait_until(lambda: problem_text(app) == "")
        assert reread(lambda: toggle.value) is True
        assert callout_text(app) == (
            f"Confirming will:\nremove Worktree {target_path}\n"
            "  despite 1 sub-agent listed as working in 1 session"
        )
        # The Branch was held only by the Worktree; acknowledging the
        # sub-agents frees it to be chosen, never chosen for the person.
        assert screen.selected() == (f"worktree:{target_path}",)

        await pilot.click("#cleanup-confirm")
        await wait_until(lambda: app.cleanups.cleaning == {})
    assert not target_path.exists()
    assert factories.git(root, "branch", "--list", "feat")
    assert acknowledgements(log) == [
        SubagentsAcknowledged(agents=("a686b12",), outcome="deleted")
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("started_in", ["sibling", "root"])
async def test_a_removal_is_offered_only_where_the_main_checkout_is_known(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, started_in: str
) -> None:
    root, target_path, sibling = sub_agent_worktrees(tmp_path)
    factories.keep_git_directory_apart(root, tmp_path / "apart.git")
    factories.git(root, "worktree", "repair", str(target_path), str(sibling))
    monkeypatch.chdir({"sibling": sibling, "root": root}[started_in])
    snapshot = observed(
        local("main"), local("feat"), anchor=str(sibling), worktree=str(target_path)
    )
    app = dashboard_app(
        SequenceCollector(snapshot),
        refresh_seconds=0,
        cleaner=InspectingCleaner(table_lookup({})),
    )

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(
            app, pilot, "worktrees-pane", row_key("worktree", PROJECT, str(target_path))
        )
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")

        shown = details(app)
        if started_in == "root":
            # The way out the refusal names.
            assert "the main checkout" not in shown
            assert screen.query("#cleanup-confirm")
            return
        assert "the records at the main checkout could not be read" in shown
        assert "run the Cleanup from the main checkout" in shown
        assert screen.query("#cleanup-unavailable")
        assert not screen.query("#cleanup-confirm")
        assert not screen.query("#cleanup-despite-subagents")
    assert target_path.exists()


@pytest.mark.asyncio
async def test_a_removable_worktree_says_which_sub_agents_go_unchecked(
    tmp_path: Path,
) -> None:
    """The gap #357 accepted, stated beside the removal it qualifies.

    A sub-agent of a session placed outside the Repository is not counted,
    so the Worktree is offered for removal with the scope said plainly
    beneath the fetch freshness, above the targets.
    """
    root, target_path, _sibling = sub_agent_worktrees(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    publish_subagent(state_directory(), elsewhere, "SubagentStart", "a686b12")
    cleaner = InspectingCleaner(table_lookup({PARENT.pid: PARENT}))
    snapshot = observed(
        local("main"), local("feat"), anchor=str(root), worktree=str(target_path)
    )
    app = dashboard_app(SequenceCollector(snapshot), refresh_seconds=0, cleaner=cleaner)

    async with app.run_test(size=(100, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(
            app, pilot, "worktrees-pane", row_key("worktree", PROJECT, str(target_path))
        )
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")

        assert screen.query_one("#cleanup-confirm", Button)
        scope = screen.query_one("#cleanup-scope", Static)
        assert str(scope.render()) == SUB_AGENT_SCOPE
        freshness = screen.query_one("#cleanup-freshness", Static)
        assert freshness.region.y < scope.region.y
        assert scope.region.y < screen.query_one("#cleanup-targets").region.y
        # No blocker: the session is placed outside the Repository.
        assert not screen.query(".cleanup-blocker")
        await pilot.press("escape")
        await wait_until(lambda: not isinstance(current_screen(app), CleanupScreen))
    assert target_path.exists()


@pytest.mark.asyncio
async def test_a_live_session_here_is_named_with_its_way_out(tmp_path: Path) -> None:
    target_path, (root, _target) = occupied_worktree(
        tmp_path, "claude-code", SESSION, CLAUDE
    )
    cleaner = InspectingCleaner(table_lookup({CLAUDE.pid: CLAUDE}))
    snapshot = observed(
        local("main"), local("feat"), anchor=str(root), worktree=str(target_path)
    )
    app = dashboard_app(SequenceCollector(snapshot), refresh_seconds=0, cleaner=cleaner)

    async with app.run_test(size=(80, 24)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(
            app, pilot, "worktrees-pane", row_key("worktree", PROJECT, str(target_path))
        )
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")

        # Beside the Worktree, not only in its collapsed Details: the session,
        # that it is live here, and the step that frees the Worktree.
        reason = (
            screen.query_one(CleanupTargetView).query(".cleanup-blocker").first(Static)
        )
        shown = str(reason.render())
        assert shown.startswith(f"Claude Code session {SESSION} is live here")
        assert shown.endswith(f"To free this Worktree, {CLAUDE_CODE_STEPS}.")
        assert "still recorded" not in details(app)
        assert not screen.query("#cleanup-confirm")
        await pilot.press("enter")
        await wait_until(lambda: not isinstance(current_screen(app), CleanupScreen))
    assert target_path.exists()


@pytest.mark.asyncio
async def test_x_is_refused_where_no_deletable_row_has_focus() -> None:
    cleaner = FakeCleaner(BRANCH_PREVIEW)
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0, cleaner=cleaner)

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.pause()
        await pilot.press("x")
        await pilot.pause()

        assert toasts(app) == ["Highlight a Branch or a Worktree to delete"]
        assert cleaner.requests == []
        assert not isinstance(current_screen(app), CleanupScreen)


@pytest.mark.asyncio
async def test_a_view_without_a_cleaner_refuses_the_key() -> None:
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0)

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "branches-pane", BRANCH_KEY)
        await pilot.press("x")
        await pilot.pause()

        assert toasts(app) == ["Deleting is not available in this view"]


@pytest.mark.asyncio
async def test_an_inspection_failure_is_a_toast_and_releases_the_project() -> None:
    cleaner = FakeCleaner(OSError("git vanished"))
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0, cleaner=cleaner)

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "branches-pane", BRANCH_KEY)
        await pilot.press("x")
        await wait_until(lambda: bool(toasts(app)))
        await pilot.pause()

        assert toasts(app) == ["Test Repository: git vanished"]
        assert app.cleanups.cleaning == {}
        assert not isinstance(current_screen(app), CleanupScreen)


@pytest.mark.asyncio
async def test_cleanup_and_fetch_exclude_each_other_per_project() -> None:
    cleaner = FakeCleaner(
        BRANCH_PREVIEW, reports=[report(BRANCH_PREVIEW, deleted(LOCAL))]
    )
    cleaner.release.clear()
    fetched = Event()

    def fetcher(anchor: Path) -> FetchReport:
        fetched.set()
        raise AssertionError("never fetched")

    app = dashboard_app(
        SequenceCollector(BEFORE, AFTER),
        refresh_seconds=0,
        fetcher=fetcher,
        cleaner=cleaner,
    )

    try:
        async with app.run_test(size=(140, 50)) as pilot:
            await wait_until(lambda: first_load_landed(app))
            await focus_row(app, pilot, "branches-pane", BRANCH_KEY)
            await pilot.press("x")
            await await_screen(app, CleanupScreen)
            await pilot.press("space")
            await pilot.click("#cleanup-confirm")
            await wait_until(lambda: len(cleaner.confirmations) == 1)
            await pilot.pause()

            # The perform is in flight: a fetch of the same Project is refused.
            await pilot.press("f")
            await pilot.pause()
            assert toasts(app) == [
                "Cleaning up Test Repository; fetch after it finishes"
            ]
            assert not fetched.is_set()

            cleaner.release.set()
            await wait_until(lambda: app.store.revision == 2)
            assert not isinstance(current_screen(app), CleanupReportScreen)
    finally:
        cleaner.release.set()


@pytest.mark.asyncio
async def test_a_fetch_in_flight_refuses_the_key() -> None:
    hold = Event()

    def fetcher(anchor: Path) -> FetchReport:
        hold.wait(timeout=RELEASE_TIMEOUT)
        raise OSError("stopped")

    cleaner = FakeCleaner(BRANCH_PREVIEW)
    app = dashboard_app(
        SequenceCollector(BEFORE),
        refresh_seconds=0,
        fetcher=fetcher,
        cleaner=cleaner,
    )

    try:
        async with app.run_test(size=(140, 50)) as pilot:
            await wait_until(lambda: first_load_landed(app))
            await focus_row(app, pilot, "branches-pane", BRANCH_KEY)
            await pilot.press("f")
            await wait_until(lambda: bool(app.fetches.fetching))
            await pilot.press("x")
            await pilot.pause()

            assert toasts(app) == ["Fetching Test Repository; delete after it finishes"]
            assert cleaner.requests == []
            hold.set()
            await wait_until(lambda: not app.fetches.fetching)
    finally:
        hold.set()


@pytest.mark.asyncio
async def test_x_is_listed_in_the_footer_and_the_legend() -> None:
    app = dashboard_app(
        SequenceCollector(BEFORE), refresh_seconds=0, cleaner=FakeCleaner()
    )

    async with app.run_test(size=(160, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))

        shown = await footer_showing(app, {"x"})
        assert shown["x"] == "Delete Branch/Worktree"

        await pilot.press("question_mark")
        await await_screen(app, LegendScreen)
        assert "Delete Branch/Worktree" in legend_keys_text(app)


@pytest.mark.asyncio
async def test_the_keyboard_alone_reaches_delete_in_a_small_terminal() -> None:
    """At 80x24 the reason and the buttons stay in view, and Tab reaches Delete."""
    cleaner = FakeCleaner(
        WORKTREE_PREVIEW,
        reports=[report(WORKTREE_PREVIEW, deleted(TREE), deleted(ATTACHED))],
    )
    app = dashboard_app(
        SequenceCollector(BEFORE, AFTER), refresh_seconds=0, cleaner=cleaner
    )

    async with app.run_test(size=(80, 24)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "worktrees-pane", WORKTREE_KEY)
        await pilot.press("x")
        await await_screen(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")

        # The first choice has focus, never the button, so a stray Enter
        # after x confirms nothing; the reason and the buttons are on screen
        # however much the preview above them scrolls.
        assert app.focused is not None
        assert app.focused.id == "cleanup-target-1"
        for selector in ("#cleanup-problem", "#cleanup-cancel", "#cleanup-confirm"):
            region = app.screen.query_one(selector).region
            assert region.right <= 80 and region.bottom <= 24, selector
        assert problem_text(app) == ""
        assert confirm_button(app).variant == "error"

        # The evidence disclosure, then Cancel, then the confirm button.
        await pilot.press("tab", "tab", "tab")
        assert app.focused.id == "cleanup-confirm"
        await pilot.press("enter")
        await wait_until(lambda: app.cleanups.cleaning == {})
        assert cleaner.confirmations == [
            CleanupConfirmation(
                WORKTREE_REQUEST,
                "0123456789abcdef",
                (TREE.identity, ATTACHED.identity),
                delete_ignored=True,
            )
        ]
        assert toasts(app) == ["Removed Worktree\nDeleted Local Branch"]
        assert not isinstance(current_screen(app), CleanupReportScreen)


@pytest.mark.asyncio
async def test_pressing_delete_too_early_explains_and_focuses_what_is_missing() -> None:
    """The button always answers: a premature press deletes nothing and says why."""
    blocked_local = LOCAL.model_copy(
        update={
            "blockers": (
                CleanupBlocker(kind="checked-out", detail="checked out at /elsewhere"),
            )
        }
    )
    available_remote = REMOTE.model_copy(update={"blockers": ()})
    shown = preview("branch", "feat", blocked_local, available_remote)
    cleaner = FakeCleaner(shown, reports=[report(shown, deleted(available_remote))])
    app = dashboard_app(
        SequenceCollector(BEFORE, AFTER), refresh_seconds=0, cleaner=cleaner
    )

    async with app.run_test(size=(140, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "branches-pane", BRANCH_KEY)
        await pilot.press("x")
        await await_screen(app, CleanupScreen)
        await pilot.pause()

        # No Branch preview starts with anything selected, and the callout
        # stays hidden while confirming would delete nothing.
        assert cleanup_screen(app).selected() == ()
        assert callout_text(app) == ""
        assert confirm_button(app).disabled is False
        await pilot.click("#cleanup-confirm")
        await pilot.pause()
        assert isinstance(current_screen(app), CleanupScreen)
        assert cleaner.confirmations == []
        assert toasts(app) == ["Select what to delete."]
        assert app.focused is not None
        assert app.focused.id == "cleanup-target-1"

        await pilot.press("space")
        await pilot.pause()
        assert confirm_button(app).variant == "error"
        assert str(confirm_button(app).label) == "Delete Branch"
        assert callout_text(app) == "Confirming will:\ndelete Branch feat at origin"
        await pilot.click("#cleanup-confirm")
        await wait_until(lambda: app.cleanups.cleaning == {})
        assert cleaner.confirmations == [
            CleanupConfirmation(
                BRANCH_REQUEST, "0123456789abcdef", (available_remote.identity,)
            )
        ]


PUSHED = target(
    "remote-branch",
    "remote:origin:refs/heads/feat",
    "Branch at origin",
    ref="refs/remotes/origin/feat",
    remote_name="origin",
    requires=TREE.identity,
)


@pytest.mark.asyncio
async def test_unticking_a_default_branch_retains_it_and_keeps_the_label():
    shown = preview("worktree", WORKTREE, TREE, ATTACHED, PUSHED, ignored=(".venv/",))
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0)
    async with app.run_test(size=(120, 45)) as pilot:
        confirmed: list[CleanupConfirmation | None] = []
        await app.push_screen(
            CleanupScreen(WORKTREE_REQUEST, shown), callback=confirmed.append
        )
        await pilot.pause()
        screen = cleanup_screen(app)
        assert not screen.query("#cleanup-target-0")
        # One grouping label however many Branches follow the Worktree.
        assert [str(one.render()) for one in screen.query("#cleanup-also")] == [
            "Also remove"
        ]
        assert screen.selected() == (
            TREE.identity,
            ATTACHED.identity,
            PUSHED.identity,
        )
        assert callout_text(app).splitlines()[-2:] == [
            "delete local Branch feat",
            "delete Branch feat at origin",
        ]

        required(choices(app)[ATTACHED.identity]).value = False
        required(choices(app)[PUSHED.identity]).value = False
        await pilot.pause()
        assert screen.selected() == (TREE.identity,)
        assert str(confirm_button(app).label) == "Remove Worktree"
        assert callout_text(app) == (
            f"Confirming will:\nremove Worktree {WORKTREE}\n"
            "  with 1 ignored path and its contents: .venv/"
        )
        await pilot.click("#cleanup-confirm")
        await pilot.pause()
        # Removing the Worktree is itself the acknowledgement of its content.
        assert confirmed == [
            CleanupConfirmation(
                WORKTREE_REQUEST,
                "0123456789abcdef",
                (TREE.identity,),
                delete_ignored=True,
            )
        ]


@pytest.mark.asyncio
async def test_a_remote_branch_away_from_the_local_tip_starts_unticked():
    moved = PUSHED.model_copy(update={"expected": "f" * 40})
    shown = preview("worktree", WORKTREE, TREE, ATTACHED, moved)
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0)
    async with app.run_test(size=(120, 45)) as pilot:
        await app.push_screen(CleanupScreen(WORKTREE_REQUEST, shown))
        await pilot.pause()
        screen = cleanup_screen(app)
        assert screen.selected() == (TREE.identity, ATTACHED.identity)
        assert marks(
            {one: choices(app)[one] for one in (ATTACHED.identity, moved.identity)}
        ) == ["▐X▌", "▐ ▌"]


@pytest.mark.asyncio
async def test_a_worktree_without_choices_focuses_the_body_not_the_button():
    shown = preview("worktree", WORKTREE, TREE, ignored=(".venv/",))
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0)
    async with app.run_test(size=(120, 45)) as pilot:
        await app.push_screen(CleanupScreen(WORKTREE_REQUEST, shown))
        await pilot.pause()
        assert app.focused is not None
        assert app.focused.id == "cleanup-body"
        assert confirm_button(app).variant == "error"


@pytest.mark.asyncio
async def test_blocked_choices_keep_all_reasons_and_keyboard_access_to_full_evidence():
    long_path = "/projects/" + "nested/" * 20 + "release-candidate"
    blocked = LOCAL.model_copy(
        update={
            "blockers": (
                CleanupBlocker(
                    kind="checked-out", detail=f"checked out at {long_path}"
                ),
                CleanupBlocker(
                    kind="unintegrated",
                    detail="3 unintegrated commits",
                    command="git log origin/main..feat",
                ),
            ),
            "integration": IntegrationFact(
                integration_ref="refs/remotes/origin/main",
                unintegrated_commits=3,
                content_integrated=False,
            ),
            "consequences": ("Recovery: git branch feat " + TIP,),
        }
    )
    shown = preview("branch", "feat", blocked)
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0)
    async with app.run_test(size=(80, 24)) as pilot:
        await app.push_screen(CleanupScreen(BRANCH_REQUEST, shown))
        await pilot.pause()
        screen = cleanup_screen(app)
        reasons = [str(one.render()) for one in screen.query(".cleanup-blocker")]
        # The detail is the reason, shortened to fit; the full path is in the
        # evidence below.
        assert reasons[1].startswith("checked out at /projects/nested/")
        assert reasons[1].endswith("release-candidate")
        # Judged against a Remote-Tracking Branch, the block may only be stale.
        assert (
            "3 commits not reachable from origin/main. "
            "If it has since merged, press f to fetch and check again."
        ) in reasons
        assert app.focused is not None
        assert app.focused.id == "cleanup-cancel"
        assert not screen.query("#cleanup-confirm")
        await pilot.press("shift+tab", "enter")
        evidence = screen.query_one("#cleanup-evidence-0", Collapsible)
        assert not evidence.collapsed
        assert long_path in details(app)
        facts = [str(one.render()) for one in evidence.query(".cleanup-fact Static")]
        assert facts[-2:] == ["Next", "git log origin/main..feat"]
        # The preview is for deciding; recovery commands are the CLI's record.
        assert "Recovery" not in details(app)
        body = screen.query_one("#cleanup-body")
        body.scroll_end(animate=False)
        content = evidence.query("Contents Static").last(Static)
        # Scrolling is deferred until layout, even with animation disabled.
        await wait_until(lambda: content.region.bottom <= body.region.bottom)
        assert screen.query_one("#cleanup-cancel").region.bottom <= 24
        await pilot.press("escape")
        assert not isinstance(current_screen(app), CleanupScreen)


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(80, 24), (120, 40)])
async def test_long_worktree_identity_and_all_ignored_paths_are_accessible(size):
    long_path = "/projects/worktrees/" + "release-candidate-" * 6
    tree = TREE.model_copy(update={"path": long_path})
    ignored = tuple(f"ignored-{number}/" for number in range(30))
    shown = preview("worktree", long_path, tree, ignored=ignored)
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0)
    async with app.run_test(size=size) as pilot:
        await app.push_screen(CleanupScreen(WORKTREE_REQUEST, shown))
        await settle_screen(app, pilot, "the Cleanup preview")
        screen = cleanup_screen(app)
        subject = screen.query_one("#cleanup-subject", Static)
        assert str(subject.render()) == Path(long_path).name
        # The full path is a hover away rather than a line of its own.
        assert subject.tooltip == long_path
        assert subject.region.height > 1
        assert long_path in details(app)
        paths = screen.query_one("#cleanup-paths", Collapsible)
        for _ in range(12):
            if app.focused is not None and app.focused.parent is paths:
                break
            await pilot.press("tab")
        assert app.focused is not None and app.focused.parent is paths
        await pilot.press("enter")
        assert not paths.collapsed
        inventory = screen.query_one("#cleanup-path-list", Static)
        assert str(inventory.render()).splitlines() == list(ignored)
        body = screen.query_one("#cleanup-body")
        body.scroll_end(animate=False)
        # Scrolling is deferred until layout, even with animation disabled.
        await wait_until(
            lambda: (
                inventory.region.height == len(ignored)
                and inventory.region.bottom <= body.region.bottom
            )
        )
        assert screen.query_one("#cleanup-confirm").region.bottom <= size[1]


@pytest.mark.asyncio
async def test_content_integration_and_changed_preview_keep_consequences_explicit():
    integrated = ATTACHED.model_copy(
        update={
            "integration": IntegrationFact(
                integration_ref="refs/remotes/origin/main",
                unintegrated_commits=3,
                content_integrated=True,
            )
        }
    )
    shown = preview("worktree", WORKTREE, TREE, integrated, ignored=(".venv/",))
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0)
    async with app.run_test(size=(80, 24)) as pilot:
        await app.push_screen(CleanupScreen(WORKTREE_REQUEST, shown, changed=True))
        await pilot.pause()
        screen = cleanup_screen(app)
        text = details(app)
        assert (
            "Content integrated into origin/main; 3 original commits are not retained there."
            in text
        )
        assert "Keeps each Branch below that is not selected." in text
        assert "Includes 1 ignored path and its contents." in text
        assert "Nothing was deleted. Select and confirm again." in str(
            screen.query_one("#cleanup-help", Static).render()
        )
        # A preview reopened because the state changed never re-arms the
        # default Branch choice: the person selects and confirms again.
        assert screen.selected() == (TREE.identity,)
        await pilot.press("space", "down", "up")
        # Focus moves at once; the preview scrolls the Branch into view once
        # it is laid out.
        branch = screen.targets()[1]
        await wait_until(
            lambda: app.focused is not None and branch in app.focused.ancestors
        )
        await settle_screen(app, pilot, "the focused Branch")
        branch_summary = branch.query_one(".cleanup-summary", Static)
        body = screen.query_one("#cleanup-body")
        assert branch_summary.region.bottom <= body.region.bottom
        assert branch_summary.region.y >= body.region.y


@pytest.mark.parametrize(
    ("kind", "integration_ref", "hinted"),
    [
        ("unintegrated", "refs/remotes/origin/main", True),
        ("unknown-integration", "refs/remotes/origin/main", True),
        # A local Integration Branch is not stale for want of a fetch.
        ("unintegrated", "refs/heads/main", False),
        ("unknown-integration", None, False),
        ("dirty", "refs/remotes/origin/main", False),
    ],
)
@pytest.mark.parametrize("subject", [LOCAL, PUSHED], ids=["local", "remote"])
def test_only_an_integration_block_against_a_remote_tracking_branch_hints_at_fetching(
    kind, integration_ref, hinted, subject
):
    blocker = CleanupBlocker(kind=kind, detail="counted")
    blocked = subject.model_copy(
        update={
            "blockers": (blocker,),
            "integration": IntegrationFact(
                integration_ref=integration_ref,
                unintegrated_commits=2,
                content_integrated=False,
            ),
        }
    )
    assert (
        blocker_summary(blocker, blocked).endswith(DEFAULT_KEYS.fill(FETCH_HINT))
        is hinted
    )


@pytest.mark.parametrize("stop", ["", "."])
def test_a_blocker_shown_by_its_detail_ends_before_the_hint(stop):
    detail = "its content could not be compared"
    blocker = CleanupBlocker(kind="unknown-integration", detail=detail + stop)

    def shown(integration_ref: str) -> str:
        fact = IntegrationFact(
            integration_ref=integration_ref,
            unintegrated_commits=2,
            content_integrated=None,
        )
        return blocker_summary(blocker, LOCAL.model_copy(update={"integration": fact}))

    hint = DEFAULT_KEYS.fill(FETCH_HINT)
    assert shown("refs/remotes/origin/main") == f"{detail}. {hint}"
    assert shown("refs/heads/main") == detail + stop


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["branch", "worktree"])
async def test_each_dialog_shows_why_a_branch_could_not_be_compared(kind):
    detail = (
        "3 commits not reachable from origin/main, whose content could not be "
        "compared with that of feat: fatal: unable to read blob object [1]"
    )
    unknown = {
        "blockers": (CleanupBlocker(kind="unknown-integration", detail=detail),),
        "integration": IntegrationFact(
            integration_ref="refs/remotes/origin/main",
            unintegrated_commits=3,
            content_integrated=None,
        ),
    }
    if kind == "branch":
        request = BRANCH_REQUEST
        shown = preview(kind, "feat", LOCAL.model_copy(update=unknown))
    else:
        request = WORKTREE_REQUEST
        shown = preview(kind, WORKTREE, TREE, ATTACHED.model_copy(update=unknown))
    app = dashboard_app(SequenceCollector(BEFORE), refresh_seconds=0)
    async with app.run_test(size=(80, 24)) as pilot:
        await app.push_screen(CleanupScreen(request, shown))
        await settle_screen(app, pilot, "the Cleanup preview")
        reasons = cleanup_screen(app).query(".cleanup-blocker").results(Static)
        hint = DEFAULT_KEYS.fill(FETCH_HINT)
        assert f"{detail}. {hint}" in [str(one.render()) for one in reasons]
        facts = cleanup_screen(app).query(".cleanup-fact Static").results(Static)
        assert detail in [str(one.render()) for one in facts]


@pytest.mark.parametrize(
    "detail",
    [
        "checked out at /w/tree, whose removal is blocked",
        "checked out at /w/other; remove that Worktree first",
        "being rebased at /w/other; finish or abort that rebase first",
        "being bisected at /w/other; end that bisect first",
    ],
)
def test_a_checked_out_branch_is_shown_by_its_detail(detail):
    # The detail names how the Branch is in use and where, which no fixed
    # summary could.
    blocker = CleanupBlocker(kind="checked-out", detail=detail)
    local = LOCAL.model_copy(update={"requires": TREE.identity, "blockers": (blocker,)})
    remote = PUSHED.model_copy(update={"blockers": (blocker,)})
    assert blocker_summary(blocker, local) == detail
    assert blocker_summary(blocker, remote) == detail


@pytest.mark.parametrize(
    "kind",
    [
        "nested-worktree",
        "protected",
        "ignored-content",
        "checkout-unknown",
        "hook-store",
    ],
)
def test_a_worktree_blocker_without_a_summary_is_shown_by_its_detail(kind):
    # The detail names the checkout inside, or Git's reason, which no fixed
    # summary could.
    blocker = CleanupBlocker(kind=kind, detail="the Worktree /w/inner is inside")
    blocked = TREE.model_copy(update={"blockers": (blocker,)})
    assert blocker_summary(blocker, blocked) == "the Worktree /w/inner is inside"


def test_details_identify_each_target_and_blocker_without_recovery():
    now = datetime(2026, 9, 26, 12, tzinfo=UTC)
    tip = TIP[:7]
    assert target_facts(TREE, now) == [("Path", WORKTREE), ("HEAD", tip)]
    assert target_facts(LOCAL, now) == [("Branch", "feat"), ("Commit", tip)]
    fetched = REMOTE.model_copy(
        update={"observed_at": (now - timedelta(hours=2)).isoformat()}
    )
    assert target_facts(fetched, now) == [
        ("Branch", "feat at origin"),
        ("Commit", f"{tip}, as of the last Repository fetch (2h ago)"),
        ("Lease", f"Refuses unless origin still has {tip}."),
        None,
        ("Blocked", "2 commits not reachable from origin/main"),
    ]
    # Never fetched: the commit stands without a claimed age.
    assert target_facts(REMOTE, now)[1] == ("Commit", tip)
    inspected = CleanupBlocker(
        kind="unintegrated",
        detail="1 commit not reachable from origin/main",
        command="git log origin/main..feat",
    )
    blocked = LOCAL.model_copy(update={"blockers": (inspected,)})
    assert target_facts(blocked, now)[-2:] == [
        ("Blocked", "1 commit not reachable from origin/main"),
        ("Next", "git log origin/main..feat"),
    ]
    # A detail naming a Branch keeps the Branch's case.
    named = CleanupBlocker(
        kind="integration-branch", detail="main is the Integration Branch"
    )
    assert target_facts(LOCAL.model_copy(update={"blockers": (named,)}), now)[-1] == (
        "Blocked",
        "main is the Integration Branch",
    )


SOURCE = "https://github.com/example/project.git"
ELSEWHERE = PUSHED.model_copy(
    update={
        "push_destination": "ssh://git@mirror.example.com:2222/a-long-team/project.git",
        "fetched_from": SOURCE,
    }
)


def test_a_push_destination_is_named_and_warned_of_only_where_it_is_elsewhere():
    now = datetime(2026, 9, 26, 12, tzinfo=UTC)
    shown = preview("worktree", WORKTREE, TREE, ATTACHED, ELSEWHERE)
    elsewhere = ELSEWHERE.push_destination
    assert target_summary(shown, ELSEWHERE).endswith(f"\nPush destination: {elsewhere}")
    assert target_facts(ELSEWHERE, now)[-2:] == [
        ("Push to", elsewhere),
        ("Fetched", f"from {SOURCE}"),
    ]
    assert elsewhere_warning(ELSEWHERE) is not None
    assert confirmation_lines(shown, (ELSEWHERE.identity,)) == [
        "delete Branch feat at origin",
        f"  pushed to {elsewhere}",
    ]

    same = ELSEWHERE.model_copy(update={"push_destination": SOURCE})
    assert target_summary(shown, same).endswith(f"\nPush destination: {SOURCE}")
    assert target_facts(same, now)[-1] == ("Push to", SOURCE)
    assert elsewhere_warning(same) is None
    at_source = preview("worktree", WORKTREE, TREE, ATTACHED, same)
    assert confirmation_lines(at_source, (same.identity,)) == [
        "delete Branch feat at origin"
    ]


@pytest.mark.asyncio
async def test_the_dialog_shows_the_whole_push_destination_at_80_columns():
    shown = preview("worktree", WORKTREE, TREE, ATTACHED, ELSEWHERE)
    app = dashboard_app(SequenceCollector(BEFORE))
    async with app.run_test(size=(80, 24)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await app.push_screen(CleanupScreen(WORKTREE_REQUEST, shown))
        screen = await await_screen(app, CleanupScreen)
        await settle_screen(app, pilot, "the Cleanup preview")

        body = screen.query_one("#cleanup-body", VerticalScroll)
        assert body.max_scroll_x == 0
        (warning,) = screen.query(".cleanup-warning").results(Static)
        summary = list(screen.query(".cleanup-summary").results(Static))[-1]
        for view, said in ((warning, SOURCE), (summary, ELSEWHERE.push_destination)):
            view.scroll_visible(animate=False)
            await settle_screen(app, pilot, "the scrolled preview")
            assert view.region.right <= body.region.right
            assert view.region.height == view.virtual_size.height
            drawn = "".join(
                "".join(segment.text for segment in view.render_line(row)).strip()
                for row in range(view.region.height)
            )
            # A URL wraps, so its lines are joined as they are drawn.
            assert said is not None and said in drawn.replace(" ", "")
        assert str(ELSEWHERE.push_destination) in callout_text(app)


def test_a_single_commit_reads_in_the_singular():
    def one(content_integrated: bool) -> CleanupTarget:
        fact = IntegrationFact(
            integration_ref="refs/heads/main",
            unintegrated_commits=1,
            content_integrated=content_integrated,
        )
        return LOCAL.model_copy(update={"integration": fact})

    blocker = CleanupBlocker(
        kind="unintegrated", detail="1 commit not reachable from main"
    )
    assert blocker_summary(blocker, one(False)) == "1 commit not reachable from main."
    assert target_summary(preview("branch", "feat", one(True)), one(True)).startswith(
        "Content integrated into main; 1 original commit is not retained there."
    )


def test_the_freshness_line_shows_only_where_the_preview_rests_on_remote_facts():
    now = datetime(2026, 9, 26, 12, tzinfo=UTC)
    local_fact = IntegrationFact(
        integration_ref="refs/heads/main",
        unintegrated_commits=0,
        content_integrated=None,
    )
    local_only = LOCAL.model_copy(update={"integration": local_fact})
    assert (
        freshness_line(preview("branch", "feat", local_only), LastFetch(), now) is None
    )

    # A remote Branch rests on the last fetch, dated by the preview's own
    # timestamp, else by the first target observed with one.
    fetched_at = (now - timedelta(hours=3)).isoformat()
    observed = REMOTE.model_copy(
        update={"observed_at": (now - timedelta(hours=5)).isoformat()}
    )
    shown = preview("branch", "feat", local_only, observed)
    line = freshness_line(shown, LastFetch(fetched_at), now)
    assert line is not None
    assert str(line.render()) == "Remote last fetched 3h ago"
    assert str(line.tooltip) == (
        f"Repository fetch timestamp: {fetched_at} (not per-remote verification)"
    )
    fallback = freshness_line(shown, LastFetch(unknown=True), now)
    assert fallback is not None
    assert str(fallback.render()) == "Remote last fetched 5h ago"

    # A local Branch judged against a Remote-Tracking Branch rests on it too;
    # never fetched, it says so without a timestamp to hover.
    tracked = freshness_line(preview("branch", "feat", LOCAL), LastFetch(), now)
    assert tracked is not None
    assert str(tracked.render()) == "Remote never fetched"
    assert tracked.tooltip is None

    # A time no record gives is said to be unknown, whether the Project's
    # observation or only a target found it so.
    undated = REMOTE.model_copy(update={"observed_at_unknown": True})
    for target, last_fetch in (
        (REMOTE, LastFetch(unknown=True)),
        (undated, LastFetch()),
    ):
        line = freshness_line(preview("branch", "feat", target), last_fetch, now)
        assert line is not None
        assert str(line.render()) == "Remote fetch time unknown"
        assert str(line.tooltip) == (
            "Repository fetch timestamp: unknown "
            "(a fetch that fails clears the time of the one before it)"
        )


@pytest.mark.parametrize(
    ("shown", "scope"),
    [
        (WORKTREE_PREVIEW, SUB_AGENT_SCOPE),
        (BLOCKED_WORKTREE_PREVIEW, None),
        (BRANCH_PREVIEW, None),
        (WORKTREE_PREVIEW.model_copy(update={"refusals": ("refused",)}), None),
        (preview("worktree", WORKTREE, ATTACHED), None),
    ],
    ids=["removable", "blocked", "branch", "refused", "no-worktree"],
)
def test_only_a_preview_that_would_remove_a_worktree_states_the_sub_agent_scope(
    shown: CleanupPreview, scope: str | None
) -> None:
    assert sub_agent_scope(shown) == scope

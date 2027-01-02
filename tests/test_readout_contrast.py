"""What warns a person is readable, in every box that draws it, and so is the Legend."""

from __future__ import annotations

from typing import override

import pytest
from rich.style import Style
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.geometry import Region
from textual.pilot import Pilot
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import Static

from app_harness import (
    SequenceCollector,
    await_screen,
    dashboard_app,
    first_load_landed,
    settle_screen,
    workspace_snapshot,
)
from dashpot.repository.cleanup import (
    CleanupBlocker,
    CleanupPreview,
    FinishedWorktreeList,
    SubagentWarning,
)
from dashpot.repository.cleanup.targets import (
    ListedWorker,
    SubagentListing,
    UnlistedWorker,
)
from dashpot.ui.alerts import SEVERITY_GLYPH, Alert, AlertItem
from dashpot.ui.app import DashpotApp, current_screen
from dashpot.ui.cleanup_view import CleanupChoice, CleanupScreen, CleanupTargetView
from dashpot.ui.finished_view import FinishedWorktreesScreen
from dashpot.ui.focus_table import FocusCursorTable
from dashpot.ui.glyphs import Glyph
from dashpot.ui.legend import LEGEND, LegendScreen, legend_glyphs
from dashpot.ui.peer_screen import paint_readout
from helpers import contrast, wait_until
from test_dashboard_cleanup import (
    BLOCKED_TREE,
    ELSEWHERE,
    HELD,
    PUSHED,
    TREE,
    WORKTREE,
    WORKTREE_REQUEST,
    preview,
)
from test_finished_cleanup import finished_worktree

type RemovalScreen = CleanupScreen | FinishedWorktreesScreen

# WCAG asks for this much of text at an ordinary size.
READABLE = 4.5
# WCAG asks for this much of a symbol.
DISTINCT = 3.0

LISTING = SubagentListing(
    worktree="/repo",
    liveness="live",
    issue_id="I_470",
    issue_reference_hint="example/project#470",
    workers=(
        ListedWorker(
            worker_id="a-worker",
            issue_id="I_471",
            issue_reference_hint="example/project#471",
            declared_worktree="/repo.worktrees/other",
        ),
    ),
)
SUB_AGENTS = SubagentWarning(
    session_id="s-1",
    harness="claude-code",
    agents=("a-worker", "another"),
    detail="2 sub-agents are listed as working",
    listing=LISTING,
)
HELD_BY_SUB_AGENTS = TREE.model_copy(
    update={
        "blockers": (
            CleanupBlocker(
                kind="sub-agent",
                detail=SUB_AGENTS.detail,
                session_id=SUB_AGENTS.session_id,
                harness=SUB_AGENTS.harness,
                agents=SUB_AGENTS.agents,
                listing=LISTING,
            ),
        )
    }
)
# Where a removal dialog warns a person, or marks whether a target is available.
WARNINGS = frozenset(
    {
        "#cleanup-despite-sessions",
        "#cleanup-problem",
        ".cleanup-availability",
        ".cleanup-blocker",
        ".cleanup-sub-agent-group",
        ".cleanup-warning",
        ".finished-note.-warning",
    }
)
# What a removal dialog says without alarm, which is fainter than its other text.
MUTED = "#cleanup-freshness, #cleanup-scope, .finished-note.-muted"


def removal_dialogs() -> tuple[RemovalScreen, ...]:
    """Removal dialogs that between them show every one of ``WARNINGS``."""

    def cleanup(shown: CleanupPreview) -> CleanupScreen:
        return CleanupScreen(WORKTREE_REQUEST, shown, changed=True)

    unlisted = UnlistedWorker(
        worker_id="a-worker",
        issue_id="I_471",
        issue_reference_hint="example/project#471",
        session_id="s-1",
        harness="claude-code",
        lead_worktree="/repo",
    )
    return (
        cleanup(preview("worktree", WORKTREE, BLOCKED_TREE, HELD, PUSHED)),
        cleanup(preview("worktree", WORKTREE, HELD_BY_SUB_AGENTS, PUSHED)),
        cleanup(preview("worktree", WORKTREE, TREE, ELSEWHERE)),
        cleanup(
            preview("worktree", WORKTREE, TREE, PUSHED).model_copy(
                update={"unlisted_workers": (unlisted,)}
            )
        ),
        FinishedWorktreesScreen(
            "example/project",
            FinishedWorktreeList(
                (finished_worktree("one", warnings=(SUB_AGENTS,)),),
                notes=("Not every merged Pull Request could be read.",),
            ),
        ),
    )


def drawn(widget: Widget) -> list[tuple[str, Style]]:
    """Each piece of text ``widget`` draws, once ``NO_COLOR`` has been applied."""
    return [
        (segment.text.strip(), segment.style)
        for strip in widget.render_lines(Region(0, 0, *widget.size))
        for segment in strip
        if segment.text.strip() and segment.style is not None
    ]


@pytest.mark.parametrize("theme", ["ansi-dark", "ansi-light"])
@pytest.mark.asyncio
async def test_an_ansi_theme_draws_diagnostics_on_the_terminals_own_background(
    monkeypatch: pytest.MonkeyPatch, theme: str
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    app = dashboard_app(SequenceCollector(workspace_snapshot()))

    async with app.run_test(size=(100, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        app.theme = theme
        diagnostics = app.dashboard.query_one("#diagnostics", Static)
        for severity in ("error", "warning"):
            paint_readout(
                diagnostics,
                Alert((AlertItem(severity, "what happened"),)),
                shown="-has-messages",
                text=lambda value: value.lines,
            )
            await settle_screen(app, pilot, f"the {severity} Diagnostics")
            for _, style in drawn(diagnostics):
                assert style.bgcolor is not None and style.bgcolor.is_default
                assert style.color is not None and not style.color.is_default


@pytest.mark.parametrize("theme", ["textual-dark", "textual-light"])
@pytest.mark.parametrize("no_color", [False, True])
@pytest.mark.asyncio
async def test_every_severity_is_drawn_readable_with_or_without_colour(
    monkeypatch: pytest.MonkeyPatch, theme: str, no_color: bool
) -> None:
    if no_color:
        monkeypatch.setenv("NO_COLOR", "1")
    else:
        monkeypatch.delenv("NO_COLOR", raising=False)
    app = dashboard_app(SequenceCollector(workspace_snapshot()))

    async with app.run_test(size=(100, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        assert app.no_color == no_color
        app.theme = theme
        alert = app.dashboard.query_one("#alert", Static)
        diagnostics = app.dashboard.query_one("#diagnostics", Static)

        weakest: dict[str, float] = {}
        for severity, glyph in SEVERITY_GLYPH.items():
            readout = Alert((AlertItem(severity, "what happened"),))
            paint_readout(
                alert, readout, shown="-visible", text=lambda value: value.text
            )
            paint_readout(
                diagnostics,
                readout,
                shown="-has-messages",
                text=lambda value: value.lines,
            )
            await settle_screen(app, pilot, f"the {severity} readouts")
            for box in (alert, diagnostics):
                pieces = drawn(box)
                # The symbol tells the severity where the colour does not.
                assert " ".join(text for text, _ in pieces) == (
                    f"{glyph.symbol} what happened"
                )
                assert min(contrast(style) for _, style in pieces) >= READABLE
            weakest[severity] = min(contrast(style) for _, style in drawn(diagnostics))
        # An alarm is no harder to read than the box's ordinary, muted text.
        assert min(weakest["error"], weakest["warning"]) >= weakest["info"]

        await app.run_action("legend")
        legend = await await_screen(app, LegendScreen)
        section = legend.query_one(f"#legend-section-{len(LEGEND) - 1}", Static)
        section.scroll_visible(animate=False)
        await settle_screen(app, pilot, "the Legend")
        pieces = drawn(section)
        symbols = {glyph.symbol for glyph in SEVERITY_GLYPH.values()}
        assert symbols <= {text for text, _ in pieces}
        assert min(contrast(style) for _, style in pieces) >= READABLE


@pytest.mark.asyncio
async def test_the_legend_opens_with_every_symbol_distinct_in_every_theme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    app = dashboard_app(SequenceCollector(workspace_snapshot()))

    async with app.run_test(size=(100, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        # The command palette offers exactly these.
        themes = sorted(app.available_themes)
        assert {"ansi-dark", "ansi-light", "textual-dark", "textual-light"} <= set(
            themes
        )
        for theme in themes:
            app.theme = theme
            await app.run_action("legend")
            legend = await await_screen(app, LegendScreen)
            await settle_screen(app, pilot, f"the Legend in {theme}")
            for index, section in enumerate(LEGEND):
                pieces = drawn(legend.query_one(f"#legend-section-{index}", Static))
                for glyph in section.glyphs:
                    # A symbol without a colour of its own is drawn with its meaning.
                    styles = [
                        style for text, style in pieces if text.startswith(glyph.symbol)
                    ]
                    assert styles, (theme, section.column, glyph)
                    for style in styles:
                        assert style.color is not None and style.bgcolor is not None
                        if not theme.startswith("ansi-"):
                            assert contrast(style) >= DISTINCT, (theme, glyph)
                            continue
                        # Only the terminal knows its own background, so a
                        # colour worked out from it could be that background.
                        assert style.bgcolor.is_default
                        if glyph.colors is None:
                            assert style.color.is_default, (theme, glyph)
            await pilot.press("escape")
            await wait_until(lambda: current_screen(app) is app.dashboard)


class GlyphTable(Screen[None]):
    """A list table, styled as the dashboard's, with a row for each Glyph colour."""

    def __init__(self, colored: tuple[Glyph, ...], *, dark: bool) -> None:
        super().__init__()
        self.cells = [Text(one.symbol, style=one.style(dark=dark)) for one in colored]

    @override
    def compose(self) -> ComposeResult:
        yield FocusCursorTable[Text](id="issues", cursor_type="row", show_header=False)

    def on_mount(self) -> None:
        table = self.query_one(FocusCursorTable)
        table.add_column("GLYPH")
        for cell in self.cells:
            table.add_row(cell)


@pytest.mark.asyncio
async def test_every_glyph_colour_is_distinct_on_a_table_row_in_every_theme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    app = dashboard_app(SequenceCollector(workspace_snapshot()))
    by_colors = {glyph.colors: glyph for glyph in legend_glyphs() if glyph.colors}
    colored = tuple(by_colors.values())
    assert len(colored) > 1

    async with app.run_test(size=(100, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        for theme in sorted(app.available_themes):
            if theme.startswith("ansi-"):
                continue  # Only the terminal knows its own background.
            app.theme = theme
            screen = GlyphTable(colored, dark=app.current_theme.dark)
            await app.push_screen(screen)
            table = screen.query_one(FocusCursorTable)
            # Without focus no cursor is drawn; with it, two places show every row.
            for cursor in (None, 0, 1):
                screen.set_focus(None if cursor is None else table)
                table.move_cursor(row=cursor or 0)
                await settle_screen(app, pilot, f"the table in {theme}")
                rows = drawn(table)
                assert [text for text, _ in rows] == [glyph.symbol for glyph in colored]
                for index, (glyph, (_, style)) in enumerate(
                    zip(colored, rows, strict=True)
                ):
                    if index == cursor:
                        # The cursor's text colour is the theme's, not the Glyph's.
                        own = Style.parse(glyph.style(dark=app.current_theme.dark))
                        assert style.color != own.color, (theme, glyph)
                    else:
                        assert contrast(style) >= DISTINCT, (theme, glyph)
            await app.pop_screen()


async def open_dialog(
    app: DashpotApp, pilot: Pilot[None], dialog: RemovalScreen
) -> dict[str, list[tuple[str, Style]]]:
    """Open a removal dialog, and read what each of ``WARNINGS`` it shows draws."""
    await app.push_screen(dialog)
    await settle_screen(app, pilot, "the removal dialog")
    shown = {
        rule: [
            piece
            for widget in dialog.query(f"{rule}, {rule} Static").results(Static)
            for piece in drawn(widget)
        ]
        for rule in WARNINGS
    }
    return {rule: pieces for rule, pieces in shown.items() if pieces}


@pytest.mark.parametrize("size", [(80, 24), (160, 50)])
@pytest.mark.parametrize("theme", ["textual-dark", "textual-light"])
@pytest.mark.parametrize("no_color", [False, True])
@pytest.mark.asyncio
async def test_the_removal_dialogs_warnings_are_drawn_readable(
    monkeypatch: pytest.MonkeyPatch, theme: str, no_color: bool, size: tuple[int, int]
) -> None:
    if no_color:
        monkeypatch.setenv("NO_COLOR", "1")
    else:
        monkeypatch.delenv("NO_COLOR", raising=False)
    app = dashboard_app(SequenceCollector(workspace_snapshot()))

    async with app.run_test(size=size) as pilot:
        await wait_until(lambda: first_load_landed(app))
        app.theme = theme
        seen: set[str] = set()
        for dialog in removal_dialogs():
            warnings = await open_dialog(app, pilot, dialog)
            seen |= set(warnings)
            muted = [
                style
                for widget in dialog.query(MUTED).results(Static)
                for _, style in drawn(widget)
            ]
            uncoloured = {style.bgcolor for style in muted}
            for rule, pieces in warnings.items():
                weakest = min(contrast(style) for _, style in pieces)
                assert weakest >= READABLE, rule
                # A warning is no harder to read than the dialog's muted text.
                assert weakest >= min(map(contrast, muted)), rule
                # Each has its colour behind it, which a readable text could lack.
                assert uncoloured.isdisjoint(style.bgcolor for _, style in pieces), rule
            # The marker's word tells a blocked target where its colour does not.
            for view in dialog.query(CleanupTargetView):
                marker = drawn(view.query_one(".cleanup-availability", Static))
                assert [text for text, _ in marker] == [
                    "AVAILABLE" if view.target.available else "BLOCKED"
                ]
        assert seen == WARNINGS


@pytest.mark.parametrize("theme", ["ansi-dark", "ansi-light"])
@pytest.mark.asyncio
async def test_an_ansi_theme_draws_the_dialogs_warnings_on_the_terminals_own_background(
    monkeypatch: pytest.MonkeyPatch, theme: str
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    app = dashboard_app(SequenceCollector(workspace_snapshot()))

    async with app.run_test(size=(80, 24)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        app.theme = theme
        seen: set[str] = set()
        for dialog in removal_dialogs():
            warnings = await open_dialog(app, pilot, dialog)
            seen |= set(warnings)
            for rule, pieces in warnings.items():
                for _, style in pieces:
                    assert style.bgcolor is not None and style.bgcolor.is_default, rule
                    assert style.color is not None and not style.color.is_default, rule
        assert seen == WARNINGS


@pytest.mark.parametrize(
    "theme", ["ansi-dark", "ansi-light", "textual-dark", "textual-light"]
)
@pytest.mark.asyncio
async def test_the_confirmation_callout_stands_out_and_is_readable(
    monkeypatch: pytest.MonkeyPatch, theme: str
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    app = dashboard_app(SequenceCollector(workspace_snapshot()))

    async with app.run_test(size=(80, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        app.theme = theme
        dialog = CleanupScreen(
            WORKTREE_REQUEST, preview("worktree", WORKTREE, TREE, PUSHED)
        )
        await app.push_screen(dialog)
        await settle_screen(app, pilot, "the Cleanup preview")
        callout = dialog.query_one("#cleanup-callout", Vertical)
        assert callout.display
        text = [piece for one in callout.query(Static) for piece in drawn(one)]
        assert text[0][0] == "Confirming will:"
        # The box itself draws only its border.
        border = [style for _, style in drawn(callout)]
        assert border

        if theme.startswith("ansi-"):
            for style in (*border, *(style for _, style in text)):
                assert style.bgcolor is not None and style.bgcolor.is_default
            for style in border:
                assert style.color is not None and not style.color.is_default
        else:
            assert min(contrast(style) for _, style in text) >= READABLE
            title = drawn(dialog.query_one("#cleanup-title", Static))
            beside = {style.bgcolor for _, style in title}
            # A faint red behind the text sets the box apart from the dialog.
            assert beside.isdisjoint(style.bgcolor for _, style in text)


@pytest.mark.asyncio
async def test_the_line_for_a_problem_is_coloured_only_while_there_is_one() -> None:
    app = dashboard_app(SequenceCollector(workspace_snapshot()))

    async with app.run_test(size=(100, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        dialog = CleanupScreen(
            WORKTREE_REQUEST, preview("worktree", WORKTREE, HELD_BY_SUB_AGENTS)
        )
        await app.push_screen(dialog)
        await settle_screen(app, pilot, "the Cleanup preview")
        problem = dialog.query_one("#cleanup-problem", Static)
        footer = dialog.query_one("#cleanup-footer")
        assert problem.background_colors[1] != footer.background_colors[1]

        dialog.query_one("#cleanup-despite-subagents", CleanupChoice).value = True
        await wait_until(lambda: not str(problem.render()))
        await settle_screen(app, pilot, "the preview without a problem")
        # The line stays, so the buttons under it do not move.
        assert problem.region.height == 1
        assert problem.background_colors[1] == footer.background_colors[1]

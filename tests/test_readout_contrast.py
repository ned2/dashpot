"""The alert line, the Diagnostics box and the Legend's severities are readable."""

from __future__ import annotations

import pytest
from rich.style import Style
from textual.geometry import Region
from textual.widgets import Static

from app_harness import (
    SequenceCollector,
    await_screen,
    dashboard_app,
    first_load_landed,
    settle_screen,
    workspace_snapshot,
)
from dashpot.ui.alerts import SEVERITY_GLYPH, Alert, AlertItem
from dashpot.ui.app import paint_readout
from dashpot.ui.legend import LEGEND, LegendScreen
from helpers import contrast, wait_until

# WCAG asks for this much of text at an ordinary size.
READABLE = 4.5


def drawn(widget: Static) -> list[tuple[str, Style]]:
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

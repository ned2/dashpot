"""What ``?`` explains on each screen of the dashboard, and that it is all there (#1094)."""

from __future__ import annotations

import importlib
import os
import pkgutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from rich.style import Style
from textual.binding import Binding
from textual.pilot import Pilot
from textual.screen import ModalScreen, Screen
from textual.widgets import Input, Static

import dashpot.ui
from app_harness import (
    SequenceCollector,
    await_screen,
    dashboard_app,
    first_load_landed,
    footer_showing,
    issue,
    open_information,
    open_issue_view,
    settle_screen,
    show_query_peer,
    workspace_snapshot,
)
from dashpot.ui import alerts, glyphs
from dashpot.ui.app import (
    DashboardScreen,
    DashpotApp,
    IssuesPullRequestsScreen,
    current_screen,
    legend_keys,
    shared_information,
)
from dashpot.ui.glyphs import theme_colors
from dashpot.ui.information_screen import InformationScreen, Terms
from dashpot.ui.issue_view import IssueScreen
from dashpot.ui.key_actions import (
    DEFAULT_KEYS,
    EffectiveKeys,
)
from dashpot.ui.key_settings import check_key_overrides
from dashpot.ui.legend import (
    CODE_MAP_GLYPHS,
    CODE_MAP_LABEL,
    LEGEND,
    HasInformation,
    LegendSection,
    section_heading,
)
from dashpot.ui.map_marks import MARK_GROUPS
from dashpot.ui.runtime_view import RuntimeScreen
from helpers import information_text, wait_until

EXPLAINED: tuple[type[HasInformation], ...] = (
    DashboardScreen,
    IssuesPullRequestsScreen,
    IssueScreen,
    RuntimeScreen,
)
NAMES = tuple(one.information().title for one in EXPLAINED)


def one_issue_app(keys: EffectiveKeys = DEFAULT_KEYS) -> DashpotApp:
    return dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "First"))),
        effective_keys=keys,
    )


async def show(app: DashpotApp, pilot: Pilot[None], name: str) -> Screen[Any]:
    """Open the screen of that name."""
    await wait_until(lambda: first_load_landed(app))
    match name:
        case "Dashboard":
            return app.dashboard
        case "Issues & Pull Requests":
            return await show_query_peer(app, pilot)
        case "Issue view":
            return await open_issue_view(app, pilot)
        case _:
            await pilot.press(app.effective_keys.key("app.runtime-events"))
            return await await_screen(app, RuntimeScreen)


def headings(screen: InformationScreen) -> list[str]:
    return [part.heading for part in screen.parts]


def key_passages(screen: InformationScreen, heading: str) -> list[str]:
    """The titles of the passages in the part of that heading."""
    (part,) = (one for one in screen.parts if one.heading == heading)
    return [passage.title for passage in part.passages]


# --- What is on each screen's part -------------------------------------------------


@pytest.mark.parametrize(
    ("name", "groups", "panes", "extra", "status_bar"),
    [
        (
            "Dashboard",
            [
                "Sessions pane",
                "Worktrees pane",
                "Cleanup preview",
                "Cleanup report",
                "Finished Worktrees",
                "Finished Worktree removals",
            ],
            {"SESSIONS", "WORKTREES", "BRANCHES", "RELATED ROWS"},
            None,
            True,
        ),
        (
            "Issues & Pull Requests",
            ["Issues pane", "column editor"],
            {"PULL REQUESTS", "ISSUES"},
            None,
            True,
        ),
        ("Issue view", [], {"ISSUES"}, ["ISSUES · ◉", "ISSUES · LABELS"], False),
        ("Runtime", [], set(), None, False),
    ],
)
@pytest.mark.asyncio
async def test_question_mark_explains_the_screen_it_is_pressed_on(
    name: str,
    groups: list[str],
    panes: set[str],
    extra: list[str] | None,
    status_bar: bool,
) -> None:
    app = one_issue_app()
    async with app.run_test(size=(120, 40)) as pilot:
        opened_over = await show(app, pilot, name)
        shown = await footer_showing(app, {"question_mark"})
        assert shown["question_mark"] == "Info"

        screen = await open_information(app, pilot)
        assert screen.name_shown == name
        shared = "every Peer Screen" if status_bar else "every screen"
        sections = extra or [
            section_heading(one, app.effective_keys)
            for one in LEGEND
            if one.pane in panes
        ]
        assert headings(screen) == [
            f"KEYS · {name}",
            *sections,
            f"KEYS · {shared}",
            *(["STATUS BAR · freshness"] if status_bar else []),
            "ALERT · DIAGNOSTICS · severity",
        ]
        # The part's heading names the screen's own keys.
        assert key_passages(screen, f"KEYS · {name}") == ["", *groups]
        assert key_passages(screen, f"KEYS · {shared}") == ["", "This information"]

        # Only a Peer Screen has the keys that go to another.
        told = information_text(screen)
        assert ("Previous Peer Screen" in told) == status_bar
        assert ("Runtime Events" in told) == status_bar
        # Tab goes through the lists of a Peer Screen, and elsewhere it only moves.
        assert ("tab Next list" in told) == status_bar
        assert ("tab Move the focus on" in told) != status_bar

        # A second ? opens no second one, and both keys go back.
        await pilot.press("question_mark")
        await wait_until(lambda: current_screen(app) is opened_over)
        await open_information(app, pilot)
        await pilot.press("escape")
        await wait_until(lambda: current_screen(app) is opened_over)


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.asyncio
async def test_a_small_terminal_shows_the_screen_and_its_keys_first(name: str) -> None:
    app = one_issue_app()
    async with app.run_test(size=(80, 24)) as pilot:
        await show(app, pilot, name)
        screen = await open_information(app, pilot)
        await settle_screen(app, pilot, "the information")
        box = screen.query_one("#information")
        assert box.has_focus
        title = screen.query_one(".information-title", Static)
        assert str(title.render()).startswith(f"{name} · ")
        keys = screen.query(Terms).first()
        for seen in (title, keys):
            assert box.region.contains_region(seen.region)


@pytest.mark.asyncio
async def test_question_mark_is_text_in_a_search() -> None:
    app = one_issue_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        peer = await show_query_peer(app, pilot)
        await pilot.press("slash")
        await wait_until(lambda: isinstance(app.focused, Input))
        await pilot.press("question_mark")
        assert current_screen(app) is peer
        assert isinstance(app.focused, Input)
        assert app.focused.value == "?"


# --- Nothing is left out ------------------------------------------------------------


def test_every_section_and_key_of_the_legend_is_on_some_screen() -> None:
    """One that is added to the Legend alone would be told nowhere else."""
    parts = [
        *(one.information() for one in EXPLAINED),
        shared_information(on_peer=True),
    ]
    told = {section for part in parts for section in part.sections}
    # The Code Map explains its own marks, and a test of its own holds them.
    assert [one for one in LEGEND if one not in told] == [
        one for one in LEGEND if one.pane == CODE_MAP_LABEL
    ]
    groups = [group for part in parts for group in part.keys]
    assert [one.label for one in legend_keys() if one not in groups] == [
        "Code Map",
        "Legend",
    ]


def test_the_code_maps_own_information_has_the_marks_of_the_legend() -> None:
    marks = {mark.symbol for group in MARK_GROUPS for mark in group.marks}
    assert {glyph.symbol for glyph in CODE_MAP_GLYPHS} <= marks


def declared_screens() -> list[type[Screen[Any]]]:
    """Every screen that a module of the dashboard declares."""
    return [
        value
        for module_info in pkgutil.iter_modules(dashpot.ui.__path__, "dashpot.ui.")
        for value in vars(importlib.import_module(module_info.name)).values()
        if isinstance(value, type)
        and issubclass(value, Screen)
        and value.__module__ == module_info.name
    ]


def test_every_screen_that_is_no_dialog_explains_itself() -> None:
    """A new screen would have a ``?`` in its key bar that does nothing."""
    silent = {
        screen.__name__
        for screen in declared_screens()
        if not issubclass(screen, ModalScreen)
        and not issubclass(screen, HasInformation)
        and "app.legend"
        not in {
            one.id for one in Binding.make_bindings(vars(screen).get("BINDINGS", []))
        }
    }
    # Only the subclasses of this one are ever shown.
    assert silent == {"PeerScreen"}


def test_every_dialog_has_its_keys_in_a_group() -> None:
    """A dialog has no ``?``, so its keys are told with the screen it opens over."""
    told = [group.bindings for group in legend_keys()]
    silent = {
        screen.__name__
        for screen in declared_screens()
        if issubclass(screen, ModalScreen)
        and (own := tuple(vars(screen).get("BINDINGS", ())))
        and any(one.show for one in Binding.make_bindings(own))
        and own not in told
    }
    # What ``?`` opens tells its own keys, whatever it explains.
    assert silent == {"InformationScreen"}


def test_the_first_keys_are_those_that_the_title_names() -> None:
    for one in EXPLAINED:
        about = one.information()
        assert about.keys[0].label == about.title


def test_a_temporary_screen_has_only_the_global_keys_that_work_there() -> None:
    (group,) = shared_information(on_peer=False).keys
    bindings = list(Binding.make_bindings(group.bindings))
    assert [one.id or one.key for one in bindings] == [
        "app.quit",
        "app.legend",
        "app.refresh",
        "tab",
        "shift+tab",
    ]


# --- Keys and colours as they are in this run ---------------------------------------


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.asyncio
async def test_every_part_has_the_keys_in_effect(name: str) -> None:
    keys = check_key_overrides(
        {
            "app.legend": "f2",
            "app.refresh": "f3",
            "app.show-dashboard": "f4",
            "dashboard.cleanup": "f5",
            "issues.columns": "f6",
            "issues.open": "f7",
            "runtime.change-level": "f8",
        },
        Path("config.toml"),
    )
    assert keys.diagnostics == ()
    app = one_issue_app(keys)
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        if name == "Issue view":
            await show_query_peer(app, pilot)
            app.query_screen.issue_table().focus()
            await pilot.press("f7")
            opened_over: Screen[Any] = await await_screen(app, IssueScreen)
        else:
            opened_over = await show(app, pilot, name)
        await pilot.press("f2")
        screen = await await_screen(app, InformationScreen)
        told = information_text(screen)
        lines = told.splitlines()
        assert {"f2 Info", "f3 Refresh", "esc f2 Close"} <= set(lines)
        assert {
            "Dashboard": "f5 Delete Branch/Worktree",
            "Issues & Pull Requests": "f6 Columns",
            "Issue view": "esc Back",
            "Runtime": "f8 Change Event Level",
        }[name] in lines
        # The notes name them too, and no key is left as its ID.
        assert ("the Cleanup F5 opens" in told) == (name == "Dashboard")
        assert ("F6 chooses and orders" in told) == (name == "Issues & Pull Requests")
        assert "{" not in told
        await pilot.press("f2")
        await wait_until(lambda: current_screen(app) is opened_over)


@pytest.mark.parametrize("theme", ["textual-dark", "textual-light", "ansi-dark"])
@pytest.mark.asyncio
async def test_a_glyph_has_the_colour_that_it_has_in_its_pane(
    theme: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    app = one_issue_app()
    async with app.run_test(size=(120, 40)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        app.theme = theme
        screen = await open_information(app, pilot)
        await settle_screen(app, pilot, "the information")
        dark = app.current_theme.dark
        drawn = {
            (segment.text.strip(), str(segment.style.color.name))
            for widget in screen.query(Terms)
            for strip in (
                widget.render_line(row) for row in range(widget.region.height)
            )
            for segment in strip
            if segment.style is not None and segment.style.color is not None
        }
        states = [
            glyph
            for glyph in glyphs.SESSION_STATE_GLYPHS.values()
            if glyph.colors is not None
        ]
        assert states
        for glyph in states:
            assert (glyph.symbol, glyph.style(dark=dark)) in drawn
        # Those of the alert have the theme's own colours, here and in the alert.
        themed = theme_colors(app.get_css_variables(), alerts.LEGEND)
        for glyph in alerts.LEGEND:
            name = Style.parse(glyph.style(dark=dark, theme=themed)).color
            assert name is not None
            assert (glyph.symbol, name.name) in drawn


# --- What opening it loads ------------------------------------------------------------

_LOADED = """
import asyncio, sys
from app_harness import SequenceCollector, await_screen, dashboard_app
from app_harness import first_load_landed, issue, workspace_snapshot
from dashpot.ui.app import DashboardScreen, IssuesPullRequestsScreen, current_screen
from dashpot.ui.issue_view import IssueScreen
from dashpot.ui.runtime_view import RuntimeScreen
from dashpot.ui.key_settings import configure_keys
from helpers import wait_until

screens = {
    "1": DashboardScreen,
    "2": IssuesPullRequestsScreen,
    "enter": IssueScreen,
    "e": RuntimeScreen,
}

def loaded():
    heavy = ("dashpot.codeflow", "tree_sitter")
    own = ("dashpot.ui.code_map", "dashpot.ui.import_map", "dashpot.ui.map_information")
    return [one for one in sys.modules if one in own or one.startswith(heavy)]

async def main():
    configure_keys()
    app = dashboard_app(
        SequenceCollector(workspace_snapshot(issue("test/repo#1", "Issue"))),
    )
    async with app.run_test() as pilot:
        await wait_until(lambda: first_load_landed(app))
        print("dashpot.ui.screen_information" in sys.modules)
        for key in screens:
            # Runtime opens over a Peer Screen, and not over the Issue view.
            if key == "e":
                await pilot.press("escape")
                await wait_until(lambda: current_screen(app) is app.query_screen)
            if key == "enter":
                app.query_screen.issue_table().focus()
            await pilot.press(key)
            await await_screen(app, screens[key])
            await pilot.press("question_mark")
            name = lambda: getattr(current_screen(app), "name_shown", "")
            await wait_until(lambda: bool(name()))
            print(name(), loaded())
            await pilot.press("escape")
            await wait_until(lambda: not name())

asyncio.run(main())
"""


def test_explaining_a_screen_loads_nothing_of_the_code_map() -> None:
    assert printed(_LOADED) == ["False", *(f"{name} []" for name in NAMES)]


def test_the_map_of_a_checkout_loads_nothing_of_the_dashboard() -> None:
    """``dashpot map`` has the same information screen, and not the dashboard's panes."""
    probe = """
import sys
import dashpot.ui.map_app
dashboards = (
    "app", "issue_table", "legend", "list_pane", "list_rows", "panes",
    "screen_information", "session_table", "worktree_table",
)
print([one for one in dashboards if f"dashpot.ui.{one}" in sys.modules])
"""
    assert printed(probe) == ["[]"]


def printed(probe: str) -> list[str]:
    """What a program prints, line by line, in an interpreter of its own."""
    here = Path(__file__).parent
    return subprocess.check_output(
        [sys.executable, "-c", probe],
        text=True,
        env={**os.environ, "PYTHONPATH": str(here)},
        timeout=60,
    ).splitlines()


def test_a_section_is_told_apart_by_its_pane_and_key() -> None:
    def name(section: LegendSection) -> tuple[str, str]:
        return section.pane, section.key

    assert len({name(section) for section in LEGEND}) == len(LEGEND)

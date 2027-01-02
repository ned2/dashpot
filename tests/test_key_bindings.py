"""Key Overrides: what is refused, and that every key and text follows one."""

from __future__ import annotations

import importlib
import pkgutil
import re
import tomllib
from pathlib import Path
from typing import Any, cast

import pytest
from textual import events
from textual._xterm_parser import XTermParser
from textual.binding import Binding, BindingType
from textual.dom import DOMNode
from textual.widgets import Input, Static

import dashpot.ui
from app_harness import (
    SequenceCollector,
    await_screen,
    dashboard_app,
    first_load_landed,
    footer_showing,
    legend_keys_text,
    open_information,
    open_legend,
    settle_screen,
)
from dashpot.repository.cleanup import CleanupBlocker
from dashpot.ui.app import DashpotApp, current_screen, priority_key_actions
from dashpot.ui.cleanup_view import CleanupScreen
from dashpot.ui.finished_view import FinishedWorktreesScreen
from dashpot.ui.information_screen import InformationScreen
from dashpot.ui.key_actions import (
    BUILT_IN_KEYS,
    DEFAULT_KEYS,
    EffectiveKeys,
    effective_keys_of,
)
from dashpot.ui.key_names import UnknownKeyError, canonical_key, key_text
from dashpot.ui.key_settings import (
    RESERVED_KEYS,
    check_key_overrides,
    configure_keys,
    key_contexts,
    key_problems,
)
from dashpot.ui.legend import LEGEND, LegendScreen
from dashpot.ui.runtime_stats_view import RuntimeStatsPane, StatsSection, next_level
from dashpot.ui.runtime_view import RuntimeScreen
from helpers import required, wait_until
from test_dashboard_cleanup import (
    BEFORE,
    BRANCH_KEY,
    BRANCH_PREVIEW,
    INTEGRATED,
    LOCAL,
    WORKTREE_KEY,
    WORKTREE_PREVIEW,
    FakeCleaner,
    focus_row,
)
from test_dashboard_fetch import RecordingFetcher
from test_finished_cleanup import (
    MAIN_KEY,
    SNAPSHOT,
    FakeFinishedCleaner,
    found,
    open_list,
)

DOCUMENTED = Path(__file__).parents[1] / "docs" / "installation.md"
PLACEHOLDER = re.compile(r"\{[a-z-]+\.[a-z-]+\}")

# Every key the dashboard shipped with before any could be configured.
SHIPPED_KEYS = {
    "app.show-dashboard": "1",
    "app.show-issues-pull-requests": "2",
    "app.show-code-map": "3",
    "app.previous-peer": "ctrl+shift+left",
    "app.next-peer": "ctrl+shift+right",
    "app.quit": "q",
    "app.legend": "question_mark",
    "app.refresh": "r",
    "app.runtime-events": "e",
    "app.runtime-stats": "s",
    "dashboard.fetch": "f",
    "dashboard.cleanup": "x",
    "dashboard.review-changes": "d",
    "dashboard.map-changes": "m",
    "sessions.show-pane": "enter",
    "sessions.copy-resume": "y",
    "worktrees.open": "enter",
    "worktrees.copy-path": "y",
    "worktrees.remove-finished": "X",
    "finished.toggle-all": "a",
    "issues-pull-requests.search": "slash",
    "issues-pull-requests.lifecycle": "o",
    "issues-pull-requests.next-page": "n",
    "issues-pull-requests.previous-page": "p",
    "issues-pull-requests.first-page": "g",
    "issues.open": "enter",
    "issues.columns": "c",
    "columns.move-up": "ctrl+up",
    "columns.move-down": "ctrl+down",
    "runtime.events-tab": "e",
    "runtime.stats-tab": "s",
    "runtime.change-level": "l",
    "runtime.reload-files": "r",
    "runtime.follow-newest": "end",
    "runtime.clear-filters": "c",
    "runtime.previous-row": "up",
    "runtime.next-row": "down",
    "runtime.show-events": "enter",
    "map.go-in": "enter",
    "map.go-back": "backspace",
    "map.read-again": "r",
    "map.open-group": "space",
    "map.filter": "slash",
    "map.change-order": "o",
    "map.show-code": "c",
    "map.open-in-editor": "v",
    "map.show-file-imports": "i",
    "map.show-all-imports": "m",
    "map.mark-all-levels": "a",
    "map.only-marked": "f",
    "map.show-tests": "t",
    "map.list-imports": "c",
    "map.search": "slash",
    "map.show-marks": "l",
}
# The keys that stay as they are: the way out of a dialog, and moving between
# a removal dialog's tick boxes and buttons or what a map shows.
FIXED_BINDINGS = {
    ("CleanupReportScreen", "enter"),
    ("CleanupReportScreen", "escape"),
    ("CleanupScreen", "escape"),
    ("FinishedRemovalScreen", "escape"),
    *(("FunctionMapView", key) for key in ("down", "left", "right", "up")),
    *(("FunctionMapView", key) for key in ("escape", "pagedown", "pageup")),
    *(("ImportMapView", key) for key in ("down", "left", "right", "up")),
    *(("ImportMapView", key) for key in ("escape", "pagedown", "pageup")),
    *(("ImportList", key) for key in ("down", "escape", "up")),
    *(("FileFunctionsView", key) for key in ("down", "up")),
    *(("ChangesView", key) for key in ("down", "pagedown", "pageup", "up")),
    ("FinishedWorktreesScreen", "escape"),
    ("IssueColumnEditor", "escape"),
    ("InformationScreen", "escape"),
    ("IssueScreen", "escape"),
    ("LegendScreen", "escape"),
    *(
        (owner, key)
        for owner in ("RemovalBody", "RemovalDialog")
        for key in ("down", "left", "right", "up")
    ),
    ("RuntimeScreen", "escape"),
}


def declared_bindings() -> list[tuple[str, Binding]]:
    """Every binding a class under ``dashpot.ui`` declares, with the class's name."""
    declared: list[tuple[str, Binding]] = []
    for module_info in pkgutil.iter_modules(dashpot.ui.__path__, "dashpot.ui."):
        for value in vars(importlib.import_module(module_info.name)).values():
            if (
                isinstance(value, type)
                and issubclass(value, DOMNode)
                and value.__module__ == module_info.name
            ):
                bindings = cast("list[BindingType]", vars(value).get("BINDINGS", []))
                declared.extend(
                    (value.__name__, binding)
                    for binding in Binding.make_bindings(bindings)
                )
    return declared


def settings(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text)
    return path


def overriding(**keys: str) -> EffectiveKeys:
    """The checked bindings for overrides written as ``app__quit="Q"``."""
    written = {
        name.replace("__", ".").replace("_", "-"): key for name, key in keys.items()
    }
    bindings = check_key_overrides(written, Path("config.toml"))
    assert bindings.diagnostics == ()
    return bindings


# --- The actions and their IDs ------------------------------------------------


def test_the_built_in_keys_are_the_ones_the_dashboard_shipped_with() -> None:
    assert dict(BUILT_IN_KEYS) == SHIPPED_KEYS


def test_every_binding_has_an_id_or_is_left_out_on_purpose() -> None:
    declared = declared_bindings()

    assert {
        (owner, binding.key) for owner, binding in declared if binding.id is None
    } == FIXED_BINDINGS
    identified = [binding for _owner, binding in declared if binding.id is not None]
    assert {binding.id for binding in identified} == set(BUILT_IN_KEYS)
    for binding in identified:
        assert binding.key == BUILT_IN_KEYS[required(binding.id)]


def test_an_id_works_as_a_dotted_toml_key() -> None:
    """No ID is the prefix of another, which TOML would read as a table and a key."""
    text = "[keys]\n" + "".join(f'{name} = "a"\n' for name in BUILT_IN_KEYS)
    tomllib.loads(text)
    assert all(name.count(".") == 1 for name in BUILT_IN_KEYS)


def test_every_id_and_its_key_is_documented() -> None:
    documented = dict(
        re.findall(r"^\| `([a-z.-]+)` \| `([^`]+)` \|", DOCUMENTED.read_text(), re.M)
    )
    assert documented == {name: key_text(key) for name, key in BUILT_IN_KEYS.items()}


# --- Naming a key -------------------------------------------------------------


@pytest.mark.parametrize(
    ("written", "key"),
    [
        ("x", "x"),
        ("X", "X"),
        ("shift+x", "X"),
        (" F5 ", "f5"),
        ("?", "question_mark"),
        ("question_mark", "question_mark"),
        ("/", "slash"),
        ("+", "plus"),
        ("ctrl++", "ctrl+plus"),
        (",", "comma"),
        ("ctrl+,", "ctrl+comma"),
        ("PgDn", "pagedown"),
        ("Return", "enter"),
        ("Shift+Control+Left", "ctrl+shift+left"),
        ("ctrl+shift+k", "ctrl+shift+k"),
        ("Option+space", "alt+space"),
        ("hyphen", "minus"),
        ("é", "é"),
    ],
)
def test_a_key_is_read_as_a_person_writes_it(written: str, key: str) -> None:
    assert canonical_key(written) == key
    assert canonical_key(key_text(key)) == key


@pytest.mark.parametrize(
    ("written", "reason"),
    [
        ("quit", "is not a key"),
        ("ctrl", "is not a key"),
        ("", "is not a key"),
        ("\t", "is not a key"),
        ("a,b", "names more than one key"),
        ("cmd+a", '"cmd" is no modifier'),
        ("ctrl+K", r"write ctrl\+k or ctrl\+shift\+k"),
        ("shift+1", "write the character it types"),
        ("shift+?", "write the character it types"),
        ("ctrl+i", "cannot be told from Tab"),
        ("ctrl+m", "cannot be told from Enter"),
        ("ctrl+h", "cannot be told from Backspace"),
        ("ctrl+@", r"cannot be told from Ctrl\+Space"),
        ("ctrl+space", r"cannot be told from Ctrl\+@"),
        ("ctrl+[", "cannot be told from Escape"),
    ],
)
def test_a_key_no_terminal_delivers_by_that_name_is_refused(
    written: str, reason: str
) -> None:
    with pytest.raises(UnknownKeyError, match=reason):
        canonical_key(written)


# --- Checking the overrides ---------------------------------------------------


def test_the_built_in_keys_do_not_conflict() -> None:
    assert key_problems({}) == ()
    # Each written out, they are still what they were.
    assert key_problems(BUILT_IN_KEYS) == ()


def test_every_configurable_action_is_checked_somewhere() -> None:
    checked = {action for context in key_contexts() for action in context.actions}
    assert checked == set(BUILT_IN_KEYS)


@pytest.mark.parametrize(
    "overrides",
    [
        {"app.quit": "Q"},
        {"app.refresh": "f5"},
        {"runtime.reload-files": "f5"},
        # Swapped, no key has two actions.
        {"dashboard.cleanup": "f", "dashboard.fetch": "x"},
        {
            "app.previous-peer": "ctrl+shift+right",
            "app.next-peer": "ctrl+shift+left",
        },
        # Offered in different places, two actions may share a key.
        {"issues.columns": "d"},
        {"runtime.change-level": "x"},
        {"runtime.events-tab": "1"},
    ],
)
def test_overrides_that_lose_nothing_are_accepted(overrides: dict[str, str]) -> None:
    assert key_problems(overrides) == ()


@pytest.mark.parametrize(
    ("overrides", "problem"),
    [
        (
            {"app.quit": "x"},
            "app.quit and dashboard.cleanup are both x in Dashboard, SESSIONS",
        ),
        (
            {"worktrees.open": "z", "worktrees.copy-path": "z"},
            "worktrees.open and worktrees.copy-path are both z in Dashboard, WORKTREES",
        ),
        # Refresh and Reload Files may share r, but not with a third action.
        (
            {"runtime.change-level": "r"},
            "app.refresh and runtime.change-level are both r in Runtime, Events",
        ),
        (
            {"runtime.reload-files": "q"},
            "app.quit and runtime.reload-files are both q in Runtime, Events",
        ),
        (
            {"dashboard.fetch": "down"},
            "dashboard.fetch cannot be Down, which has a fixed use in Dashboard, "
            "SESSIONS",
        ),
        (
            {"app.next-peer": "ctrl+right"},
            "app.next-peer cannot be Ctrl+Right, which has a fixed use in a filter "
            "or menu",
        ),
    ],
)
def test_an_override_that_would_lose_an_action_is_refused(
    overrides: dict[str, str], problem: str
) -> None:
    assert problem in key_problems(overrides)


@pytest.mark.parametrize("key", sorted(RESERVED_KEYS))
def test_no_action_takes_a_key_that_leads_out(key: str) -> None:
    (problem, *_) = key_problems({"finished.toggle-all": key})
    assert problem.startswith(f"finished.toggle-all cannot be {key_text(key)}, which ")
    assert problem.endswith(" everywhere")


@pytest.mark.parametrize("key", ["enter", "space", "up", "down"])
@pytest.mark.parametrize(
    "action_id", ["dashboard.cleanup", "worktrees.remove-finished"]
)
def test_a_key_that_opens_a_cleanup_does_nothing_inside_it(
    action_id: str, key: str
) -> None:
    """Even with Enter taken from the tables, it may not open what it could confirm."""
    freed = {"sessions.show-pane": "v", "worktrees.open": "v", "issues.open": "v"}
    assert any(
        problem.startswith(f"{action_id} cannot be {key_text(key)}")
        for problem in key_problems({**freed, action_id: key})
    )


def test_one_wrong_override_keeps_every_built_in_key_and_names_each_problem(
    tmp_path: Path,
) -> None:
    path = settings(
        tmp_path,
        '[keys]\n"app.refresh" = "f5"\n"app.quit" = "x"\n"app.legend" = "help"\n',
    )
    bindings = configure_keys(path)

    assert bindings.overrides == {}
    (diagnostic,) = bindings.diagnostics
    assert (diagnostic.code, diagnostic.severity) == ("settings-keys", "error")
    assert diagnostic.source == f"settings:{path}"
    assert f"Using the built-in keys, as [keys] in {path} is wrong: " in (
        diagnostic.message
    )
    assert 'app.legend: "help" is not a key; app.quit and' in diagnostic.message


def test_an_unknown_action_is_warned_about_and_the_rest_applied(
    tmp_path: Path,
) -> None:
    path = settings(tmp_path, '[keys]\napp.refresh = "F5"\napp.dance = "z"\n')
    bindings = configure_keys(path)

    assert bindings.overrides == {"app.refresh": "f5"}
    (diagnostic,) = bindings.diagnostics
    assert (diagnostic.code, diagnostic.severity) == (
        "settings-unknown-key-action",
        "warning",
    )
    assert diagnostic.message.endswith(f"{path}: app.dance")


@pytest.mark.parametrize("text", [None, "", "refresh_seconds = 5\n", "[keys]\n"])
def test_without_overrides_the_keys_are_built_in(
    tmp_path: Path, text: str | None
) -> None:
    path = tmp_path / "config.toml"
    if text is not None:
        path.write_text(text)
    assert configure_keys(path) == DEFAULT_KEYS


def test_settings_that_cannot_be_read_leave_their_diagnostic_to_the_launcher(
    tmp_path: Path,
) -> None:
    path = settings(tmp_path, "[keys]\napp.quit = 5\n")
    assert configure_keys(path) == DEFAULT_KEYS


# --- Texts --------------------------------------------------------------------


def test_every_text_names_actions_that_exist() -> None:
    """A misspelt ID would be shown as written, or stop the Legend opening."""
    named = {
        found
        for section in LEGEND
        for text in (section.column, section.note or "")
        for found in PLACEHOLDER.findall(text)
    }
    assert named
    assert {name.strip("{}") for name in named} <= set(BUILT_IN_KEYS)


def test_only_dashpots_own_ids_are_filled() -> None:
    bindings = overriding(app__quit="ctrl+x")
    assert bindings.fill("{app.quit} {path} {app}") == "Ctrl+x {path} {app}"
    assert bindings.overridden("app.quit")
    assert not bindings.overridden("app.refresh")


def rebound() -> dict[str, str]:
    """A free key of its own for every action, none of them built in."""
    letters = iter(
        [
            *"ABCDEFGHIJKLMNOPQRSTUVWYZbghjkluwz0456789",
            *(f"f{number}" for number in (1, 2, 3, 4, 5, 6, 9, 10, 11, 12)),
            "ctrl+b",
        ]
    )
    return {
        name: "f7"
        if name == "app.previous-peer"
        else "f8"
        if name == "app.next-peer"
        else next(letters)
        for name in BUILT_IN_KEYS
    }


@pytest.fixture
def everything() -> EffectiveKeys:
    bindings = check_key_overrides(rebound(), Path("config.toml"))
    assert bindings.diagnostics == ()
    return bindings


def app_with(bindings: EffectiveKeys, **options: Any) -> DashpotApp:
    return dashboard_app(
        SequenceCollector(SNAPSHOT), effective_keys=bindings, **options
    )


@pytest.mark.asyncio
async def test_the_footer_the_legend_and_the_status_bar_show_the_keys_in_effect(
    everything: EffectiveKeys,
) -> None:
    app = app_with(everything)
    keys = everything.overrides
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        assert effective_keys_of(app) is everything
        app.dashboard.worktrees_pane().table.focus()
        shown = await footer_showing(
            app,
            [
                keys[name]
                for name in (
                    "app.quit",
                    "app.legend",
                    "app.refresh",
                    "dashboard.cleanup",
                    "worktrees.copy-path",
                    "worktrees.remove-finished",
                )
            ],
        )
        assert not {"q", "r", "x", "X", "y", "question_mark"} & set(shown)
        selector = app.screen.query_one("#peer-issues-pull-requests", Static)
        assert str(selector.render()) == (
            f"{keys['app.show-issues-pull-requests']} Issues & Pull Requests"
        )

        await pilot.press("question_mark")
        assert current_screen(app) is app.dashboard
        legend = await open_legend(app)
        descriptions = dict(
            line.split(maxsplit=1) for line in legend_keys_text(app).splitlines()
        )
        assert descriptions[keys["dashboard.cleanup"]] == "Delete Branch/Worktree"
        assert descriptions[keys["issues.columns"]] == "Columns"
        assert descriptions["f7"] == "Previous Peer Screen"
        headings = [str(one.render()) for one in legend.query(".legend-heading")]
        sections = " ".join(
            str(one.render()) for one in legend.query(".legend-section")
        )
        assert (
            "WORKTREES · "
            + " · ".join(
                keys[name]
                for name in (
                    "dashboard.cleanup",
                    "worktrees.remove-finished",
                    "worktrees.open",
                    "dashboard.review-changes",
                    "dashboard.map-changes",
                    "worktrees.copy-path",
                )
            )
            in headings
        )
        for expected in (
            f"since {keys['worktrees.remove-finished']} checks everything else",
            f"the Cleanup {keys['dashboard.cleanup']} opens",
            f"and {keys['dashboard.fetch']} fetches and prunes",
            f"and {keys['issues-pull-requests.lifecycle']} cycles which states",
            f"{keys['issues.open']} opens the Issue view",
            f"{keys['issues.columns']} chooses and orders",
            f"{keys['sessions.show-pane']} shows the tmux pane",
        ):
            assert expected in sections
        assert not PLACEHOLDER.search(sections + " ".join(headings))
        # The key that explains a screen closes the Legend too.
        await pilot.press(keys["app.legend"])
        await wait_until(lambda: current_screen(app) is app.dashboard)


@pytest.mark.asyncio
async def test_a_header_tooltip_names_the_key_in_effect() -> None:
    app = app_with(overriding(dashboard__fetch="F5"))
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.pause()
        table = app.dashboard.list_pane("branches-pane").table
        index = table.get_column_index("remote")
        tooltip = required(table.header_tooltip_at({"row": -1, "column": index}))
        assert "and F5 fetches and prunes" in tooltip


@pytest.mark.asyncio
async def test_an_issue_header_tooltip_names_the_key_in_effect() -> None:
    app = app_with(overriding(issues__open="F6"))
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.press("2")
        await wait_until(lambda: current_screen(app) is app.query_screen)
        await settle_screen(app, pilot, "the query peer")
        table = app.query_screen.issue_table()
        index = table.get_column_index("title")
        tooltip = required(table.header_tooltip_at({"row": -1, "column": index}))
        assert "F6 opens the Issue view" in tooltip


@pytest.mark.asyncio
async def test_a_cleanup_preview_names_and_obeys_the_fetch_key_in_effect() -> None:
    """Both in a blocker's advice and once the preview could not be refreshed."""
    unmerged = BRANCH_PREVIEW.model_copy(
        update={
            "targets": (
                LOCAL.model_copy(
                    update={
                        "integration": INTEGRATED.model_copy(
                            update={"unintegrated_commits": 1}
                        ),
                        "blockers": (
                            CleanupBlocker(kind="unintegrated", detail="not merged"),
                        ),
                    }
                ),
            )
        }
    )
    cleaner = FakeCleaner(unmerged, RuntimeError("denied"), BRANCH_PREVIEW)
    app = dashboard_app(
        SequenceCollector(BEFORE, BEFORE, BEFORE),
        refresh_seconds=0,
        cleaner=cleaner,
        fetcher=RecordingFetcher(),
        effective_keys=overriding(dashboard__fetch="F6"),
    )
    async with app.run_test(size=(120, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "branches-pane", BRANCH_KEY)
        await pilot.press("x")
        screen = await await_screen(app, CleanupScreen)
        advice = [str(one.render()) for one in screen.query(".cleanup-blocker")]
        assert any("press F6 to fetch and check again" in one for one in advice)
        await pilot.press("f")
        assert len(cleaner.requests) == 1
        await pilot.press("f6")
        await wait_until(lambda: len(cleaner.requests) == 2 and not screen.busy)
        assert required(screen.selection_problem()).endswith(
            "Press F6 to retry or cancel."
        )


@pytest.mark.asyncio
async def test_the_finished_worktrees_name_the_fetch_key_in_effect() -> None:
    app = app_with(
        overriding(dashboard__fetch="F6"),
        finished_cleaner=FakeFinishedCleaner(found("one", unfetched=1)),
    )
    async with app.run_test(size=(120, 50)) as pilot:
        screen = await open_list(app, pilot)
        hint = screen.query_one("#finished-unfetched", Static)
        assert "press F6, and open it again" in str(hint.render())


@pytest.mark.asyncio
async def test_the_legend_shows_the_character_a_key_types() -> None:
    app = app_with(overriding(app__legend="€", app__refresh="ctrl+k", app__quit="f7"))
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.press("euro_sign")
        await await_screen(app, InformationScreen)
        await pilot.press("euro_sign")
        await wait_until(lambda: current_screen(app) is app.dashboard)
        await open_legend(app)
        shown = legend_keys_text(app)
        assert re.search(r"^\s*€ +Info", shown, re.M)
        assert re.search(r"^\s*f7 +Quit", shown, re.M)
        assert re.search(r"^\s*\^k +Refresh", shown, re.M)
        assert r"Previous Row" in shown


def test_a_control_byte_is_never_accepted_under_a_name_it_does_not_arrive_as() -> None:
    """A terminal without extended keys sends a control combination as one byte."""
    for code in (0, *range(1, 27), *range(28, 32)):
        character = chr(code + 64).lower()
        (press,) = (
            event
            for event in XTermParser().feed(chr(code))
            if isinstance(event, events.Key)
        )
        try:
            accepted = canonical_key(f"ctrl+{character}")
        except UnknownKeyError:
            continue
        assert accepted == press.key


def test_every_priority_key_action_is_one_the_app_offers() -> None:
    """The check and the filter's precedence read the app's own bindings alone."""
    assert dict(priority_key_actions()) == {
        "previous_peer": "app.previous-peer",
        "next_peer": "app.next-peer",
    }
    assert {binding.id for _, binding in declared_bindings() if binding.priority} <= {
        None,
        *priority_key_actions().values(),
    }


@pytest.mark.asyncio
async def test_the_runtime_screen_names_and_obeys_the_keys_in_effect(
    everything: EffectiveKeys,
) -> None:
    app = app_with(everything)
    keys = everything.overrides
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.press(keys["app.runtime-events"])
        screen = await await_screen(app, RuntimeScreen)
        await settle_screen(app, pilot, "the Runtime screen")
        header = screen.query_one("#runtime-header", Static)
        change = keys["runtime.change-level"]
        before = app.event_log.level
        assert f"{before} ({change} changes it)" in str(header.render())
        await pilot.press("up")
        table = screen.query_one("#runtime-events").query("EventTable").first()
        await wait_until(
            lambda: (
                str(table.border_title)
                == f"paused · {keys['runtime.follow-newest']} follows"
            )
        )
        await pilot.press(change)
        await wait_until(
            lambda: f"{next_level(before)} ({change} " in str(header.render())
        )
        await pilot.press(keys["runtime.stats-tab"])
        await wait_until(lambda: screen.tab == "stats")
        stats = screen.query_one(RuntimeStatsPane)
        await wait_until(
            lambda: any(
                f"· {change} changes it for this run" in str(row)
                for section in stats.query(StatsSection)
                for row in section.rows
            )
        )
        await pilot.press(keys["runtime.events-tab"])
        await wait_until(lambda: screen.tab == "events")
        # The built-in keys no longer do anything here.
        await pilot.press("s", "l")
        assert screen.tab == "events"
        assert app.event_log.level == next_level(before)


# --- Precedence ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_letter_given_to_an_action_still_types_into_a_filter() -> None:
    """The cycling keys too, though they are matched ahead of the focused control."""
    app = app_with(
        overriding(
            app__refresh="u",
            app__next_peer="z",
            app__previous_peer="-",
            issues_pull_requests__next_page="k",
        )
    )
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.press("z")
        await wait_until(lambda: current_screen(app) is app.query_screen)
        await settle_screen(app, pilot, "the query peer")
        search = app.query_screen.query_one("#issue-search", Input)
        search.focus()
        await pilot.press("u", "z", "k", "-", "q")
        assert search.value == "uzk-q"
        assert current_screen(app) is app.query_screen
        # Out of the filter the same letter is the action again.
        app.query_screen.issue_table().focus()
        await pilot.press("minus")
        await wait_until(lambda: current_screen(app) is app.dashboard)


@pytest.mark.asyncio
async def test_the_built_in_cycling_keys_still_work_from_a_filter() -> None:
    app = app_with(DEFAULT_KEYS)
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await pilot.press("2")
        await wait_until(lambda: current_screen(app) is app.query_screen)
        await settle_screen(app, pilot, "the query peer")
        app.query_screen.query_one("#issue-search", Input).focus()
        await pilot.press("ctrl+shift+left")
        await wait_until(lambda: current_screen(app) is app.dashboard)


@pytest.mark.asyncio
async def test_a_dialog_keeps_the_app_and_dashboard_keys_out() -> None:
    cleaner = FakeCleaner(WORKTREE_PREVIEW)
    app = app_with(
        overriding(app__quit="w", dashboard__cleanup="v", app__next_peer="z"),
        cleaner=cleaner,
    )
    async with app.run_test(size=(120, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "worktrees-pane", WORKTREE_KEY)
        await pilot.press("x")
        assert cleaner.requests == []
        await pilot.press("v")
        screen = await await_screen(app, CleanupScreen)
        await pilot.press("w", "z", "v")
        assert current_screen(app) is screen
        await pilot.press("escape")
        await wait_until(lambda: current_screen(app) is app.dashboard)
        assert cleaner.confirmations == []


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["v", "a", "delete", "ctrl+k"])
async def test_a_held_cleanup_key_never_confirms(key: str) -> None:
    cleaner = FakeCleaner(WORKTREE_PREVIEW)
    app = app_with(overriding(dashboard__cleanup=key), cleaner=cleaner)
    async with app.run_test(size=(120, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "worktrees-pane", WORKTREE_KEY)
        await pilot.press(*[key] * 10)
        screen = await await_screen(app, CleanupScreen)
        chosen = screen.selected()
        await pilot.press(*[key] * 10)
        assert isinstance(current_screen(app), CleanupScreen)
        assert screen.selected() == chosen
        assert len(cleaner.requests) == 1
        assert cleaner.confirmations == []


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["v", "delete", "ctrl+k"])
async def test_a_held_finished_worktrees_key_never_confirms(key: str) -> None:
    cleaner = FakeFinishedCleaner(found("one", "two"))
    app = app_with(overriding(worktrees__remove_finished=key), finished_cleaner=cleaner)
    async with app.run_test(size=(120, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        await focus_row(app, pilot, "worktrees-pane", MAIN_KEY)
        await pilot.press(*[key] * 10)
        screen = await await_screen(app, FinishedWorktreesScreen)
        await settle_screen(app, pilot, "the finished Worktrees")
        await pilot.press(*[key] * 10)
        assert current_screen(app) is screen
        assert len(screen.selected()) == 2
        assert len(cleaner.listed) == 1
        assert cleaner.confirmed == []


# --- The ways out -------------------------------------------------------------


@pytest.mark.asyncio
async def test_ctrl_q_quits_and_the_palette_lists_the_legend_on_any_keys(
    everything: EffectiveKeys,
) -> None:
    app = app_with(everything)
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        commands = {one.title: one for one in app.get_system_commands(app.screen)}
        assert "Quit" in commands
        commands["Legend"].callback()
        await wait_until(lambda: isinstance(current_screen(app), LegendScreen))
        # Over a dialog it would only cover what the dialog asks.
        assert "Legend" not in {
            one.title for one in app.get_system_commands(app.screen)
        }
        await pilot.press("escape")
        await wait_until(lambda: current_screen(app) is app.dashboard)
        await pilot.press("ctrl+q")
        await wait_until(lambda: not app.is_running)


@pytest.mark.asyncio
async def test_wrong_overrides_open_the_dashboard_on_its_built_in_keys(
    tmp_path: Path,
) -> None:
    path = settings(tmp_path, '[keys]\napp.quit = "x"\napp.legend = "v"\n')
    app = app_with(configure_keys(path))
    async with app.run_test(size=(160, 50)) as pilot:
        await wait_until(lambda: first_load_landed(app))
        readout = app.screen.query_one("#diagnostics", Static)
        await wait_until(
            lambda: "app.quit and dashboard.cleanup are both x" in str(readout.render())
        )
        await open_information(app, pilot)

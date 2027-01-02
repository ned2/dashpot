"""Read the Key Overrides from the settings, and refuse any that would lose an action.

Textual applies a keymap without complaint: an override that lands on a key
another binding of the same screen or table has simply takes it. So every
place a person can press a key is checked here first, from the binding
declarations themselves, and nothing is applied while any override is wrong.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.dom import DOMNode
from textual.widgets import Button, Input, OptionList, Select, Tabs

from ..core.diagnostics import Diagnostic
from ..project.settings import SettingsError, default_settings_path, load_settings
from .app import (
    DashboardScreen,
    DashpotApp,
    IssuesPullRequestsScreen,
    priority_key_actions,
)
from .cleanup_view import CleanupChoice, CleanupScreen
from .code_map_screen import CodeMapScreen
from .column_editor import IssueColumnEditor
from .finished_view import FinishedWorktreesScreen
from .issue_table import IssueTable
from .issue_view import IssueScreen
from .key_actions import BUILT_IN_KEYS, DEFAULT_KEYS, EffectiveKeys
from .key_names import UnknownKeyError, canonical_key, key_text
from .legend import LegendScreen
from .marked_widgets import MarkedSelectionList
from .panes import DASHBOARD_PANE_SPECS, QUERY_PANE_SPECS
from .runtime_events_view import EventsPane, EventTable
from .runtime_stats_view import RuntimeStatsPane, StatsSection
from .runtime_view import RuntimeScreen

# The ways out that work whatever the settings say: leaving a dialog, moving
# to its buttons, quitting, and the palette, which lists Quit and the Legend.
RESERVED_KEYS = {
    "escape": "closes or cancels",
    "tab": "moves the focus",
    "shift+tab": "moves the focus",
    "ctrl+q": "always quits",
    "ctrl+p": "opens the command palette",
    "ctrl+c": "copies, and says how to quit",
}
# Offered on a Peer Screen alone, whatever screen lies over one.
PEER_SCREEN_ACTIONS = frozenset(
    {
        "app.show-dashboard",
        "app.show-issues-pull-requests",
        "app.show-code-map",
        "app.previous-peer",
        "app.next-peer",
        "app.runtime-events",
        "app.runtime-stats",
    }
)
# Pairs that share a key because only one of them is ever offered: the
# Runtime screen reloads files only where it is showing files, and the Code Map
# always reads its own again. Their bindings are asked before the app's.
SHARED_KEY_PAIRS = frozenset(
    {
        frozenset({"app.refresh", "runtime.reload-files"}),
        frozenset({"app.refresh", "map.read-again"}),
    }
)


@dataclass(frozen=True, slots=True)
class KeyContext:
    """One place a person presses keys, and everything a key could do there.

    ``actions`` holds the Key Actions offered, and ``fixed`` the keys that
    belong to Textual or Dashpot and cannot be configured.
    """

    place: str
    actions: frozenset[str]
    fixed: frozenset[str]


def merged_bindings(node: type[DOMNode]) -> tuple[Binding, ...]:
    """The bindings a node of this class has, a subclass's key replacing its base's."""
    # Textual's own rule for ``BINDINGS`` and ``inherit_bindings``, which it
    # offers nowhere else before a node exists.
    merged = node._merge_bindings()
    return tuple(binding for _key, binding in merged)


def key_context(
    place: str,
    *nodes: type[DOMNode],
    app: bool = False,
    peer: bool = False,
    opened_by: str | None = None,
) -> KeyContext:
    """The keys of the node classes from a focused widget up to its screen.

    ``app`` adds the keys of the app, which a modal screen hides, and
    ``peer`` those it offers on a Peer Screen alone. ``opened_by`` is the
    action whose key opened the screen: held down it is pressed here again,
    so it may do nothing here.
    """
    actions = set[str]() if opened_by is None else {opened_by}
    fixed = set[str]()
    for node in (*nodes, *((DashpotApp,) if app else ())):
        for binding in merged_bindings(node):
            if binding.id is None:
                fixed.add(binding.key)
            elif peer or binding.id not in PEER_SCREEN_ACTIONS:
                actions.add(binding.id)
    return KeyContext(place, frozenset(actions), frozenset(fixed))


@cache
def key_contexts() -> tuple[KeyContext, ...]:
    """Every place a configurable key can be pressed, in reading order.

    A focused filter or menu is one for the priority bindings alone. It keeps
    the keys it uses from every other action, which waits until the focus is
    elsewhere.
    """
    # Loaded with the first Key Override there is to check, as the dashboard's
    # start would otherwise pay for a Code Map that is not shown (ADR 0298).
    from .changes_view import ChangesView
    from .code_map import CodeMapView
    from .file_functions import FileFunctionsView
    from .function_map import FunctionMapView
    from .import_list import ImportList
    from .import_map import ImportMapView
    from .information_screen import InformationScreen
    from .layers_view import LayersView
    from .map_app import MapApp
    from .picture_view import PictureView

    ahead_of_controls = frozenset(priority_key_actions().values())
    peers = (
        *((DashboardScreen, "Dashboard", spec) for spec in DASHBOARD_PANE_SPECS),
        *(
            (IssuesPullRequestsScreen, "Issues & Pull Requests", spec)
            for spec in QUERY_PANE_SPECS
        ),
    )
    return (
        *(
            key_context(
                f"{name}, {spec.label}", spec.table_type, screen, app=True, peer=True
            )
            for screen, name, spec in peers
        ),
        key_context(
            "Issues & Pull Requests, ISSUES",
            IssueTable,
            IssuesPullRequestsScreen,
            app=True,
            peer=True,
        ),
        *(
            key_context(
                f"Code Map, {name}",
                *nodes,
                CodeMapView,
                CodeMapScreen,
                app=True,
                peer=True,
            )
            for name, nodes in (
                ("imports", (LayersView, ImportMapView)),
                ("list of imports", (ImportList, ImportMapView)),
                ("functions of a file", (PictureView, FileFunctionsView)),
                ("what changed", (PictureView, ChangesView)),
            )
        ),
        key_context("Issue view", VerticalScroll, IssueScreen, app=True),
        *(
            key_context(f"Runtime, {tab}", *nodes, RuntimeScreen, app=True)
            for tab, nodes in (
                ("Events", (EventTable, EventsPane)),
                ("Stats", (StatsSection, RuntimeStatsPane)),
                ("tabs", (Tabs,)),
            )
        ),
        key_context("column editor", MarkedSelectionList, Button, IssueColumnEditor),
        key_context(
            "Cleanup preview",
            VerticalScroll,
            CleanupChoice,
            Button,
            CleanupScreen,
            opened_by="dashboard.cleanup",
        ),
        key_context(
            "Finished Worktrees",
            VerticalScroll,
            CleanupChoice,
            Button,
            FinishedWorktreesScreen,
            opened_by="worktrees.remove-finished",
        ),
        key_context("Legend", VerticalScroll, LegendScreen),
        key_context("Import Map", LayersView, ImportMapView, CodeMapView, MapApp),
        key_context(
            "Import Map, its list", ImportList, ImportMapView, CodeMapView, MapApp
        ),
        key_context(
            "functions of a file", PictureView, FileFunctionsView, CodeMapView, MapApp
        ),
        key_context("Function Map", PictureView, FunctionMapView, CodeMapView, MapApp),
        key_context("information screen", VerticalScroll, InformationScreen),
        KeyContext(
            "a filter or menu",
            ahead_of_controls,
            frozenset(
                binding.key
                for control in (Input, Select, OptionList)
                for binding in merged_bindings(control)
            )
            # Built in, these two take the filter's word selection (ADR 0051).
            - {BUILT_IN_KEYS[action_id] for action_id in ahead_of_controls},
        ),
    )


def key_problems(overrides: Mapping[str, str]) -> tuple[str, ...]:
    """Say why each Key Override cannot be applied, once however many places it is in."""
    keys = EffectiveKeys(overrides)
    problems: dict[object, str] = {}
    for action_id, key in overrides.items():
        if key in RESERVED_KEYS:
            problems[action_id] = (
                f"{action_id} cannot be {key_text(key)}, which "
                f"{RESERVED_KEYS[key]} everywhere"
            )
    for context in key_contexts():
        # In the order the actions are published, so the wording is stable.
        offered = [
            action_id for action_id in BUILT_IN_KEYS if action_id in context.actions
        ]
        for index, action_id in enumerate(offered):
            key = keys.key(action_id)
            if keys.overridden(action_id) and key in context.fixed:
                problems.setdefault(
                    action_id,
                    f"{action_id} cannot be {key_text(key)}, which has a fixed "
                    f"use in {context.place}",
                )
            for other in offered[index + 1 :]:
                pair = frozenset({action_id, other})
                if keys.key(other) == key and pair not in SHARED_KEY_PAIRS:
                    problems.setdefault(
                        pair,
                        f"{action_id} and {other} are both {key_text(key)} in "
                        f"{context.place}",
                    )
    return tuple(problems.values())


def check_key_overrides(written: Mapping[str, str], path: Path) -> EffectiveKeys:
    """The keys the settings ask for, or the built-in ones and what is wrong.

    One wrong override leaves every key built in: applying the rest could
    put two actions on one key, and a person learns one set of keys or the
    other rather than a mixture. An ID this Dashpot does not know is only
    warned about, as an unknown settings field is, since another version
    sharing the file may know it.
    """
    overrides: dict[str, str] = {}
    problems: list[str] = []
    for action_id, text in written.items():
        if action_id not in BUILT_IN_KEYS:
            continue
        try:
            overrides[action_id] = canonical_key(text)
        except UnknownKeyError as exc:
            problems.append(f"{action_id}: {exc}")
    problems.extend(key_problems(overrides))
    diagnostics: list[Diagnostic] = []
    if problems:
        diagnostics.append(
            Diagnostic(
                source=f"settings:{path}",
                code="settings-keys",
                severity="error",
                message=(
                    f"Using the built-in keys, as [keys] in {path} is wrong: "
                    f"{'; '.join(problems)}"
                ),
            )
        )
    unknown = sorted(set(written) - set(BUILT_IN_KEYS))
    if unknown:
        diagnostics.append(
            Diagnostic(
                source=f"settings:{path}",
                code="settings-unknown-key-action",
                severity="warning",
                message=(
                    f"Ignoring unknown actions in [keys] in {path}: "
                    f"{', '.join(unknown)}"
                ),
            )
        )
    return EffectiveKeys({} if problems else overrides, tuple(diagnostics))


def configure_keys(path: Path | None = None) -> EffectiveKeys:
    """Load the Key Overrides once, for a dashboard that is about to open."""
    try:
        source = path if path is not None else default_settings_path()
        settings = load_settings(source)
    except SettingsError:
        # The launcher's configuration reads the same file and reports it.
        return DEFAULT_KEYS
    return check_key_overrides(settings.keys, source) if settings.keys else DEFAULT_KEYS

"""The dashboard's Key Actions, their built-in keys, and the keys now in effect.

Every binding with a Key Action ID takes its key from here, and every text
that names such a key writes the ID in braces, as ``{worktrees.open}``, so a
Key Override reaches the binding, the Footer, the Legend and the prose alike.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable

from textual.app import App
from textual.binding import Binding

from ..core.diagnostics import Diagnostic
from .key_names import key_text

# Published in docs/installation.md: an ID is a contract with every settings
# file, so it is never renamed, and none is the prefix of another, since TOML
# reads a dotted one as nested tables.
BUILT_IN_KEYS: Mapping[str, str] = MappingProxyType(
    {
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
)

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

_PLACEHOLDER = re.compile(r"\{([a-z-]+\.[a-z-]+)\}")


def action_binding(
    action_id: str,
    action: str,
    description: str,
    *,
    show: bool = True,
    priority: bool = False,
    explained: str = "",
) -> Binding:
    """Bind a Key Action to its built-in key, which a Key Override replaces.

    ``explained`` says what the key does in more words than the one or two that the
    Footer has room for.
    """
    return Binding(
        BUILT_IN_KEYS[action_id],
        action,
        description,
        show=show,
        priority=priority,
        tooltip=explained,
        id=action_id,
    )


@dataclass(frozen=True, slots=True)
class EffectiveKeys:
    """The key each Key Action has in this run, and what was wrong with the settings.

    ``overrides`` maps a Key Action ID to the key that replaces its built-in
    one, already checked and in Textual's spelling.
    """

    overrides: Mapping[str, str] = field(default_factory=dict)
    diagnostics: tuple[Diagnostic, ...] = ()

    def key(self, action_id: str) -> str:
        """The key in effect for a Key Action, in Textual's spelling."""
        return self.overrides.get(action_id, BUILT_IN_KEYS[action_id])

    def overridden(self, action_id: str) -> bool:
        """Whether a Key Action has a key other than its built-in one."""
        return self.key(action_id) != BUILT_IN_KEYS[action_id]

    def fill(self, text: str) -> str:
        """Replace each Key Action ID ``text`` holds in braces with its key.

        Fill Dashpot's own wording before adding observed text to it, which
        could hold braces of its own.
        """
        return _PLACEHOLDER.sub(lambda found: key_text(self.key(found[1])), text)

    def effective(self, binding: Binding) -> Binding:
        """``binding`` on the key it has in this run."""
        if binding.id is None or binding.id not in self.overrides:
            return binding
        return binding.with_key(self.overrides[binding.id])


DEFAULT_KEYS = EffectiveKeys()


@runtime_checkable
class HasEffectiveKeys(Protocol):
    """An application that was given the keys in effect."""

    effective_keys: EffectiveKeys


def effective_keys_of(app: App[Any]) -> EffectiveKeys:
    """The keys in effect in a widget's application, else the built-in ones."""
    return app.effective_keys if isinstance(app, HasEffectiveKeys) else DEFAULT_KEYS

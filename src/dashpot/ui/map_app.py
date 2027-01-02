"""The Function Map alone in a terminal: what ``dashpot map`` opens."""

from __future__ import annotations

import asyncio
import signal
from collections.abc import Collection
from pathlib import Path
from typing import ClassVar, override

from textual.app import App, ComposeResult
from textual.binding import BindingType
from textual.widgets import Footer

from ..codeflow.languages import language_of
from ..codeflow.reader import LinkReader
from ..core.pydantic import build_deferred_models
from ..project.settings import SettingsError, default_settings_path, load_settings
from .function_map import FunctionMapView
from .key_actions import DEFAULT_KEYS, EffectiveKeys, action_binding
from .picture_view import PictureView

# What ends the command from outside: a request, an interrupt, and the terminal
# going away. Each would otherwise end it before it has stopped the server.
ENDINGS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


class MapApp(App[None]):
    """One Function Map, and the keys there are in it.

    ``endings`` are the signals it closes on, for a command that has the process
    to itself.
    """

    TITLE = "Dashpot map"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding("app.quit", "quit", "Quit"),
    ]

    def __init__(
        self,
        reader: LinkReader,
        path: Path,
        line: int,
        *,
        effective_keys: EffectiveKeys = DEFAULT_KEYS,
        problems: Collection[str] = (),
        endings: Collection[signal.Signals] = (),
    ) -> None:
        super().__init__()
        self._map = FunctionMapView(reader, path, line)
        self._problems = problems
        self._endings = endings
        self.effective_keys = effective_keys
        self.set_keymap(dict(effective_keys.overrides))

    @override
    def compose(self) -> ComposeResult:
        """The map over its keys."""
        yield self._map
        yield Footer()

    def on_mount(self) -> None:
        """Give the map the keys, and say what was wrong with the settings."""
        loop = asyncio.get_running_loop()
        for one in self._endings:
            # It stays until the loop ends, since a second one must not cut
            # short the stopping of the server.
            loop.add_signal_handler(one, self._end, one)
        self._map.query_one(PictureView).focus()
        for one in self._problems:
            self.notify(one, severity="warning", markup=False)

    def _end(self, by: signal.Signals) -> None:
        # As a shell gives the status of a command that a signal ended.
        self.exit(return_code=128 + by)


def run_map(
    root: Path, path: Path, line: int, *, checkouts: Collection[Path], timeout: float
) -> int:
    """Open the map of what is at a line, and return the status its run ends with.

    ``path`` is relative to ``root``, a checkout's. What cannot be mapped is
    refused before anything opens.
    """
    reader = LinkReader(root, language_of(path), checkouts=checkouts, timeout=timeout)
    reader.check(path, line)
    build_deferred_models()
    keys, problems = _keys()
    app = MapApp(
        reader, path, line, effective_keys=keys, problems=problems, endings=ENDINGS
    )
    try:
        app.run()
    finally:
        # Where it never came to close it itself.
        reader.close()
    return app.return_code or 0


def _keys() -> tuple[EffectiveKeys, tuple[str, ...]]:
    """The keys the settings ask for, and what was wrong with them."""
    try:
        written = load_settings(default_settings_path()).keys
    except SettingsError as exc:
        return DEFAULT_KEYS, (str(exc),)
    if not written:
        return DEFAULT_KEYS, ()
    # Checking them loads the whole dashboard, which takes longer than Textual.
    from .key_settings import configure_keys

    keys = configure_keys()
    return keys, tuple(one.message for one in keys.diagnostics)

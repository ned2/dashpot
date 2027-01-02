"""The Code Map alone in a terminal: what ``dashpot map`` opens."""

from __future__ import annotations

import asyncio
import os
import signal
from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, override

from rich.console import RenderableType
from textual import events
from textual.app import App, ComposeResult
from textual.binding import BindingType
from textual.message import Message
from textual.widgets import Footer
from textual.widgets._footer import FooterKey
from textual.worker import get_current_worker

from ..codeflow.canvas import shown
from ..codeflow.channel import PlaceListener
from ..codeflow.git import checkout_git, project_checkouts
from ..codeflow.import_reader import ImportReader
from ..codeflow.imports import read_import_map
from ..codeflow.language import Language
from ..codeflow.languages import language_of
from ..codeflow.model import CodeMapError
from ..codeflow.outline import read_outline
from ..codeflow.programs import Choice
from ..codeflow.reader import LinkReader
from ..core.errors import failure_text, one_line
from ..core.pydantic import build_deferred_models
from ..project.settings import SettingsError, default_settings_path, load_settings
from ..repository.editor_launcher import (
    PlaceOpener,
    configure_editor,
    refusing_opener,
)
from .code_map import CodeMapView
from .key_actions import DEFAULT_KEYS, EffectiveKeys, action_binding
from .map_step import MapStep

# What ends the command from outside: a request, an interrupt, and the terminal
# going away. Each would otherwise end it before it has stopped the server.
ENDINGS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


# How long, in seconds, it is said why no editor opened, which can be a setting.
_PROBLEM_TIME = 10

# For an app that is given no way to open a place.
_NO_EDITOR = refusing_opener("this map opens no editor")


class MapFooter(Footer):
    """The keys of what is shown, with the way out at the right.

    A narrow terminal cuts off the last of the others, and never that one.
    """

    DEFAULT_CSS = """
    MapFooter FooterKey.-quit { dock: right; margin: 0; padding-left: 1; }
    """

    @override
    def compose(self) -> ComposeResult:
        """The keys in the order of what has them, but for the one that quits."""
        for one in super().compose():
            if isinstance(one, FooterKey) and one.action == "quit":
                one.add_class("-quit")
            yield one


class MapApp(App[None]):
    """One Code Map, the keys there are in it, and its ways to an editor and back.

    ``open_place`` opens what the map has selected, on a thread, and a place that
    another program sends becomes a Focus. ``endings`` are the signals it
    closes on, for a command that has the process to itself.
    """

    TITLE = "Dashpot map"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding("app.quit", "quit", "Quit"),
    ]

    @dataclass
    class Opened(Message):
        """That a place was asked to be opened, or why it could not be."""

        place: tuple[Path, int]
        problem: str | None

    def __init__(
        self,
        code_map: CodeMapView,
        *,
        effective_keys: EffectiveKeys = DEFAULT_KEYS,
        problems: Collection[str] = (),
        open_place: PlaceOpener = _NO_EDITOR,
        endings: Collection[signal.Signals] = (),
    ) -> None:
        super().__init__()
        self._map = code_map
        self._problems = problems
        self._endings = endings
        self._open_place = open_place
        # What an editor is being started for, as a key that is held repeats.
        self._opening: set[tuple[Path, int]] = set()
        self._listener = PlaceListener(code_map.root, code_map.go_to)
        self.effective_keys = effective_keys
        self.set_keymap(dict(effective_keys.overrides))

    @override
    def compose(self) -> ComposeResult:
        """The map over its keys."""
        yield self._map
        yield MapFooter(compact=True)

    async def on_mount(self) -> None:
        """Give the map the keys, say what was wrong, and listen for places."""
        loop = asyncio.get_running_loop()
        for one in self._endings:
            # It stays until the loop ends, since a second one must not cut
            # short the stopping of the server.
            loop.add_signal_handler(one, self._end, one)
        self._map.step.keys.focus()
        for one in self._problems:
            self.notify(one, severity="warning", markup=False)
        try:
            await self._listener.open()
        except CodeMapError as exc:
            # The map itself needs no editor.
            said = f"--goto cannot reach this map: {exc}"
            self.notify(said, severity="warning", markup=False)

    @override
    def exit(
        self,
        result: None = None,
        return_code: int = 0,
        message: RenderableType | None = None,
    ) -> None:
        """End, and take no more places, as it can take a while to stop the server."""
        self._listener.close()
        super().exit(result, return_code, message)

    def on_unmount(self) -> None:
        """Take no more places, where it ends by a fault."""
        self._listener.close()

    @override
    async def on_event(self, event: events.Event) -> None:
        """Be the map that answers ``--goto`` while it is the one used last."""
        if isinstance(event, events.Key | events.MouseDown):
            self._listener.used()
        # This is the dispatch itself, so the base has to run.
        await super().on_event(event)

    def on_map_step_open_place(self, message: MapStep.OpenPlace) -> None:
        """Open a place in the person's editor, off the event loop."""
        message.stop()
        root, path, line = message.root, message.path, message.line
        place = path, line
        if place in self._opening:
            return
        self._opening.add(place)

        def work() -> None:
            worker, problem = get_current_worker(), None
            try:
                self._open_place(root, path, line, lambda: not worker.is_cancelled)
            # Whatever went wrong, the map itself goes on.
            except Exception as exc:
                problem = one_line(failure_text(exc))
            self.post_message(self.Opened(place, problem))

        self.run_worker(work, thread=True, exit_on_error=False)

    def on_map_app_opened(self, message: Opened) -> None:
        """Say why a place did not open."""
        self._opening.discard(message.place)
        if message.problem is not None:
            path, line = message.place
            said = f"{path.as_posix()}:{line} did not open: {message.problem}"
            self.notify(
                # A file's name, or what an editor printed, can hold an escape.
                shown(said),
                severity="error",
                timeout=_PROBLEM_TIME,
                markup=False,
            )

    def _end(self, by: signal.Signals) -> None:
        # As a shell gives the status of a command that a signal ended.
        self.exit(return_code=128 + by)


def run_map(
    root: Path,
    start: Path | None,
    line: int | None,
    choose: Callable[[Language], Choice],
    *,
    timeout: float,
) -> int:
    """Open the map of a checkout, and return the status its run ends with.

    ``start`` is relative to ``root``, the checkout's: with a ``line``, the place
    of a function, and without one a file to go into or a directory to select among
    the imports. What cannot be mapped is refused before anything opens, and
    ``choose`` says then which server may be asked for a function's map.
    """

    def open_reader(path: Path) -> LinkReader:
        return LinkReader(root, language_of(path), timeout=timeout)

    checkouts = project_checkouts(root, checkout_git(root, timeout))
    imports = ImportReader(lambda: read_import_map(root, timeout=timeout))
    build_deferred_models()
    is_file = start is not None and line is None and (root / start).is_file()
    code_map = CodeMapView(root, imports, open_reader, start, line, opens_file=is_file)
    if start is not None and line is not None:
        code_map.reader_for(start).check(start, line, choose)
    elif start is not None and is_file:
        read_outline(root, start)
    keys, problems = _keys()
    app = MapApp(
        code_map,
        effective_keys=keys,
        problems=problems,
        open_place=configure_editor(os.environ, checkouts),
        endings=ENDINGS,
    )
    try:
        app.run()
    finally:
        # Where it never came to close it itself.
        code_map.close()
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

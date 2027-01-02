"""The Code Map whole: from every import into a file, into a function, and back.

A widget that any screen can hold. It knows neither an editor, nor what sends it
places, nor the command line, and reads nothing before it is shown.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Generator
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import ClassVar, override

from textual.app import ComposeResult
from textual.binding import BindingType
from textual.containers import Vertical

from ..codeflow.import_reader import ImportReader
from ..codeflow.model import CodeMapError, Symbol
from ..codeflow.places import shown_path
from ..codeflow.reader import LinkReader
from .changes_view import ChangesRead, ChangesView
from .file_functions import FileFunctionsView
from .function_map import FunctionMapView
from .import_map import ImportMapView
from .information_screen import InformationScreen, Part, keys_of
from .key_actions import action_binding, effective_keys_of
from .map_information import map_part, marks_part, message_part
from .map_step import MapStep, why
from .map_title import Heading, Said

# The most steps kept to go back along.
MAX_STEPS = 30
# How long, in seconds, a language server is kept that nothing is asked of, and how
# often that is looked at. It can hold hundreds of megabytes, and the next question
# starts another.
IDLE_TIME = 600.0
IDLE_CHECK = 60.0


class CodeMapView(Vertical):
    """The steps a person went, of which the last is shown and the rest are kept.

    ``start`` is the file or directory to select among the imports, or with a
    ``line`` the place whose function is shown first. With ``opens_file`` it is a
    file that was gone into already, out of the imports. ``open_reader`` gives the
    reader for a file's language, and no language server starts before a function is
    shown or gone into. With ``changes`` it opens on what that reads to have changed
    instead, and ``start`` is of no use. Both readers are this widget's own from here
    on, and all its steps share them. A server that nothing is asked of for a time is
    stopped.
    """

    DEFAULT_CSS = """
    CodeMapView { height: 1fr; }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        action_binding(
            "map.show-file-imports",
            "show_file_imports",
            "File",
            explained="show the file of the selection on the map of imports",
        ),
        action_binding(
            "map.show-all-imports",
            "show_all_imports",
            "Map",
            explained="show the whole map of imports",
        ),
        action_binding(
            "map.show-marks",
            "show_marks",
            "Marks",
            show=False,
            explained="show what the marks mean in the title row, or no more",
        ),
        action_binding(
            "app.legend",
            "show_information",
            "Info",
            explained="show all there is to know of what is shown, as here",
        ),
    ]

    def __init__(
        self,
        root: Path,
        imports: ImportReader,
        open_reader: Callable[[Path], LinkReader],
        start: Path | None = None,
        line: int | None = None,
        *,
        opens_file: bool = False,
        changes: ChangesRead | None = None,
    ) -> None:
        super().__init__()
        self.root = root
        self._heading = Heading(shown_path(root.name))
        self._imports = imports
        self._open_reader = open_reader
        self._reader: LinkReader | None = None
        # Held while there comes to be a reader, and while it is seen whether there
        # is one to stop.
        self._opening = threading.Lock()
        self._is_vacated = False
        first: MapStep
        if changes is not None:
            first = ChangesView(root, changes)
        elif start is not None and line is not None:
            reader = self.reader_for(start)
            first = FunctionMapView(reader, start, line, is_step=True)
        else:
            first = ImportMapView(imports, root, start)
        self._steps: list[MapStep] = [first]
        if changes is None and start is not None and line is None and opens_file:
            # The imports are not read before they are gone back to.
            first.display = False
            self._steps.append(FileFunctionsView(root, start))
        # The step that was left last. A key can still be on its way through it, and
        # would be lost with it, so it goes only when another is left.
        self._left: MapStep | None = None
        # A function's map that takes the place of the last step once it is read.
        self._coming: FunctionMapView | None = None

    @override
    def compose(self) -> ComposeResult:
        """The steps there are at first."""
        yield from self._steps

    @property
    def step(self) -> MapStep:
        """The step that is shown."""
        return self._steps[-1]

    @property
    def heading(self) -> Heading:
        """What the title row says over every step."""
        return self._heading

    @heading.setter
    def heading(self, heading: Heading) -> None:
        self._heading = heading
        # Another step takes it as it comes to be shown.
        self.step.head(heading)

    def reader_for(self, path: Path) -> LinkReader:
        """The one reader of what functions use."""
        with self._opening:
            if self._reader is None:
                if self._is_vacated:
                    raise CodeMapError("this checkout is being removed")
                self._reader = self._open_reader(path)
            return self._reader

    def on_mount(self) -> None:
        """Learn when the terminal is gone back to, and when a server is of no use."""
        self.watch(self.app, "app_focus", self._hand_on_keys, init=False)
        self.set_interval(IDLE_CHECK, self._stop_if_idle)

    def _stop_if_idle(self) -> None:
        if self._reader is not None:
            stop = partial(self._reader.stop_if_idle, IDLE_TIME)
            self.run_worker(stop, thread=True, exit_on_error=False)

    async def on_unmount(self) -> None:
        """Stop what reads, off the event loop as a server can take a second."""
        await asyncio.to_thread(self.close)

    def close(self) -> None:
        """Stop every program that was started to read."""
        self._imports.close()
        if self._reader is not None:
            self._reader.close()

    def stop_server(self) -> None:
        """Stop the language server unless it is being asked; the next question starts one."""
        if self._reader is not None:
            self._reader.stop_if_idle(0)

    @contextmanager
    def vacated(self) -> Generator[None]:
        """Have no language server in the checkout for the block, from any thread."""
        with self._opening:
            self._is_vacated = True
            reader = self._reader
        try:
            with nullcontext() if reader is None else reader.vacated():
                yield
        finally:
            self._is_vacated = False

    def resume(self) -> None:
        """Go on with what waits while this is out of sight, as it is shown again."""
        if isinstance(self.step, FunctionMapView):
            self.step.come_back()

    # --- Going from step to step --------------------------------------------

    def go_to(self, path: Path, line: int) -> None:
        """Show what is at a place, which was asked for from outside.

        What is shown before stays until that is read, and is then gone back to.
        """
        if not self.children:
            # It has been removed, or is not there yet.
            return
        if isinstance(self.step, FunctionMapView):
            self.step.go_to(path, line)
            return
        self._go_into(path, line, f"{path.as_posix()}:{line}")

    def show_changes(self, changes: ChangesRead) -> None:
        """Show what changed, as it now is, with what was shown kept to go back to."""
        step = self.step
        if isinstance(step, ChangesView):
            self._drop_coming()
            step.read_from(changes)
            return
        last = next(
            (one for one in reversed(self._steps) if isinstance(one, ChangesView)), None
        )
        self._enter(ChangesView(self.root, changes, like=last))

    def on_changes_view_nothing_to_list(
        self, message: ChangesView.NothingToList
    ) -> None:
        """Show every import in the place of a step that has nothing, and say why."""
        message.stop()
        left = message.step
        if left is not self.step:
            # It says so itself once it is gone back to.
            return
        self._steps.pop()
        if not (self._steps and isinstance(self.step, ImportMapView)):
            imports = ImportMapView(self._imports, self.root, is_first=not self._steps)
            self._steps.append(imports)
            self.mount(imports)
        self._put_away(left)
        # A place that was sent meanwhile is still gone into.
        self.step.wait_for(left.awaited)
        self.step.say(
            f"{message.said}; every import is shown instead",
            is_failure=message.is_failure,
        )

    def on_map_step_went_into(self, message: MapStep.WentInto) -> None:
        """Show what a file defines, or the map of a function."""
        target = message.target
        if message.step is not self.step:
            # The key came twice before the first was done.
            message.stop()
            return
        message.stop()
        if isinstance(target, Symbol):
            self._go_into(target.path, target.name_line, target.name, target)
        else:
            self._enter(FileFunctionsView(self.root, target))

    def _go_into(
        self, path: Path, line: int, name: str, symbol: Symbol | None = None
    ) -> None:
        """Read a function's map out of sight, so that a failure moves nothing."""
        try:
            reader = self.reader_for(path)
        except CodeMapError as exc:
            self.step.say(f"could not read {name}: {why(exc)}", is_failure=True)
            return
        self._drop_coming()
        self._coming = coming = FunctionMapView(
            reader, path, line, symbol=symbol, is_step=True
        )
        coming.display = False
        self.mount(coming)
        self.step.wait_for(f"asking {reader.server_name} about {name}…")

    def _drop_coming(self) -> None:
        if self._coming is not None:
            if self._reader is not None:
                self._reader.give_up()
            self._coming.remove()
            self._coming = None
            self.step.wait_for("")

    def on_function_map_view_started(self, message: FunctionMapView.Started) -> None:
        """Show a function's map once it is read, or say why it could not be."""
        message.stop()
        coming = self._coming
        if coming is None or message.step is not coming:
            return
        if message.problem:
            self._drop_coming()
            self.step.say(message.problem, is_failure=True)
        else:
            self._coming = None
            self.step.wait_for("")
            self._enter(coming)

    def on_map_step_gave_up(self, message: MapStep.GaveUp) -> None:
        """Stay where one is, and read no more for elsewhere."""
        message.stop()
        if message.step is not self.step:
            # It was read just before the key, which then goes back from it.
            self.step.action_go_back()
            return
        self._drop_coming()
        self.step.say("no longer reading it")

    def _enter(self, step: MapStep) -> None:
        """Show a step after the last one."""
        self._drop_coming()
        before = self.step
        self._steps.append(step)
        if not step.is_attached:
            self.mount(step)
        self._swap(before, step)
        if len(self._steps) > MAX_STEPS:
            self._steps.pop(0).remove()

    def _swap(self, before: MapStep, after: MapStep) -> None:
        # What was said of it is old by the time it is gone back to.
        before.say("")
        after.head(self._heading)
        after.display = True
        if before.has_focus_within:
            # At once, as ``focus`` would let a key come between that is for nobody.
            self.screen.set_focus(after.keys)
        before.display = False
        after.make_sure_it_is_told()
        self.refresh_bindings()

    def _hand_on_keys(self, has_app_focus: bool) -> None:
        """Have the step that is shown take the keys that Textual gave to another.

        While another terminal has the focus no widget has it, and then Textual gives
        it back to the one that had it. A place that was sent meanwhile can have
        another step in the place of that one. This runs before any key is handled.
        """
        focused = self.screen.focused
        if not has_app_focus or focused is None:
            return
        steps = (one for one in focused.ancestors if isinstance(one, MapStep))
        its_step = next(steps, None)
        if its_step is not None and its_step in self.children and not its_step.display:
            self.screen.set_focus(self.step.keys)

    def on_map_step_left(self, message: MapStep.Left) -> None:
        """Go back to the step before, as it was left."""
        message.stop()
        if message.step is not self.step:
            # The key came again before the last was done, and is for what shows now.
            self.step.action_go_back()
            return
        if len(self._steps) == 1:
            said = "nothing to go back to"
            if not isinstance(self.step, ImportMapView):
                key = effective_keys_of(self.app).fill("{map.show-all-imports}")
                said += f"; {key} shows every import"
            self.step.say(said)
            return
        left = self._steps.pop()
        self._put_away(left)
        self.step.come_back()

    def _put_away(self, left: MapStep) -> None:
        """Show the last step there is in the place of one that was left."""
        self._swap(left, self.step)
        if isinstance(left, ChangesView):
            left.give_up()
        if self._left is not None:
            self._left.remove()
        self._left = left

    # --- Keys ---------------------------------------------------------------

    def action_show_marks(self) -> None:
        """Show what the marks mean in the title row, or no more, over every step."""
        self.step.say("")
        shows = not self._heading.shows_marks
        self.heading = replace(self._heading, shows_marks=shows)

    def action_show_information(self) -> None:
        """Say all there is to know of what is shown, each thing in full."""
        step, heading = self.step, self._heading
        notes, message = step.notes, step.message
        parts = [] if message is None else [message_part(message)]
        if step.problem:
            parts.append(message_part(Said(step.problem, "failure")))
        parts += (
            map_part(
                heading.name,
                shown_path(self.root),
                notes,
                standing=heading.standing,
                selected=step.about_selection,
            ),
            marks_part(step.marks, notes.always if notes is not None else ()),
            Part("KEYS", keys_of(self.app)),
        )
        self.app.push_screen(InformationScreen("Code Map", parts), self._was_informed)

    def _was_informed(self, _: None) -> None:
        # What a map reads ahead waits while another screen is over it, as that one
        # still is.
        self.call_later(self.resume)

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Offer the way to the imports where they are not shown."""
        if action in ("show_file_imports", "show_all_imports"):
            return not isinstance(self.step, ImportMapView)
        return super().check_action(action, parameters)

    def action_show_file_imports(self) -> None:
        """Show the file of the selection among the imports."""
        self._show_imports(self.step.selected_path)

    def action_show_all_imports(self) -> None:
        """Show every import, as at first."""
        self._show_imports(None)

    def _show_imports(self, start: Path | None) -> None:
        self._enter(ImportMapView(self._imports, self.root, start, is_first=False))

"""The whole way through the Code Map: from every import to a function, and back."""

from __future__ import annotations

import asyncio
import sys
import threading
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, override

import pytest
from rich.color import Color
from rich.style import Style
from textual import events
from textual._compositor import Compositor, ReflowResult
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.geometry import Region, Size
from textual.pilot import Pilot
from textual.widget import Widget
from textual.widgets import Input

from code_server import CodeServer
from dashpot.codeflow.canvas import Span
from dashpot.codeflow.channel import send_place
from dashpot.codeflow.import_map import FileImport, Files, ImportMap, Imports
from dashpot.codeflow.import_reader import ImportReader
from dashpot.codeflow.languages import language_of
from dashpot.codeflow.model import CodeMapError
from dashpot.codeflow.outline import read_outline
from dashpot.codeflow.picture import Node, Picture
from dashpot.codeflow.reader import LinkReader
from dashpot.core.commands import CommandError, run_command
from dashpot.ui import code_map
from dashpot.ui.code_map import CodeMapView
from dashpot.ui.code_pane import CodeLines, CodePane
from dashpot.ui.file_functions import FileFunctionsView
from dashpot.ui.function_map import FunctionMapView
from dashpot.ui.import_list import MARK, ImportList
from dashpot.ui.import_map import ImportMapView
from dashpot.ui.layers_view import LayersView
from dashpot.ui.map_app import MapApp
from dashpot.ui.map_colors import colors_of
from dashpot.ui.map_step import MapStep
from dashpot.ui.map_strip import MapStrip
from dashpot.ui.picture_view import PictureView
from helpers import contrast, required, reread, settled, wait_until
from strip_reader import strip_rows, strip_values

WIDE = (120, 34)


def files(**imported: str) -> Files:
    """Files named with ``__`` for ``/``, and what each imports."""

    def path(name: str) -> Path:
        return Path(f"{name.replace('__', '/')}.py")

    return {
        path(one): frozenset(path(to) for to in held.split())
        for one, held in imported.items()
    }


# ``app`` and ``lib`` are files of the code server's project.
FILES = files(
    app="lib core__x",
    lib="",
    core__x="core__y core__in__z",
    core__y="",
    core__in__z="",
    core__in__w="",
    alone="",
    far__one="",
    tests__test_app="app",
)
DOUBT = "core/y.py is drawn to import it: on a supposition"
FOUND = ImportMap(
    Imports(
        FILES,
        unread=frozenset({Path("alone.py")}),
        notes=("what was guessed",),
        doubts={Path("lib.py"): (DOUBT,), Path("core/y.py"): ("one", "two")},
    ),
    tests=frozenset({Path("tests/test_app.py")}),
)


class Reads:
    """What reads the imports: a fake that can be held, can fail, and is counted."""

    def __init__(self) -> None:
        self.found: ImportMap | Exception = FOUND
        self.count = 0
        self.may_end = threading.Event()
        self.may_end.set()
        self.instead: Callable[[], ImportMap] | None = None

    def __call__(self) -> ImportMap:
        self.count += 1
        if self.instead is not None:
            return self.instead()
        assert self.may_end.wait(10)
        if isinstance(self.found, Exception):
            raise self.found
        return self.found


@pytest.fixture
def server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runtime_directory: Path
) -> Generator[CodeServer]:
    found = CodeServer(tmp_path.resolve(), monkeypatch)
    yield found
    assert not [*runtime_directory.glob("*/*")]
    if found.pids:
        # Whatever a test did, closing its map left nothing behind.
        found.assert_nothing_is_left()


@pytest.fixture
def reads() -> Generator[Reads]:
    found = Reads()
    yield found
    # No thread is left waiting by a test that failed.
    found.may_end.set()


class Shown:
    """The Code Map of an app under test, and what a person sees of it."""

    def __init__(self, app: App[Any], pilot: Pilot[Any], whole: CodeMapView) -> None:
        self.app = app
        self.pilot = pilot
        self.whole = whole

    @property
    def step(self) -> MapStep:
        return self.whole.step

    @property
    def rows(self) -> list[str]:
        """What is in view of the picture, as text."""
        view = self.step.keys
        if isinstance(view, ImportList):
            view = self.step.query_one(LayersView)
        assert isinstance(view, LayersView | PictureView)
        return [view.render_line(row).text.rstrip() for row in range(view.size.height)]

    @property
    def text(self) -> str:
        return "\n".join(self.rows)

    @property
    def status(self) -> str:
        """The rows of the strip, one after the other."""
        return " ".join(strip_rows(self.step.query_one(MapStrip)))

    @property
    def strip(self) -> dict[str, str]:
        return strip_values(self.step.query_one(MapStrip))

    @property
    def about(self) -> str:
        """What the information screen has of the selection alone."""
        return "; ".join(self.step.about_selection)

    @property
    def title(self) -> str:
        """The title row as it is on the screen."""
        return self.step.title.text

    @property
    def message(self) -> str:
        """What the title row says of what goes on, or what stands for a map, whole."""
        said = self.step.message
        return " ".join(filter(None, (self.step.problem, said.text if said else "")))

    @property
    def panel(self) -> str:
        assert isinstance(self.step, ImportMapView)
        listed = self.step._list
        return "\n".join(one.text for one in listed.rows) if listed.display else ""

    @property
    def selected(self) -> str:
        """The name that is marked as selected in what is in view."""
        (found,) = [row for row in self.rows if "[" in row]
        name = found.partition("[")[2].partition("]")[0]
        # What it is marked with is the picture's own test's.
        return name.partition(" ◆")[0].partition(" !")[0]

    async def rest(self) -> None:
        await settled(
            self.pilot, lambda: (self.rows, self.status, self.title), "the map"
        )

    async def until(self, holds: Callable[[], bool]) -> None:
        await wait_until(holds, timeout=10)
        await self.rest()

    async def press(self, *keys: str) -> None:
        for key in keys:
            await self.pilot.press(key)
            await self.rest()

    async def choose(self, name: str) -> None:
        """Go to a box of the import map by its name, over all that are before it."""
        view = self.step.keys
        assert isinstance(view, LayersView)
        names = [one.path.as_posix() for one in view.picture.boxes]
        at = names.index(required(view.selected).as_posix())
        for _ in range(abs(names.index(name) - at)):
            await self.press("right" if names.index(name) > at else "left")
        assert view.selected == Path(name)

    async def at(self, kind: type[MapStep]) -> None:
        """Wait for a step of a kind that has been read."""
        await self.until(lambda: type(self.step) is kind and "[" in self.text)


@asynccontextmanager
async def opened(
    server: CodeServer,
    reads: Reads,
    start: str | None = None,
    line: int | None = None,
    *,
    size: tuple[int, int] = WIDE,
    host: Callable[[CodeMapView], App[Any]] = MapApp,
    reader: Callable[[Path], LinkReader] | None = None,
    opens_file: bool = False,
) -> AsyncGenerator[Shown]:
    whole = CodeMapView(
        server.root,
        ImportReader(reads),
        reader or (lambda _: server.reader()),
        None if start is None else Path(start),
        line,
        opens_file=opens_file,
    )
    app = host(whole)
    async with app.run_test(size=size) as pilot:
        yield Shown(app, pilot, whole)


# --- The way in and out ----------------------------------------------------------


@pytest.mark.asyncio
async def test_enter_goes_all_the_way_in_and_backspace_all_the_way_out(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        assert shown.selected == "app.py"
        layers = shown.rows

        await shown.press("enter")
        await shown.at(FileFunctionsView)
        assert shown.selected == "main"
        await shown.press("down")
        # Nothing was asked of a language server to come this far.
        assert server.starts == 0
        await shown.press("enter")
        await shown.at(FunctionMapView)
        assert shown.selected == "start"
        await shown.press("right", "enter")
        await shown.until(lambda: "lib.py" in shown.status)
        assert shown.selected == "load"

        await shown.press("backspace")
        assert shown.selected == "load"
        assert "start" in shown.text
        await shown.press("backspace")
        assert isinstance(shown.step, FileFunctionsView)
        assert shown.selected == "start"
        await shown.press("backspace")
        assert isinstance(shown.step, ImportMapView)
        assert shown.rows == layers
        await shown.press("backspace")
        assert shown.message.startswith("nothing to go back to")
        assert (reads.count, server.starts) == (1, 1)


@pytest.mark.asyncio
async def test_a_functions_file_is_shown_and_the_function_is_as_it_was_after(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py", 10) as shown:
        await shown.at(FunctionMapView)
        assert reads.count == 0
        await shown.press("right")
        function, before = shown.step, shown.rows
        assert shown.selected == "load"

        await shown.press("i")
        await shown.at(ImportMapView)
        # It is the file of what was selected.
        assert shown.selected == "lib.py"
        # A directory opened here closes again first.
        await shown.choose("far")
        await shown.press("enter")
        assert shown.selected == "one.py"
        await shown.press("backspace")
        assert shown.selected == "far/ 1"
        await shown.press("backspace")
        assert shown.step is function
        assert (shown.selected, shown.rows) == ("load", before)

        await shown.press("m")
        await shown.at(ImportMapView)
        assert reads.count == 1
        await shown.press("backspace")
        assert (shown.step, shown.selected) == (function, "load")
        await shown.press("backspace")
        assert shown.message.startswith("nothing to go back to")


@pytest.mark.asyncio
async def test_a_file_can_be_shown_first_and_is_left_for_the_imports(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py", opens_file=True) as shown:
        await shown.at(FileFunctionsView)
        assert shown.selected == "main"
        assert shown.app.focused is shown.step.keys
        assert reads.count == 0
        await shown.press("enter")
        await shown.at(FunctionMapView)
        await shown.press("backspace", "backspace")
        await shown.at(ImportMapView)
        assert shown.selected == "app.py"
        assert reads.count == 1
        await shown.press("backspace")
        assert shown.message.startswith("nothing to go back to")


@pytest.mark.asyncio
async def test_nothing_is_marked_as_selected_where_a_file_defines_nothing(
    server: CodeServer, reads: Reads
) -> None:
    server.write("lib.py", "")
    async with opened(server, reads, "lib.py", opens_file=True) as shown:
        await shown.until(lambda: "defines no function, class or value" in shown.text)
        assert "[" not in shown.text
        await shown.press("down", "enter")
        assert isinstance(shown.step, FileFunctionsView)


@pytest.mark.asyncio
async def test_no_picture_has_what_is_of_no_node_marked_as_selected() -> None:
    class Host(App[None]):
        @override
        def compose(self) -> ComposeResult:
            yield PictureView()

    rows = ((Span(0, 0, "said", "name"),), (Span(1, 0, "one", "name", "1"),))
    picture = Picture(4, rows, (Node("1", None, None, "", 0, 1, 0, 3),))
    app = Host()
    async with app.run_test() as pilot:
        view = app.query_one(PictureView)
        for selected, marked in (("", "one"), ("1", "[one]")):
            view.show(picture, selected)
            await pilot.pause()
            lines = [view.render_line(row).text.strip() for row in range(2)]
            assert lines == ["said", marked]


# --- Trust ---------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [WIDE, (80, 24)])
@pytest.mark.parametrize("way", ["file", "goto"])
async def test_a_repository_without_trust_leaves_the_map_open_and_says_what_to_do(
    server: CodeServer, reads: Reads, size: tuple[int, int], way: str
) -> None:
    server.give_project(is_trusted=False)
    server.trust(None)
    server.program.unlink()
    async with opened(server, reads, "app.py", size=size) as shown:
        await shown.at(ImportMapView)
        if way == "file":
            await shown.press("enter")
            await shown.at(FileFunctionsView)
        step, before = shown.step, shown.selected

        async def go_in() -> None:
            if way == "file":
                await shown.press("enter")
            else:
                shown.whole.go_to(Path("app.py"), 6)

        await go_in()
        await shown.until(lambda: "could not read" in shown.message)
        # A path that is too long for a row goes on in the next.
        said = "".join(shown.message.split())
        assert ".venv/bin/tycanrunthisproject'sowncode" in said
        assert f"`dashpottrustadd{server.root}`" in said
        assert said.endswith("`uvtoolinstallty`")
        assert (shown.step, shown.selected) == (step, before)
        assert server.starts == 0

        # Trust that is given elsewhere meanwhile is found by the next key.
        server.trust(True)
        await go_in()
        await shown.at(FunctionMapView)
        assert server.starts == 1
        await shown.press("backspace")
        assert (shown.step, shown.selected) == (step, before)
        assert "trust" not in shown.message


@pytest.mark.asyncio
async def test_a_field_set_on_an_object_is_gone_into_as_itself(
    server: CodeServer, reads: Reads
) -> None:
    server.write(
        "app.py", "class Box:\n    def __init__(self):\n        self.size = 1\n"
    )
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("enter", "down", "down")
        assert shown.selected == "size"
        assert (shown.strip["Path"], shown.strip["Kind"]) == ("app.py:3", "field")
        await shown.press("enter")
        await shown.at(FunctionMapView)
        assert shown.selected == "Box.size"


@pytest.mark.asyncio
async def test_a_place_from_outside_is_gone_into_from_the_imports(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads) as shown:
        await shown.at(ImportMapView)
        before = shown.rows
        server.behave("wait start")
        shown.whole.go_to(Path("app.py"), 10)
        await shown.until(lambda: server.has_met)
        # What is shown stays while it is read, and can be moved over.
        assert "about app.py:10…" in shown.message
        assert shown.rows == before
        server.behave("")
        await shown.at(FunctionMapView)
        assert shown.selected == "start"
        # From a function it is that map's own to go back from.
        function = shown.step
        shown.whole.go_to(Path("lib.py"), 1)
        await shown.until(lambda: shown.selected == "load")
        assert shown.step is function
        await shown.press("backspace", "backspace")
        assert isinstance(shown.step, ImportMapView)
        assert shown.rows == before


@pytest.mark.asyncio
async def test_a_place_another_program_sends_is_gone_into_from_the_imports(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads) as shown:
        await shown.at(ImportMapView)
        assert await asyncio.to_thread(send_place, server.root, Path("app.py"), 10)
        await shown.at(FunctionMapView)
        assert shown.selected == "start"
        await shown.press("backspace")
        assert isinstance(shown.step, ImportMapView)


@pytest.mark.asyncio
async def test_what_cannot_be_gone_into_moves_nothing_and_says_why(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads) as shown:
        await shown.at(ImportMapView)
        before = shown.selected
        shown.whole.go_to(Path("gone.py"), 1)
        await shown.until(lambda: "could not read gone.py:1" in shown.message)
        assert shown.selected == before
        assert "asking" not in shown.message
        assert len(shown.whole.query(FunctionMapView)) == 0
        await shown.press("right")
        assert "could not" not in shown.message


@pytest.mark.asyncio
async def test_a_place_from_outside_is_gone_into_from_the_list_of_a_file(
    server: CodeServer, reads: Reads
) -> None:
    def reader(path: Path) -> LinkReader:
        language_of(path)
        return server.reader()

    async with opened(server, reads, "app.py", reader=reader) as shown:
        await shown.at(ImportMapView)
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        await shown.press("down")
        # One that no language reads is refused where the person is.
        shown.whole.go_to(Path("a.txt"), 1)
        await shown.rest()
        assert "could not read a.txt:1" in shown.message
        shown.whole.go_to(Path("lib.py"), 1)
        await shown.at(FunctionMapView)
        assert shown.selected == "load"
        await shown.press("backspace")
        assert isinstance(shown.step, FileFunctionsView)
        assert shown.selected == "start"


@pytest.mark.asyncio
async def test_backspace_gives_up_what_is_being_read(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        server.behave("wait main")
        await shown.press("enter")
        await shown.until(lambda: server.has_met)
        assert "about main…" in shown.message
        await shown.press("backspace")
        assert "no longer reading it" in shown.message
        server.behave("")
        await shown.press("down", "enter")
        await shown.at(FunctionMapView)
        assert shown.selected == "start"
        assert server.starts == 1


@pytest.mark.asyncio
async def test_a_key_pressed_twice_at_once_is_for_what_is_then_shown(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        imports = shown.step
        assert isinstance(imports, ImportMapView)
        # The second comes before the first was acted on.
        imports.action_go_in()
        imports.action_go_in()
        await shown.at(FileFunctionsView)
        assert len(shown.whole.query(MapStep)) == 2
        await shown.press("enter")
        await shown.at(FunctionMapView)
        function = shown.step
        function.action_go_back()
        function.action_go_back()
        await shown.until(lambda: shown.step is imports)


@pytest.mark.asyncio
async def test_no_key_is_lost_as_one_step_takes_the_place_of_another(
    server: CodeServer, reads: Reads
) -> None:
    def key(name: str) -> None:
        shown.app.post_message(events.Key(name, None))

    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        imports = shown.step
        # The second key comes at each moment of what the first one starts.
        for turns in range(12):
            for kind, name in ((FileFunctionsView, "enter"), (ImportMapView, "m")):
                key(name)
                await wait_until(lambda kind=kind: type(shown.step) is kind, 10)
            await shown.pilot.pause()
            for _ in range(2):
                key("backspace")
                for _ in range(turns):
                    await asyncio.sleep(0)
                    # Or a key that comes now would be for nobody.
                    assert shown.app.focused is not None
            await wait_until(lambda: shown.step is imports, 10)
            assert shown.app.focused is imports.keys
        # Of all that were left, one at most is kept.
        await shown.until(lambda: len(shown.whole.query(MapStep)) <= 2)


@pytest.mark.parametrize("keys", [(), ("slash", "l"), ("c", "tab")])
@pytest.mark.asyncio
async def test_what_an_editor_sent_has_the_keys_as_its_terminal_is_gone_back_to(
    server: CodeServer, reads: Reads, keys: tuple[str, ...]
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press(*keys)
        shown.app.post_message(events.AppBlur())
        await shown.until(lambda: shown.app.focused is None)
        shown.whole.go_to(Path("app.py"), 10)
        await shown.at(FunctionMapView)
        assert reread(lambda: shown.app.focused) is None
        # No key can come between the two that is for the step before.
        shown.app.post_message(events.AppFocus())
        shown.app.post_message(events.Key("right", None))
        await shown.until(lambda: shown.selected == "load")
        assert shown.app.focused is shown.step.keys
        await shown.press("backspace")
        await shown.at(ImportMapView)
        assert shown.app.focused is shown.step.keys


@pytest.mark.asyncio
async def test_a_function_read_while_another_terminal_has_the_focus_has_the_keys(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py", opens_file=True) as shown:
        await shown.at(FileFunctionsView)
        shown.app.post_message(events.Key("enter", None))
        await wait_until(lambda: bool(shown.step.awaited), 10)
        shown.app.post_message(events.AppBlur())
        await shown.at(FunctionMapView)
        assert reread(lambda: shown.app.focused) is None
        shown.app.post_message(events.AppFocus())
        await shown.until(lambda: shown.app.focused is shown.step.keys)


@pytest.mark.asyncio
async def test_another_widget_that_had_the_keys_has_them_again_after_an_editor(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py", host=Host) as shown:
        await shown.at(ImportMapView)
        field = shown.app.query_one("#beside", Input)
        shown.app.post_message(events.AppBlur())
        await shown.until(lambda: shown.app.focused is None)
        shown.whole.go_to(Path("app.py"), 10)
        await shown.at(FunctionMapView)
        shown.app.post_message(events.AppFocus())
        await shown.until(lambda: shown.app.focused is not None)
        await shown.press("m")
        assert shown.app.focused is field
        assert field.value == "m"


@pytest.mark.parametrize(
    ("there", "kind", "back"),
    [
        ("m", ImportMapView, "backspace"),
        ("backspace", ImportMapView, "enter"),
        ("enter", FunctionMapView, "backspace"),
    ],
)
@pytest.mark.asyncio
async def test_a_step_that_was_left_does_not_take_the_keys_to_be_typed_in(
    server: CodeServer, reads: Reads, there: str, kind: type[MapStep], back: str
) -> None:
    async with opened(server, reads, "app.py", opens_file=True) as shown:
        await shown.at(FileFunctionsView)
        # The key of the search or the filter comes at each moment of what the key
        # that leaves it starts.
        left = 0
        for turns in range(14):
            await shown.press(there)
            await shown.at(kind)
            shown.app.post_message(events.Key(back, None))
            for _ in range(turns):
                await asyncio.sleep(0)
            shown.app.post_message(events.Key("slash", "/"))
            for _ in range(5):
                await shown.pilot.pause()
            await shown.rest()
            assert shown.step.has_focus_within, turns
            left += isinstance(shown.step, FileFunctionsView)
            if type(shown.step) is kind:
                # Of two keys this close the second can come first, and is typed in.
                await shown.press("escape", back)
            await shown.at(FileFunctionsView)
        assert left > 7


@pytest.mark.asyncio
async def test_a_step_that_textual_tells_nothing_of_its_layout_is_still_read(
    server: CodeServer, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    swap = CodeMapView._swap

    def swap_during_a_scroll(whole: CodeMapView, *steps: MapStep) -> None:
        swap(whole, *steps)
        # What Textual does as something scrolls. It then takes the step for one
        # that was there before, and sends it neither Resize nor Show.
        layout = whole.screen._compositor
        layout.reflow_visible(whole.screen, whole.screen.size)
        assert steps[-1] in layout.full_map

    monkeypatch.setattr(CodeMapView, "_swap", swap_during_a_scroll)
    async with opened(server, reads, "app.py", opens_file=True) as shown:
        await shown.at(FileFunctionsView)
        await shown.press("backspace")
        await shown.at(ImportMapView)
        assert shown.selected == "app.py"


@pytest.mark.asyncio
async def test_back_as_an_answer_comes_goes_back_from_it(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        functions = shown.step
        await shown.press("enter")
        await shown.at(FunctionMapView)
        # What was pressed on the list before it was left is acted on only now.
        functions.post_message(MapStep.GaveUp(functions))
        await shown.until(lambda: shown.step is functions)
        assert "no longer" not in shown.message


@pytest.mark.asyncio
async def test_back_from_the_first_map_while_it_is_read_lets_it_be_read(
    server: CodeServer, reads: Reads
) -> None:
    server.behave("wait start")
    async with opened(server, reads, "app.py", 10) as shown:
        await shown.until(lambda: server.has_met)
        await shown.press("backspace")
        assert "about app.py:10…" in shown.message
        server.behave("")
        await shown.at(FunctionMapView)
        assert shown.selected == "start"


@pytest.mark.asyncio
async def test_going_elsewhere_gives_up_the_function_that_is_read(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        server.behave("wait main")
        await shown.press("enter")
        await shown.until(lambda: server.has_met)
        await shown.press("i")
        await shown.at(ImportMapView)
        assert len(shown.whole.query(FunctionMapView)) == 0
        server.behave("")
        await shown.press("backspace")
        assert isinstance(shown.step, FileFunctionsView)
        assert "asking" not in shown.message


@pytest.mark.asyncio
async def test_only_so_many_steps_are_kept(
    server: CodeServer, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(code_map, "MAX_STEPS", 3)
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        for _ in range(2):
            await shown.press("enter")
            await shown.at(FileFunctionsView)
            await shown.press("i")
            await shown.at(ImportMapView)
        assert len(shown.whole.query(MapStep)) == 3
        await shown.press("backspace", "backspace", "backspace")
        assert shown.message.startswith("nothing to go back to")


# --- The imports -----------------------------------------------------------------


@pytest.mark.asyncio
async def test_directories_open_and_close_where_they_are(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "core") as shown:
        await shown.at(ImportMapView)
        assert shown.selected == "core/ 4"
        assert shown.strip["Path"] == "core/"
        await shown.press("space")
        assert shown.selected == "x.py"
        await shown.press("space")
        assert shown.selected == "core/ 4"
        await shown.press("enter")
        await shown.choose("core/in")
        await shown.press("enter")
        assert shown.step.selected_path in {Path("core/in/z.py"), Path("core/in/w.py")}
        await shown.press("backspace")
        assert shown.selected.startswith("in/ 2")
        await shown.press("backspace")
        assert shown.selected == "core/ 4"
        await shown.press("backspace")
        assert shown.message.startswith("nothing to go back to")
        await shown.choose("lib.py")
        await shown.press("space")
        assert shown.message.startswith("no directory holds this file")
        assert reads.count == 1


@pytest.mark.asyncio
async def test_the_arrows_reach_every_box_and_the_last_row(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, size=(60, 12)) as shown:
        await shown.at(ImportMapView)
        view = shown.step.keys
        assert isinstance(view, LayersView)
        met = {shown.selected}
        for _ in view.picture.boxes:
            await shown.press("right")
            met.add(shown.selected)
        assert len(met) == len(view.picture.boxes)
        await shown.choose("app.py")
        for _ in range(10):
            await shown.press("down")
        assert "no imports to or from the rest" in shown.text
        # A short pane has the selection out of view by then. The first key up
        # comes back to it, and the next goes on from it.
        await shown.choose("lib.py")
        await shown.pilot.resize_terminal(60, 7)
        await shown.rest()
        view.scroll_end(animate=False, force=True)
        await shown.rest()
        before = view.selected
        assert "[" not in shown.text
        await shown.press("up")
        assert view.selected == before
        assert "[" in shown.text
        await shown.press("up")
        assert view.selected != before


@pytest.mark.asyncio
async def test_a_row_under_the_kept_names_of_the_directories_is_not_in_view(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py", size=(60, 12)) as shown:
        await shown.at(ImportMapView)
        view = shown.step.keys
        assert isinstance(view, LayersView)
        heading = view.picture.heading
        assert heading is not None
        view.scroll_to(y=heading + 1, animate=False, force=True)
        await shown.rest()
        assert "./" in shown.rows[0]
        assert not view.is_in_view(range(heading + 1, heading + 2))
        assert view.is_in_view(range(heading + 2, heading + 3))


@pytest.mark.asyncio
async def test_links_are_marked_at_all_levels_or_shown_alone(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.choose("lib.py")
        assert shown.strip["Imported by"] == "1 file"
        assert shown.strip["Imports"] == "none"
        await shown.press("f")
        assert "core/" not in shown.text
        assert shown.strip["Left out"] == "6 files · f · 1 test file · t"
        assert shown.step.notes is not None
        assert shown.step.notes.left_out[0] == (
            "6 other files, with no import to or from lib.py"
        )
        await shown.press("f")
        assert "core/" in shown.text

        await shown.press("t")
        assert "tests are shown" in shown.message
        assert "← tests/" not in shown.text
        await shown.press("a")
        assert "← tests/" in shown.text
        assert shown.strip["Imported by"] == "2 files · all levels"
        assert shown.strip["Imports"] == "none · all levels"
        assert shown.strip["Left out"] == "nothing"
        await shown.press("a", "t")
        assert "tests/" not in shown.text


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(120, 30), (80, 30)])
async def test_the_panel_is_hidden_until_it_is_asked_for(
    server: CodeServer, reads: Reads, size: tuple[int, int]
) -> None:
    async with opened(server, reads, "core", size=size) as shown:
        await shown.at(ImportMapView)
        assert shown.panel == ""
        # What is in doubt is said to be there without it, and where to read it.
        assert shown.strip["In doubt"] == "1 here · 3 on the map"
        await shown.press("c")
        for said in ("imported by 1 file", "app.py", "y.py: one", "y.py: two"):
            assert said in shown.panel
        assert shown.strip["In doubt"] == "1 here · 3 on the map"
        await shown.press("pagedown", "pageup")
        assert shown.selected == "core/ 4"
        await shown.press("c")
        assert shown.panel == ""


@pytest.mark.asyncio
async def test_a_short_pane_gives_the_panel_all_but_the_selected_box(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "core/y.py", size=(80, 11)) as shown:
        await shown.at(ImportMapView)
        assert shown.strip["In doubt"] == "1 here · 3 on the map"
        await shown.press("c")
        assert len(shown.rows) == 2
        assert shown.selected == "y.py"
        assert "core/" in shown.rows[0]
        panel = shown.step.query_one("#import-list")
        assert panel.size.height >= 4
        before = panel.scroll_offset.y
        await shown.press("pagedown")
        assert panel.scroll_offset.y > before
        await shown.choose("core/x.py")
        assert shown.selected == "x.py"
        assert shown.panel.startswith("x.py")
        await shown.press("c")
        assert shown.panel == ""
        assert len(shown.rows) > 2
        before = shown.rows
        await shown.press("pagedown")
        assert shown.rows != before


@pytest.mark.asyncio
async def test_reading_again_keeps_what_is_opened_and_selected(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "core/y.py") as shown:
        await shown.at(ImportMapView)
        assert shown.selected == "y.py"
        reads.may_end.clear()
        await shown.press("r")
        # The map is there while it is read, and one read is enough.
        assert "reading every import" in shown.message
        assert shown.selected == "y.py"
        await shown.press("r")
        more = {**FILES, Path("new.py"): frozenset({Path("core/y.py")})}
        reads.found = ImportMap(Imports(more))
        reads.may_end.set()
        await shown.until(lambda: "new.py" in shown.text)
        assert shown.selected == "y.py"
        assert reads.count == 2

        less = {one: held for one, held in FILES.items() if one != Path("core/y.py")}
        less[Path("core/x.py")] = frozenset()
        reads.found = ImportMap(Imports(less))
        await shown.press("r")
        await shown.until(lambda: "core/y.py is no longer there" in shown.message)
        assert shown.step.selected_path is not None
        assert shown.step.selected_path.parts[0] == "core"

        reads.found = CodeMapError("the reader broke")
        await shown.press("r")
        await shown.until(lambda: "the reader broke" in shown.message)
        # What was read before is still there.
        assert "app.py" in shown.text


@pytest.mark.asyncio
async def test_what_was_read_again_meanwhile_is_shown_on_the_way_back(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        await shown.press("i")
        await shown.at(ImportMapView)
        reads.found = ImportMap(Imports({**FILES, Path("new.py"): frozenset()}))
        await shown.press("r")
        await shown.until(lambda: "new.py" in shown.text)
        await shown.press("backspace", "backspace")
        assert "new.py" in shown.text
        assert shown.selected == "app.py"


@pytest.mark.asyncio
async def test_a_first_read_that_fails_can_be_tried_again(
    server: CodeServer, reads: Reads
) -> None:
    reads.found = CodeMapError("no such program")
    async with opened(server, reads) as shown:
        await shown.until(lambda: "no such program; Enter tries again" in shown.message)
        # No key needs a map to be there.
        for key in ("up", "left", "a", "f", "t", "c", "c", "v", "space"):
            await shown.press(key)
        # And the reason is still there after them.
        assert "no such program; Enter tries again" in shown.message
        reads.found = FOUND
        await shown.press("enter")
        await shown.at(ImportMapView)


@pytest.mark.asyncio
async def test_what_is_not_on_the_map_is_said(server: CodeServer, reads: Reads) -> None:
    async with opened(server, reads, "docs") as shown:
        await shown.at(ImportMapView)
        assert shown.message.startswith("docs is not on this map")


@pytest.mark.asyncio
async def test_tests_are_shown_where_they_are_what_was_asked_for(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "tests/test_app.py") as shown:
        await shown.at(ImportMapView)
        assert shown.selected == "test_app.py"
        await shown.press("t")
        assert "test_app.py" not in shown.text
    alone = Path("test_a.py")
    reads.found = ImportMap(Imports({alone: frozenset()}), frozenset({alone}))
    async with opened(server, reads) as shown:
        await shown.at(ImportMapView)
        assert shown.selected == "test_a.py"
        await shown.press("t")
        assert "there are only tests here" in shown.message
    reads.found = ImportMap(Imports({alone: frozenset()}))
    async with opened(server, reads) as shown:
        await shown.at(ImportMapView)
        await shown.press("t")
        assert "no file here is known as a test" in shown.message


# --- In an app -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v_opens_a_file_and_a_function_in_the_editor(
    server: CodeServer, reads: Reads
) -> None:
    places: list[tuple[Path, int]] = []

    def open_place(
        root: Path, path: Path, line: int, is_wanted: Callable[[], bool]
    ) -> None:
        assert root == server.root
        places.append((path, line))

    def app(whole: CodeMapView) -> MapApp:
        return MapApp(whole, open_place=open_place)

    async with opened(server, reads, "core", host=app) as shown:
        await shown.at(ImportMapView)
        await shown.press("v")
        assert "a directory is in no one place" in shown.message
        await shown.choose("app.py")
        await shown.press("v")
        assert "asked for app.py in an editor" in shown.message
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        await shown.press("down", "v")
        await shown.until(lambda: len(places) == 2)
    assert places == [(Path("app.py"), 1), (Path("app.py"), 9)]


class Host(App[None]):
    """An app with a control of its own beside a Code Map it may hide."""

    CSS = "#beside { width: 30; } .-away { display: none; }"

    def __init__(self, whole: CodeMapView, *, is_away: bool = False) -> None:
        super().__init__()
        self.whole = whole
        whole.set_class(is_away, "-away")

    @override
    def compose(self) -> ComposeResult:
        with Horizontal():
            yield Input(id="beside")
            yield self.whole


@pytest.mark.asyncio
async def test_beside_another_widget_it_takes_no_focus(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py", host=Host) as shown:
        await shown.at(ImportMapView)
        field = shown.app.query_one(Input)
        assert shown.app.focused is field
        # A place from outside changes what is shown, and not who has the keys.
        shown.whole.go_to(Path("app.py"), 10)
        await shown.at(FunctionMapView)
        await shown.press("m", "i")
        assert field.value == "mi"
        shown.step.keys.focus()
        await shown.press("i")
        await shown.at(ImportMapView)
        assert shown.app.focused is shown.step.keys
        await shown.press("backspace", "backspace")
        assert shown.app.focused is shown.step.keys
        await shown.whole.remove()
        server.assert_nothing_is_left()
        shown.whole.go_to(Path("app.py"), 10)
        await shown.pilot.press("q")
        assert shown.app.is_running


@pytest.mark.asyncio
async def test_nothing_is_read_before_it_is_first_shown(
    server: CodeServer, reads: Reads
) -> None:
    def host(whole: CodeMapView) -> Host:
        return Host(whole, is_away=True)

    async with opened(server, reads, host=host) as shown:
        for _ in range(5):
            await shown.pilot.pause()
        assert reads.count == 0
        shown.whole.remove_class("-away")
        await shown.at(ImportMapView)
        shown.whole.add_class("-away")
        await shown.pilot.pause()
        shown.whole.remove_class("-away")
        await shown.at(ImportMapView)
        assert reads.count == 1


def leave_steps_untold(monkeypatch: pytest.MonkeyPatch) -> None:
    """Have Textual tell no step that it is shown, nor its size, as it can after a scroll.

    It tells neither of what comes into view just as it rebuilds its layout after
    something has scrolled.
    """
    reflow = Compositor.reflow

    def untold(layout: Compositor, parent: Widget, size: Size) -> ReflowResult:
        found = reflow(layout, parent, size)
        steps = {
            one
            for one in found.shown
            if any(isinstance(around, MapStep) for around in one.ancestors_with_self)
        }
        return found._replace(shown=found.shown - steps)

    monkeypatch.setattr(Compositor, "reflow", untold)


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(80, 24), (130, 34)])
async def test_every_step_is_drawn_where_textual_does_not_tell_it_is_shown(
    server: CodeServer,
    reads: Reads,
    monkeypatch: pytest.MonkeyPatch,
    size: tuple[int, int],
) -> None:
    async def screens() -> list[list[str]]:
        found: list[list[str]] = []

        def look(shown: Shown) -> None:
            strips = shown.app.screen._compositor.render_strips()
            found.append([one.text for one in strips])

        async with opened(server, reads, "app.py", size=size) as shown:
            await shown.at(ImportMapView)
            look(shown)
            await shown.press("enter")
            await shown.at(FileFunctionsView)
            look(shown)
            await shown.press("down", "enter")
            await shown.at(FunctionMapView)
            look(shown)
            await shown.press("backspace", "backspace")
            look(shown)
        async with opened(server, reads, "app.py", 10, size=size) as shown:
            await shown.at(FunctionMapView)
            look(shown)
        return found

    expected = await screens()
    leave_steps_untold(monkeypatch)

    assert await screens() == expected


@pytest.mark.asyncio
async def test_no_server_starts_before_the_map_of_a_function_is_first_shown(
    server: CodeServer, reads: Reads
) -> None:
    def host(whole: CodeMapView) -> Host:
        return Host(whole, is_away=True)

    async with opened(server, reads, "app.py", 10, host=host) as shown:
        for _ in range(5):
            await shown.pilot.pause()
        assert server.starts == 0
        shown.whole.remove_class("-away")
        await shown.at(FunctionMapView)
        assert shown.selected == "start"


@pytest.mark.asyncio
async def test_removing_it_stops_the_program_that_reads_the_imports(
    server: CodeServer, reads: Reads, tmp_path: Path
) -> None:
    started = tmp_path / "started"
    code = (
        f"import pathlib, time; pathlib.Path({str(started)!r}).touch(); time.sleep(60)"
    )
    codes: list[str | None] = []

    def read() -> ImportMap:
        try:
            run_command([sys.executable, "-c", code], tmp_path, 50)
        except CommandError as exc:
            codes.append(exc.code)
            raise
        return FOUND

    reads.instead = read
    async with opened(server, reads, host=Host) as shown:
        await wait_until(started.exists, timeout=20)
        await shown.whole.remove()
        await wait_until(lambda: codes == ["command-interrupted"], timeout=20)


@pytest.mark.asyncio
async def test_it_is_resized_left_and_removed_while_the_imports_are_read(
    server: CodeServer, reads: Reads
) -> None:
    reads.may_end.clear()
    async with opened(server, reads, "app.py", 10, host=Host) as shown:
        await shown.at(FunctionMapView)
        shown.step.keys.focus()
        await shown.press("i")
        await shown.until(lambda: reads.count == 1)
        assert "reading every import" in shown.message
        await shown.pilot.resize_terminal(90, 20)
        await shown.press("backspace")
        assert isinstance(shown.step, FunctionMapView)
        # Asked for again, it is the same read that is waited for.
        await shown.press("i")
        reads.may_end.set()
        await shown.at(ImportMapView)
        assert reads.count == 1
        reads.may_end.clear()
        await shown.press("r")
        await shown.whole.remove()
        reads.may_end.set()
        await shown.pilot.press("x")
        assert shown.app.is_running


def test_closing_stops_the_program_that_reads_the_imports(tmp_path: Path) -> None:
    started = tmp_path / "started"
    code = (
        f"import pathlib, time; pathlib.Path({str(started)!r}).touch(); time.sleep(60)"
    )

    def read() -> ImportMap:
        run_command([sys.executable, "-c", code], tmp_path, 50)
        return FOUND

    reader = ImportReader(read)
    failures: list[CommandError] = []

    def work() -> None:
        try:
            reader.newer_than(None)
        except CommandError as exc:
            failures.append(exc)
        # The thread is its owner's again, whose commands go on.
        run_command([sys.executable, "-c", ""], tmp_path, 50)

    thread = threading.Thread(target=work)
    thread.start()
    while not started.exists():
        thread.join(0.01)
    reader.close()
    thread.join(20)
    assert not thread.is_alive()
    assert [one.code for one in failures] == ["command-interrupted"]


# --- What a file defines -----------------------------------------------------------


@pytest.mark.asyncio
async def test_a_file_is_listed_again_as_it_is_now(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py", size=(60, 10)) as shown:
        await shown.at(ImportMapView)
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        assert shown.rows[0] == " app.py"
        await shown.press("down", "down", "up")
        assert shown.selected == "start"
        server.write("app.py", "A = 1\n\n\ndef start():\n    pass\n")
        await shown.press("r")
        await shown.until(lambda: shown.strip["Path"] == "app.py:4")
        assert shown.selected == "start"
        assert shown.step.notes is not None
        assert "what the file imports" in shown.step.notes.left_out[0]

        (server.root / "app.py").write_text("def (")
        await shown.press("r")
        await shown.until(lambda: "could not read app.py" in shown.message)
        assert "r tries again" in shown.message
        server.write("app.py", "print()\n")
        await shown.press("r")
        await shown.until(lambda: "defines no function" in shown.text)
        await shown.press("up", "enter", "v", "backspace")
        assert isinstance(shown.step, ImportMapView)


@pytest.mark.asyncio
async def test_a_file_that_cannot_be_read_at_first_says_why_until_it_can(
    server: CodeServer, reads: Reads
) -> None:
    server.write("app.py", "def (")
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("enter")
        await shown.until(lambda: "could not read app.py" in shown.message)
        await shown.press("down", "v", "down")
        assert "could not read app.py" in shown.message
        server.write("app.py", "def go():\n    pass\n")
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        assert shown.selected == "go"


@pytest.mark.asyncio
async def test_a_late_answer_does_not_replace_a_newer_list(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        older = read_outline(server.root, Path("app.py"))
        server.write("app.py", "def go():\n    pass\n")
        await shown.press("r")
        await shown.until(lambda: shown.selected == "go")
        shown.step.post_message(FileFunctionsView.Answered(1, older))
        await shown.rest()
        assert "main" not in shown.text


# --- Search ----------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [WIDE, (80, 24)])
async def test_a_search_selects_what_has_the_text_and_opens_what_holds_it(
    server: CodeServer, reads: Reads, size: tuple[int, int]
) -> None:
    async with opened(server, reads, "app.py", size=size) as shown:
        await shown.at(ImportMapView)
        layers = shown.rows

        await shown.press("slash")
        assert shown.title.strip() == "project"
        # The map keeps its size, and the keys that are typed are no keys of it.
        assert len(shown.rows) == len(layers)
        await shown.press("i", "n", "slash")
        assert shown.title.endswith("  1 of 2")
        assert shown.strip["Path"] == "core/in/w.py"
        assert shown.selected == "w.py"
        await shown.press("down")
        assert shown.title.endswith("  2 of 2")
        assert shown.strip["Path"] == "core/in/z.py"
        assert shown.selected == "z.py"
        await shown.press("down")
        assert shown.selected == "z.py"
        await shown.press("up")
        assert shown.selected == "w.py"

        await shown.press("enter")
        assert shown.selected == "w.py"
        assert shown.app.focused is shown.step.keys
        assert shown.strip["Path"] == "core/in/w.py"
        assert shown.strip["Imports"] == "none"
        assert shown.step.query_one("#import-search").size.height == 0
        await shown.press("left")
        assert shown.selected != "w.py"


@pytest.mark.asyncio
async def test_a_search_that_is_dropped_leaves_the_map_as_it_was(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "lib.py", size=(60, 14)) as shown:
        await shown.at(ImportMapView)
        await shown.press("f")
        before = shown.rows
        await shown.press("slash", "z")
        assert shown.selected == "z.py"
        # What no longer matches is not left selected.
        await shown.press("q")
        assert shown.selected == "lib.py"
        assert shown.title.endswith("  none")
        await shown.press("backspace")
        assert shown.selected == "z.py"
        await shown.press("escape")
        assert shown.rows == before
        assert shown.app.focused is shown.step.keys
        # Escape is for what is around the map again.
        assert shown.step.check_action("drop_search", ()) is False


@pytest.mark.asyncio
async def test_a_search_says_what_matches_and_is_not_on_the_map(
    server: CodeServer, reads: Reads
) -> None:
    imports = Imports(FILES, unlisted=frozenset({Path("made/app_pb.py")}))
    reads.found = ImportMap(imports, tests=FOUND.tests)
    async with opened(server, reads, "lib.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("slash", *"test_")
        assert shown.title.endswith("  none on the map · 1 test matches")
        await shown.press(*["backspace"] * 5, *"app")
        said = "1 of 1 · 1 test matches · 1 undrawn file matches"
        assert shown.title.endswith(f"  {said}")
        await shown.press("escape", "t", "slash", *"test_")
        assert shown.title.endswith("  1 of 1")
        assert shown.strip["Path"] == "tests/test_app.py"


@pytest.mark.asyncio
async def test_a_search_goes_on_in_what_is_read_meanwhile(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        reads.may_end.clear()
        await shown.press("r", "slash", "n", "e", "w")
        assert shown.title.endswith("  none")
        reads.found = ImportMap(Imports({**FILES, **files(core__new="")}))
        reads.may_end.set()
        await shown.until(lambda: "1 of 1" in shown.title)
        assert shown.selected == "new.py"
        # Going elsewhere keeps what was found.
        shown.step.keys.focus()
        await shown.until(lambda: shown.strip["Path"] == "core/new.py")


@pytest.mark.asyncio
async def test_a_read_that_fails_in_a_search_is_said_until_the_next_key(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        reads.may_end.clear()
        await shown.press("r", "slash", "z")
        reads.found = CodeMapError("it broke")
        reads.may_end.set()
        await shown.until(lambda: "it broke" in shown.message)
        await shown.press("down")
        assert shown.title.endswith("  1 of 1")
        assert shown.strip["Path"] == "core/in/z.py"


@pytest.mark.asyncio
async def test_a_search_says_where_git_could_not_look_everywhere(
    server: CodeServer, reads: Reads
) -> None:
    reads.found = ImportMap(Imports(FILES, is_partial=True))
    async with opened(server, reads, "app.py", size=(80, 24)) as shown:
        await shown.at(ImportMapView)
        await shown.press("slash", *"hidden")
        assert shown.title.endswith("  none · Git gave a warning")


@pytest.mark.asyncio
async def test_what_is_typed_right_behind_the_key_of_a_search_is_searched(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        typed = [("slash", "/"), ("q", "q"), ("backspace", "\x7f"), ("z", "z")]
        for key, character in typed:
            shown.app.post_message(events.Key(key, character))
        await shown.until(lambda: "1 of 1" in shown.title)
        assert shown.selected == "z.py"
        await shown.press("escape")
        # The focus comes between two keys.
        shown.app.post_message(events.Key("slash", "/"))
        shown.app.post_message(events.Key("i", "i"))
        await shown.until(lambda: shown.app.focused is shown.step.query_one(Input))
        await shown.press("n", "slash", "z")
        assert shown.step.query_one(Input).value == "in/z"
        await shown.press("escape")
        for key, character in (("slash", "/"), ("w", "w"), ("enter", "\r")):
            shown.app.post_message(events.Key(key, character))
        await shown.until(lambda: shown.strip["Path"] == "core/in/w.py")
        assert shown.app.focused is shown.step.keys


@pytest.mark.asyncio
async def test_the_list_selects_another_import_where_one_is_gone_and_is_left_by_c(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "core/y.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("c", "tab")
        listed = shown.step.query_one(ImportList)
        y = Path("core/y.py")
        assert listed.selected == FileImport(Path("core/x.py"), y)
        reads.found = ImportMap(
            Imports({**FILES, **files(core__x="", lib="core__y")}, unread=FOUND.tests)
        )
        await shown.press("r")
        await shown.until(lambda: reads.count == 2 and "lib.py" in shown.panel)
        assert listed.selected == FileImport(Path("lib.py"), y)
        await shown.press("c")
        assert shown.app.focused is shown.step.query_one(LayersView)
        assert shown.panel == ""


@pytest.mark.asyncio
async def test_nothing_is_searched_before_the_imports_are_read(
    server: CodeServer, reads: Reads
) -> None:
    reads.may_end.clear()
    async with opened(server, reads) as shown:
        await shown.press("slash")
        assert "nothing to search before the imports are read" in shown.message
        reads.may_end.set()
        await shown.at(ImportMapView)


@pytest.mark.asyncio
async def test_a_key_right_after_enter_does_not_change_what_was_found(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("slash", "x")
        for key, character in (("enter", "\r"), ("c", "c")):
            shown.app.post_message(events.Key(key, character))
        await shown.until(lambda: shown.app.focused is shown.step.keys)
        assert shown.selected == "x.py"


# --- The list of imports ---------------------------------------------------------


@pytest.mark.asyncio
async def test_v_opens_the_line_of_a_listed_import(
    server: CodeServer, reads: Reads
) -> None:
    places: list[tuple[Path, int]] = []

    def app(whole: CodeMapView) -> MapApp:
        return MapApp(
            whole, open_place=lambda _, path, line, __: places.append((path, line))
        )

    server.write("app.py", "import os\n\nfrom core import (\n    x,\n)\nimport lib\n")
    (server.root / "core").mkdir()
    server.write("core/x.py", "import core.y\n")
    async with opened(server, reads, "app.py", host=app) as shown:
        await shown.at(ImportMapView)
        await shown.press("c")
        await shown.until(lambda: "at app.py:3" in shown.panel)
        assert "at app.py:6" in shown.panel

        await shown.press("tab")
        listed = shown.step.query_one(ImportList)
        assert shown.app.focused is listed
        met = set()
        for _ in range(4):
            met.add(listed.selected)
            await shown.press("down")
        ours = FileImport(Path("app.py"), Path("lib.py"))
        assert met == {ours, FileImport(Path("app.py"), Path("core/x.py"))}
        while listed.selected != ours:
            await shown.press("up")
        marked = [
            listed.render_line(row).text
            for row in range(listed.size.height)
            if MARK in listed.render_line(row).text
        ]
        assert marked == [one for one in marked if "lib.py" in one]
        assert len(marked) == 1
        assert shown.strip["Path"] == "app.py:6"
        assert shown.strip["Imported by"] == "-"
        assert shown.strip["Imports"] == "lib.py"
        assert shown.about == "app.py imports lib.py; on line 6"
        await shown.press("v")
        await shown.until(lambda: places == [(Path("app.py"), 6)])

        # Enter goes into the file at the other end, and back is to the list.
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        await shown.press("backspace")
        assert shown.app.focused is listed
        assert listed.selected == ours
        # From the list it is back to the map, and from there on out.
        await shown.press("backspace")
        assert shown.app.focused is shown.step.query_one(LayersView)
        assert listed.selected is None
        assert (shown.strip["Path"], shown.strip["Imports"]) == ("app.py", "2 files")
        await shown.press("tab", "escape")
        assert shown.app.focused is shown.step.query_one(LayersView)


@pytest.mark.asyncio
async def test_an_import_with_no_known_line_opens_nothing(
    server: CodeServer, reads: Reads
) -> None:
    supposed = FileImport(Path("core/x.py"), Path("core/y.py"))
    reads.found = ImportMap(Imports(FILES, supposed={supposed: "if it is installed"}))
    async with opened(server, reads, "core/y.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("c")
        # That file is on no disk.
        await shown.until(lambda: "which cannot be read, only supposed" in shown.panel)
        await shown.press("tab")
        assert "only supposed: if it is installed" in shown.about
        assert shown.strip["In doubt"] == "supposed"
        await shown.press("v")
        assert "no line is known for this import" in shown.message


@pytest.mark.asyncio
async def test_a_click_selects_an_import_and_the_list_scrolls_to_it(
    server: CodeServer, reads: Reads
) -> None:
    many = {f"m{n}": "lib" for n in range(8)}
    reads.found = ImportMap(Imports(files(lib="", **many)))
    async with opened(server, reads, "lib.py", size=(80, 30)) as shown:
        await shown.at(ImportMapView)
        await shown.press("c")
        listed = shown.step.query_one(ImportList)
        rows = [listed.render_line(row).text for row in range(listed.size.height)]
        at = next(row for row, one in enumerate(rows) if "m1.py" in one)
        inside = listed.content_region.y - listed.region.y
        # Above it is the title, which is no import.
        title = next(row for row, one in enumerate(rows) if "imported by" in one)
        await shown.pilot.click(ImportList, offset=(6, inside + title))
        await shown.rest()
        assert listed.selected == FileImport(Path("m0.py"), Path("lib.py"))
        await shown.pilot.click(ImportList, offset=(6, inside + at))
        await shown.rest()
        assert listed.selected == FileImport(Path("m1.py"), Path("lib.py"))
        for _ in range(8):
            await shown.press("down")
        assert listed.selected == FileImport(Path("m7.py"), Path("lib.py"))
        in_view = [listed.render_line(row).text for row in range(listed.size.height)]
        assert any(f"{MARK} " in one and "m7.py" in one for one in in_view)
        # The selection of another box starts at the top, with nothing selected.
        await shown.press("escape", "left")
        assert listed.scroll_offset.y == 0


@pytest.mark.asyncio
async def test_why_no_line_could_be_read_is_said(
    server: CodeServer, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise CodeMapError("the disk is gone")

    monkeypatch.setattr("dashpot.ui.import_map.read_import_lines", fail)
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("c")
        await shown.until(lambda: "could not read the lines" in shown.message)
        assert "the disk is gone" in shown.message
        assert "which cannot be read" in shown.panel


# --- The keys at the foot, and the colours ---------------------------------------


def foot(shown: Shown) -> str:
    """The Footer as it is on the screen."""
    row = shown.app.size.height - 1
    return "".join(
        segment.text for segment in shown.app.screen._compositor.render_strips()[row]
    )


@pytest.mark.asyncio
async def test_a_narrow_terminal_says_every_key_of_the_imports_and_the_way_out(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py", size=(80, 24)) as shown:
        await shown.at(ImportMapView)
        await shown.until(lambda: "q Quit" in foot(shown))
        said = ("In", "Out", "Search", "List", "Edit", "Open", "Only", "Deep")
        places = [
            foot(shown).index(one) for one in (*said, "Tests", "? Info", "q Quit")
        ]
        assert places == sorted(places)
        # There is no room for this one, which the information screen has.
        assert "Read" not in foot(shown)

        await shown.press("slash")
        await shown.until(lambda: "esc Cancel" in foot(shown))
        assert "q Quit" not in foot(shown)
        await shown.press("escape")
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        await shown.until(lambda: "q Quit" in foot(shown))
        await shown.press("down", "enter")
        await shown.at(FunctionMapView)
        await shown.until(lambda: "q Quit" in foot(shown))
        said = ("In", "Out", "Filter", "Code", "Edit", "Open", "Order", "Read")
        places = [foot(shown).index(one) for one in (*said, "File", "? Info", "q Quit")]
        assert places == sorted(places)
        assert "Map" not in foot(shown)
        await shown.pilot.resize_terminal(40, 24)
        await shown.until(lambda: foot(shown).endswith("q Quit"))


def inks(widget: Widget) -> list[tuple[str, Style]]:
    return [
        (segment.text.strip(), segment.style)
        # What is inside its border, which is no text.
        for strip in widget.render_lines(
            Region(0, 0, *widget.outer_size).shrink(widget.styles.gutter)
        )
        for segment in strip
        if segment.text.strip() and segment.style is not None
    ]


def assert_readable(widget: Widget, theme: str) -> None:
    drawn = inks(widget)
    assert drawn
    for text, style in drawn:
        # What is faint is blended into the background, and so is not what it says.
        assert not style.dim, (theme, text)
        assert contrast(style) >= 4.5, (theme, text, style)


@pytest.mark.asyncio
async def test_all_that_is_drawn_can_be_read_in_every_theme(
    server: CodeServer, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    async with opened(server, reads, "core/x.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("c")
        themes = [one for one in shown.app.available_themes if "ansi" not in one]
        assert len(themes) > 5
        met = set()
        for theme in themes:
            # It is drawn anew while it is open.
            shown.app.theme = theme
            await shown.rest()
            assert_readable(shown.step.query_one(LayersView), theme)
            assert_readable(shown.step.query_one(ImportList), theme)
            # A box is told by what is behind it, and has the theme's own text.
            view = shown.step.query_one(LayersView)
            ground, text = view.rich_style.bgcolor, view.rich_style.color
            (box, *_) = [one for name, one in inks(view) if "far/" in name]
            behind = Style(color=box.bgcolor, bgcolor=ground)
            assert contrast(behind) > 1.1, theme
            if contrast(Style(color=text, bgcolor=ground)) >= 4.5:
                assert colors_of(view).inks.plain.color == text, theme
            met |= {style.color for _, style in inks(shown.step.keys)}
        assert len(met) > 8


@pytest.mark.asyncio
async def test_the_map_and_code_of_a_function_can_be_read_in_every_theme(
    server: CodeServer, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    async with opened(server, reads, "app.py", 10) as shown:
        await shown.at(FunctionMapView)
        await shown.until(lambda: bool(inks(shown.step.query_one(CodeLines))))
        for theme in shown.app.available_themes:
            if "ansi" in theme:
                continue
            shown.app.theme = theme
            await shown.rest()
            assert_readable(shown.step.query_one(PictureView), theme)
            assert_readable(shown.step.query_one(CodeLines), theme)


@pytest.mark.asyncio
@pytest.mark.parametrize(("theme", "ground"), [("ansi-dark", 0), ("ansi-light", 255)])
async def test_a_terminals_own_background_is_left_and_taken_for_black_or_white(
    server: CodeServer,
    reads: Reads,
    monkeypatch: pytest.MonkeyPatch,
    theme: str,
    ground: int,
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    async with opened(server, reads, "core/x.py") as shown:
        await shown.at(ImportMapView)
        shown.app.theme = theme
        await shown.rest()
        behind = Style(bgcolor=Color.from_rgb(ground, ground, ground))
        colored = 0
        for text, style in inks(shown.step.query_one(LayersView)):
            assert style.bgcolor is None or style.bgcolor.is_default
            if style.color is not None and not style.color.is_default:
                colored += 1
                assert contrast(style + behind) >= 4.5, text
        assert colored


@pytest.mark.asyncio
async def test_no_color_loses_nothing_that_is_said(
    server: CodeServer, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    async with opened(server, reads, "core/x.py") as shown:
        await shown.at(ImportMapView)
        assert shown.selected == "x.py"
        assert "→ y.py" in shown.text
        assert "← app.py" in shown.text


@pytest.mark.parametrize("kind", ["imports", "function"])
@pytest.mark.asyncio
async def test_a_map_reads_though_textual_does_not_say_that_it_is_shown(
    server: CodeServer, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    leave_steps_untold(monkeypatch)
    step = (
        ImportMapView(ImportReader(Reads()), server.root)
        if kind == "imports"
        else FunctionMapView(server.reader(), Path("app.py"), 10)
    )

    class OneStep(App[None]):
        @override
        def compose(self) -> ComposeResult:
            yield step

    async with OneStep().run_test(size=(90, 30)):
        await wait_until(lambda: step.selected_path is not None, timeout=10)
        if isinstance(step, FunctionMapView):
            await wait_until(lambda: step._position is not None, timeout=10)
            # It has given the code its part of the rows too.
            code = step.query_one(CodePane)
            await wait_until(lambda: code.size.height == step._code_rows)


@pytest.mark.asyncio
async def test_imports_are_read_on_the_way_back_though_textual_does_not_say_so(
    server: CodeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    leave_steps_untold(monkeypatch)
    reads = Reads()
    shown = CodeMapView(
        server.root,
        ImportReader(reads),
        lambda _: server.reader(),
        Path("app.py"),
        opens_file=True,
    )

    class OneMap(App[None]):
        @override
        def compose(self) -> ComposeResult:
            yield shown

    async with OneMap().run_test(size=WIDE) as pilot:
        await wait_until(lambda: isinstance(shown.step, FileFunctionsView))
        shown.step.keys.focus()
        await pilot.pause()
        assert reads.count == 0
        await pilot.press("backspace")
        await wait_until(lambda: reads.count == 1)
        assert isinstance(shown.step, ImportMapView)

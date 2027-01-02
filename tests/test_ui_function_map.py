"""The map that is moved over: alone, in a narrow pane, and beside another widget."""

from __future__ import annotations

import asyncio
import os
import pty
import select
import signal
import socket
import subprocess
import sys
import sysconfig
import termios
import threading
import time
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, override

import pytest
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.pilot import Pilot
from textual.widgets import Input, Static

from code_server import APP, LIB, CodeServer, wait_for
from dashpot.cli import main
from dashpot.codeflow.import_map import ImportMap
from dashpot.codeflow.import_reader import ImportReader
from dashpot.codeflow.passage import Passage
from dashpot.codeflow.picture import FOCUS
from dashpot.codeflow.reader import LinkReader
from dashpot.repository.editor_launcher import EditorError
from dashpot.ui import code_pane, function_map, map_app
from dashpot.ui.code_map import CodeMapView
from dashpot.ui.code_pane import CodeLines, CodePane, coloured
from dashpot.ui.function_map import FunctionMapView
from dashpot.ui.key_actions import EffectiveKeys
from dashpot.ui.map_app import MapApp
from dashpot.ui.map_strip import MapStrip
from dashpot.ui.picture_view import PictureView
from factories import git
from helpers import required, reread, settled, wait_until
from strip_reader import strip_rows, strip_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.pseudo_terminal import Step, drive, shown_text

sys.path.pop(0)

WIDE = (120, 30)
# What marks an entry that leads further on the right.
LEADS_ON = "\N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK}"


@pytest.fixture
def server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runtime_directory: Path
) -> Generator[CodeServer]:
    found = CodeServer(tmp_path.resolve(), monkeypatch)
    found.environment["XDG_RUNTIME_DIR"] = str(runtime_directory)
    yield found
    # Whatever a test did, no map that ended can still be sent a place.
    assert not [*runtime_directory.glob("*/*")]
    if found.pids:
        # Whatever a test did, closing its map left nothing behind.
        found.assert_nothing_is_left()


class Shown:
    """The one map of an app under test, and what a person sees of it."""

    def __init__(self, app: App[Any], pilot: Pilot[Any], server: CodeServer) -> None:
        self.app = app
        self.pilot = pilot
        self.server = server
        self.map = app.query_one(FunctionMapView)
        self.view = app.query_one(PictureView)

    @property
    def rows(self) -> list[str]:
        """What is in view of the picture, as text."""
        height = self.view.size.height
        return [self.view.render_line(row).text.rstrip() for row in range(height)]

    @property
    def text(self) -> str:
        return "\n".join(self.rows)

    @property
    def status(self) -> str:
        """The rows of the strip, one after the other."""
        return " ".join(strip_rows(self.map.query_one(MapStrip)))

    @property
    def strip(self) -> dict[str, str]:
        return strip_values(self.map.query_one(MapStrip))

    @property
    def about(self) -> str:
        """What the information screen has of the selection alone."""
        return "; ".join(self.map.about_selection)

    @property
    def message(self) -> str:
        """What the title row says of what goes on, or what stands for a map, whole."""
        said = self.map.message
        return " ".join(filter(None, (self.map.problem, said.text if said else "")))

    @property
    def title(self) -> str:
        """What is said over the code."""
        return str(self.map.query_one("#code-title", Static).render())

    @property
    def code(self) -> list[str]:
        """What is in view of the code, as text."""
        lines = self.map.query_one(CodeLines)
        return [
            lines.render_line(row).text.rstrip() for row in range(lines.size.height)
        ]

    @property
    def selected(self) -> str:
        """The name that is marked as selected in what is in view."""
        (found,) = [row for row in self.rows if "[" in row]
        return found.partition("[")[2].partition("]")[0]

    @property
    def focus(self) -> str:
        position = self.map._position
        return "" if position is None else position.found.focus.name

    async def until(self, holds: Callable[[], bool]) -> None:
        await wait_until(holds, timeout=10)

    async def press(self, *keys: str) -> None:
        """Press keys, and wait for what each has the map read."""
        for key in keys:
            await self.pilot.press(key)
            await self.read()

    async def read(self) -> None:
        """Wait for what was asked for, then for the layout to come to rest."""
        await self.until(lambda: self.map._wish is None)
        await settled(self.pilot, lambda: self.rows, "the map")

    async def read_ahead(self) -> None:
        """Wait until every entry that will be has been read past."""
        await self.until(lambda: not self.map._is_reading_ahead)
        await settled(self.pilot, lambda: self.rows, "the map")


def code_map(reader: LinkReader, line: int) -> CodeMapView:
    """A Code Map that starts at a line of the app, and has no imports to read."""

    def no_imports() -> ImportMap:
        raise AssertionError("nobody asked for the imports")

    imports = ImportReader(no_imports)
    return CodeMapView(reader.root, imports, lambda _: reader, Path("app.py"), line)


@asynccontextmanager
async def opened(
    server: CodeServer,
    line: int = 10,
    *,
    size: tuple[int, int] = WIDE,
    app: App[Any] | None = None,
    reader: LinkReader | None = None,
) -> AsyncGenerator[Shown]:
    found = app or MapApp(code_map(reader or server.reader(), line))
    async with found.run_test(size=size) as pilot:
        yield Shown(found, pilot, server)


# --- Moving --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_person_moves_goes_in_and_goes_back(server: CodeServer) -> None:
    async with opened(server) as shown:
        await shown.read()
        assert shown.focus == shown.selected == "start"
        assert shown.strip["Path"] == "app.py:9"

        await shown.press("left")
        assert shown.selected == "main"
        await shown.press("enter")
        assert (shown.focus, shown.selected) == ("main", "main")
        await shown.press("right", "down")
        assert shown.selected == "save"
        await shown.press("up", "up", "left")
        assert shown.selected == "main"

        await shown.press("backspace")
        assert (shown.focus, shown.selected) == ("start", "main")
        await shown.press("backspace")
        assert shown.message.startswith("nothing to go back to")
        assert shown.focus == "start"
        await shown.press("escape")
        assert shown.focus == "start"
        await shown.pilot.press("q")
    assert shown.app.return_code == 0
    assert server.starts == 1


@pytest.mark.asyncio
async def test_an_entry_opens_in_place_until_the_way_comes_round(
    server: CodeServer,
) -> None:
    async with opened(server) as shown:
        await shown.read()
        await shown.press("right", "right")
        assert shown.focus == "start"
        assert shown.selected == "parse"
        # ``parse`` calls ``load``, which this way came through already.
        await shown.press("right")
        assert shown.selected == "load"
        assert "↺" in shown.text
        assert "already on the way here" in shown.about
        asked = len(server.questions)
        await shown.press("right")
        assert shown.selected == "load"
        assert len(server.questions) == asked

        # What was opened is still so after going in and back.
        before = shown.rows
        await shown.press("enter")
        assert shown.focus == "load"
        await shown.press("backspace")
        assert shown.focus == "start"
        await shown.read_ahead()
        assert shown.rows == before


@pytest.mark.asyncio
async def test_a_function_that_calls_itself_leads_back_to_the_focus(
    server: CodeServer,
) -> None:
    server.write("app.py", "def again():\n    again()\n")
    async with opened(server, 1) as shown:
        await shown.read()
        await shown.press("right")
        assert "↺" in shown.text
        await shown.press("enter")
        assert shown.map._position is not None
        assert shown.map._position.selected == FOCUS
        assert not shown.map._history


@pytest.mark.asyncio
async def test_code_in_no_function_says_why_it_does_not_open(
    server: CodeServer,
) -> None:
    server.write("app.py", APP + "\n\nstart()\nLIMIT = 1\n\ndef most():\n    LIMIT\n")
    async with opened(server) as shown:
        await shown.read()
        await shown.press("left", "down")
        assert shown.selected == "<module>"
        for key in ("left", "enter"):
            await shown.press(key)
            assert "it has no map of its own" in shown.message
        assert shown.focus == "start"


# --- What is read before it is asked for ---------------------------------------


@pytest.mark.asyncio
async def test_a_mark_says_an_entry_leads_on_only_once_that_is_known(
    server: CodeServer,
) -> None:
    server.behave("wait load")
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.press("right", "down")
        assert shown.selected == "save"
        await shown.until(lambda: server.has_met)
        # ``start`` is being read past, and nothing is said of it until then.
        await shown.press("up")
        assert LEADS_ON not in shown.text
        assert shown.strip["Uses"] == "not read yet"
        before = shown.rows

        server.behave("")
        await shown.read_ahead()
        assert shown.strip["Uses"] == "1"
        assert shown.strip["Used by"] == "1"
        # Only the mark is new.
        assert shown.text.count(LEADS_ON) == 1
        assert [row.replace(LEADS_ON, "") for row in shown.rows] == before
        await shown.press("down")
        assert shown.strip["Uses"] == "none found"
        assert "ty found none here, types aside" in shown.about
        await shown.press("right")
        assert shown.message.startswith("nothing found past save")
        assert shown.strip["Uses"] == "none found"


@pytest.mark.asyncio
async def test_an_entry_that_leads_nowhere_says_what_is_missing_past_it(
    server: CodeServer,
) -> None:
    lib = LIB.replace("    return 2", "    print(other())\n    other.more()")
    server.write("lib.py", lib)
    async with opened(server, 4, size=(60, 30)) as shown:
        await shown.read()
        await shown.read_ahead()
        await shown.press("right", "down")
        assert shown.selected == "save"
        # Those calls may be of anything, so it is not said to call nothing. In 60
        # columns the last row has the one value of the whole map at its end too.
        assert shown.strip["Uses"] == "none found…"
        assert "3 calls not resolved" in shown.about
        assert "1 name not resolved" in shown.about


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any file")
@pytest.mark.asyncio
async def test_a_narrow_pane_says_that_a_file_could_not_be_read(
    server: CodeServer,
) -> None:
    server.write("locked.py", "start()\n")
    (server.root / "locked.py").chmod(0)
    async with opened(server, size=(40, 10)) as shown:
        await shown.read()
        # It is one row there, and has the number whatever else gives way.
        assert shown.status.endswith("  1 in doubt · ?")


@pytest.mark.asyncio
async def test_what_is_asked_for_does_not_wait_for_what_is_read_ahead(
    server: CodeServer,
) -> None:
    server.behave("wait load")
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.press("right", "down")
        await shown.until(lambda: server.has_met)

        await shown.pilot.press("enter")
        await shown.until(lambda: shown.map._reader._asked == 2)
        server.behave("")
        await shown.read()

        assert shown.focus == "save"
        assert server.starts == 1


@pytest.mark.asyncio
async def test_moving_on_does_not_wait_for_an_entry_that_is_opening(
    server: CodeServer,
) -> None:
    server.behave("wait load")
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.press("right", "up")
        assert shown.selected == "start"
        await shown.pilot.press("right")
        await shown.until(lambda: server.has_met)
        await shown.pilot.press("down")
        server.behave("")
        await shown.read()

        # It opened, and did not take the selection back.
        assert shown.selected == "save"
        assert "load" in shown.text


@pytest.mark.asyncio
async def test_a_change_met_while_reading_ahead_marks_the_map_as_old(
    server: CodeServer,
) -> None:
    server.behave("wait load")
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.until(lambda: server.has_met)
        server.write("lib.py", LIB + "\n")
        server.behave("")
        await shown.read_ahead()

        assert shown.strip["In doubt"].startswith("files changed")
        notes = shown.map.notes
        assert notes is not None
        assert notes.in_doubt[0] == "files changed since this was read"
        # Nothing of the new text is mixed into the old map.
        assert LEADS_ON not in shown.text
        await shown.press("enter")
        await shown.read_ahead()
        assert "files changed" not in shown.status
        assert LEADS_ON in shown.text


@pytest.mark.asyncio
async def test_a_value_says_what_was_looked_for_past_it(server: CodeServer) -> None:
    server.write("app.py", "LIMIT = 1\n\n\ndef most():\n    return LIMIT\n")
    async with opened(server, 1) as shown:
        await shown.read()
        await shown.read_ahead()
        await shown.press("left")
        assert shown.selected == "most"
        assert "ty found no uses in the files read" in shown.about


@pytest.mark.asyncio
async def test_reading_ahead_has_a_limit(
    server: CodeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(function_map, "MAX_AHEAD", 1)
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.read_ahead()
        assert shown.map._position is not None
        assert len(shown.map._position.ahead) == 1
        # What is asked for is read all the same.
        await shown.press("right", "up", "right")
        assert shown.selected == "load"


@pytest.mark.asyncio
async def test_reading_ahead_rests_while_it_fails(server: CodeServer) -> None:
    calls = "".join(f"    f{one}()\n" for one in range(8))
    functions = "".join(f"\n\ndef f{one}():\n    sink()\n" for one in range(8))
    server.write("app.py", f"def main():\n{calls}{functions}\n\ndef sink():\n    1\n")
    server.behave("die sink")
    async with opened(server, 1) as shown:
        await shown.read()
        await shown.read_ahead()
        assert shown.map._setbacks == 3
        await shown.press("right")
        assert shown.strip["Used by"] == shown.strip["Uses"] == "not known"
        assert shown.strip["In doubt"] == "3 not read past"
        notes = shown.map.notes
        assert notes is not None
        assert any("could not read past " in one for one in notes.in_doubt)
        # What a server says can hold anything.
        position = shown.map._position
        assert position is not None
        position.ahead[position.selected] = "ty said \x1b[31m"
        notes = shown.map.notes
        assert notes is not None
        assert any("ty said" in one for one in notes.in_doubt)
        assert not any("\x1b" in one for one in notes.in_doubt)
        started = server.starts
        await shown.press("down", "down")
        assert server.starts == started

        # The map is as usable as before, and takes it up again.
        server.behave("")
        await shown.press("right")
        assert shown.selected == "sink"
        await shown.read_ahead()
        assert shown.map._setbacks == 0


# --- A server or a file that fails ---------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mode", "said"),
    [
        ("die load", "ty stopped before answering"),
        ("silent load", "ty did not answer"),
    ],
)
async def test_a_server_that_fails_is_told_of_and_the_map_stays_usable(
    server: CodeServer, mode: str, said: str
) -> None:
    server.behave(mode.replace("load", "unused"))
    async with opened(server, 14, reader=server.reader(timeout=1)) as shown:
        await shown.read()
        assert "could not read app.py:14" in shown.message
        assert said in shown.message.replace("\n", " ")
        assert shown.text.strip() == ""
        # There is nowhere to move to yet.
        await shown.press("left", "down", "backspace")
        server.behave("")
        await shown.press("enter")
        assert shown.focus == "unused"

        server.behave(mode.replace("load", "unused"))
        server.write("lib.py", LIB + "\n")
        before = shown.rows
        await shown.press("enter")
        assert "could not read unused" in shown.message
        assert shown.rows == before
        server.behave("")
        await shown.press("enter")
        assert "could not read" not in shown.message


@pytest.mark.asyncio
async def test_it_says_what_it_reads_and_a_person_can_give_that_up(
    server: CodeServer,
) -> None:
    async with opened(server) as shown:
        await shown.read()
        await shown.read_ahead()
        server.behave("wait main")
        server.write("lib.py", LIB + "\n")
        await shown.press("left")
        await shown.pilot.press("enter")
        await shown.until(lambda: server.has_met)
        assert "asking ty about main…" in shown.message

        await shown.pilot.press("backspace")
        assert "no longer reading main" in shown.message
        server.behave("")
        await shown.read_ahead()
        assert shown.focus == "start"


@pytest.mark.asyncio
async def test_an_edit_is_told_of_and_read_when_asked(server: CodeServer) -> None:
    async with opened(server) as shown:
        await shown.read()
        await shown.press("right")
        assert "files changed" not in shown.status
        server.write("lib.py", "\n" + LIB)
        await shown.press("left", "right")
        assert shown.strip["In doubt"] == "files changed · r"
        await shown.press("left", "enter")
        assert "files changed" not in shown.status
        assert "lib.py:2" in shown.text

        # Going back to a map from before an edit reads it again too.
        await shown.press("left", "enter")
        server.write("app.py", APP.replace("    load()", "    save()"))
        await shown.press("backspace")
        assert shown.focus == "start"
        assert "save" in shown.text
        assert "load" not in shown.text

        # The entry it was left at has moved since, and is selected all the same.
        await shown.press("right", "right", "enter")
        assert shown.focus == "save"
        server.write("lib.py", "\n\n\n" + LIB)
        await shown.press("backspace")
        assert (shown.focus, shown.selected) == ("start", "save")

        (server.root / "app.py").unlink()
        await shown.press("left", "enter")
        assert "could not read start" in shown.message
        await shown.press("left")
        assert "files changed" in shown.strip["In doubt"]


@pytest.mark.asyncio
async def test_reading_again_keeps_what_is_opened_and_selected(
    server: CodeServer,
) -> None:
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.press("right", "up", "right", "right")
        assert (shown.focus, shown.selected) == ("main", "parse")
        # Nothing changed, and nothing does.
        before = shown.rows
        await shown.press("r")
        await shown.read_ahead()
        assert shown.rows == before

        # Every entry moves, and the innermost is replaced by another.
        server.write("app.py", "\n\n" + APP)
        server.write("lib.py", "\n" + LIB)
        await shown.press("r")
        assert (shown.focus, shown.selected) == ("main", "parse")
        assert "files changed" not in shown.status
        assert "lib.py:10" in shown.text
        assert shown.view.picture is not None
        assert [one.distance for one in shown.view.picture.nodes].count(3) == 1

        # What is gone leaves the selection on what it hung from.
        server.write("lib.py", LIB.replace("    parse()", "    save()"))
        await shown.press("r")
        assert shown.selected == "load"
        assert "parse" not in shown.text
        # It was open, and still is, onto what it uses now.
        await shown.press("right")
        assert shown.selected == "save"

        server.write("app.py", "def main():\n    pass\n")
        await shown.press("r")
        assert (shown.focus, shown.selected) == ("main", "main")
        assert "load" not in shown.text


@pytest.mark.asyncio
async def test_reading_again_keeps_a_group_selected(server: CodeServer) -> None:
    server.write("app.py", "A = 1\n\n\ndef most():\n    return A\n")
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.press("right")
        assert "1 value used" in shown.selected
        server.write("app.py", "\nA = 1\nB = 1\n\n\ndef most():\n    return A + B\n")
        await shown.press("r")
        assert "2 values used" in shown.selected


@pytest.mark.asyncio
async def test_reading_again_tries_what_could_not_be_read_past(
    server: CodeServer,
) -> None:
    server.behave("die parse")
    async with opened(server) as shown:
        await shown.read()
        await shown.read_ahead()
        await shown.press("right")
        assert shown.strip["In doubt"] == "1 not read past"
        server.behave("")
        await shown.press("r")
        await shown.read_ahead()
        assert shown.selected == "load"
        assert shown.strip["In doubt"] == "none found"
        assert LEADS_ON in shown.text


@pytest.mark.asyncio
async def test_an_opened_entry_that_fails_does_not_keep_the_map_from_being_read(
    server: CodeServer,
) -> None:
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.press("right", "up", "right")
        assert shown.selected == "load"
        await shown.press("left")
        assert shown.selected == "start"
        server.write("app.py", APP.replace("    save()", "    unused()"))
        # Only the map of what was opened asks about it.
        server.behave("die load")
        await shown.press("r")
        assert (shown.focus, shown.selected) == ("main", "start")
        assert "unused" in shown.text
        assert "load" not in shown.text
        assert "1 not read past" in shown.strip["In doubt"]

        server.behave("")
        await shown.press("right")
        assert shown.selected == "load"


@pytest.mark.asyncio
async def test_asked_to_read_again_twice_a_map_is_of_the_later_text(
    server: CodeServer,
) -> None:
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.press("right", "up", "right")
        server.write("app.py", "\n" + APP)
        server.behave("wait load")
        await shown.pilot.press("r")
        await shown.until(lambda: server.has_met)
        # Asked for once more, the first gives way.
        await shown.pilot.press("r")
        server.write("app.py", "\n\n" + APP.replace("    save()", "    unused()"))
        server.behave("")
        await shown.read()
        assert (shown.focus, shown.selected) == ("main", "load")
        assert "unused" in shown.text
        assert "files changed" not in shown.status


@pytest.mark.asyncio
async def test_an_edit_while_a_map_is_read_again_is_in_all_of_it(
    server: CodeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    draw = function_map.draw
    drawings = 0

    def edited_once(*asked: Any, **how: Any) -> Any:
        nonlocal drawings
        drawings += 1
        # The first is of the map as it was. By the second the Focus has been
        # read, and what was opened in it has not.
        if drawings == 2:
            text = APP.replace("    save()", "    unused()")
            server.write("app.py", "\n" + text)
        return draw(*asked, **how)

    async with opened(server, 4) as shown:
        await shown.read()
        await shown.press("right", "up", "right")
        monkeypatch.setattr(function_map, "draw", edited_once)
        await shown.press("r")
        assert (shown.focus, shown.selected) == ("main", "load")
        assert "unused" in shown.text
        assert "files changed" not in shown.status


@pytest.mark.asyncio
async def test_a_map_whose_files_keep_changing_stays_as_it_was(
    server: CodeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    draw = function_map.draw

    def edited_meanwhile(*asked: Any, **how: Any) -> Any:
        server.write("lib.py", (server.root / "lib.py").read_text() + "\n")
        return draw(*asked, **how)

    async with opened(server, 4) as shown:
        await shown.read()
        await shown.press("right", "up", "right")
        before = shown.rows
        monkeypatch.setattr(function_map, "draw", edited_meanwhile)
        await shown.press("r")
        monkeypatch.undo()
        assert "files of the checkout changed while they were read" in shown.message
        assert shown.rows == before


@pytest.mark.asyncio
async def test_the_first_map_is_read_again_where_it_failed(server: CodeServer) -> None:
    server.behave("die start")
    async with opened(server) as shown:
        await shown.read()
        assert "could not read app.py:10" in shown.message
        server.behave("")
        await shown.press("r")
        assert shown.focus == "start"


@pytest.mark.asyncio
async def test_an_entry_of_an_old_map_does_not_open_onto_new_text(
    server: CodeServer,
) -> None:
    async with opened(server) as shown:
        await shown.read()
        await shown.read_ahead()
        await shown.press("right")
        before = shown.rows
        server.write("lib.py", LIB.replace("    parse()", "    save()"))
        await shown.press("right")
        assert shown.message.startswith("load was not opened")
        assert shown.strip["In doubt"].startswith("files changed")
        assert shown.rows == before
        await shown.press("left", "enter", "right", "right")
        assert shown.selected == "save"


@pytest.mark.asyncio
async def test_a_file_from_the_future_is_not_taken_for_an_edit(
    server: CodeServer,
) -> None:
    os.utime(server.root / "app.py", (2**32, 2**32))
    async with opened(server) as shown:
        await shown.read()
        assert "files changed" not in shown.status


@pytest.mark.asyncio
async def test_a_fault_of_its_own_ends_neither_the_map_nor_the_app(
    server: CodeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fault(*_: object) -> None:
        raise KeyError("lost")

    async with opened(server) as shown:
        await shown.read()
        await shown.read_ahead()
        monkeypatch.setattr(LinkReader, "together", fault)
        await shown.press("enter")
        assert "could not read start: KeyError: 'lost'" in shown.message
        monkeypatch.undo()
        await shown.press("left")
        assert shown.selected == "main"


# --- Its size ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_narrow_pane_scrolls_to_the_selection_and_cuts_no_name(
    server: CodeServer,
) -> None:
    long = "a_function_with_quite_a_long_name"
    server.write("app.py", APP.replace("start", long))
    async with opened(server, 10, size=(40, 10)) as shown:
        await shown.read()
        assert shown.selected == long
        assert shown.view.max_scroll_x > 0
        for key, name in (("left", "main"), ("right", long), ("right", "load")):
            await shown.press(key)
            assert shown.selected == name
        # Its one column is in view whole, with its line.
        assert required(shown.view.picture).width > 40
        # In no room at all it still does not fail.
        await shown.pilot.resize_terminal(3, 2)
        await shown.press("left", "right")
        await shown.pilot.resize_terminal(*WIDE)
        await shown.read()
        assert shown.view.max_scroll_x == 0
        assert shown.selected == "load"


@pytest.mark.asyncio
async def test_the_selection_keeps_its_place_as_the_map_grows(
    server: CodeServer,
) -> None:
    calls = "".join(f"    f{one}()\n" for one in range(9))
    functions = "".join(f"\n\ndef f{one}():\n    main()\n" for one in range(9))
    server.write("app.py", f"def main():\n{calls}{functions}")
    async with opened(server, 1, size=(90, 12)) as shown:
        await shown.read()
        await shown.press("right", "down", "down")
        size = shown.view.outer_size
        height = shown.view.size.height
        for key in ["down", "down", "right", "left", "down", "down", "up", "left"]:
            await shown.press(key)
            row = required(shown.view.row_of(shown.view.selected))
            assert 0 <= row < height
            assert shown.view.outer_size == size

        # Scrolled to an entry, going in and back finds it on the row it was on.
        await shown.press("right", "down", "down", "down", "down")
        key, scrolled = shown.view.selected, shown.view.scroll_offset
        row = shown.view.row_of(key)
        assert scrolled.y > 0
        await shown.press("enter")
        assert shown.view.scroll_offset.y == 0
        await shown.press("backspace")
        assert (shown.view.selected, shown.view.row_of(key)) == (key, row)
        # So does opening what is past it.
        await shown.press("right")
        assert shown.selected == "main"
        assert shown.view.row_of(key) == row
        await shown.press("left")

        # Past the last entry it stays there, as nothing is under it.
        await shown.press(*["down"] * 20)
        assert shown.selected.startswith("f")
        await shown.press(*["up"] * 20)
        assert "CALLEES" in shown.text


@pytest.mark.asyncio
async def test_every_node_is_marked_by_more_than_a_style(server: CodeServer) -> None:
    async with opened(server) as shown:
        await shown.read()
        await shown.press("right", "right")
        picture = required(shown.view.picture)
        plain = [row.replace("[", " ").replace("]", " ").rstrip() for row in shown.rows]
        for node in picture.nodes:
            shown.view.show(picture, node.key)
            await shown.pilot.pause()
            assert shown.selected == (node.entry.spelled if node.entry else "start")
            # The marks take only what was blank.
            assert [
                row.replace("[", " ").replace("]", " ").rstrip() for row in shown.rows
            ] == plain


# --- In another app ------------------------------------------------------------


class Host(App[None]):
    """An app with a control of its own beside the map, which comes and goes."""

    CSS = "#beside { width: 30; }"

    def __init__(self, server: CodeServer, line: int = 10) -> None:
        super().__init__()
        self.reader = server.reader()
        self.line = line

    @override
    def compose(self) -> ComposeResult:
        with Horizontal():
            yield Input(id="beside")
            yield FunctionMapView(self.reader, Path("app.py"), self.line)


@pytest.mark.asyncio
async def test_it_lives_beside_another_widget_and_cleans_up_when_removed(
    server: CodeServer,
) -> None:
    app = Host(server)
    async with opened(server, app=app) as shown:
        await shown.read()
        field = app.query_one(Input)
        # It took neither the focus nor the keys of the other one.
        assert app.focused is field
        await shown.press("a", "left", "b")
        assert field.value == "ba"
        assert shown.selected == "start"
        assert shown.view.outer_size.width < WIDE[0]

        shown.view.focus()
        await shown.press("left", "enter")
        assert shown.focus == "main"
        await shown.press("q")
        assert app.is_running

        server.behave("wait save")
        server.write("lib.py", LIB + "\n")
        await shown.press("right", "down")
        await shown.pilot.press("enter")
        await shown.until(lambda: server.has_met)
        await shown.map.remove()
        # A real server would be gone by now too, whatever it was doing.
        server.assert_nothing_is_left()
        assert app.is_running
        await shown.pilot.press("c")
    assert not app.return_code


@pytest.mark.asyncio
@pytest.mark.parametrize("wait", [0, 0.005, 0.03])
async def test_it_can_be_removed_as_soon_as_it_is_there(
    server: CodeServer, wait: float
) -> None:
    app = Host(server)
    async with opened(server, app=app) as shown:
        await asyncio.sleep(wait)
        await shown.map.remove()
        added = FunctionMapView(server.reader(), Path("app.py"), 10)
        await app.query_one(Horizontal).mount(added)
        await added.remove()
        await shown.pilot.press("a")
        assert app.query_one(Input).value == "a"


# --- Groups, the filter and the order -------------------------------------------

GROUPED = """\
from lib import load
A = 1
B = 2


def most():
    load()
    return A + B


def low():
    most()
"""


@pytest.mark.asyncio
async def test_a_group_opens_and_closes_and_keeps_the_selection(
    server: CodeServer,
) -> None:
    server.write("app.py", GROUPED)
    async with opened(server, 6) as shown:
        await shown.read()
        await shown.press("right", "down")
        assert "2 values used" in shown.selected
        assert shown.strip["Group"] == "2 values used"
        assert (shown.strip["Path"], shown.strip[""]) == ("-", "")
        assert "no code" in shown.title
        await shown.press("space")
        assert "▾ 2 values used" in shown.text
        assert shown.strip["Group"] == "2 values used"
        await shown.press("space")
        assert "▸ 2 values used" in shown.text
        # Enter does the same, and the arrow outwards opens it, then goes in.
        await shown.press("enter")
        assert "▾" in shown.text
        await shown.press("enter", "right")
        assert "▾" in shown.text
        await shown.press("right")
        assert shown.selected == "▸ app.py  2"
        await shown.press("right", "right")
        assert shown.selected == "A"
        # It is as it was after going in and back.
        await shown.press("enter")
        assert shown.focus == "A"
        await shown.press("backspace")
        assert shown.selected == "A"
        # Folded from under the selection, the group has it.
        position = required(shown.map._position)
        position.opened.clear()
        shown.map._show()
        await shown.read()
        assert "2 values used" in shown.selected


@pytest.mark.asyncio
async def test_space_closes_what_an_entry_was_opened_onto(server: CodeServer) -> None:
    async with opened(server) as shown:
        await shown.read()
        await shown.read_ahead()
        before = shown.rows
        await shown.press("right", "space")
        assert shown.selected == "parse"
        await shown.press("space")
        assert (shown.selected, "↺" in shown.text) == ("load", True)
        # All that was opened past it closes with it.
        await shown.press("left", "left", "space")
        assert shown.selected == "load"
        assert "parse" not in shown.text
        await shown.press("space")
        assert "↺" not in shown.text
        await shown.press("left", "space", "left")
        assert shown.selected == "start"
        await shown.read_ahead()
        assert shown.rows == before


@pytest.mark.asyncio
async def test_a_filter_hides_counts_and_gives_way_to_escape(
    server: CodeServer,
) -> None:
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.read_ahead()
        before, size = shown.rows, shown.view.outer_size
        await shown.press("right", "up")
        assert shown.selected == "start"
        await shown.press("slash", *"SA")
        # What was selected is hidden, so what it hung from is.
        assert shown.selected == "main"
        assert "save" in shown.text
        assert "start" not in shown.text
        assert "+ 1 hidden by the filter" in shown.text
        assert shown.view.outer_size == size
        assert shown.strip["Left out"] == "1 by filter · Esc · some uses"

        await shown.press("enter", "right")
        assert shown.selected == "save"
        assert shown.strip["Left out"].startswith("1 by filter")
        # It goes on with the map that is gone in to, until it is cleared.
        await shown.press("slash", *"zz", "enter")
        assert shown.selected == "main"
        assert "+ 2 hidden by the filter" in shown.text
        assert "found none" not in shown.text
        await shown.press("escape")
        await shown.read_ahead()
        assert shown.strip["Left out"] == "some uses · press ?"
        assert shown.rows == before
        # Cleared as it is typed, too.
        await shown.press("slash", *"q", "escape")
        assert shown.app.focused is shown.view
        assert shown.rows == before


@pytest.mark.asyncio
async def test_what_a_filter_hides_past_an_entry_is_not_said_to_be_none(
    server: CodeServer,
) -> None:
    async with opened(server) as shown:
        await shown.read()
        await shown.press("slash", *"load", "enter", "right", "right")
        assert shown.selected == "load"
        assert shown.message.startswith("the filter hides all there is past load")
        assert "nothing found" not in shown.message
        # A group of a filter folds, and another filter opens it again.
    server.write("app.py", GROUPED)
    async with opened(server, 6) as shown:
        await shown.read()
        await shown.press("slash", *"app.py", "enter", "right", "up")
        assert "[▾ 2 values used]" in shown.text
        await shown.press("space")
        assert "▸ 2 values used" in shown.text
        await shown.press("slash", "end", "backspace", "enter")
        assert "▾ 2 values used" in shown.text


@pytest.mark.asyncio
async def test_callees_are_in_the_order_of_use_or_by_file(server: CodeServer) -> None:
    swapped = APP.replace("    start()\n    save()", "    save()\n    start()")
    server.write("app.py", "\n" + swapped)
    async with opened(server, 5) as shown:
        await shown.read()
        await shown.press("right", "up")
        assert shown.selected == "save"
        before = shown.text.index("save"), shown.text.index("start")
        await shown.press("o")
        assert "by file, the nearest first" in shown.message
        # The same entry stays selected where it goes.
        assert shown.selected == "save"
        after = shown.text.index("save"), shown.text.index("start")
        assert before[0] < before[1]
        assert after[0] > after[1]
        await shown.press("o")
        assert "as they are used" in shown.message


@pytest.mark.asyncio
async def test_what_is_hidden_on_the_way_back_leaves_what_it_hung_from(
    server: CodeServer,
) -> None:
    async with opened(server) as shown:
        await shown.read()
        await shown.press("right", "right", "enter")
        assert shown.focus == "parse"
        await shown.press("slash", *"load", "enter", "backspace")
        assert (shown.focus, shown.selected) == ("start", "load")


@pytest.mark.asyncio
async def test_an_entry_with_nothing_past_it_has_nothing_to_close(
    server: CodeServer,
) -> None:
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.press("right", "down")
        for _ in range(3):
            await shown.press("space")
            assert shown.message.startswith("nothing found past save")


@pytest.mark.asyncio
async def test_the_filter_is_put_away_as_another_widget_takes_the_keys(
    server: CodeServer,
) -> None:
    app = Host(server)
    async with opened(server, app=app) as shown:
        await shown.read()
        shown.view.focus()
        await shown.press("slash", *"lo")
        # Not as the person looks at another window, and comes back to type on.
        app.app_focus = False
        await shown.read()
        app.app_focus = True
        await shown.press("a")
        assert shown.map.query_one("#map-filter", Input).value == "loa"
        app.query_one("#beside", Input).focus()
        await shown.read()
        assert not shown.map.title.is_typing
        assert app.focused is app.query_one("#beside")
        assert "by filter" in shown.strip["Left out"]


HELPED = """\
from app import low


def helper():
    low()


def test_it():
    helper()
"""


@pytest.mark.asyncio
@pytest.mark.parametrize("keys", [("r",), ("enter", "backspace")])
async def test_all_that_is_held_for_a_map_outlasts_an_edit(
    server: CodeServer, keys: tuple[str, ...]
) -> None:
    server.write("app.py", GROUPED)
    async with opened(server, 11) as shown:
        await shown.read()
        await shown.press("right", "right", "down", "space")
        assert shown.selected == "▾ 2 values used"
        await shown.press("o", "c", "down", "space", "down")
        assert shown.selected == "A"
        # Every key has another line in it now.
        server.write("app.py", "\n\n" + GROUPED)
        await shown.press(*keys)
        assert (shown.focus, shown.selected) == ("low", "A")
        assert "files changed" not in shown.status
        assert "▾ 2 values used" in shown.text
        assert not shown.map.query_one(CodePane).display
        assert shown.map._by_file

        # A filter has groups of its own, and what it hides stays open.
        await shown.press("slash", *"app.py", "enter", "up", "up", "space")
        assert shown.selected == "▸ 2 values used"
        server.write("app.py", GROUPED)
        await shown.press("r")
        assert shown.selected == "▸ 2 values used"
        await shown.press("slash", "end", *"zz", "enter", "r")
        assert shown.selected == "low"
        server.write("app.py", "\n" + GROUPED)
        await shown.press("r")
        assert "by filter" in shown.strip["Left out"]
        await shown.press("escape")
        assert "most" in shown.text
        assert "▾ 2 values used" in shown.text


@pytest.mark.asyncio
async def test_enter_on_the_focus_keeps_what_is_open_in_a_folded_group(
    server: CodeServer,
) -> None:
    server.write("app.py", GROUPED)
    server.write("test_app.py", HELPED)
    async with opened(server, 11) as shown:
        await shown.read()
        await shown.press("left", "space", "left")
        while shown.selected != "helper":
            await shown.press("left")
        await shown.press("left", "space")
        assert "test_it" in shown.text
        await shown.press("right")
        while "1 test" not in shown.selected:
            await shown.press("up")
        await shown.press("space")
        assert "helper" not in shown.text
        # Nobody sees it, and it is read again with the rest.
        server.write("test_app.py", "\n" + HELPED.replace("test_it", "test_on"))
        await shown.press("right", "enter")
        assert (shown.focus, shown.selected) == ("low", "low")
        await shown.press("left", "space")
        assert "helper" in shown.text
        assert "test_on" in shown.text


@pytest.mark.asyncio
@pytest.mark.parametrize("keys", [("r",), ("left", "enter"), ("enter", "backspace")])
async def test_an_entry_that_cannot_be_read_again_takes_nothing_else_along(
    server: CodeServer, keys: tuple[str, ...]
) -> None:
    server.write("app.py", GROUPED)
    async with opened(server, 11) as shown:
        await shown.read()
        await shown.press("right", "right", "down", "space", "left", "o", "c")
        assert shown.selected == "most"
        if "enter" in keys:
            await shown.press("slash", *"app.py", "enter")
        # Only the map of what was opened asks about it.
        *before, last = keys
        await shown.press(*before)
        server.write("app.py", "\n" + GROUPED)
        server.behave("die load")
        await shown.press(last)
        assert shown.focus == "low"
        assert "most" in shown.text
        assert "values used" not in shown.text
        assert shown.map._by_file
        assert not shown.map.query_one(CodePane).display
        assert ("by filter" in shown.status) == ("enter" in keys)

        # Another edit, with the entry closed, keeps its groups too.
        server.behave("")
        server.write("app.py", "\n\n" + GROUPED)
        await shown.press("r")
        await shown.press("escape")
        if shown.selected == "low":
            await shown.press("right")
        assert shown.selected == "most"
        await shown.press("right")
        assert "▾ 2 values used" in shown.text


@pytest.mark.asyncio
async def test_an_entry_can_be_opened_while_the_map_is_read_again(
    server: CodeServer,
) -> None:
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.read_ahead()
        await shown.press("right", "up")
        assert shown.selected == "start"
        later = "\n" + APP.replace("    save()", "    unused()")

        async def held(*keys: str) -> None:
            server.behave("wait main")
            await shown.pilot.press("r")
            await shown.until(lambda: server.has_met)
            await shown.pilot.press(*keys)

        server.write("app.py", later)
        await held("right")
        assert "asking ty about start…" in shown.message
        server.behave("")
        await shown.read()
        # Both were done: the map has the edit, and the entry is open.
        assert (shown.focus, shown.selected) == ("main", "load")
        assert "unused" in shown.text
        assert "files changed" not in shown.status

        # Given up, the map is read again all the same.
        await shown.press("left", "space")
        assert "load" not in shown.text
        server.write("app.py", APP)
        await held("right", "backspace")
        assert "asking ty about main…" in shown.message
        server.behave("")
        await shown.read()
        assert shown.message.startswith("no longer opening start")
        assert shown.selected == "start"
        assert "save" in shown.text
        assert "load" not in shown.text

        # What was closed meanwhile stays closed.
        await shown.press("right", "left")
        server.write("app.py", later)
        await held("space")
        server.behave("")
        await shown.read()
        assert "unused" in shown.text
        assert "load" not in shown.text

        # An entry that is gone by then says that it did not open.
        server.write("app.py", later.replace("    start()\n", ""))
        await held("right")
        server.behave("")
        await shown.read()
        assert shown.selected == "main"
        assert shown.message.startswith("start was not opened")


@pytest.mark.asyncio
@pytest.mark.parametrize("again", [("r",), ("down", "right"), ("left", "enter")])
async def test_what_was_to_open_still_does_as_more_is_asked_for(
    server: CodeServer, again: tuple[str, ...]
) -> None:
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.read_ahead()
        await shown.press("right", "up")
        assert shown.selected == "start"
        server.write("app.py", "\n" + APP)
        server.behave("wait main")
        await shown.pilot.press("r")
        await shown.until(lambda: server.has_met)
        # Pressed twice, it is opened once.
        await shown.pilot.press("right", "right", *again)
        assert len(required(shown.map._wish).opening) == (2 if "down" in again else 1)
        server.behave("")
        await shown.read()
        assert "load" in shown.text
        assert "files changed" not in shown.status


@pytest.mark.asyncio
async def test_an_entry_that_was_opening_still_does_as_the_map_is_read_again(
    server: CodeServer,
) -> None:
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.read_ahead()
        await shown.press("right", "up")
        server.write("app.py", "\n" + APP)
        server.behave("wait start")
        await shown.pilot.press("right")
        await shown.until(lambda: server.has_met)
        await shown.pilot.press("r")
        server.behave("")
        await shown.read()
        assert shown.selected == "load"
        assert "files changed" not in shown.status


TWICE = """\
def work():
    quick()


def work():
    slow()


def quick():
    pass


def slow():
    pass


def both():
    work()
"""


@pytest.mark.asyncio
async def test_the_same_of_two_definitions_of_a_name_stays_selected(
    server: CodeServer,
) -> None:
    server.write("app.py", TWICE)
    async with opened(server, 17) as shown:
        await shown.read()
        await shown.press("right")
        while shown.strip["Path"] != "app.py:5":
            await shown.press("down")
        await shown.press("right", "left")
        assert "slow" in shown.text
        # The first is now where this one was.
        server.write("app.py", "\n" * 4 + TWICE)
        await shown.press("r")
        assert shown.selected == "work"
        assert "app.py:9" in shown.status
        assert "slow" in shown.text
        assert "quick" not in shown.text
        # The first is taken for itself, where the other was before.
        await shown.read_ahead()
        await shown.press("up")
        assert "app.py:5" in shown.status
        await shown.press("right")
        assert "quick" in shown.text
        await shown.press("left", "enter")
        assert "app.py:5" in shown.status
        assert "quick" in shown.text
        assert "slow" not in shown.text
        await shown.press("backspace")
        if "app.py:5" in shown.status:
            await shown.press("down")
        assert "app.py:9" in shown.status
        # So does the Focus, which has no other to be told from on the screen.
        await shown.press("enter")
        assert "slow" in shown.text
        server.write("app.py", "\n" * 8 + TWICE)
        await shown.press("r")
        assert "app.py:13" in shown.status
        assert "slow" in shown.text
        assert "quick" not in shown.text
        await shown.press("backspace")
        assert (shown.focus, shown.selected) == ("both", "work")
        assert "app.py:13" in shown.status
        # With one gone, it is the one left.
        server.write("app.py", TWICE.replace("def work():\n    quick()", ""))
        await shown.press("r")
        assert shown.selected == "work"


# --- The code -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_code_of_the_selection_says_where_the_link_is(
    server: CodeServer,
) -> None:
    async with opened(server) as shown:
        await shown.read()
        await shown.until(lambda: shown.title.startswith("app.py:9-10"))
        assert shown.code[:2] == ["  9 def start():", " 10     load()"]
        await shown.press("left")
        await shown.until(lambda: shown.title.startswith("app.py:4-6"))
        assert "→ where it uses start" in shown.title
        assert shown.code[:3] == [" 4 def main():", "→5     start()", " 6     save()"]
        await shown.press("right", "right")
        await shown.until(lambda: shown.title.startswith("lib.py:1-2"))
        assert "used at app.py:10" in shown.title
        await shown.press("c")
        # With the code hidden, that is still said where there is room for it.
        assert "used at app.py:10" in shown.about


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(110, 34), (80, 24), (100, 16)])
async def test_showing_the_code_moves_nothing_in_the_map(
    server: CodeServer, size: tuple[int, int]
) -> None:
    async with opened(server, size=size) as shown:
        await shown.read()
        await shown.press("right")
        pane = shown.map.query_one(CodePane)
        assert pane.display
        assert pane.region.y >= shown.view.region.bottom
        assert pane.region.width == shown.map.region.width
        before = shown.rows
        await shown.press("c")
        assert not reread(lambda: pane.display)
        assert shown.rows[: len(before)] == before
        await shown.press("c")
        assert reread(lambda: pane.display)
        assert shown.rows == before


@pytest.mark.asyncio
async def test_a_short_terminal_shows_the_map_alone_and_says_why(
    server: CodeServer,
) -> None:
    async with opened(server, size=(100, 9)) as shown:
        await shown.read()
        assert not shown.map.query_one(CodePane).display
        await shown.press("c", "c")
        assert "no room for the code" in shown.message


@pytest.mark.asyncio
async def test_the_title_says_which_lines_there_are_and_which_are_shown(
    server: CodeServer,
) -> None:
    server.write("app.py", APP + "\n\nstart()\n")
    async with opened(server) as shown:
        await shown.read()
        await shown.press("left", "down")
        assert shown.selected == "<module>"
        # The text ends in a new line, and there is no line after that.
        await shown.until(lambda: shown.title.startswith("app.py:1-17  ·  →"))

    filler = "".join(f"    x{one} = {one}\n" for one in range(1500))
    server.write("app.py", f"def low():\n    pass\n{filler}")
    async with opened(server, 1) as shown:
        await shown.read()
        await shown.until(lambda: "app.py:1-1502" in shown.title)
        assert "only 1-1001 here" in shown.title


@pytest.mark.asyncio
async def test_long_code_opens_at_its_link_and_scrolls(server: CodeServer) -> None:
    filler = "".join(f"    x{one} = {one}\n" for one in range(60))
    server.write(
        "app.py", f"def main():\n{filler}    low()\n\n\ndef low():\n    pass\n"
    )
    async with opened(server, 65) as shown:
        await shown.read()
        await shown.press("left")
        await shown.until(lambda: any("→62     low()" in one for one in shown.code))
        await shown.press(*["pageup"] * 12)
        await shown.until(lambda: shown.code[0] == "  1 def main():")
        await shown.press("pagedown")
        assert shown.code[0] != "  1 def main():"
        await shown.press("c")
        # With no code to scroll the key is left to whatever is around the map.
        assert not shown.map.check_action("scroll_code", (1,))


@pytest.mark.asyncio
async def test_a_use_that_is_only_possible_is_not_said_to_be_one(
    server: CodeServer,
) -> None:
    async with opened(server) as shown:
        await shown.read()
        await shown.read_ahead()
        position = required(shown.map._position)
        (used,), (uses,) = position.found.incoming, position.found.outgoing
        position.found = replace(
            position.found,
            incoming=(replace(used, possible_lines=(6,)),),
            outgoing=(replace(uses, possible_lines=(12,)),),
        )
        shown.map._show()
        await shown.press("left")
        await shown.until(lambda: shown.title.startswith("app.py:4-6"))
        assert "→ where it uses start  ·  ? where it may use start" in shown.title
        assert shown.code[1:3] == ["→5     start()", "?6     save()"]
        await shown.press("right", "right")
        await shown.until(lambda: shown.title.startswith("lib.py:1-2"))
        assert "used at app.py:10, possibly at 12" in shown.title

        position.found = replace(
            position.found, outgoing=(replace(uses, kind="possible"),)
        )
        shown.map._show()
        await shown.press("right", "space", "down")
        await shown.until(lambda: "possibly used at app.py:10" in shown.title)


@pytest.mark.asyncio
async def test_the_line_of_the_link_stays_in_view_as_the_size_changes(
    server: CodeServer,
) -> None:
    filler = "".join(f"    x{one} = {one}\n" for one in range(60))
    server.write(
        "app.py", f"def main():\n{filler}    low()\n\n\ndef low():\n    pass\n"
    )

    def is_seen() -> bool:
        return any("→62     low()" in one for one in shown.code)

    async with opened(server, 65, size=(80, 30)) as shown:
        await shown.read()
        await shown.press("left")
        await shown.until(is_seen)
        for size in ((80, 16), (200, 80), (80, 30), (40, 30)):
            await shown.pilot.resize_terminal(*size)
            await shown.read()
            assert is_seen()
        # Once a person has scrolled away from it, that is where it stays.
        await shown.press(*["pageup"] * 12)
        await shown.pilot.resize_terminal(80, 16)
        await shown.read()
        assert shown.code[0] == "  1 def main():"


@pytest.mark.asyncio
async def test_the_code_of_another_entry_never_stays_on_show(
    server: CodeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    read, going = code_pane.read_passage, threading.Event()

    def slow(
        root: Path, passage: Passage, is_wanted: Callable[[], bool]
    ) -> tuple[str, ...]:
        if passage.path.name == "lib.py":
            going.wait(10)
            raise MemoryError("too long")
        return read(root, passage, is_wanted)

    monkeypatch.setattr(code_pane, "read_passage", slow)
    async with opened(server) as shown:
        await shown.read()
        await shown.until(lambda: shown.title.startswith("app.py:9"))
        await shown.press("right")
        await shown.until(lambda: shown.title == "reading lib.py…")
        assert not any(shown.code)
        # An answer that comes late is not of what is selected now.
        await shown.press("left")
        await shown.until(lambda: shown.title.startswith("app.py:9"))
        going.set()
        await shown.until(lambda: not shown.map.query_one(CodePane).workers._workers)
        await shown.read()
        assert shown.title.startswith("app.py:9")
        await shown.press("right")
        await shown.until(lambda: shown.title == "no code: MemoryError: too long")


@pytest.mark.asyncio
async def test_a_slow_read_keeps_the_place_and_ends_with_the_map(
    server: CodeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    filler = "".join(f"    x{one} = {one}\n" for one in range(60))
    server.write(
        "app.py", f"def main():\n{filler}    low()\n\n\ndef low():\n    pass\n"
    )
    read, going = code_pane.read_passage, threading.Event()
    going.set()
    waiting: list[bool] = []

    def slow(
        root: Path, passage: Passage, is_wanted: Callable[[], bool]
    ) -> tuple[str, ...]:
        waiting.append(True)
        end = time.monotonic() + 20
        while is_wanted() and not going.wait(0.01) and time.monotonic() < end:
            pass
        waiting.pop()
        return read(root, passage, is_wanted)

    monkeypatch.setattr(code_pane, "read_passage", slow)
    app = Host(server, 65)
    async with opened(server, app=app) as shown:
        await shown.read()
        shown.view.focus()
        await shown.press("left")
        await shown.until(lambda: any("→62" in one for one in shown.code))
        await shown.press(*["pageup"] * 12)
        going.clear()
        # The same code is read again, for longer than another would wait.
        await shown.press("o")
        await asyncio.sleep(0.5)
        assert waiting
        assert shown.code[0] == "  1 def main():"
        going.set()
        await shown.until(lambda: not waiting)
        await shown.read()
        assert shown.code[0] == "  1 def main():"

        going.clear()
        await shown.press("right")
        await shown.until(lambda: bool(waiting))
        await shown.map.remove()
        await shown.until(lambda: not waiting)


@pytest.mark.asyncio
async def test_code_that_changed_or_went_since_is_told_of(server: CodeServer) -> None:
    async with opened(server) as shown:
        await shown.read()
        await shown.until(lambda: shown.title.startswith("app.py"))
        assert "files changed" not in shown.title
        server.write("lib.py", "# new\n" + LIB)
        await shown.press("right")
        await shown.until(lambda: shown.title.startswith("lib.py"))
        assert "files changed since the map was read" in shown.title
        assert shown.code[0] == " 1 # new"
        await shown.press("left")
        (server.root / "lib.py").unlink()
        await shown.press("right")
        await shown.until(lambda: "cannot read lib.py" in shown.title)
        assert not any(shown.code)


@pytest.mark.asyncio
async def test_code_is_text_whatever_it_looks_like(server: CodeServer) -> None:
    body = '    x = "[red]no[/red] \x1b[31m \x9b2J"\n    y = "' + "ab" * 150 + '"\n'
    server.write("app.py", f"def main():\n{body}")
    async with opened(server, 1, size=(80, 40)) as shown:
        await shown.read()
        await shown.until(lambda: shown.title.startswith("app.py"))
        text = "\n".join(shown.code)
        assert "[red]no[/red]" in text
        assert "\x1b" not in text
        assert "\x9b" not in text
        # A long line goes on in the rows under it, whole.
        assert "ab" * 150 in "".join(one[3:] for one in shown.code)
        assert all(len(one) <= 80 for one in shown.code)


def test_code_is_coloured_by_what_its_language_names_or_is_plain() -> None:
    lines = ["", "def a():", "    return 'x'", "", ""]
    found = coloured(lines, "python")
    assert [one.plain for one in found] == lines
    assert any(one.spans for one in found)
    for highlighter in ("", "no such lexer"):
        plain = coloured(lines, highlighter)
        assert [one.plain for one in plain] == lines
        assert not any(one.spans for one in plain)
    assert not any(one.spans for one in coloured(["x = 1"] * 30_000, "python"))


@pytest.mark.asyncio
async def test_that_some_uses_are_not_looked_for_is_never_said_to_be_nothing(
    server: CodeServer,
) -> None:
    async with opened(server) as shown:
        await shown.read()
        assert "not shown" not in shown.text
        assert shown.strip["Left out"] == "some uses · press ?"
        for key in ("left", "right", "right", "enter"):
            await shown.press(key)
            assert shown.strip["Left out"] == "some uses · press ?"
        notes = shown.map.notes
        assert notes is not None
        assert "files not ending in .py" in notes.left_out


@pytest.mark.asyncio
async def test_all_of_it_works_beside_another_widget(server: CodeServer) -> None:
    app = Host(server)
    async with opened(server, 4, app=app) as shown:
        await shown.read()
        shown.view.focus()
        await shown.press("slash", *"load", "enter", "right", "o", "c")
        assert shown.selected == "load"
        assert app.query_one("#beside", Input).value == ""
        await shown.press("c", "pagedown", "escape", "space")
        assert "main" in shown.text
        await shown.until(lambda: shown.title.startswith("lib.py"))
        # A filter there is not takes no Escape from the host.
        assert not shown.map.check_action("clear_filter", ())


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["left", "o", "c", "space", "escape", "resize"])
async def test_it_can_be_removed_at_any_moment_after_a_key(
    server: CodeServer, key: str
) -> None:
    app = Host(server)
    async with opened(server, app=app) as shown:
        for turns in range(24):
            await shown.map.remove()
            added = FunctionMapView(server.reader(), Path("app.py"), 10)
            await app.query_one(Horizontal).mount(added)
            shown.map, shown.view = added, added.query_one(PictureView)
            await shown.until(lambda: bool(shown.focus))
            shown.view.focus()
            if key == "escape":
                await shown.pilot.press("slash", "l")
            if key == "resize":
                await shown.pilot.resize_terminal(80 + turns, 20 + turns % 9)
            else:
                app.simulate_key(key)
            for _ in range(turns):
                await asyncio.sleep(0)
        await shown.map.remove()
        assert app.is_running


# --- To an editor and back -----------------------------------------------------


class Editor:
    """An editor as the map knows it: what it was told to open, and what it said."""

    def __init__(self) -> None:
        self.opened: list[tuple[Path, str]] = []
        self.problem = ""
        self.is_wanted: Callable[[], bool] = lambda: True
        self.waits = threading.Event()
        self.waits.set()

    def __call__(
        self, root: Path, path: Path, line: int, is_wanted: Callable[[], bool]
    ) -> None:
        self.opened.append((root, f"{path}:{line}"))
        self.is_wanted = is_wanted
        assert self.waits.wait(10)
        if self.problem:
            raise EditorError(self.problem)


@asynccontextmanager
async def edited(
    server: CodeServer, line: int = 10
) -> AsyncGenerator[tuple[Shown, Editor]]:
    """A map open with an editor beside it."""
    editor = Editor()
    app = MapApp(code_map(server.reader(), line), open_place=editor)
    async with opened(server, app=app) as shown:
        try:
            yield shown, editor
        finally:
            editor.waits.set()


async def goto(server: CodeServer, place: str) -> int:
    """Ask for a place as an editor does."""
    return await asyncio.to_thread(main, ["map", f"{server.root}/{place}", "--goto"])


@pytest.mark.asyncio
async def test_what_is_selected_opens_at_the_line_the_code_marks(
    server: CodeServer,
) -> None:
    server.behave("wait start")
    async with edited(server) as (shown, editor):
        await shown.until(lambda: server.has_met)
        # There is nothing to open yet.
        await shown.pilot.press("v")
        server.behave("")
        await shown.read()
        for keys in (["v"], ["left", "v"], ["right", "right", "v"]):
            await shown.press(*keys)
        await shown.until(lambda: len(editor.opened) == 3)
        # The caller opens where it calls, and the callee where it is.
        places = ["app.py:9", "app.py:5", "lib.py:1"]
        assert editor.opened == [(server.root, one) for one in places]
        assert shown.message.startswith("asked for lib.py:1 in an editor")
        assert (shown.focus, shown.selected) == ("start", "load")


@pytest.mark.asyncio
async def test_a_group_is_in_no_one_place(server: CodeServer) -> None:
    uses = "".join(f"\n\ndef use{one}():\n    start()\n" for one in range(30))
    server.write("app.py", APP + uses)
    async with edited(server) as (shown, editor):
        await shown.read()
        await shown.press("left")
        assert required(required(shown.map._node()).entry).symbol is None
        await shown.press("v")
        assert shown.message.startswith("a group is in no one place")
        assert editor.opened == []


@pytest.mark.asyncio
async def test_an_editor_that_fails_is_told_of_and_asked_once_at_a_time(
    server: CodeServer,
) -> None:
    async with edited(server) as (shown, editor):
        await shown.read()
        editor.problem = "no [display]\nat\x1b]52;c;all"
        editor.waits.clear()
        await shown.press("v", "v", "v")
        await shown.until(lambda: len(editor.opened) == 1)
        assert editor.is_wanted()
        editor.waits.set()
        await shown.until(lambda: len(shown.app._notifications) == 1)
        (said,) = shown.app._notifications
        assert said.message == "app.py:9 did not open: no [display]; at�]52;c;all"
        assert said.severity == "error"
        editor.problem = ""
        await shown.press("v")
        await shown.until(lambda: len(editor.opened) == 2)
        editor.waits.clear()
        await shown.press("v")
        await shown.until(lambda: len(editor.opened) == 3)
        shown.app.exit()
        # Nothing waits for an editor as the map ends.
        await shown.until(lambda: not editor.is_wanted())


@pytest.mark.asyncio
async def test_a_line_from_before_an_edit_is_said_to_be_one(
    server: CodeServer,
) -> None:
    async with edited(server) as (shown, editor):
        await shown.read()
        server.write("app.py", "\n\n" + APP)
        await shown.press("v")
        assert "app.py:9 in an editor, a line from before files" in shown.message
        await shown.press("r", "v")
        assert shown.message.startswith("asked for app.py:11 in an editor")
        await shown.until(lambda: len(editor.opened) == 2)
        assert [place for _, place in editor.opened] == ["app.py:9", "app.py:11"]


@pytest.mark.asyncio
async def test_a_map_that_is_closing_takes_no_place(server: CodeServer) -> None:
    # It takes its time to stop, and the map waits for it.
    server.behave("silent start")
    async with opened(server) as shown:
        await shown.until(lambda: server.has_met)
        shown.app.exit()
        assert await goto(server, "app.py:5") == 3


@pytest.mark.asyncio
async def test_a_place_from_an_editor_is_gone_to_and_back_from(
    server: CodeServer,
) -> None:
    async with opened(server) as shown:
        await shown.read()
        await shown.press("right", "right", "left")
        await shown.read_ahead()
        before = shown.rows
        assert await goto(server, "lib.py:6") == 0
        await shown.read()
        assert (shown.focus, shown.selected) == ("save", "save")
        await shown.press("backspace")
        await shown.read_ahead()
        assert (shown.focus, shown.rows) == ("start", before)

        # To what is the Focus already, it goes without reading it anew.
        assert await goto(server, "app.py:9") == 0
        await shown.read()
        assert shown.selected == "start"
        assert "parse" in shown.text
        assert not shown.map._history


@pytest.mark.asyncio
async def test_a_place_shows_all_of_itself_and_the_filter_comes_back(
    server: CodeServer,
) -> None:
    async with opened(server, 4) as shown:
        await shown.read()
        await shown.press("slash", *"sa")
        assert await goto(server, "app.py:9") == 0
        await shown.read()
        assert shown.focus == "start"
        assert "hidden by the filter" not in shown.text
        assert shown.strip["Left out"] == "some uses · press ?"
        assert shown.app.focused is shown.view
        await shown.press("backspace")
        assert shown.focus == "main"
        assert shown.strip["Left out"].startswith("1 by filter")
        assert "+ 1 hidden by the filter" in shown.text

        # Also where it is the Focus already.
        assert await goto(server, "app.py:4") == 0
        await shown.read()
        assert shown.focus == "main"
        assert "hidden by the filter" not in shown.text
        await shown.press("backspace")
        assert "+ 1 hidden by the filter" in shown.text


@pytest.mark.asyncio
async def test_a_place_that_comes_while_the_map_reads_takes_its_turn(
    server: CodeServer,
) -> None:
    server.behave("wait start")
    async with opened(server) as shown:
        await shown.until(lambda: server.has_met)
        assert await goto(server, "lib.py:5") == 0
        assert await goto(server, "app.py:14") == 0
        server.behave("")
        await shown.read()
        # Only what was asked for last was ever shown.
        assert shown.focus == "unused"
        assert not shown.map._history


@pytest.mark.asyncio
async def test_a_place_that_cannot_be_read_leaves_the_map_as_it_was(
    server: CodeServer,
) -> None:
    server.behave("die")
    async with opened(server, reader=server.reader(timeout=1)) as shown:
        await shown.read()
        assert "could not read app.py:10" in shown.message
        # Enter then tries the place that was sent, since there is no map.
        assert await goto(server, "app.py:5") == 0
        await shown.read()
        assert "could not read app.py:5" in shown.message
        server.behave("")
        await shown.press("enter")
        assert shown.focus == "main"
        await shown.read_ahead()

        before = shown.rows
        server.behave("die unused")
        assert await goto(server, "app.py:14") == 0
        await shown.read()
        assert "could not read app.py:14" in shown.message
        assert shown.rows == before
        assert not shown.map._history


@pytest.mark.asyncio
async def test_a_place_in_a_file_that_changed_is_of_its_new_text(
    server: CodeServer,
) -> None:
    async with opened(server) as shown:
        await shown.read()
        server.write(
            "app.py",
            APP.replace("def start():\n    load()", "def start():\n    save()"),
        )
        # The same function, though what it uses is not what is shown.
        assert await goto(server, "app.py:10") == 0
        await shown.read()
        assert "save" in shown.text
        assert "load" not in shown.text
        assert "files changed" not in shown.status
        await shown.press("backspace")
        assert "load" not in shown.text


@pytest.mark.asyncio
async def test_a_place_reaches_the_map_whose_keys_were_used_last(
    server: CodeServer, runtime_directory: Path
) -> None:
    async with opened(server) as shown:
        await shown.read()
        (own,) = runtime_directory.glob("*/*.sock")
        other = own.with_name(own.name.replace(".sock", "0.sock"))
        os.utime(own, (1, 1))
        with socket.socket(socket.AF_UNIX) as stuck:
            stuck.bind(str(other))
            os.utime(other, (2, 2))
            await shown.press("left")
            assert own.stat().st_mtime > 2
            assert await goto(server, "app.py:5") == 0
            os.utime(own, (1, 1))
            await shown.pilot.click(PictureView)
            assert own.stat().st_mtime > 2
        other.unlink()


@pytest.mark.asyncio
async def test_a_map_that_no_place_can_reach_says_so_and_works(
    server: CodeServer, runtime_directory: Path
) -> None:
    (runtime_directory / "dashpot-map").mkdir(mode=0o755)
    async with opened(server) as shown:
        await shown.read()
        (said,) = shown.app._notifications
        assert said.message.startswith("--goto cannot reach this map: ")
        await shown.press("left")
        assert shown.selected == "main"


@pytest.mark.asyncio
async def test_a_place_can_come_before_the_map_is_there_and_after_it_went(
    server: CodeServer,
) -> None:
    app = Host(server)
    early = FunctionMapView(app.reader, Path("app.py"), 10)
    early.go_to(Path("app.py"), 5)
    assert early._start == (Path("app.py"), 5)
    async with opened(server, app=app) as shown:
        await shown.read()
        # Beside another widget, it takes no keys from it.
        shown.map.go_to(Path("lib.py"), 5)
        await shown.read()
        assert shown.focus == "save"
        assert app.focused is app.query_one(Input)
        await shown.map.remove()
        shown.map.go_to(Path("app.py"), 5)
        assert shown.focus == "save"
    app.reader.close()


# --- Trust ---------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [WIDE, (60, 24)])
async def test_trust_that_is_taken_back_ends_no_map_and_says_what_to_do(
    server: CodeServer, size: tuple[int, int]
) -> None:
    server.give_project(is_trusted=True)
    server.program.unlink()
    async with opened(server, size=size) as shown:
        await shown.read()
        await shown.read_ahead()
        server.trust(None)
        await shown.press("right")
        assert shown.selected == "load"

        server.write("app.py", APP + "\n\nstart()\n")
        await shown.press("r")
        said = " ".join(shown.message.split())
        assert ".venv/bin/ty can run this project's own code" in said
        assert said.endswith("ty`")
        assert "`dashpot trust add" in said
        # The row cuts it, and says which key has all of it. Nothing moves for that.
        assert shown.map.title.text.endswith("? has all of it")
        rows = shown.view.size.height
        assert (shown.focus, server.starts) == ("start", 1)

        server.trust(True)
        await shown.press("r")
        assert "<module>" in shown.text
        assert "trust" not in shown.message
        assert shown.view.size.height == rows
        assert server.starts == 2


@pytest.mark.asyncio
async def test_an_open_map_says_which_server_was_passed_over(
    server: CodeServer,
) -> None:
    server.give_project(is_trusted=False)
    async with opened(server) as shown:
        await shown.read()
        assert "was asked" not in shown.text
        assert shown.strip["Notes"] == "1 · press ?"
        notes = shown.map.notes
        assert notes is not None
        (said,) = notes.notes
        assert "ty was asked, and not the project's own .venv/bin/ty" in said
    async with opened(server, size=(60, 9)) as shown:
        await shown.read()
        assert "1 note" in shown.strip["all"]


@pytest.mark.parametrize("answer", ["y", "n"])
def test_the_command_asks_about_trust_before_it_opens_the_map(
    server: CodeServer, environment: dict[str, str], answer: str
) -> None:
    # Said of this one alone, in the state of whoever the command runs as.
    server.give_project(is_trusted=True)
    server.program.unlink()
    steps = [Step(("can run this project's own code", "Trust the"), f"{answer}\n")]
    if answer == "y":
        steps.append(Step(("CALLERS", "[start]"), "q"))

    def run() -> None:
        drive(
            [DASHPOT, "map", "app.py:10"],
            steps,
            cwd=server.root,
            environment=environment,
        )

    if answer == "y":
        run()
        server.assert_nothing_is_left()
        # It is not asked again.
        del steps[0]
        run()
    else:
        with pytest.raises(AssertionError, match=r"code 2(?s:.*)you said not to"):
            run()
        assert server.starts == 0


def test_goto_asks_nothing_and_runs_nothing_of_the_projects(
    server: CodeServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    own = server.give_project(is_trusted=False).with_name("git")
    server.trust(None)
    server.program.unlink()
    ran = server.root.parent / "ran"
    own.write_text(f"#!/bin/sh\n: > {ran}\n")
    own.chmod(0o755)
    subprocess.run(
        ["git", "config", "core.fsmonitor", str(own)], cwd=server.root, check=True
    )
    monkeypatch.setenv("PATH", str(own.parent), prepend=":")

    def choose(*_: object) -> None:
        raise AssertionError("it needs no server")

    monkeypatch.setattr("dashpot.cli.map.server_for", choose)

    assert main(["map", f"{server.root}/app.py:10", "--goto"]) == 3

    said = capsys.readouterr()
    assert said.err.startswith("dashpot: no map is open on ")
    assert not ran.exists()
    assert server.starts == 0


# --- The command ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("place", "others", "status", "said"),
    [
        ("app.py:10", [], 3, "dashpot: no map is open on "),
        ("app.py:2", [], 2, "no function, class or value"),
        ("app.py:99", [], 2, "app.py"),
        ("gone.py:1", [], 2, "gone.py"),
        ("app.py:10", ["--print"], 2, "--print"),
    ],
)
def test_goto_says_what_kept_it_from_a_map(
    server: CodeServer,
    capsys: pytest.CaptureFixture[str],
    place: str,
    others: list[str],
    status: int,
    said: str,
) -> None:
    assert main(["map", f"{server.root}/{place}", "--goto", *others]) == status
    told = capsys.readouterr()
    assert said in told.err
    assert told.out == ""
    assert server.starts == 0


def test_the_command_goes_to_an_editor_and_back(
    server: CodeServer, environment: dict[str, str], tmp_path: Path
) -> None:
    """The editor here sends the place on, as one would that a person works in."""
    settings = Path(environment["HOME"]) / ".config/dashpot/config.toml"
    settings.parent.mkdir(parents=True)
    editor = tmp_path / "an editor"
    editor.write_text(
        f"#!{sys.executable}\n"
        "import subprocess, sys\n"
        "path, _, line = sys.argv[1].rpartition(':')\n"
        "assert line == '5'\n"
        "place = path.replace('app.py', 'lib.py') + ':5'\n"
        f"sys.exit(subprocess.call([{DASHPOT!r}, 'map', place, '--goto']))\n"
    )
    editor.chmod(0o755)
    settings.write_text(f'editor_command = ["{editor}", "{{path}}:{{line}}"]\n')

    drive(
        [DASHPOT, "map", "app.py:10"],
        [
            Step(("CALLERS", "[start]", "Edit"), "\x1b[D"),
            Step(("[main]",), "v"),
            Step(("[save]",), "q"),
        ],
        cwd=server.root,
        environment=environment,
    )

    server.assert_nothing_is_left()


@pytest.mark.parametrize("lacks", ["stdin", "stdout"])
def test_without_a_terminal_it_names_the_other_ways(
    server: CodeServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    lacks: str,
) -> None:
    for name in ("stdin", "stdout"):
        monkeypatch.setattr(getattr(sys, name), "isatty", lambda has=name != lacks: has)

    assert main(["map", f"{server.root}/app.py:10"]) == 2

    said = "the map opens in a terminal; without one, add --print, --draw or --json"
    assert said in capsys.readouterr().err
    assert server.starts == 0


@pytest.mark.parametrize("way", ["--print", "--goto"])
def test_only_an_opened_map_loads_textual(server: CodeServer, way: str) -> None:
    program = (
        "import sys; from dashpot.cli import main; "
        f"main(['map', 'app.py:10', '{way}']); "
        "assert not {'textual', 'dashpot.ui'} & set(sys.modules)"
    )

    subprocess.run([sys.executable, "-c", program], cwd=server.root, check=True)


DASHPOT = str(Path(sysconfig.get_path("scripts")) / "dashpot")


@pytest.fixture
def environment(server: CodeServer, tmp_path: Path) -> dict[str, str]:
    """What the command needs, and nothing of whoever runs the suite."""
    home = tmp_path / "home"
    home.mkdir()
    return {
        **server.environment,
        "HOME": str(home),
        "TERM": "xterm-256color",
        "LANG": "C.UTF-8",
    }


def test_the_command_opens_the_map_and_quits(
    server: CodeServer, environment: dict[str, str]
) -> None:
    settings = Path(environment["HOME"]) / ".config/dashpot/config.toml"
    settings.parent.mkdir(parents=True)
    settings.write_text('[keys]\napp.quit = "Q"\nmap.go-in = "z"\n')

    drive(
        [DASHPOT, "map", "app.py:10"],
        [
            Step(("CALLERS", "[start]", "some uses", "Quit"), "\x1b[D"),
            Step(("[main]",), "z"),
            Step(("save",), "Q"),
        ],
        cwd=server.root,
        environment=environment,
    )

    server.assert_nothing_is_left()


def test_the_command_opens_every_import_and_goes_all_the_way_in_and_out(
    server: CodeServer, environment: dict[str, str]
) -> None:
    # The dev group's ruff, after the server of the test's own.
    beside = str(Path(sys.executable).parent)
    environment["PATH"] = os.pathsep.join([environment["PATH"], beside])

    drive(
        [DASHPOT, "map"],
        [
            Step(("[app.py", "lib.py", "Imports      1 file", "Quit"), "\r"),
            Step(("[main]", "some names", "function"), "\r"),
            Step(("CALLERS", "CALLEES", "some uses"), "\x7f"),
            Step(("[main]",), "\x7f"),
            Step(("[app.py",), "q"),
        ],
        cwd=server.root,
        environment=environment,
    )

    assert server.starts == 1
    server.assert_nothing_is_left()


def test_the_command_starts_at_the_directory_it_is_given(
    server: CodeServer, environment: dict[str, str]
) -> None:
    beside = str(Path(sys.executable).parent)
    environment["PATH"] = os.pathsep.join([environment["PATH"], beside])
    (server.root / "parts").mkdir()
    server.write("parts/one.py", "")

    drive(
        [DASHPOT, "map", "parts"],
        [Step(("[parts/ 1", "Path         parts/ ", "Quit"), "q")],
        cwd=server.root,
        environment=environment,
    )


def test_the_command_starts_at_the_functions_of_a_file_it_is_given(
    server: CodeServer, environment: dict[str, str]
) -> None:
    beside = str(Path(sys.executable).parent)
    environment["PATH"] = os.pathsep.join([environment["PATH"], beside])

    drive(
        [DASHPOT, "map", "app.py"],
        [
            Step(("[main]", "Kind         function", "Quit"), "\x7f"),
            Step(("[app.py", "Imports      1 file"), "q"),
        ],
        cwd=server.root,
        environment=environment,
    )
    assert server.starts == 0

    server.write("broken.py", "def (")
    with pytest.raises(AssertionError, match=r"code 2(?s:.*)broken\.py"):
        drive(
            [DASHPOT, "map", "broken.py"],
            [Step(("Quit",), "q")],
            cwd=server.root,
            environment=environment,
        )


def test_the_command_refuses_before_it_opens(
    server: CodeServer, environment: dict[str, str]
) -> None:
    with pytest.raises(AssertionError, match=r"code 2(?s:.*)no function, class or val"):
        drive(
            [DASHPOT, "map", "app.py:2"],
            [Step(("CALLERS",), "q")],
            cwd=server.root,
            environment=environment,
        )
    assert server.starts == 0


@pytest.mark.parametrize("ending", ["SIGTERM", "SIGINT", "SIGHUP", "hang-up"])
@pytest.mark.parametrize("mode", ["", "silent start"])
def test_however_it_ends_the_server_ends_with_it(
    server: CodeServer, environment: dict[str, str], ending: str, mode: str
) -> None:
    server.behave(mode)
    terminal, command_side = pty.openpty()
    termios.tcsetwinsize(command_side, (30, 100))
    # A session leader with this as its own terminal, which is what is told of
    # the terminal going away.
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import fcntl, os, sys, termios; fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
            "os.execv(sys.argv[1], sys.argv[1:])",
            DASHPOT,
            "map",
            "app.py:10",
        ],
        cwd=server.root,
        env=environment,
        stdin=command_side,
        stdout=command_side,
        stderr=command_side,
        start_new_session=True,
    )
    is_open = True
    try:
        output = b""
        wanted = "asking ty about" if mode else "[start]"
        deadline = time.monotonic() + 30
        while wanted not in shown_text(output) or (mode and not server.has_met):
            assert time.monotonic() < deadline, shown_text(output)
            if select.select([terminal], [], [], 0.1)[0]:
                output += os.read(terminal, 65536)
        if ending == "hang-up":
            os.close(terminal)
            is_open = False
        else:
            process.send_signal(signal.Signals[ending])
        while process.poll() is None:
            assert time.monotonic() < deadline, "it did not end"
            if is_open and select.select([terminal], [], [], 0.05)[0]:
                # Left unread, it could not finish writing.
                output += os.read(terminal, 65536)
            elif not is_open:
                time.sleep(0.05)
        if is_open:
            assert process.returncode == 128 + signal.Signals[ending]
        assert b"Traceback" not in output
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        # Held open until now, as in ``drive``.
        os.close(command_side)
        if is_open:
            os.close(terminal)
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_settings_that_are_wrong_are_told_of(
    server: CodeServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "config.toml"
    monkeypatch.setattr(map_app, "default_settings_path", lambda: path)
    monkeypatch.setattr("dashpot.ui.key_settings.default_settings_path", lambda: path)
    assert map_app._keys() == (EffectiveKeys(), ())
    path.write_text("[keys]\napp.quit = 5\n")
    assert map_app._keys()[1] != ()
    path.write_text('[keys]\nmap.go-in = "q"\n')
    keys, problems = map_app._keys()
    assert keys.overrides == {}
    assert "app.quit and map.go-in are both q in Code Map, imports" in problems[0]

    app = MapApp(
        code_map(server.reader(), 10),
        effective_keys=keys,
        problems=problems,
    )
    async with opened(server, app=app) as shown:
        await shown.read()
        assert [one.message for one in app._notifications] == list(problems)


def test_run_map_returns_what_the_app_ended_with(
    server: CodeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(map_app, "_keys", lambda: (EffectiveKeys(), ()))

    def run(app: MapApp) -> None:
        wait_for(lambda: app.return_code is None, "it has run")
        app.exit(return_code=3)

    monkeypatch.setattr(MapApp, "run", run)
    for name in ("stdin", "stdout"):
        monkeypatch.setattr(getattr(sys, name), "isatty", lambda: True)

    assert main(["map", f"{server.root}/app.py:10"]) == 3


def test_an_editor_in_another_worktree_is_passed_over(
    server: CodeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = server.root.parent / "other"
    git(server.root, "commit", "-q", "--allow-empty", "-m", "one")
    git(server.root, "worktree", "add", "-q", str(other))
    editor = other / "bin/ed-it"
    editor.parent.mkdir()
    editor.write_text("#!/bin/sh\n")
    editor.chmod(0o755)
    monkeypatch.setenv("VISUAL", "ed-it")
    monkeypatch.setenv("TMUX", "/nowhere,1,0")
    monkeypatch.setenv("TMUX_PANE", "%0")
    monkeypatch.setenv("PATH", str(editor.parent), prepend=":")
    opened: list[str] = []

    def run(app: MapApp) -> None:
        with pytest.raises(EditorError, match="ed-it on PATH is the project's own"):
            app._open_place(server.root, Path("app.py"), 1, lambda: True)
        opened.append("")

    monkeypatch.setattr(MapApp, "run", run)
    for name in ("stdin", "stdout"):
        monkeypatch.setattr(getattr(sys, name), "isatty", lambda: True)

    assert main(["map", f"{server.root}/app.py:10"]) == 0
    assert opened

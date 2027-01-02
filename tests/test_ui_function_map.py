"""The map that is moved over: alone, in a narrow pane, and beside another widget."""

from __future__ import annotations

import asyncio
import os
import pty
import select
import signal
import subprocess
import sys
import sysconfig
import termios
import time
from collections.abc import AsyncGenerator, Callable, Generator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, override

import pytest
from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.pilot import Pilot
from textual.widgets import Input, Static

from code_server import APP, LIB, CodeServer, wait_for
from dashpot.cli import main
from dashpot.codeflow.picture import FOCUS
from dashpot.codeflow.reader import LinkReader
from dashpot.ui import function_map, map_app
from dashpot.ui.function_map import FunctionMapView
from dashpot.ui.key_actions import EffectiveKeys
from dashpot.ui.map_app import MapApp
from dashpot.ui.picture_view import PictureView
from helpers import required, settled, wait_until

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.pseudo_terminal import Step, drive, shown_text

sys.path.pop(0)

WIDE = (120, 30)
# What marks an entry that leads further on the right.
LEADS_ON = "\N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK}"


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[CodeServer]:
    found = CodeServer(tmp_path.resolve(), monkeypatch)
    yield found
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
        return str(self.map.query_one("#map-status", Static).render())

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


@asynccontextmanager
async def opened(
    server: CodeServer,
    line: int = 10,
    *,
    size: tuple[int, int] = WIDE,
    app: App[Any] | None = None,
    reader: LinkReader | None = None,
) -> AsyncGenerator[Shown]:
    found = app or MapApp(reader or server.reader(), Path("app.py"), line)
    async with found.run_test(size=size) as pilot:
        yield Shown(found, pilot, server)


# --- Moving --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_person_moves_goes_in_and_goes_back(server: CodeServer) -> None:
    async with opened(server) as shown:
        await shown.read()
        assert shown.focus == shown.selected == "start"
        assert "function app.py:9" in shown.status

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
        assert shown.status.startswith("nothing to go back to")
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
        assert "already on the way here" in shown.status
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
async def test_code_in_no_function_and_groups_say_why_they_do_not_open(
    server: CodeServer,
) -> None:
    server.write("app.py", APP + "\n\nstart()\nLIMIT = 1\n\ndef most():\n    LIMIT\n")
    async with opened(server) as shown:
        await shown.read()
        await shown.press("left", "down")
        assert shown.selected == "<module>"
        for key in ("left", "enter"):
            await shown.press(key)
            assert "it has no map of its own" in shown.status
        assert shown.focus == "start"

    async with opened(server, 20) as shown:
        await shown.read()
        await shown.press("right")
        assert "1 value used" in shown.selected
        for key in ("right", "enter"):
            await shown.press(key)
            assert "does not open here yet" in shown.status


# --- What is read before it is asked for ---------------------------------------


@pytest.mark.asyncio
async def test_a_mark_says_an_entry_leads_on_only_once_that_is_known(
    server: CodeServer,
) -> None:
    async with opened(server, 4) as shown:
        server.behave("wait load")
        await shown.read()
        await shown.press("right", "down")
        assert shown.selected == "save"
        await shown.until(lambda: server.has_met)
        # ``start`` is being read past, and nothing is said of it until then.
        await shown.press("up")
        assert LEADS_ON not in shown.text
        assert "not read past yet" in shown.status
        before = shown.rows

        server.behave("")
        await shown.read_ahead()
        assert "not read past yet" not in shown.status
        assert "callees:" not in shown.status
        # Only the mark is new.
        assert shown.text.count(LEADS_ON) == 1
        assert [row.replace(LEADS_ON, "") for row in shown.rows] == before
        await shown.press("down")
        assert "callees: ty found none here, types aside" in shown.status
        await shown.press("right")
        assert shown.status.startswith("nothing found past save")
        assert "callees: ty found none here, types aside" in shown.status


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
        # Those calls may be of anything, so it is not said to call nothing.
        assert "callees: + 1 name not resolved; + 3 c" in shown.status


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read any file")
@pytest.mark.asyncio
async def test_a_narrow_pane_says_that_a_file_could_not_be_read(
    server: CodeServer,
) -> None:
    server.write("locked.py", "start()\n")
    (server.root / "locked.py").chmod(0)
    async with opened(server, size=(40, 10)) as shown:
        await shown.read()
        assert "\n1 file not read" in shown.status


@pytest.mark.asyncio
async def test_what_is_asked_for_does_not_wait_for_what_is_read_ahead(
    server: CodeServer,
) -> None:
    async with opened(server, 4) as shown:
        server.behave("wait load")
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
    async with opened(server, 4) as shown:
        server.behave("wait load")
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
    async with opened(server, 4) as shown:
        server.behave("wait load")
        await shown.read()
        await shown.until(lambda: server.has_met)
        server.write("lib.py", LIB + "\n")
        server.behave("")
        await shown.read_ahead()

        assert "files changed since this was read" in shown.status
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
        assert "callers: ty found no uses in the files read" in shown.status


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
    async with opened(server, 1) as shown:
        server.behave("die sink")
        await shown.read()
        await shown.read_ahead()
        assert shown.map._setbacks == 3
        await shown.press("right")
        assert "could not be read past: ty stopped before" in shown.status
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
    async with opened(server, 14, reader=server.reader(timeout=1)) as shown:
        server.behave(mode.replace("load", "unused"))
        await shown.read()
        assert "could not read app.py:14" in shown.status
        assert said in shown.status.replace("\n", " ")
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
        assert "could not read unused" in shown.status
        assert shown.rows == before
        server.behave("")
        await shown.press("enter")
        assert "could not read" not in shown.status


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
        assert "asking ty about main…" in shown.status

        await shown.pilot.press("backspace")
        assert "no longer reading main" in shown.status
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
        assert "files changed since this was read: r reads it again" in shown.status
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
        assert "could not read start" in shown.status
        await shown.press("left")
        assert "files changed since" in shown.status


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
    async with opened(server) as shown:
        server.behave("die parse")
        await shown.read()
        await shown.read_ahead()
        await shown.press("right")
        assert "could not be read past" in shown.status
        server.behave("")
        await shown.press("r")
        await shown.read_ahead()
        assert shown.selected == "load"
        assert "could not be read past" not in shown.status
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
        assert "could not be read past: ty stopped before answering" in shown.status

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
    later = ["\n" + APP.replace("    save()", "    unused()")]

    def edited_once(*asked: Any, **how: Any) -> Any:
        # The Focus has been read by now, and what was opened in it has not.
        if later:
            server.write("app.py", later.pop())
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
        assert "files of the checkout changed while they were read" in shown.status
        assert shown.rows == before


@pytest.mark.asyncio
async def test_the_first_map_is_read_again_where_it_failed(server: CodeServer) -> None:
    async with opened(server) as shown:
        server.behave("die start")
        await shown.read()
        assert "could not read app.py:10" in shown.status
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
        assert shown.status.startswith("load was not opened")
        assert "files changed since this was read" in shown.status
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
        assert "could not read start: KeyError: 'lost'" in shown.status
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

        # Past the last entry it scrolls on to what is said under the map, as
        # far as the selection stays in view.
        await shown.press(*["down"] * 20)
        assert "not shown" in shown.text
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

    def __init__(self, server: CodeServer) -> None:
        super().__init__()
        self.reader = server.reader()

    @override
    def compose(self) -> ComposeResult:
        with Horizontal():
            yield Input(id="beside")
            yield FunctionMapView(self.reader, Path("app.py"), 10)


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


# --- The command ---------------------------------------------------------------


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


def test_only_an_opened_map_loads_textual(server: CodeServer) -> None:
    program = (
        "import sys; from dashpot.cli import main; "
        "main(['map', 'app.py:10', '--print', *sys.argv[1:]]); "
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
            Step(("CALLERS", "[start]", "not shown", "Quit"), "\x1b[D"),
            Step(("[main]",), "z"),
            Step(("save",), "Q"),
        ],
        cwd=server.root,
        environment=environment,
    )

    server.assert_nothing_is_left()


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
    assert "app.quit and map.go-in are both q in Function Map" in problems[0]

    app = MapApp(
        server.reader(),
        Path("app.py"),
        10,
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

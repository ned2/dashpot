"""What is over and under a map: its title row, its strip, and the information screen."""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from dataclasses import replace
from pathlib import Path
from typing import override

import pytest
from textual.app import App, ComposeResult
from textual.widgets import Input

from app_harness import await_screen, current
from code_server import CodeServer
from dashpot.codeflow.channel import send_place
from dashpot.codeflow.entries import notes_below
from dashpot.codeflow.import_map import ImportMap, Imports
from dashpot.codeflow.model import CodeMapError
from dashpot.codeflow.outline import LEFT_OUT, NO_MAP
from dashpot.ui.file_functions import FileFunctionsView
from dashpot.ui.function_map import FunctionMapView
from dashpot.ui.import_map import ImportMapView
from dashpot.ui.information_screen import InformationScreen
from dashpot.ui.key_settings import check_key_overrides
from dashpot.ui.map_app import MapApp
from dashpot.ui.map_marks import FUNCTION_MARKS, IMPORT_MARKS, MarkGroup
from dashpot.ui.map_strip import MapStrip
from dashpot.ui.map_title import Heading, MapTitle, Said
from helpers import information_text
from test_codeflow_picture import told
from test_ui_code_map import DOUBT, FILES, FOUND, Reads, Shown, opened

pytestmark = pytest.mark.usefixtures("runtime_directory")

LONG = "1093-show-what-the-code-map-says-in-a-fixed-strip"
IMPORTS = "◆ unimported here  ← imports [it]  → [it] imports  ↔ both  ! partly read"
NO_CALL = "┄ not a call, or only possible"
LEADS_ON = f"{FUNCTION_MARKS.in_title[1].symbol} leads on"
FUNCTIONS = f"{NO_CALL}  {LEADS_ON}  ↺ already on the way"
# What was not found is long enough to go over any terminal.
FAILURE = "the tool said why: " + "a reason, " * 40 + "the end"


class Alone(App[None]):
    """A title row and nothing else."""

    def __init__(self, title: MapTitle) -> None:
        super().__init__()
        self.title_row = title

    @override
    def compose(self) -> ComposeResult:
        yield self.title_row


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[CodeServer]:
    (tmp_path / "project").mkdir()
    found = CodeServer(tmp_path / "project", monkeypatch)
    yield found
    if found.pids:
        # Whatever a test did, closing its map left nothing behind.
        found.assert_nothing_is_left()


@pytest.fixture
def reads() -> Generator[Reads]:
    found = Reads()
    yield found
    # No thread is left waiting by a test that failed.
    found.may_end.set()


# --- The row by itself -----------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("group", "width", "told"),
    [
        (IMPORT_MARKS, 170, IMPORTS),
        (IMPORT_MARKS, 120, IMPORTS),
        # A name of 24 columns, and two blanks before all five.
        (IMPORT_MARKS, 100, IMPORTS),
        (IMPORT_MARKS, 99, IMPORTS.partition("  !")[0]),
        (IMPORT_MARKS, 85, IMPORTS.partition("  !")[0]),
        (IMPORT_MARKS, 84, IMPORTS.partition("  ↔")[0]),
        (IMPORT_MARKS, 77, IMPORTS.partition("  ↔")[0]),
        (IMPORT_MARKS, 76, "◆ unimported here"),
        (IMPORT_MARKS, 45, "◆ unimported here"),
        (IMPORT_MARKS, 40, ""),
        (FUNCTION_MARKS, 120, FUNCTIONS),
        (FUNCTION_MARKS, 80, f"{NO_CALL}  {LEADS_ON}"),
        (FUNCTION_MARKS, 62, NO_CALL),
        (FUNCTION_MARKS, 50, ""),
    ],
)
async def test_a_narrow_row_cuts_the_name_and_then_leaves_out_whole_marks(
    group: MarkGroup, width: int, told: str
) -> None:
    title = MapTitle(LONG, group.in_title)
    async with Alone(title).run_test(size=(width, 5)) as pilot:
        await pilot.pause()
        assert title.region.height == 1
        room = width - 2
        left = room - (len(told) + 2 if told else 0)
        cut = LONG if len(LONG) <= left else f"{LONG[: left - 1]}…"
        assert title.text == cut + " " * (room - len(cut) - len(told)) + told


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("width", "last"), [(83, "! partly read"), (82, "↔ both"), (60, "→ [it] imports")]
)
async def test_a_short_name_leaves_the_marks_more_room(width: int, last: str) -> None:
    title = MapTitle("dashpot", IMPORT_MARKS.in_title)
    async with Alone(title).run_test(size=(width, 5)):
        assert title.text.startswith("dashpot  ")
        assert title.text.endswith(last)


@pytest.mark.asyncio
async def test_a_mark_has_the_colour_it_has_on_the_map() -> None:
    title = MapTitle("dashpot", IMPORT_MARKS.in_title)
    async with Alone(title).run_test(size=(120, 5)):
        styles = {
            segment.text.strip(): segment.style for segment in title.render_line(0)
        }
        by, to = styles["←"], styles["→"]
        assert by is not None and to is not None
        assert by.color != to.color
        selected = styles["[it]"]
        assert selected is not None and selected.reverse


@pytest.mark.asyncio
async def test_a_message_takes_the_place_of_the_marks_and_says_where_it_goes_on() -> (
    None
):
    title = MapTitle(LONG, IMPORT_MARKS.in_title)
    async with Alone(title).run_test(size=(80, 5)) as pilot:
        title.say(Said("nothing to go back to"))
        assert title.text == f"{LONG}        nothing to go back to"
        title.say(Said(FAILURE, "failure"))
        assert title.text.startswith(f"{LONG[:23]}…  the tool said why")
        assert title.text.endswith("… · ? has all of it")
        assert len(title.text) == 78
        # What is under way says no more on the information screen.
        title.say(Said(FAILURE, "under way"))
        assert title.text.endswith("…")
        # Where there is hardly room, the key alone.
        title.say(Said(FAILURE))
        await pilot.resize_terminal(40, 5)
        await pilot.pause()
        assert title.text.endswith("… ?")
        assert len(title.text) == 38
        title.say(None)
        assert "the tool" not in title.text


@pytest.mark.asyncio
async def test_what_stands_is_no_message_and_covered_columns_are_kept_clear() -> None:
    title = MapTitle("dashpot", IMPORT_MARKS.in_title)
    async with Alone(title).run_test(size=(120, 5)) as pilot:
        title.head(Heading("dashpot", standing="the checkout is gone", covered=30))
        await pilot.pause()
        # The strip says it, and so a key cannot take it away.
        assert "◆ unimported here" in title.text
        assert "gone" not in title.text
        assert len(title.text.rstrip()) <= 88
        title.say(Said("nothing to go back to"))
        assert title.text.endswith("  nothing to go back to")
        title.say(None)
        title.head(Heading("dashpot", shows_marks=False))
        await pilot.pause()
        assert title.text == f"{'dashpot':<118}"


@pytest.mark.asyncio
@pytest.mark.parametrize("width", [30, 80, 170])
async def test_what_is_typed_has_room_beside_the_name_and_its_count(width: int) -> None:
    field = Input(compact=True)
    title = MapTitle(LONG, IMPORT_MARKS.in_title, field)
    async with Alone(title).run_test(size=(width, 5)) as pilot:
        title.show_field("1 of 13 · 10 tests match")
        await pilot.pause()
        assert title.is_typing
        assert title.region.height == 1
        assert field.region.height == 1
        assert field.region.width >= (width - 2) // 4
        name = title.text[: field.region.x - 1]
        count = title.text[field.region.right - 1 :]
        assert name.strip() == (f"{LONG[:23]}…" if width > 30 else f"{LONG[:8]}…")
        assert count.strip() == (
            "1 of 13 · 10 tests match" if width > 30 else "1 of 13…"
        )
        # Nothing that is said is under the field.
        assert not title.text[len(name) : field.region.right - 1].strip()
        title.hide_field()
        await pilot.pause()
        assert not field.display


# --- On a map --------------------------------------------------------------------


async def informed(shown: Shown) -> str:
    """All that the information screen says, as ``?`` opens it."""
    await shown.pilot.press("question_mark")
    return information_text(await await_screen(shown.app, InformationScreen))


async def closed(shown: Shown, key: str = "question_mark") -> None:
    await shown.pilot.press(key)
    await shown.until(lambda: len(shown.app.screen_stack) == 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(170, 48), (120, 40), (100, 30), (80, 24)])
async def test_nothing_that_is_said_or_typed_changes_the_size_of_the_map(
    server: CodeServer, reads: Reads, size: tuple[int, int]
) -> None:
    async with opened(server, reads, "app.py", size=size) as shown:
        sizes = dict[str, set[object]]()

        def look() -> None:
            step = shown.step
            title = step.title
            assert (title.region.y, title.region.height) == (0, 1)
            strip = step.query_one(MapStrip)
            # On the three rows over the key bar, whatever the step.
            assert (strip.region.y, strip.region.height) == (size[1] - 4, 3)
            assert strip.region.width == size[0]
            held = sizes.setdefault(type(step).__name__, set())
            held.add((step.keys.region.y, step.keys.region.height))

        async def press(*keys: str) -> None:
            for key in keys:
                await shown.press(key)
                look()

        def fail() -> None:
            shown.step.say(FAILURE, is_failure=True)

        await shown.at(ImportMapView)
        await press("left", "right", "l", "l", "slash", "z", "q", "escape")
        fail()
        await shown.rest()
        look()
        assert shown.title.endswith(" ?") or shown.title.endswith("? has all of it")
        await shown.choose("app.py")
        await press("enter")
        await shown.at(FileFunctionsView)
        await press("down", "l", "l")
        fail()
        await shown.rest()
        look()
        await press("up", "enter")
        await shown.at(FunctionMapView)
        await press("right", "left", "slash", "s", "escape", "l", "l")
        fail()
        await shown.rest()
        look()
        assert {name: len(held) for name, held in sizes.items()} == {
            "ImportMapView": 1,
            "FileFunctionsView": 1,
            "FunctionMapView": 1,
        }


@pytest.mark.asyncio
async def test_the_marks_stay_hidden_over_every_step_until_the_key_comes_again(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        assert shown.title.endswith("! partly read")
        await shown.press("l")
        assert shown.title.strip() == "project"
        # A message still comes, and gives way to none of them.
        await shown.press("backspace")
        assert shown.title.endswith("nothing to go back to")
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        await shown.press("enter")
        await shown.at(FunctionMapView)
        assert shown.title.strip() == "project"
        await shown.press("l")
        assert shown.title.endswith("↺ already on the way")
        await shown.press("backspace", "backspace")
        await shown.at(ImportMapView)
        assert shown.title.endswith("! partly read")


@pytest.mark.asyncio
async def test_what_the_keys_are_set_to_is_what_works_and_what_is_said(
    server: CodeServer, reads: Reads
) -> None:
    keys = check_key_overrides(
        {"map.show-marks": "k", "app.legend": "f1"}, Path("config.toml")
    )
    async with opened(
        server,
        reads,
        "app.py",
        size=(80, 24),
        host=lambda one: MapApp(one, effective_keys=keys),
    ) as shown:
        await shown.at(ImportMapView)
        await shown.press("l")
        assert "◆" in shown.title
        await shown.press("k")
        assert "◆" not in shown.title
        shown.step.say(FAILURE)
        await shown.rest()
        assert shown.title.endswith("F1 has all of it")
        await shown.press("question_mark")
        assert len(shown.app.screen_stack) == 1
        await shown.pilot.press("f1")
        told = information_text(await await_screen(shown.app, InformationScreen))
        assert "k show what the marks mean in the title row, or no more" in told
        await closed(shown, "f1")


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["pagedown", "tab", "slash", "down", "l", "z"])
async def test_any_key_is_done_with_what_was_said_in_every_step(
    server: CodeServer, reads: Reads, key: str
) -> None:
    async with opened(server, reads, "app.py") as shown:

        async def look() -> None:
            shown.step.say(FAILURE, is_failure=True)
            await shown.rest()
            assert shown.title.endswith("? has all of it")
            await shown.press(key)
            assert shown.step.message is None
            await shown.press("escape")

        await shown.at(ImportMapView)
        await look()
        await shown.choose("app.py")
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        await look()
        await shown.press("enter")
        await shown.at(FunctionMapView)
        await shown.until(lambda: shown.step.message is None)
        await look()


@pytest.mark.asyncio
async def test_leaving_the_list_is_done_with_what_was_said_too(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("c", "tab", "v")
        assert shown.title.endswith("no line is known for this import")
        await shown.press("escape")
        assert shown.step.message is None


@pytest.mark.asyncio
async def test_what_was_said_of_a_step_is_not_said_as_it_is_gone_back_to(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        await shown.press("v")
        assert "in an editor" in shown.title
        # Without a key, as from an editor.
        assert await asyncio.to_thread(send_place, server.root, Path("lib.py"), 1)
        await shown.at(FunctionMapView)
        await shown.press("v")
        assert "in an editor" in shown.title
        await shown.press("m", "backspace")
        await shown.at(FunctionMapView)
        assert "in an editor" not in shown.title
        await shown.press("backspace")
        await shown.at(FileFunctionsView)
        assert "in an editor" not in shown.title


# --- The strip -------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("size", "imports", "function"),
    [
        ((170, 48), 43, 29),
        ((120, 40), 35, 24),
        ((100, 30), 25, 16),
        ((80, 24), 19, 10),
        ((80, 12), 7, 7),
        ((60, 12), 7, 7),
        # One row less for the map, and the strip gives it two.
        ((80, 10), 7, 7),
    ],
)
async def test_the_map_has_all_the_rows_that_the_strip_leaves_it(
    server: CodeServer,
    reads: Reads,
    size: tuple[int, int],
    imports: int,
    function: int,
) -> None:
    async with opened(server, reads, "app.py", size=size) as shown:
        await shown.at(ImportMapView)
        assert len(shown.rows) == imports
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        assert len(shown.rows) == imports
        await shown.press("enter")
        await shown.at(FunctionMapView)
        assert len(shown.rows) == function


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(170, 48), (100, 30), (80, 24), (60, 12), (60, 9)])
async def test_the_number_in_doubt_is_in_view_at_every_size(
    server: CodeServer, reads: Reads, size: tuple[int, int]
) -> None:
    server.write("bad.py", "start(\n")
    async with opened(server, reads, "app.py", size=size) as shown:
        await shown.at(ImportMapView)
        place = "all" if size[0] < 76 else "In doubt"
        said = "3 in doubt" if size[0] < 76 else "none here · 3 on the map"
        # With the words for the marks and without, and whatever is selected.
        for key in ("l", "right", "l"):
            await shown.press(key)
            assert shown.strip[place].startswith(said)
        await shown.choose("app.py")
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        await shown.press("down", "enter")
        await shown.at(FunctionMapView)
        assert isinstance(shown.step, FunctionMapView)
        position = shown.step._position
        assert position is not None
        position.found = replace(
            position.found, unresolved=18, unread=(Path("bad.py"),)
        )
        shown.step._show()
        for key in ("l", "left"):
            await shown.press(key)
            # Two kinds do not fit here, so it is one number in every width.
            assert shown.strip[place].startswith("19 in doubt")


@pytest.mark.asyncio
async def test_nothing_is_none_that_was_not_read_or_is_left_out(
    server: CodeServer, reads: Reads
) -> None:
    reads.may_end.clear()
    async with opened(server, reads, "core/y.py") as shown:
        unread = ("Imported by", "Imports", "Left out", "In doubt", "Notes")
        assert shown.strip == {
            "Path": "core/y.py",
            **dict.fromkeys(unread, "reading…"),
        }
        reads.found = CodeMapError("it broke")
        reads.may_end.set()
        await shown.until(lambda: "it broke" in shown.message)
        assert {shown.strip[one] for one in unread} == {"not known"}

        reads.found = FOUND
        await shown.press("r")
        await shown.until(lambda: shown.strip["Imports"] == "none")
        # Of a file that was not read in full, no import is known to be all.
        await shown.choose("alone.py")
        assert shown.strip["Imports"] == "not known"
        assert shown.strip["Imported by"] == "none"
        assert shown.strip["In doubt"] == "1 here · 3 on the map"
        # A test imports it, and no test is on the map.
        await shown.choose("app.py")
        assert shown.strip["Imported by"] == "none · 1 test left out"
        await shown.press("t")
        await shown.choose("app.py")
        assert shown.strip["Imported by"] == "1 file"


@pytest.mark.asyncio
async def test_all_that_was_said_under_a_function_is_counted_and_in_full_on_one_key(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py", 10, size=(170, 48)) as shown:
        await shown.at(FunctionMapView)
        step = shown.step
        assert isinstance(step, FunctionMapView)
        await shown.until(lambda: not step._is_reading_ahead and step.message is None)
        position = step._position
        assert position is not None
        # As much as a map can have to say, over a real one.
        every = told()
        position.found = found = replace(
            position.found,
            incoming=(
                *position.found.incoming,
                *(one for one in every.incoming if one.kind == "possible"),
            ),
            checked=every.checked,
            possibly_overridden_by=every.possibly_overridden_by,
            unresolved=every.unresolved,
            unresolved_names=every.unresolved_names,
            unread=every.unread,
            listing_warnings=every.listing_warnings,
        )
        step._show()
        await shown.rest()

        assert shown.strip == {
            "Path": "app.py:9",
            "Used by": "1 · 1 possible",
            "Uses": "1 · 5 not resolved",
            "Left out": "some uses · press ?",
            "In doubt": "9 in doubt · ?",
            "Notes": "2 · press ?",
        }
        for line in notes_below(found):
            assert line.split(": ")[0] not in shown.text
        said = await informed(shown)
        for line in notes_below(found):
            for one in line.removeprefix("not shown: ").split("; "):
                assert one in said


@pytest.mark.asyncio
async def test_what_is_in_doubt_of_a_file_that_is_not_drawn_is_counted_too(
    server: CodeServer, reads: Reads
) -> None:
    test = Path("tests/test_app.py")
    imports = Imports(FILES, unread=frozenset({test}))
    reads.found = ImportMap(imports, tests=frozenset({test}))
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        assert shown.strip["In doubt"] == "none here · 1 in all"
        told = await informed(shown)
        assert f"{test} (not on the map): not all it imports could be read" in told
        await closed(shown)
        await shown.press("t")
        assert shown.strip["In doubt"] == "none here · 1 on the map"
        # So is that of a file that is not marked.
        await shown.choose("lib.py")
        await shown.press("f")
        assert shown.strip["In doubt"] == "none here · 1 in all"


@pytest.mark.asyncio
async def test_what_a_file_defines_says_that_some_names_are_not_listed(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        assert shown.strip == {
            "Path": "app.py:4",
            "Kind": "function",
            "": "",
            "Left out": "some names · press ?",
            "In doubt": "none found",
            "Notes": "none",
        }
        assert LEFT_OUT not in shown.text
        said = await informed(shown)
        assert LEFT_OUT in said
        assert NO_MAP in said


@pytest.mark.asyncio
async def test_what_a_filter_hides_past_an_opened_entry_is_counted_and_told(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py", 4, size=(170, 48)) as shown:
        await shown.at(FunctionMapView)
        await shown.press("right", "up", "right")
        assert shown.selected == "load"
        # Of the two that ``main`` uses it keeps one, and nothing that one uses.
        await shown.press("slash", *"start", "enter")
        assert shown.strip["Left out"] == "2 by filter · Esc · some uses"
        said = await informed(shown)
        assert "2 by the filter: what has no “start” in its name or path" in said
        assert "start (app.py:9): 1 hidden by the filter" in said


# --- The information screen ------------------------------------------------------


@pytest.mark.asyncio
async def test_all_that_is_known_of_the_imports_is_on_one_key(
    server: CodeServer, reads: Reads
) -> None:
    held = ImportMap(
        Imports(
            FILES,
            unread=frozenset({Path("alone.py")}),
            unlisted=frozenset({Path("made/app_pb.py")}),
            notes=("what holds always", "what was guessed"),
            doubts={Path("lib.py"): (DOUBT,), Path("core/y.py"): ("one", "two")},
            always=("what holds always",),
        ),
        tests=frozenset({Path("tests/test_app.py")}),
    )
    reads.found = held
    async with opened(server, reads, "lib.py", size=(80, 24)) as shown:
        await shown.at(ImportMapView)
        before = shown.rows
        told = await informed(shown)
        lines = told.splitlines()
        assert lines[:2] == ["Code Map", "THIS MAP"]
        assert f"Path {server.root}" in told
        left, doubt, notes, marks = (
            lines.index(one) for one in ("Left out", "In doubt", "Notes", "MARKS")
        )
        assert any("1 test file" in one for one in lines[left:doubt])
        assert any("made/app_pb.py" in one for one in lines[left:doubt])
        # Those of the selection come first, and each is by the file it is of.
        assert lines[doubt + 1] == f"· lib.py: {DOUBT}"
        assert "· alone.py: not all it imports could be read" in lines[doubt:notes]
        assert {"· core/y.py: one", "· core/y.py: two"} <= {*lines[doubt:notes]}
        assert lines[notes + 1 : marks] == ["· what was guessed"]
        # What every such map has is no remark on this one.
        assert lines[lines.index("What it can never see") + 1] == "· what holds always"
        # The strip counts all of it.
        assert shown.strip == {
            "Path": "lib.py",
            "Imported by": "1 file",
            "Imports": "none",
            "Left out": "1 test file · 1 not drawn",
            "In doubt": "1 here · 3 on the map",
            "Notes": "1 · press ?",
        }
        assert lines[marks + 1] == "On the map of imports"
        for mark in (*IMPORT_MARKS.marks, *FUNCTION_MARKS.marks):
            assert f"{mark.symbol} {mark.meaning}" in lines
        assert "/ find a file or directory by a part of its path" in lines
        assert "on the whole screen" in lines

        await closed(shown)
        assert shown.rows == before
        assert shown.app.focused is shown.step.keys
        await informed(shown)
        await closed(shown, "escape")


@pytest.mark.asyncio
async def test_a_message_is_whole_there_and_first_and_stays_as_it_closes(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py", size=(80, 24)) as shown:
        await shown.at(ImportMapView)
        reads.found = CodeMapError(FAILURE)
        await shown.press("r")
        await shown.until(lambda: "has all of it" in shown.title)
        told = (await informed(shown)).splitlines()
        assert told[1] == "WHAT WENT WRONG"
        assert FAILURE in told[2]
        await closed(shown)
        assert "has all of it" in shown.title
        # Any other key is done with it.
        await shown.press("right")
        assert "◆ unimported here" in shown.title
        assert "WHAT WENT WRONG" not in await informed(shown)


@pytest.mark.asyncio
async def test_why_there_is_no_map_is_whole_there_too(
    server: CodeServer, reads: Reads
) -> None:
    reads.found = CodeMapError(FAILURE)
    async with opened(server, reads, size=(80, 24)) as shown:
        await shown.until(lambda: FAILURE in shown.message)
        told = await informed(shown)
        assert told.splitlines()[1] == "WHAT WENT WRONG"
        assert FAILURE in told
        assert "nothing is known of it before it is read" in told


@pytest.mark.asyncio
async def test_what_is_being_read_is_said_there_and_goes_on_behind_it(
    server: CodeServer, reads: Reads
) -> None:
    reads.may_end.clear()
    async with opened(server, reads, "app.py") as shown:
        await shown.until(lambda: "reading" in shown.title)
        told = (await informed(shown)).splitlines()
        assert told[1] == "BEING READ"
        assert "nothing is known of it before it is read" in told[-1] + "\n".join(told)
        reads.may_end.set()
        await closed(shown)
        await shown.at(ImportMapView)


@pytest.mark.asyncio
async def test_each_step_has_its_own_and_its_marks_first(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("enter")
        await shown.at(FileFunctionsView)
        told = (await informed(shown)).splitlines()
        marks = told.index("MARKS")
        assert told[marks + 1].startswith("On the lists of what a file defines")
        assert told[told.index("Left out") + 1] != "· nothing"
        await closed(shown)

        await shown.press("down", "enter")
        await shown.at(FunctionMapView)
        told = (await informed(shown)).splitlines()
        assert told[told.index("MARKS") + 1] == "On the map of a function"
        await closed(shown)
        # What is read ahead goes on behind it.
        await shown.until(lambda: "asking" not in shown.message)
        await shown.press("slash", "s", "enter")
        told = (await informed(shown)).splitlines()
        assert any("“s”" in one for one in told[told.index("Left out") :])


@pytest.mark.asyncio
async def test_it_has_what_an_opened_map_could_not_tell_and_no_raw_control_character(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py", 4, size=(200, 48)) as shown:
        await shown.at(FunctionMapView)
        await shown.until(lambda: shown.step.message is None)
        await shown.press("right", "right")
        told = await informed(shown)
        # No row of the map has it, as the next column has no room under it.
        assert "ty found none here, types aside" not in shown.text
        about = [one for one in told.splitlines() if "ty found none here" in one]
        assert any(one.startswith("· save (lib.py:5): ") for one in about), told
        await closed(shown)

        await shown.press("slash")
        shown.step.query_one(Input).insert_text_at_cursor("a\x1b[31m")
        await shown.rest()
        await shown.press("enter")
        told = await informed(shown)
        assert "has no “a" in told
        assert "\x1b" not in told


@pytest.mark.asyncio
async def test_a_place_that_is_sent_changes_no_map_under_it(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await informed(shown)
        with pytest.raises(CodeMapError, match="shows something else over the map"):
            await asyncio.to_thread(send_place, server.root, Path("lib.py"), 1)
        await closed(shown)
        assert shown.step.message is None
        assert await asyncio.to_thread(send_place, server.root, Path("lib.py"), 1)
        await shown.at(FunctionMapView)


@pytest.mark.asyncio
async def test_why_there_was_no_function_goes_as_it_is_asked_for_again(
    server: CodeServer, reads: Reads
) -> None:
    server.behave("die")
    async with opened(server, reads, "app.py", 10) as shown:
        await shown.until(lambda: bool(shown.step.problem))
        server.behave("silent")
        await shown.press("enter")
        assert "asking" in shown.title
        assert not shown.step.problem
        server.behave("")


@pytest.mark.asyncio
async def test_its_key_is_text_where_something_is_typed(
    server: CodeServer, reads: Reads
) -> None:
    async with opened(server, reads, "app.py") as shown:
        await shown.at(ImportMapView)
        await shown.press("slash", "question_mark", "l")
        assert shown.step.query_one(Input).value == "?l"
        await shown.press("escape", "enter")
        await shown.at(FileFunctionsView)
        await shown.press("enter")
        await shown.at(FunctionMapView)
        await shown.press("slash", "question_mark", "l")
        assert shown.step.query_one(Input).value == "?l"
        assert len(shown.app.screen_stack) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("theme", ["textual-light", "textual-dark", "ansi-light"])
async def test_it_is_drawn_whole_in_any_theme(
    server: CodeServer, reads: Reads, theme: str
) -> None:
    async with opened(server, reads, "app.py", size=(80, 24)) as shown:
        if theme not in shown.app.available_themes:
            pytest.skip("this Textual has no such theme")
        shown.app.theme = theme
        await shown.at(ImportMapView)
        await informed(shown)
        screen = current(shown.app, InformationScreen)
        held = screen.query_one("#information")
        # It scrolls, and nothing of it is wider than it is.
        assert held.max_scroll_y > 0
        assert held.max_scroll_x == 0
        assert held.region.right <= 80 and held.region.bottom <= 24

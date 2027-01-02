"""The strip under a Code Map by itself: where its values stand, and what gives way."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from typing import override

import pytest
from textual.app import App, ComposeResult
from textual.pilot import Pilot

from dashpot.ui.map_strip import (
    Doubts,
    Fact,
    MapStrip,
    Pair,
    Whole,
    count_or,
    fitted,
    place,
    told,
)
from strip_reader import strip_rows, strip_values

SELECTED = (
    place("Path", "src/dashpot/observation/"),
    told("Imported by", "24 files"),
    told("Imports", "26 files"),
)
WHOLE = Whole(
    (Fact("244 test files", "t"),),
    Doubts(4, (Fact("none here"), Fact("4 on the map"))),
    notes=1,
)


class StripApp(App[None]):
    @override
    def compose(self) -> ComposeResult:
        yield MapStrip()


@asynccontextmanager
async def strip_in(
    width: int, selected: Sequence[Pair] = SELECTED, whole: Whole | str = WHOLE
) -> AsyncGenerator[tuple[MapStrip, Pilot[None]]]:
    app = StripApp()
    async with app.run_test(size=(width, 5)) as pilot:
        strip = app.query_one(MapStrip)
        strip.tell(selected, whole)
        await pilot.pause()
        yield strip, pilot


@pytest.mark.asyncio
@pytest.mark.parametrize(("width", "right"), [(170, 129), (120, 79), (100, 59)])
async def test_each_key_and_each_value_has_its_column(width: int, right: int) -> None:
    async with strip_in(width) as (strip, _):
        rows = strip_rows(strip)
    keys = ("Path         src", "Imported by  24", "Imports      26")
    others = ("Left out  244 test files · t", "In doubt  none here · 4", "Notes     1")
    assert [row.index(key) for row, key in zip(rows, keys, strict=True)] == [1] * 3
    assert [row.index(key) for row, key in zip(rows, others, strict=True)] == (
        [right] * 3
    )
    assert rows[2].rstrip().endswith("Notes     1 · press ?")


@pytest.mark.asyncio
@pytest.mark.parametrize(("width", "right"), [(99, 62), (80, 43), (76, 39)])
async def test_the_right_block_is_narrower_under_a_hundred_columns(
    width: int, right: int
) -> None:
    async with strip_in(width) as (strip, _):
        rows = strip_rows(strip)
        values = strip_values(strip)
    assert [
        row.index(key)
        for row, key in zip(rows, ("Left out", "In doubt", "Notes"), strict=True)
    ] == [right] * 3
    assert values == {
        "Path": "src/dashpot/observation/",
        "Imported by": "24 files",
        "Imports": "26 files",
        "Left out": "244 test files · t",
        "In doubt": "none here · 4 on the map",
        "Notes": "1 · press ?",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("width", [75, 60])
async def test_a_narrow_strip_has_one_value_for_the_whole_map(width: int) -> None:
    async with strip_in(width) as (strip, _):
        assert strip_values(strip) == {
            "Path": "src/dashpot/observation/",
            "Imported by": "24 files",
            "Imports": "26 files",
            "all": "4 in doubt · 1 note · ?",
        }
        strip.tell(SELECTED, Whole((), Doubts()))
        assert strip_values(strip)["all"] == "no doubt found · ?"
        strip.tell(SELECTED, "reading…")
        assert strip_values(strip)["all"] == "reading…"


@pytest.mark.asyncio
@pytest.mark.parametrize("width", [120, 80, 60])
async def test_one_row_has_the_path_and_what_is_in_doubt(width: int) -> None:
    async with strip_in(width) as (strip, pilot):
        strip.add_class("-one-row")
        await pilot.pause()
        assert strip.size.height == 1
        values = strip_values(strip)
    assert values.keys() == {"Path", "all"}
    assert values["all"] == "4 in doubt · 1 note · ?"
    assert values["Path"].endswith("observation/")


@pytest.mark.asyncio
async def test_nothing_is_said_to_be_none_before_the_map_is_read() -> None:
    unknown = (
        place("Path", ""),
        told("Imported by", "reading…"),
        told("Imports", "reading…"),
    )
    async with strip_in(120, unknown, "reading…") as (strip, _):
        assert strip_values(strip) == {
            "Path": "-",
            "Imported by": "reading…",
            "Imports": "reading…",
            "Left out": "reading…",
            "In doubt": "reading…",
            "Notes": "reading…",
        }


@pytest.mark.asyncio
async def test_what_puts_the_whole_map_in_doubt_is_said_first() -> None:
    many = Doubts(149, (Fact("18 not resolved"), Fact("131 possible")))
    stale = Whole((Fact("some uses", "press ?"),), many, is_stale=True)
    async with strip_in(120, whole=stale) as (strip, _):
        # There is no room for each kind, and the number is never left out.
        assert strip_values(strip)["In doubt"] == "files changed · 149 in doubt"
        strip.tell(SELECTED, Whole((), Doubts(), is_stale=True))
        assert strip_values(strip)["In doubt"] == "files changed · r"
        strip.tell_gone(True)
        assert strip_values(strip)["In doubt"] == "checkout is gone"
        strip.tell(SELECTED, "not known")
        assert strip_values(strip)["In doubt"] == "checkout is gone"
        strip.tell_gone(False)
        assert strip_values(strip)["In doubt"] == "not known"


@pytest.mark.asyncio
async def test_the_number_in_doubt_is_in_view_in_the_narrowest_strip() -> None:
    huge = Whole((), Doubts(999, (Fact("999 possible"),)), 12, is_stale=True)
    async with strip_in(60, whole=huge) as (strip, _):
        assert strip_values(strip)["all"] == "changed · 999 in doubt · ?"
        strip.tell_gone(True)
        assert strip_values(strip)["all"] == "checkout gone · 999 in doubt"


@pytest.mark.asyncio
@pytest.mark.parametrize("width", [40, 30, 20, 1])
async def test_a_strip_with_next_to_no_room_has_the_number_first(width: int) -> None:
    async with strip_in(width) as (strip, pilot):
        strip.add_class("-one-row")
        await pilot.pause()
        (row,) = strip_rows(strip)
    assert len(row) <= width
    assert ("4 in doubt" in row) == (width > 1)


@pytest.mark.asyncio
async def test_a_path_is_cut_at_its_front() -> None:
    long = (place("Path", "src/dashpot/observation/some/way/down/issue_table.py:113"),)
    async with strip_in(80, long) as (strip, _):
        assert strip_values(strip)["Path"] == "…/down/issue_table.py:113"
        strip.tell((place("Path", f"{'long_name' * 9}.py:7"),), WHOLE)
        value = strip_values(strip)["Path"]
        assert value.startswith("…") and value.endswith("long_name.py:7")


@pytest.mark.asyncio
async def test_a_name_that_would_steer_the_terminal_is_made_safe() -> None:
    bad = (place("Path", "a\x1b[31m.py"), told("Kind", "\x1b[31m"))
    async with strip_in(120, bad) as (strip, _):
        assert "\x1b" not in "".join(strip_rows(strip))


FACTS = (Fact("7 deleted", "d"), Fact("2 files not read"), Fact("3 more kinds"))


@pytest.mark.parametrize(
    ("room", "said"),
    [
        (47, "7 deleted · d · 2 files not read · 3 more kinds"),
        (46, "7 deleted · 2 files not read · 3 more kinds"),
        (42, "7 deleted · 2 files not read + 1 more · ?"),
        (40, "7 deleted · 2 files not read + 1 more"),
        (30, "7 deleted + 2 more · ?"),
        (20, "7 deleted + 2 more"),
        (17, "7 deleted…"),
        (10, "7 deleted…"),
        (8, "7 delet…"),
    ],
)
def test_the_parts_that_fit_are_said_and_how_many_more_there_are(
    room: int, said: str
) -> None:
    assert fitted(FACTS, room, "?") == said


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("width", "said"),
    [(120, "18 not resolved · 131 possible"), (99, "149 in doubt · ?")],
)
async def test_doubts_that_do_not_all_fit_are_one_number(width: int, said: str) -> None:
    many = Doubts(149, (Fact("18 not resolved"), Fact("131 possible")))
    async with strip_in(width) as (strip, pilot):
        strip.tell(SELECTED, Whole((), many))
        await pilot.pause()
        assert strip_values(strip)["In doubt"] == said


def test_none_is_said_in_the_words_it_is_given() -> None:
    assert count_or(1, "file") == "1 file"
    assert count_or(2) == "2"
    assert count_or(0, "file") == "none"
    assert count_or(0, none="none found") == "none found"


@pytest.mark.parametrize(
    ("height", "rows"), [(48, 3), (11, 3), (10, 3), (9, 1), (5, 1)]
)
def test_the_strip_gives_way_where_the_map_would_have_fewer_than_six_rows(
    height: int, rows: int
) -> None:
    assert MapStrip.rows_in(height) == rows

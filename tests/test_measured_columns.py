"""A table shows its cells whole when Textual draws it before measuring them.

``DataTable`` measures new cells while idle, and a frame drawn before that
leaves lines in its caches that are cut to the old widths. Each test forces
that frame, which a loaded machine draws now and then.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Literal, Self, override

import pytest
from textual.app import App, ComposeResult
from textual.geometry import Region
from textual.pilot import Pilot
from textual.strip import Strip
from textual.widgets.data_table import RowKey

from dashpot.ui.focus_table import FocusCursorTable
from dashpot.ui.spread_table import SpreadTable
from helpers import settled, wait_until

type Rows = tuple[tuple[str, str, str], ...]
type Change = Literal["rows", "columns", "cells"]

SHORT: Rows = (("a", "b", "c"), ("d", "e", "f"))
LONG: Rows = (("a longer first", "a much longer second", "c"), ("d", "e", "f"))


class RecordingTable(FocusCursorTable[str]):
    """A list pane's table that records each frame drawn and each redraw asked for."""

    def __init__(self) -> None:
        super().__init__(id="table")
        self.frames: list[list[str]] = []
        self.redraws = 0
        self.measurements = 0

    # Nothing public says that Textual has measured the cells.
    @override
    def _update_dimensions(self, new_rows: Iterable[RowKey]) -> None:
        super()._update_dimensions(new_rows)
        self.measurements += 1

    @override
    def render_lines(self, crop: Region) -> list[Strip]:
        strips = super().render_lines(crop)
        if crop.size == self.size:
            self.frames.append([strip.text for strip in strips])
        return strips

    @override
    def refresh(
        self,
        *regions: Region,
        repaint: bool = True,
        layout: bool = False,
        recompose: bool = False,
    ) -> Self:
        self.redraws += 1
        return super().refresh(
            *regions, repaint=repaint, layout=layout, recompose=recompose
        )


class RecordingSpreadTable(RecordingTable, SpreadTable[str]):
    """The Issue table's kind, recorded the same way."""


TABLES = pytest.mark.parametrize("table_type", [RecordingTable, RecordingSpreadTable])
# The long rows fit the wide terminal, and scroll in the narrow one.
WIDTHS = pytest.mark.parametrize("width", [80, 24])


class TableApp(App[None]):
    def __init__(self, table: RecordingTable) -> None:
        super().__init__()
        self.table = table

    @override
    def compose(self) -> ComposeResult:
        yield self.table


def load(table: RecordingTable, rows: Rows, *, columns: bool) -> None:
    """Rebuild the table as a pane does, its columns too when they are redeclared."""
    table.clear(columns=columns)
    if columns:
        for label in ("A", "B", "C"):
            table.add_column(label, key=label)
    for index, row in enumerate(rows):
        table.add_row(*row, key=str(index))


def apply(table: RecordingTable, rows: Rows, change: Change) -> None:
    if change != "cells":
        load(table, rows, columns=change == "columns")
        return
    for index, row in enumerate(rows):
        for label, value in zip(("A", "B", "C"), row, strict=True):
            table.update_cell(str(index), label, value, update_width=True)


async def after_measuring[T](
    pilot: Pilot[None], table: RecordingTable, read: Callable[[], T]
) -> T:
    """Read what holds once the cells changed just now have been measured."""
    measured = table.measurements
    await wait_until(lambda: table.measurements > measured)
    return await settled(pilot, read, "the measured table")


async def last_frame(
    table_type: type[RecordingTable],
    width: int,
    shown: Rows,
    change: Change,
    before_measuring: Callable[[RecordingTable], object],
) -> list[str]:
    """The last frame drawn after a change from the ``shown`` rows to long ones."""
    table = table_type()
    app = TableApp(table)
    async with app.run_test(size=(width, 6)) as pilot:
        load(table, shown, columns=True)
        await after_measuring(pilot, table, lambda: table.frames[-1:])
        apply(table, LONG, change)
        before_measuring(table)
        return await after_measuring(pilot, table, lambda: table.frames[-1])


def draw(table: RecordingTable) -> list[Strip]:
    """Draw the table now, as the compositor does for a frame."""
    return table.render_lines(Region(0, 0, *table.size))


@TABLES
@WIDTHS
@pytest.mark.parametrize("shown", [SHORT, LONG], ids=["short", "long"])
@pytest.mark.parametrize("change", ["rows", "columns", "cells"])
@pytest.mark.asyncio
async def test_a_frame_drawn_before_measuring_leaves_no_cell_cut(
    table_type: type[RecordingTable], width: int, shown: Rows, change: Change
) -> None:
    expected = await last_frame(table_type, width, shown, change, lambda table: None)
    assert "a longer first" in expected[1]

    assert await last_frame(table_type, width, shown, change, draw) == expected


@TABLES
@WIDTHS
@pytest.mark.asyncio
async def test_measuring_redraws_a_table_only_when_a_width_changed(
    table_type: type[RecordingTable], width: int
) -> None:
    table = table_type()
    app = TableApp(table)

    async def redraws_measuring(rows: Rows) -> int:
        load(table, rows, columns=False)
        table.redraws = 0
        return await after_measuring(pilot, table, lambda: table.redraws)

    async with app.run_test(size=(width, 6)) as pilot:
        load(table, LONG, columns=True)
        await after_measuring(pilot, table, lambda: table.frames[-1:])

        # The dashboard rebuilds a pane with the rows it already shows.
        assert await redraws_measuring(LONG) == 0
        longer = (("the longest first cell yet", *LONG[0][1:]), LONG[1])
        assert await redraws_measuring(longer) > 0

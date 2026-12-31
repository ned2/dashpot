"""A DataTable whose row cursor appears only while focused, with header help."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar, Literal, Self, cast, override

from rich.segment import Segment
from rich.style import Style
from rich.text import Text, TextType
from textual import events
from textual.geometry import Region
from textual.message import Message
from textual.reactive import reactive
from textual.strip import Strip
from textual.widgets import DataTable
from textual.widgets.data_table import CellType, ColumnKey, RowKey


def literal_cell[Cell](cell: Cell) -> Cell:
    """The cell as a list table holds it: a string as the ``Text`` that spells it.

    A ``DataTable`` reads a string cell as markup, and a cell can quote an
    Issue title or a path: a bracketed part would vanish, or end the dashboard
    where it reads as a closing tag. A cell that carries style is a ``Text``
    already and is kept as it is.
    """
    return cast("Cell", Text(cell)) if isinstance(cell, str) else cell


class FocusCursorTable(DataTable[CellType]):
    """Show the table cursor only while this table has focus.

    A string cell is shown as written, never read as markup, however it is
    set, so a pane need not know which of its cells quote outside text. The
    table holds it as the ``Text`` ``literal_cell`` makes of it.

    A column added with a ``tooltip`` explains itself to a mouse resting on
    its header; the tooltip follows the hovered header and clears over the
    body and on leaving, so the table never offers a stale one.
    """

    COMPONENT_CLASSES: ClassVar[set[str]] = DataTable.COMPONENT_CLASSES | {
        "datatable--related-activity"
    }
    # The rows related to the focused cursor and the columns that emphasise
    # them; a change repaints the table, and the watchers drop the cached
    # row renders the old emphasis was painted into. A related row's first
    # cell, the activity column every emphasising pane pins, takes the
    # emphasis background, so a relationship is marked on one small surface
    # rather than across the whole row.
    related_rows: reactive[frozenset[str]] = reactive(frozenset[str]())
    related_columns: reactive[frozenset[str]] = reactive(frozenset[str]())
    # Header tooltips by column key; created on first use rather than in
    # ``__init__``, whose long DataTable signature would have to be repeated.
    _header_tooltips: dict[ColumnKey, str] | None = None
    # The width of each column in the frame drawn last, before any frame none.
    _drawn_widths: tuple[int, ...] | None = None

    @dataclass(eq=False)
    class FocusChanged(Message):
        """Recompute relationships when the visible cursor changes focus."""

    @override
    def add_column(
        self,
        label: TextType,
        *,
        width: int | None = None,
        key: str | None = None,
        default: CellType | None = None,
        tooltip: str | None = None,
    ) -> ColumnKey:
        column_key = super().add_column(
            label, width=width, key=key, default=literal_cell(default)
        )
        if tooltip is not None:
            if self._header_tooltips is None:
                self._header_tooltips = {}
            self._header_tooltips[column_key] = tooltip
        return column_key

    @override
    def add_row(
        self,
        *cells: CellType,
        height: int | None = 1,
        key: str | None = None,
        label: TextType | None = None,
    ) -> RowKey:
        return super().add_row(
            *(literal_cell(cell) for cell in cells),
            height=height,
            key=key,
            label=literal_cell(label),
        )

    @override
    def update_cell(
        self,
        row_key: RowKey | str,
        column_key: ColumnKey | str,
        value: CellType,
        *,
        update_width: bool = False,
    ) -> None:
        super().update_cell(
            row_key, column_key, literal_cell(value), update_width=update_width
        )

    @override
    def clear(self, columns: bool = False) -> Self:
        super().clear(columns)
        if columns:
            self._header_tooltips = None
            self.tooltip = None
        return self

    # Textual measures new cells while idle, and a frame drawn before that
    # leaves lines in the table's caches at the old widths. ``DataTable`` can
    # keep showing those lines, cut to the old widths, once the columns are wider
    # (https://github.com/Textualize/textual/issues/6740). Remove these two
    # overrides once a Textual release fixes that. Textual has no public hook
    # that follows a measurement: ``on_idle`` here would run before
    # ``DataTable`` measures, and a watcher of ``virtual_size`` misses widths
    # that change while their total does not. So this one is private.
    @override
    def _update_dimensions(self, new_rows: Iterable[RowKey]) -> None:
        super()._update_dimensions(new_rows)
        if self._drawn_widths not in (None, self._column_widths()):
            self._clear_caches()
            self.refresh()

    @override
    def render_lines(self, crop: Region) -> list[Strip]:
        self._drawn_widths = self._column_widths()
        return super().render_lines(crop)

    def _column_widths(self) -> tuple[int, ...]:
        return tuple(column.get_render_width(self) for column in self.ordered_columns)

    # Textual runs ``DataTable._on_mouse_move`` and ``_on_leave`` by name on
    # their own class, so these handlers add to them rather than overriding
    # and calling them, which would run the base handlers twice.
    def on_mouse_move(self, event: events.MouseMove) -> None:
        # Textual resolves one tooltip per widget when its hover timer fires,
        # and the headers are painted rather than composed, so the table
        # reads the hovered column from the segment meta the header render
        # stamps and offers that column's tooltip as its own.
        self.tooltip = self.header_tooltip_at(event.style.meta)

    def on_leave(self, _: events.Leave) -> None:
        self.tooltip = None

    def header_tooltip_at(self, meta: Mapping[str, object]) -> str | None:
        """The tooltip of the header the mouse rests on, or nothing off a header."""
        if meta.get("row") != -1 or not self._header_tooltips:
            return None
        index = meta.get("column")
        if not isinstance(index, int) or not 0 <= index < len(self.ordered_columns):
            return None
        return self._header_tooltips.get(self.ordered_columns[index].key)

    def set_related_rows(self, keys: frozenset[str], columns: frozenset[str]) -> None:
        """Emphasize related rows without changing their values or selection."""
        self.related_rows, self.related_columns = keys, columns

    def watch_related_rows(self) -> None:
        self._clear_caches()

    def watch_related_columns(self) -> None:
        self._clear_caches()

    def is_related_row(self, row_index: int) -> bool:
        return (
            0 <= row_index < self.row_count
            and self.ordered_rows[row_index].key.value in self.related_rows
        )

    @override
    def _render_cell(
        self,
        row_index: int,
        column_index: int,
        base_style: Style,
        width: int,
        cursor: bool = False,
        hover: bool = False,
    ) -> list[list[Segment]]:
        if self.is_related_row(row_index) and column_index == 0:
            base_style += self.get_component_rich_style("datatable--related-activity")
        if (
            self.is_related_row(row_index)
            and 0 <= column_index < len(self.ordered_columns)
            and self.ordered_columns[column_index].key.value in self.related_columns
        ):
            base_style += Style(bold=True)
        return super()._render_cell(
            row_index, column_index, base_style, width, cursor, hover
        )

    @dataclass(eq=False)
    class RowBoundaryReached(Message):
        """Report a row move beyond this table so its screen may move focus."""

        table: FocusCursorTable[Any]
        step: Literal[-1, 1]

        @property
        @override
        def control(self) -> FocusCursorTable[Any]:
            return self.table

    @override
    def on_mount(self) -> None:
        self.show_cursor = self.has_focus

    # The row cursor is left where it was, as a stock DataTable leaves it: a
    # table cannot tell pane entry from the terminal handing focus back after
    # a window switch, and the user who switched windows never left the pane.
    def on_focus(self, _: events.Focus) -> None:
        self.show_cursor = True
        self.post_message(self.FocusChanged())

    def on_blur(self, _: events.Blur) -> None:
        self.show_cursor = False
        self.post_message(self.FocusChanged())

    @override
    def action_cursor_up(self) -> None:
        at_start = (
            self.show_cursor
            and self.cursor_type in {"cell", "row"}
            and (not self.row_count or self.cursor_row == 0)
        )
        if at_start:
            self.post_message(self.RowBoundaryReached(self, -1))
        else:
            super().action_cursor_up()

    @override
    def action_cursor_down(self) -> None:
        at_end = (
            self.show_cursor
            and self.cursor_type in {"cell", "row"}
            and (not self.row_count or self.cursor_row == self.row_count - 1)
        )
        if at_end:
            self.post_message(self.RowBoundaryReached(self, 1))
        else:
            super().action_cursor_down()

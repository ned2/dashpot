"""Drive the Issue table's submitted query, columns, rows, and selection.

The controller owns the Issue table's query state and rebuilds the table
from the accepted page. It drives a ``DataTable``, so it touches Textual,
but it is not a Screen: column headings for submitted ordering are pure.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

from rich.text import Text
from textual.content import Content
from textual.widgets import DataTable

from ..observation.issue_list import IssueListRow, IssueListSummary
from ..observation.list_result import ListResult
from ..queries.page_navigation import PageDetail, page_text
from ..queries.pages import QueryRequest
from .focus_table import literal_cell
from .glyphs import ACTIVITY_WIDTH
from .issue_cells import TableCell, cells_match
from .issue_table import (
    COLUMNS_BY_KEY,
    ColumnKey,
    IssueTable,
    IssueTableViewState,
    build_rows,
    column_header,
    column_specs,
    shown_columns,
)
from .key_actions import effective_keys_of
from .keyed_table import cursor_row_key, restore_selection
from .list_rows import column_help

if TYPE_CHECKING:
    from .app import IssuesPullRequestsScreen


def issue_column_label(
    name: ColumnKey, request: QueryRequest, *, orderable: bool
) -> Text:
    """Head a column with the submitted ordering when the source can order by it."""
    spec = COLUMNS_BY_KEY[name]
    if not orderable:
        return Text(spec.label)
    descending = (
        request.ordering.endswith(":desc")
        if request.ordering.startswith(name + ":")
        else None
    )
    return column_header(spec, descending)


class IssueTableController:
    """Own the Issue table's query state and rebuild its rows from the accepted page."""

    def __init__(self, screen: IssuesPullRequestsScreen) -> None:
        self.screen = screen
        self.issue_view = IssueTableViewState()
        self.selected_row_key: str | None = None
        self.rows_by_key: dict[str, IssueListRow] = {}

    @property
    def table(self) -> IssueTable:
        """The Issue table the controller drives."""
        return self.screen.issue_table()

    @staticmethod
    def table_columns(table: DataTable[TableCell]) -> tuple[ColumnKey, ...]:
        """The columns the table shows now: the chosen ones a conditional column may leave."""
        return tuple(cast(ColumnKey, str(key.value)) for key in table.columns)

    def show_table_columns(self, columns: tuple[ColumnKey, ...]) -> None:
        """Rebuild the table's columns when they differ from ``columns``."""
        table = self.table
        if columns == self.table_columns(table):
            return
        table.clear(columns=True)
        table.fixed_columns = 1
        for column in column_specs(columns):
            table.add_column(
                self.column_label(column.key),
                key=column.key,
                width=ACTIVITY_WIDTH if column.key == "agent_state" else None,
                spread_weight=column.spread_weight,
                tooltip=column_help(column, effective_keys_of(self.screen.app)),
            )

    def column_label(self, name: ColumnKey) -> Text:
        """Head a column for the submitted request and what its source can order."""
        queries = self.screen.dashpot.queries
        return issue_column_label(
            name,
            queries.navigation["issues"].request,
            orderable=queries.supports_sort("issues", name),
        )

    def update_sort_headers(self) -> None:
        """Re-head every column for the ordering the source last accepted."""
        table = self.table
        for key in table.columns:
            table.relabel_column(
                key, self.column_label(cast("ColumnKey", str(key.value)))
            )

    def apply_issue_columns(self, columns: tuple[ColumnKey, ...] | None) -> None:
        """Show the columns the editor chose; nothing changes on cancel or no change."""
        if columns is None or columns == self.issue_view.columns:
            return
        self.issue_view = self.issue_view.with_columns(columns)
        if self.screen.dashpot.store.has_observations:
            self.reconcile_rows()
            return
        self.show_table_columns(shown_columns(columns, ()))

    def update_page_summary(self) -> None:
        """Fit the Issue page summary to the dashboard's current layout."""
        navigation = self.screen.dashpot.queries.navigation["issues"]
        now = datetime.now(UTC)
        detail: PageDetail = (
            "compact" if self.screen.has_class("-compact") else "relative"
        )
        self.screen.issue_filter_bar.count.update(
            page_text(navigation, now, detail=detail)
        )
        # The summary carries a reader's age; the tooltip has room for the
        # observation itself. Both can carry a page error verbatim, and only
        # the summary's widget is told not to read a string as markup.
        self.screen.issue_filter_bar.count.tooltip = Content(
            page_text(navigation, now, detail="exact")
        )

    def update_loading(self) -> None:
        """Show the loading indicator in place of the table until its first page lands."""
        self.table.loading = self.screen.dashpot.queries.page_states["issues"].loading

    def reconcile_rows(self) -> ListResult[IssueListRow, IssueListSummary]:
        """Rebuild the table from the accepted page and return the query result."""
        app = self.screen.dashpot
        table = self.table
        self.update_loading()
        result = app.store.query_issues()
        self.update_page_summary()
        shown = shown_columns(self.issue_view.columns, result.rows)
        self.show_table_columns(shown)
        contexts, cells_by_key = build_rows(
            result, columns=shown, dark=app.current_theme.dark
        )
        # A rebuild clears the table's scroll offset and moves its cursor, so
        # a page with the rows already shown, in the order shown, only has
        # its changed cells replaced. Provider order can change with
        # identical row identities, so any other page is rebuilt and
        # keyed-table insertion history never becomes ordering; the cursor
        # returns to its Issue by key, else to the first row. A change of
        # shown columns rebuilds too: ``show_table_columns`` has already
        # cleared the rows with the columns, so no key matches.
        in_place = [str(row.key.value) for row in table.ordered_rows] == list(
            cells_by_key
        )
        with app.batch_update():
            # Relabelled first, so a rebuild's clear measures the headers it
            # will show rather than the ones it replaces.
            self.update_sort_headers()
            if in_place:
                self.update_changed_cells(cells_by_key)
            else:
                table.clear()
                for key, cells in cells_by_key.items():
                    table.add_row(*cells, key=key)
        self.rows_by_key = contexts
        if in_place and table.row_count:
            selected_key = cursor_row_key(table)
        else:
            selected_key = restore_selection(table, self.selected_row_key, 0, contexts)
        if selected_key is None:
            self.selected_row_key = None
            return result
        self.show_row(selected_key)
        return result

    def update_changed_cells(
        self, cells_by_key: dict[str, tuple[TableCell, ...]]
    ) -> None:
        """Replace the cells that render differently, leaving cursor and scroll alone.

        The rows and their order are the ones the table already shows, under
        the columns it shows. A replaced cell is measured again, as a rebuilt
        one would be, so a longer value widens its column.
        """
        table = self.table
        for key, cells in cells_by_key.items():
            for column, shown, cell in zip(
                table.ordered_columns, table.get_row(key), cells, strict=True
            ):
                # The table holds a string cell as Text, so the two compare
                # as the table would hold them.
                if not cells_match(shown, literal_cell(cell)):
                    table.update_cell(key, column.key, cell, update_width=True)

    def show_row(self, key: str) -> None:
        """Select the Issue under the cursor, when the store can still detail it."""
        row = self.rows_by_key.get(key)
        context = self.screen.dashpot.store.detail_for(row) if row is not None else None
        # A row the store can no longer detail selects nothing; keeping the
        # previous selection would open the wrong Issue.
        self.selected_row_key = key if context is not None else None

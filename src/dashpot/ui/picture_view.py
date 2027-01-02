"""A drawn map on the screen, with one of its nodes selected and always in view."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import override

from rich.segment import Segment
from rich.style import Style
from textual.geometry import Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip

from ..codeflow.canvas import Role, Span
from ..codeflow.picture import Node, Picture
from .map_colors import Inks, colors_of

_SELECTED = Style(reverse=True, bold=True)
# What is at either side of the selected name, where the picture always has a
# blank. A terminal that shows no style shows these.
_BRACKETS = ("[", "]")
# The roles of a node's own name, rather than of what is said beside it.
_NAMES: frozenset[Role] = frozenset({"focus", "name", "group", "note"})
# The blank columns at either edge, which leave room for a bracket.
_MARGIN = 1
# The rows that are kept in view over the selected name, and under it.
_ABOVE, _BELOW = 1, 2


class PictureView(ScrollView, can_focus=True, inherit_bindings=False):
    """A picture larger than its space scrolls to the node that is selected.

    It leaves out the scrolling keys it would inherit, as they would take the
    arrows, which move the selection.
    """

    DEFAULT_CSS = """
    PictureView { scrollbar-size: 1 1; }
    """

    @dataclass
    class Scrolled(Message):
        """Other rows or columns of the picture are in view than before."""

    def __init__(self) -> None:
        super().__init__()
        self.picture: Picture | None = None
        self.selected = ""

    @property
    def room(self) -> Size:
        """The size a picture fits in unscrolled, the same with scrollbars or without."""
        size = self.outer_size
        return Size(max(size.width - 2 * _MARGIN, 1), max(size.height, 1))

    def row_of(self, key: str) -> int | None:
        """The row of the screen that a node is on, counted from the view's top."""
        node = self.picture.node(key) if self.picture else None
        return None if node is None else node.row - self.scroll_offset.y

    def is_in_view(self, rows: range) -> bool:
        """Whether some rows of the picture are in view whole."""
        if self.picture is None:
            return False
        left, top = self.scroll_offset
        size = self.scrollable_content_region.size
        ends = [
            self.picture.rows[row][-1].end for row in rows if self.picture.rows[row]
        ]
        return (
            top <= rows.start
            and rows.stop <= top + size.height
            and left <= _MARGIN
            and max(ends, default=0) + _MARGIN <= left + size.width
        )

    @override
    def watch_scroll_x(self, old_value: float, new_value: float) -> None:
        """Tell whoever says what is out of view."""
        super().watch_scroll_x(old_value, new_value)
        self.post_message(self.Scrolled())

    @override
    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        """Tell whoever says what is out of view."""
        super().watch_scroll_y(old_value, new_value)
        self.post_message(self.Scrolled())

    def show(
        self, picture: Picture, selected: str, *, keep: tuple[str, int] | None = None
    ) -> None:
        """Paint a picture with a node of it selected, and scroll that into view.

        ``keep`` is a node and the row of the screen it stays on, where it can;
        otherwise the one that was selected stays where it is.
        """
        if keep is None and (row := self.row_of(self.selected)) is not None:
            keep = self.selected, row
        self.selected = selected
        self.repaint(picture)
        top = self.scroll_offset.y
        if keep is not None and (kept := picture.node(keep[0])) is not None:
            top = kept.row - keep[1]
        self._follow(top)
        # A new picture can add or remove a scrollbar, which changes the room.
        self.call_after_refresh(self._follow, top)

    def repaint(self, picture: Picture) -> None:
        """Paint a picture with its nodes where they were, wherever it is scrolled to."""
        self.picture = picture
        self.virtual_size = Size(picture.width + 2 * _MARGIN, picture.height)
        self.refresh()

    def read_on(self, rows: int) -> None:
        """Scroll past the last node of a column, as far as the selection stays in view."""
        if self.picture is not None:
            self._follow(self.scroll_offset.y + rows)

    def _follow(self, top: int) -> None:
        """Scroll to a row, or to the nearest from which the selection is in view."""
        node = self.picture.node(self.selected) if self.picture else None
        if self.picture is None or node is None:
            return
        size = self.scrollable_content_region.size
        lowest = node.row + _BELOW + 1 - size.height
        top = min(max(top, lowest), max(node.row - _ABOVE, 0))
        self.scroll_to(
            self._left_of(self.picture, node, size.width),
            max(top, 0),
            animate=False,
            force=True,
        )

    def _left_of(self, picture: Picture, node: Node, width: int) -> int:
        """Where the view starts across for a node, however it was reached.

        Its whole column is in view, so moving up or down never shifts the map
        sideways. The rest of the room goes to the side the Focus is on, and a
        column too wide for the view shows the end its names are at.
        """
        if node.side is None:
            left = node.column + _MARGIN + (node.width - width) // 2
            # A name wider than the view shows where it starts.
            left = min(left, node.column)
        else:
            column = {one.key for one in picture.column_of(node)}
            drawn = [one for row in picture.rows for one in row if one.key in column]
            first = min(one.column for one in drawn)
            last = max(one.end for one in drawn) + 2 * _MARGIN
            if node.side == "incoming":
                left = max(first, last - width)
            else:
                left = min(first, last - width)
        return max(0, min(left, picture.width + 2 * _MARGIN - width))

    @override
    def render_line(self, y: int) -> Strip:
        """One row of the picture, as far as it is scrolled into view."""
        left, top = self.scroll_offset
        rows = self.picture.rows if self.picture else ()
        row = rows[top + y] if top + y < len(rows) else ()
        segments: list[Segment] = []
        inks = colors_of(self).inks
        at = -_MARGIN
        for one in row:
            # A piece that belongs to no node has no key, as nothing selected has none.
            if one.key and one.key == self.selected and one.role in _NAMES:
                before, after = _BRACKETS
                segments += [
                    Segment(" " * (one.column - at - 1)),
                    Segment(f"{before}{one.text}{after}", _SELECTED),
                ]
                at = one.end + 1
                continue
            segments += [
                Segment(" " * (one.column - at)),
                Segment(one.text, _style(one, inks)),
            ]
            at = one.end
        strip = Strip(segments).crop_extend(
            left, left + self.size.width, self.rich_style
        )
        # Under every segment, or text would show the terminal's own background.
        return strip.apply_style(self.rich_style)


def _style(span: Span, inks: Inks) -> Style:
    styles: Mapping[Role, Style] = {
        "title": inks.muted,
        "place": inks.muted,
        "note": inks.muted,
        "line": inks.muted,
        "focus": Style(bold=True),
        "group": inks.both,
        "more": inks.both,
    }
    style = styles.get(span.role, inks.plain)
    if span.tint is None:
        return style
    tints = {"class": inks.attention, "value": inks.good, "module": inks.muted}
    return style + tints[span.tint]

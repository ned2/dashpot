"""The layers of an Import Map on the screen, scrolled to keep the selection in view."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import override

from rich.segment import Segment
from rich.style import Style
from textual.geometry import Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip

from ..codeflow.import_picture import Box, BoxRole, ImportPicture
from .map_colors import MapColors, colors_of

_BOLD = Style(bold=True)
# The rows that are kept in view over the name of the selected box, one of them
# for the directories, and under it.
_ABOVE, _BELOW = 3, 2
# The column that a scrollbar takes, which is left free without one too, so that
# the boxes stay where they are as it comes and goes.
_SCROLLBAR = 1


class LayersView(ScrollView, can_focus=True, inherit_bindings=False):
    """Layers taller than their space scroll to the box that is selected.

    The names of the directories stay on show over their columns. It leaves out the
    scrolling keys it would inherit, as they would take the arrows.
    """

    DEFAULT_CSS = """
    LayersView { scrollbar-size: 1 1; }
    """

    @dataclass
    class Scrolled(Message):
        """Other rows of the picture are in view than before."""

    def __init__(self) -> None:
        super().__init__()
        self.picture = ImportPicture((), ())
        self.selected: Path | None = None

    @property
    def room(self) -> Size:
        """The size that a picture fits in unscrolled."""
        size = self.outer_size
        return Size(max(size.width - _SCROLLBAR, 1), max(size.height, 1))

    def is_in_view(self, rows: range) -> bool:
        """Whether some rows of the picture are in view whole."""
        top = self.scroll_offset.y
        height = self.scrollable_content_region.height
        first = top + 1 if self._is_heading_kept(top) else top
        return first <= rows.start and rows.stop <= top + height

    def _is_heading_kept(self, top: int) -> bool:
        """Whether the directories' names take the place of the top row in view."""
        heading = self.picture.heading
        return heading is not None and top > heading

    @override
    def watch_scroll_y(self, old_value: float, new_value: float) -> None:
        """Tell whoever says what is out of view."""
        super().watch_scroll_y(old_value, new_value)
        self.post_message(self.Scrolled())

    def show(self, picture: ImportPicture, selected: Path | None) -> None:
        """Paint a picture, with what was selected before on the row it was on."""
        top = self.scroll_offset.y
        before = self.picture.box(self.selected)
        now = picture.box(self.selected)
        if before is not None and now is not None:
            top += now.row - before.row
        self.picture, self.selected = picture, selected
        width = max((one[-1].end for one in picture.rows if one), default=0)
        self.virtual_size = Size(width, len(picture.rows))
        self.refresh()
        self._follow(top)
        # A new picture can add or remove a scrollbar, which changes the room.
        self.call_after_refresh(self._follow, top)

    def read_on(self, rows: int) -> None:
        """Scroll past the selection, to what is said under the layers."""
        self.scroll_to(y=self.scroll_offset.y + rows, animate=False, force=True)

    def return_to_selection(self) -> bool:
        """Scroll to the selection where it is out of view, and say whether it was."""
        box = self.picture.box(self.selected)
        if box is None or self.is_in_view(range(box.row, box.row + 1)):
            return False
        self._follow(self.scroll_offset.y)
        return True

    def return_to(self, top: int) -> None:
        """Scroll back to a row, as far as the selection stays in view."""
        self._follow(top)
        self.call_after_refresh(self._follow, top)

    def _follow(self, top: int) -> None:
        """Scroll to a row, or to the nearest from which the selection is in view."""
        box: Box | None = self.picture.box(self.selected)
        if box is not None:
            height = self.scrollable_content_region.height
            lowest = box.row + _BELOW + 1 - height
            top = min(max(top, lowest), box.row - min(_ABOVE, max(height - 1, 0)))
        self.scroll_to(y=max(top, 0), animate=False, force=True)

    @override
    def render_line(self, y: int) -> Strip:
        """One row of the layers, or the directories while theirs is out of view."""
        left, top = self.scroll_offset
        row, rows = top + y, self.picture.rows
        heading = self.picture.heading
        if y == 0 and heading is not None and self._is_heading_kept(top):
            row = heading
        segments: list[Segment] = []
        styles = _styles(colors_of(self))
        at = 0
        for one in rows[row] if row < len(rows) else ():
            segments += [
                Segment(" " * (one.column - at)),
                Segment(one.text, styles[one.role]),
            ]
            at = one.end
        strip = Strip(segments).crop_extend(
            left, left + self.size.width, self.rich_style
        )
        # Under every segment, or text would show the terminal's own background.
        return strip.apply_style(self.rich_style)


def _styles(colors: MapColors) -> Mapping[BoxRole, Style]:
    """Each look, where what is behind a box tells it if it has no border."""
    inks, boxed = colors.inks, colors.boxed
    return {
        "note": inks.muted,
        "heading": inks.plain + _BOLD,
        "loop": inks.muted,
        "box": boxed.plain,
        "selected": Style(reverse=True, bold=True),
        "importer": boxed.good + _BOLD,
        "imported": boxed.attention + _BOLD,
        "both": boxed.both + _BOLD,
        "aside": boxed.muted,
        "importer line": inks.good,
        "imported line": inks.attention,
        "both lines": inks.both,
    }

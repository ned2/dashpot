"""The title row over a Code Map: the checkout's name, and the marks or a message.

It is one row at any width and nothing else moves with what it says. The dashboard
loads this at its start, and so it loads nothing of the Code Map itself (ADR 0298).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import groupby
from typing import Literal, override

from rich.cells import cell_len
from rich.style import Style
from rich.text import Text
from textual.app import ComposeResult
from textual.widget import Widget
from textual.widgets import Input

from .key_actions import effective_keys_of
from .map_colors import Inks, colors_of
from .map_marks import SELECTED, MapMark

# The columns that the name is cut down to before anything gives way to it.
NAME_COLUMNS = 24
# The blanks between the name and what is at the right, and between two marks.
_BETWEEN = 2
_BOLD = Style(bold=True)
# How a map draws the selected box.
_SELECTED = Style(reverse=True, bold=True)


@dataclass(frozen=True, slots=True)
class Said:
    """A message, and how long it is to stay."""

    text: str
    # What is under way stays while that lasts, and the others until the next key.
    kind: Literal["under way", "remark", "failure"] = "remark"


@dataclass(frozen=True, slots=True)
class Heading:
    """What the title row of every step of one Code Map has alike."""

    name: str
    shows_marks: bool = True
    # What holds of the whole map until it does no more, such as that its checkout
    # is gone. A step's own message goes before it.
    standing: str = ""
    # The columns at the right that something else covers, as the dashboard's alert.
    covered: int = 0


class MapTitle(Widget):
    """Name the checkout at the left, and say one thing at the right.

    That is a message while there is one, and otherwise a few words for each of the
    ``marks``, as many as there is room for. The name is cut for either. With a
    ``field`` there can be something to type in between, and then a count at the right.
    """

    DEFAULT_CSS = """
    MapTitle {
        height: 1; layout: horizontal; padding: 0 1;
        background: $surface; color: $foreground;
    }
    MapTitle > Input { display: none; width: 1fr; }
    MapTitle.-typing > Input { display: block; }
    """

    def __init__(
        self,
        name: str = "",
        marks: Sequence[MapMark] = (),
        field: Input | None = None,
        *,
        id: str | None = None,
    ) -> None:
        super().__init__(id=id)
        self.heading = Heading(name)
        self._marks = marks
        self._field = field
        self._said: Said | None = None
        # What is said at the right while the field has the keys.
        self._count = ""

    @override
    def compose(self) -> ComposeResult:
        """What is typed in, if this step has anything of the kind."""
        if self._field is not None:
            yield self._field

    def head(self, heading: Heading) -> None:
        """Take what is the same over every step."""
        if heading != self.heading:
            self.heading = heading
            self.styles.padding = (0, 1 + heading.covered, 0, 1)
            self._lay_out()

    def say(self, said: Said | None) -> None:
        """Say a message in the place of the marks, or show those again."""
        if said != self._said:
            self._said = said
            self._lay_out()

    def show_field(self, count: str = "") -> None:
        """Show the field, with something to say of what is typed in it."""
        self._count = count
        self.add_class("-typing")
        self._lay_out()

    def hide_field(self) -> None:
        """Put the field away."""
        self.remove_class("-typing")
        self._lay_out()

    @property
    def is_typing(self) -> bool:
        """Whether the field is there to type in."""
        return self.has_class("-typing")

    @property
    def text(self) -> str:
        """What the row says now, but for what is typed in the field."""
        return self.render().plain

    def on_resize(self) -> None:
        """Give the field what the rest leaves it."""
        self._lay_out()

    def _lay_out(self) -> None:
        if self._field is not None and self.is_typing:
            name, right = self._parts()
            self._field.styles.margin = (
                0,
                right.cell_len + _BETWEEN if right else 0,
                0,
                name.cell_len + _BETWEEN if name else 0,
            )
        self.refresh()

    @override
    def render(self) -> Text:
        """The name, and what is said at the other end."""
        name, right = self._parts()
        between = max(self.size.width - name.cell_len - right.cell_len, 0)
        return Text.assemble(name, " " * between, right, no_wrap=True, end="")

    def _parts(self) -> tuple[Text, Text]:
        width = self.size.width
        name = Text(self.heading.name, _BOLD)
        # Of a row too narrow for both, the name has no more than a third.
        least = min(name.cell_len, NAME_COLUMNS, max(width // 3, 1))
        room = max(width - least - _BETWEEN, 0)
        if self._field is not None and self.is_typing:
            # Half of it is to type in.
            said = self._said
            if said is None or (self._count and said.kind == "under way"):
                # What is being read comes into this as it is there.
                said = Said(self._count)
            right = self._cut(said, room // 2)
            return _shortened(name, least), right
        said = self._said or (
            Said(self.heading.standing, "under way") if self.heading.standing else None
        )
        if said is not None:
            right = self._cut(said, room)
        elif self.heading.shows_marks:
            right = self._legend(max(width - min(name.cell_len, NAME_COLUMNS), 0))
        else:
            right = Text()
        taken = right.cell_len + _BETWEEN if right else 0
        return _shortened(name, width - taken), right

    def _cut(self, said: Said, width: int) -> Text:
        """A message in some columns, and where the rest of it is if it is cut."""
        text = Text(said.text, _BOLD if said.kind == "failure" else "")
        if text.cell_len <= width:
            return text
        tail = ""
        # What is under way is known in full, and a key that is typed is text.
        if said.kind != "under way" and not self.is_typing:
            key = effective_keys_of(self.app).fill("{app.legend}")
            tail = f" · {key} has all of it"
            if len(tail) > width // 2:
                tail = f" {key}"
        return _shortened(text, width - cell_len(tail)) + Text(tail)

    def _legend(self, width: int) -> Text:
        """The marks there is room for beside a blank, those that go last kept."""
        inks = colors_of(self).inks
        ranks = [one.rank for one in self._marks]
        kept = Text()
        for least in sorted({*ranks}):
            kept = Text()
            for one in self._marks:
                if one.rank >= least:
                    kept += Text(" " * _BETWEEN if kept else "") + _entry(one, inks)
            if kept.cell_len + _BETWEEN <= width:
                return kept
        return Text()


def _shortened(text: Text, width: int) -> Text:
    """Text cut at its end to some columns, which may be none."""
    if width <= 0:
        return Text()
    text.truncate(width, overflow="ellipsis")
    return text


def _entry(mark: MapMark, inks: Inks) -> Text:
    """A mark as the map draws it, with its short words."""
    words = Text()
    for is_selected, held in groupby(
        mark.words.split(" "), key=lambda one: one == SELECTED
    ):
        style = _SELECTED if is_selected else inks.muted
        words += Text(" ") + Text(" ".join(held), style)
    return Text(mark.symbol, inks.named(mark.ink) + _BOLD) + words

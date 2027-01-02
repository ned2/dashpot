"""The code of what a Function Map has selected, read from its file on a thread."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import override

from rich.cells import cell_len, chop_cells
from rich.segment import Segment
from rich.style import Style
from rich.syntax import Syntax
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.geometry import Size
from textual.message import Message
from textual.scroll_view import ScrollView
from textual.strip import Strip
from textual.widgets import Static

from ..codeflow.canvas import shortened, shown
from ..codeflow.model import CodeMapError
from ..codeflow.passage import Passage, read_passage
from ..codeflow.reader import LinkReader
from ..core.errors import failure_text, one_line
from .map_colors import colors_of

# The most characters that are coloured, which takes longer than reading them.
MAX_COLOURED = 100_000
# What marks a line that makes the link, beside its number, and one that may.
USE = "→"
MAYBE = "?"
# How long, in seconds, the code before is left there while other is read.
_PATIENCE = 0.3
_USE = Style(bold=True)
# The fewest cells a line of code is wrapped to.
_NARROWEST = 8
# The rows over the line that makes the link, where it is not in view otherwise.
_ABOVE = 2


@dataclass(frozen=True, slots=True)
class _Row:
    """One row of the screen: a part of one line, in cells."""

    line: int
    start: int
    end: int


class CodeLines(ScrollView, can_focus=False):
    """Numbered lines, each over as many rows as it needs."""

    DEFAULT_CSS = """
    CodeLines {
        height: 1fr; overflow-x: hidden;
        scrollbar-gutter: stable; scrollbar-size-vertical: 1;
    }
    """

    def __init__(self) -> None:
        super().__init__()
        self._lines: Sequence[Text] = ()
        self._passage: Passage | None = None
        self._rows: list[_Row] = []
        self._width = 0
        self._height = 0

    @property
    def _gutter(self) -> int:
        """The cells before the code: the mark, the number and a blank."""
        return len(str(self._passage.shown[-1])) + 2 if self._passage else 0

    def has(self, passage: Passage) -> bool:
        """Whether a passage is the one shown."""
        return passage == self._passage

    def show(self, passage: Passage | None, lines: Sequence[Text]) -> None:
        """Show a passage where its link is, or where it was left if it is the same."""
        is_same = passage == self._passage
        self._passage, self._lines = passage, lines
        top = self.scroll_offset.y
        self._lay_out()
        if not is_same:
            top = self._top_of(passage) if passage else 0
        self.scroll_to(0, top, animate=False, force=True)

    def _top_of(self, passage: Passage) -> int:
        """The top row from which the line that makes the link is in view."""
        at = passage.at - passage.shown[0]
        row = self._row_of(at)
        height = self.scrollable_content_region.height
        # From the top where that shows it too, as the name is there.
        return 0 if row < height - 1 else max(row - _ABOVE, 0)

    def _row_of(self, line: int) -> int:
        """The first row of a line, counted from the passage's first."""
        return next((n for n, one in enumerate(self._rows) if one.line == line), 0)

    def on_resize(self) -> None:
        """Wrap the lines to a new width, with the same one at the top.

        The line that makes the link stays in view if it was.
        """
        passage, top, height = self._passage, self.scroll_offset.y, self._height
        line = self._rows[top].line if top < len(self._rows) else 0
        at = passage.at - passage.shown[0] if passage else 0
        was_seen = 0 <= self._row_of(at) - top < height
        self._lay_out()
        top, row = self._row_of(line), self._row_of(at)
        if passage and was_seen and not 0 <= row - top < self._height:
            top = self._top_of(passage)
        self.scroll_to(0, top, animate=False, force=True)

    def _lay_out(self) -> None:
        self._width, self._height = self.scrollable_content_region.size
        room = max(self._width - self._gutter, _NARROWEST)
        self._rows = []
        for number, line in enumerate(self._lines):
            at = 0
            parts = chop_cells(line.plain, room) if line.cell_len > room else [""]
            for index, part in enumerate(parts):
                end = at + cell_len(part) if index < len(parts) - 1 else line.cell_len
                self._rows.append(_Row(number, at, end))
                at = end
        self.virtual_size = Size(self._width, len(self._rows))
        self.refresh()

    @override
    def render_line(self, y: int) -> Strip:
        """One row: its number and mark where a line starts, then its code."""
        index = self.scroll_offset.y + y
        passage, segments = self._passage, list[Segment]()
        colors = colors_of(self)
        if passage is not None and index < len(self._rows):
            row = self._rows[index]
            number = passage.shown[row.line]
            before, style = " " * self._gutter, colors.inks.muted
            if row.start == 0:
                mark = " "
                if number in passage.uses:
                    mark, style = USE, _USE
                elif number in passage.possible:
                    mark, style = MAYBE, _USE
                before = f"{mark}{number:>{self._gutter - 2}} "
            code = Strip(self._lines[row.line].render(self.app.console))
            segments = [
                Segment(before, style),
                *(
                    Segment(text, colors.code(look) if look else None)
                    for text, look, _ in code.crop(row.start, row.end)
                ),
            ]
        strip = Strip(segments).crop_extend(0, self.size.width, self.rich_style)
        return strip.apply_style(self.rich_style)


class CodePane(Vertical):
    """A passage of a file under a line that says which, as the file now is."""

    DEFAULT_CSS = """
    CodePane > #code-title { height: 1; background: $panel; color: $text; }
    """

    @dataclass
    class Loaded(Message):
        """A passage as it was read on a thread, or why it could not be."""

        number: int
        passage: Passage
        lines: Sequence[Text] | Exception
        # Whether its file is not as it was when the map was read.
        has_changed: bool
        legend: str

    def __init__(self, reader: LinkReader) -> None:
        super().__init__()
        self._reader = reader
        # Counts what was asked for; an answer to anything but the last is late.
        self._asked = 0
        # The last of those that is on the screen.
        self._answered = 0
        self._said = ""
        # Held, and not looked up, as they can be gone while the map is removed.
        self._title = Static(id="code-title")
        self._lines = CodeLines()

    @override
    def compose(self) -> ComposeResult:
        """What the code is of, over the code."""
        yield self._title
        yield self._lines

    def on_unmount(self) -> None:
        """Give up what is being read, or the app would wait for it to end."""
        self._asked += 1

    def on_resize(self) -> None:
        """Cut the title to a new width."""
        self._entitle(self._said)

    def say(self, text: str) -> None:
        """Say why there is no code, in place of any."""
        self._asked += 1
        self._show(text, None, ())

    def show(self, passage: Passage, *, legend: str, is_old: bool) -> None:
        """Read a passage and show it. ``legend`` says where the link is.

        ``is_old`` is whether the map is known to be of other text than the files.
        """
        self._asked += 1
        number = self._asked

        def work() -> None:
            # Another key may have come before this thread did.
            if number != self._asked:
                return
            lines: Sequence[Text] | Exception
            try:
                read = read_passage(
                    self._reader.root, passage, lambda: number == self._asked
                )
                lines = coloured(read, self._reader.highlighter)
            # Whatever went wrong, the code of another entry must not stay.
            except Exception as exc:
                lines = exc
            # Looked at after it was read, so that no newer text goes unsaid.
            changed = is_old or self._reader.has_changed(passage.path)
            self.post_message(self.Loaded(number, passage, lines, changed, legend))

        def wait() -> None:
            is_waiting = self._answered < number == self._asked
            # The same code read again stays, with where a person is in it.
            if is_waiting and not self._lines.has(passage):
                self._show(f"reading {passage.path.as_posix()}…", None, ())

        self.run_worker(work, thread=True, exit_on_error=False)
        self.set_timer(_PATIENCE, wait)

    def on_code_pane_loaded(self, message: Loaded) -> None:
        """Show what was read, unless something else was asked for since."""
        message.stop()
        if message.number != self._asked:
            return
        self._answered = message.number
        passage, lines = message.passage, message.lines
        if isinstance(lines, Exception):
            kind = (
                "" if isinstance(lines, CodeMapError) else f"{type(lines).__name__}: "
            )
            self._show(f"no code: {kind}{one_line(failure_text(lines))}", None, ())
            return
        read = passage.shown
        # A file can have become shorter, and its last line can be an empty one.
        end = passage.last if len(lines) == len(read) else read[len(lines) - 1]
        said = [f"{passage.path.as_posix()}:{passage.first}-{end}"]
        if message.has_changed:
            said.append("files changed since the map was read: lines may have moved")
        if (read[0], read[-1]) != (passage.first, passage.last):
            said.append(f"only {read[0]}-{read[len(lines) - 1]} here")
        if message.legend:
            said.append(message.legend)
        self._show("  ·  ".join(said), passage, lines)

    def _show(self, title: str, passage: Passage | None, lines: Sequence[Text]) -> None:
        self._entitle(title)
        self._lines.show(passage, lines)

    def _entitle(self, title: str) -> None:
        self._said = title
        width = max(self.size.width, 1)
        text = Text(shortened(shown(title), width))
        self._title.update(text)

    def read_on(self, pages: int) -> None:
        """Read on in the code, or back, by most of what is in view."""
        rows = max(self._lines.size.height - 1, 1)
        self._lines.scroll_relative(y=pages * rows, animate=False, force=True)


def coloured(lines: Sequence[str], highlighter: str) -> Sequence[Text]:
    """Lines in the colours of their syntax, or plain where that is not to be had.

    They name a terminal's own colours, which are made those of the theme as they are
    drawn, since that can change while the code is there.
    """
    if highlighter and sum(map(len, lines)) <= MAX_COLOURED:
        text = Syntax("", highlighter, theme="ansi_dark").highlight("\n".join(lines))
        found = text.split("\n", allow_blank=True)[: len(lines)]
        # A lexer may change text, and what is shown is the file's own.
        if [one.plain for one in found] == list(lines):
            return found
    return [Text(one) for one in lines]

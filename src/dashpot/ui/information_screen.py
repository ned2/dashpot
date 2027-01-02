"""The information screen: all there is to know of what is shown, each thing in full.

Whoever shows something says what there is to know of it, as parts to read from the
top. This knows nothing of a Code Map, so any screen can have one. It brings its own
styles, as ``dashpot map`` has none of the dashboard's.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, ClassVar, override

from rich.style import Style
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Static

from .glyphs import Glyph, theme_colors
from .key_actions import action_binding, effective_keys_of
from .map_colors import colors_of
from .map_marks import Ink


@dataclass(frozen=True, slots=True)
class Line:
    """Some text, and what it is the meaning of, such as a mark or a key.

    The term has the colour of an ink of the map, or that of a pane's Glyph.
    """

    text: str
    term: str = ""
    ink: Ink | Glyph = "plain"


@dataclass(frozen=True, slots=True)
class Passage:
    """A few lines under a name of their own, or under none."""

    lines: tuple[Line, ...]
    title: str = ""


@dataclass(frozen=True, slots=True)
class Part:
    """One part of the screen, with a heading."""

    heading: str
    passages: tuple[Passage, ...]


def told(title: str, said: Iterable[str], nothing: str = "") -> Passage:
    """Some things to say under a title, or what to say where there are none."""
    return Passage(tuple(Line(one, "·") for one in [*said] or [nothing]), title)


class InformationScreen(ModalScreen[None]):
    """Show what there was to know as it was opened, until the key comes again."""

    DEFAULT_CSS = """
    InformationScreen { align: center middle; }
    InformationScreen > VerticalScroll {
        width: 90%; max-width: 110; height: auto; max-height: 90%;
        padding: 1 2; border: round $primary; background: $surface;
        scrollbar-size-vertical: 1;
    }
    InformationScreen .information-title { text-style: bold; }
    InformationScreen .information-heading {
        margin-top: 1; text-style: bold; color: $text-primary;
    }
    InformationScreen .information-passage { text-style: bold; }
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "close", "Close"),
        action_binding("app.legend", "close", "Close"),
    ]

    def __init__(self, title: str, parts: Sequence[Part]) -> None:
        super().__init__()
        self.name_shown = title
        self.parts = tuple(parts)

    @override
    def compose(self) -> ComposeResult:
        """Each part under its heading."""
        with VerticalScroll(id="information"):
            key = effective_keys_of(self.app).fill("{app.legend}")
            yield Static(
                f"{self.name_shown} · {key} or Esc closes this",
                classes="information-title",
                markup=False,
            )
            for part in self.parts:
                yield Static(part.heading, classes="information-heading", markup=False)
                for passage in part.passages:
                    yield from _told(passage)

    def action_close(self) -> None:
        """Go back to what was shown."""
        self.dismiss(None)


def _told(passage: Passage) -> Iterator[Static]:
    if passage.title:
        yield Static(passage.title, classes="information-passage", markup=False)
    if any(one.term for one in passage.lines):
        yield Terms(passage.lines)
        return
    # Plain text can be selected, as it can hold a command to copy.
    for one in passage.lines:
        yield Static(one.text, markup=False)


class Terms(Static):
    """Terms at the left, and the meaning of each beside it."""

    def __init__(self, lines: Sequence[Line]) -> None:
        super().__init__()
        self._lines = lines

    @override
    def render(self) -> Table:
        """Each in the colours of the theme that is on."""
        inks = colors_of(self).inks
        dark = self.app.current_theme.dark
        glyphs = [one.ink for one in self._lines if isinstance(one.ink, Glyph)]
        theme = theme_colors(self.app.get_css_variables(), glyphs)
        table = Table.grid(padding=(0, 2, 0, 0), expand=True)
        table.add_column(no_wrap=True)
        table.add_column(ratio=1, overflow="fold")
        for line in self._lines:
            look = (
                Style.parse(line.ink.style(dark=dark, theme=theme))
                if isinstance(line.ink, Glyph)
                else inks.named(line.ink)
            ) + Style(bold=True)
            table.add_row(Text(line.term, look), Text(line.text))
        return table


def keys_of(app: App[Any]) -> tuple[Passage, ...]:
    """The keys that do something where the focus is now, with what each does.

    First are those of what has the focus and all around it, and then those of the
    screen and the app. Those that do one thing together, as the arrows do, are on
    one line.
    """
    near: dict[str, list[str]] = {}
    far: dict[str, list[str]] = {}
    for node, binding, enabled, _ in app.screen.active_bindings.values():
        # A system binding is Textual's own.
        if enabled and not binding.system:
            lines = far if isinstance(node, App | Screen) else near
            held = lines.setdefault(binding.tooltip or binding.description, [])
            held.append(app.get_key_display(binding))
    titles = (("", near), ("on the whole screen", far))
    return tuple(
        Passage(
            tuple(Line(text, " ".join(keys)) for text, keys in lines.items()), title
        )
        for title, lines in titles
        if lines
    )

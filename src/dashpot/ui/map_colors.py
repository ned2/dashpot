"""The colours of the Code Map, each readable on the background it is drawn on.

The Glyphs' colours say what something is, in the light theme's value or the dark
one's. They are for symbols, and a map writes words in them, which have to differ
more from what is behind them. So each is taken as far towards black or white as
that needs, and no theme has to be known here by its name.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from rich.color import ColorType
from rich.style import Style
from rich.terminal_theme import TerminalTheme
from textual.color import BLACK, WHITE, Color
from textual.widget import Widget

from .glyphs import ATTENTION_COLORS, DONE_COLORS, GOOD_COLORS, MUTED_COLORS
from .map_marks import Ink

# What WCAG asks of text at an ordinary size.
READABLE = 4.5
# How much of the theme's text is in what is behind a box.
_BOX_TINT = 0.1
_STEPS = 20


@dataclass(frozen=True, slots=True)
class Inks:
    """The colours of words on one background, which each has with it."""

    plain: Style
    muted: Style
    # What imports the selection or is a value, what it imports or is a class, and
    # both of those, or a group.
    good: Style
    attention: Style
    both: Style

    def named(self, ink: Ink) -> Style:
        """The colour that a mark says it has."""
        return {
            "plain": self.plain,
            "muted": self.muted,
            "good": self.good,
            "attention": self.attention,
            "both": self.both,
        }[ink]


@dataclass(frozen=True, slots=True)
class MapColors:
    """The colours a map has in the theme that is on."""

    inks: Inks
    # The same in a box.
    boxed: Inks
    # What is behind everything, as far as that is known.
    _ground: Color
    _terminal: TerminalTheme

    def code(self, style: Style) -> Style:
        """The look of some code, with its colour made readable in this theme.

        A terminal's own colour has the value that Textual draws it in. What is to
        be faint, which Textual blends into the background, is in the muted ink.
        """
        if style.dim:
            return style + self.inks.muted + Style(dim=False)
        if style.color is None or style.color.type is ColorType.DEFAULT:
            return style
        color = Color(*style.color.get_truecolor(self._terminal))
        return style + Style(color=_readable(color, self._ground).rich_color)


def colors_of(widget: Widget) -> MapColors:
    """The colours for what a widget draws on its own background, as it is now."""
    app = widget.app
    _, ground = widget.background_colors
    # The widget's own style has no colour where it takes that of what holds it.
    text = widget.rich_style.color
    inherited = None if text is None or text.triplet is None else Color(*text.triplet)
    return _colors(ground, inherited, app.current_theme.dark, app.ansi_theme)


@lru_cache(maxsize=32)
def _colors(
    ground: Color, text: Color | None, is_dark: bool, terminal: TerminalTheme
) -> MapColors:
    # An ANSI theme leaves the background to the terminal, and says only whether it
    # is a dark one. Nothing can be tinted there.
    is_known = ground.ansi is None
    if not is_known:
        ground = BLACK if is_dark else WHITE
    if text is None:
        text = WHITE if is_dark else BLACK
    box = ground.blend(text, _BOX_TINT) if is_known else ground

    def inks(behind: Color) -> Inks:
        backdrop = Style(bgcolor=behind.rich_color) if is_known else Style()

        def ink(color: Color) -> Style:
            return backdrop + Style(color=_readable(color, behind).rich_color)

        return Inks(
            plain=ink(text) if is_known else Style(),
            muted=ink(Color.parse(MUTED_COLORS[is_dark])),
            good=ink(Color.parse(GOOD_COLORS[is_dark])),
            attention=ink(Color.parse(ATTENTION_COLORS[is_dark])),
            both=ink(Color.parse(DONE_COLORS[is_dark])),
        )

    return MapColors(inks(ground), inks(box), ground, terminal)


def _readable(color: Color, ground: Color) -> Color:
    """A colour, or the nearest to it towards black or white that can be read."""
    end = max((BLACK, WHITE), key=lambda one: _contrast(one, ground))
    for step in range(_STEPS):
        found = color.blend(end, step / _STEPS)
        if _contrast(found, ground) >= READABLE:
            return found
    return end


def _contrast(one: Color, other: Color) -> float:
    """The contrast ratio of two colours, as WCAG defines it."""
    darker, lighter = sorted((_luminance(one), _luminance(other)))
    return (lighter + 0.05) / (darker + 0.05)


def _luminance(color: Color) -> float:
    red, green, blue = (
        part / 12.92 if part <= 0.04045 else float(((part + 0.055) / 1.055) ** 2.4)
        for part in color.normalized
    )
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue

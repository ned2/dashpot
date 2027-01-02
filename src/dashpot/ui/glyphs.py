"""The Glyph vocabulary: a rendered symbol is never separated from its meaning.

Each pane owns the Glyphs it renders and expresses them as `Glyph` values, so
a cell reads `glyph.symbol` and the Legend reads `glyph.meaning` from the
same constant. A Glyph therefore cannot be added without a meaning, and the
Legend cannot omit one that a pane renders.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from rich.text import Text
from textual.color import Color

from ..core.model import SessionActivity
from ..observation.session_list import SESSION_STATE_ORDER

# GitHub Primer foreground colours every pane's Glyphs share; each pair is
# (light theme, dark theme), and a Glyph never spells a colour of its own. Each
# is at 3 to 1 or more, as WCAG asks of a symbol, on the surface of every theme
# of its kind the command palette offers, the ANSI ones aside. The dark red is
# therefore Primer's next lighter one: its foreground red, #f85149, is too faint.
GOOD_COLORS = ("#1a7f37", "#3fb950")
ATTENTION_COLORS = ("#9a6700", "#d29922")
BAD_COLORS = ("#cf222e", "#ff7b72")
MUTED_COLORS = ("#59636e", "#8b949e")
DONE_COLORS = ("#8250df", "#ab7df8")
# Primer emphasis colours: an Issue's state chip, which has white text on it, and
# the ISSUE pane border, which repeats the chip's so its meaning is discoverable.
# They are too faint for a Glyph on the surface of most dark themes.
OPEN_EMPHASIS_COLORS = ("#1f883d", "#238636")
DONE_EMPHASIS_COLORS = ("#8250df", "#8957e5")
NEUTRAL_EMPHASIS_COLORS = ("#59636e", "#656c76")


@dataclass(frozen=True, slots=True)
class Glyph:
    """One rendered symbol and the fact it stands for."""

    symbol: str
    meaning: str
    # (light theme, dark theme) when the symbol carries a semantic colour of
    # its own; ``theme_color`` names a Textual theme variable when the colour
    # comes from the enclosing widget's stylesheet instead.
    colors: tuple[str, str] | None = None
    theme_color: str | None = None

    def style(self, *, dark: bool, theme: Mapping[str, str] | None = None) -> str:
        """The colour for the current theme, or no style."""
        if self.colors is not None:
            return self.colors[dark]
        if self.theme_color is not None and theme is not None:
            return theme.get(self.theme_color, "")
        return ""


@dataclass(frozen=True, slots=True)
class LegendSection:
    """One Legend entry: a pane column's Glyphs, ranked, and its Column Description.

    ``key`` names it within its pane whatever its heading says, as a column's own
    key does. A section that is not a column, such as a pane's key actions, names
    itself in ``column``.
    """

    pane: str
    key: str
    column: str
    glyphs: tuple[Glyph, ...] = ()
    note: str | None = None


ACTIVITY_COLUMN_GLYPH = Glyph("◈", "the agent activity column")
ACTIVITY_WIDTH = 1
SESSION_STATE_GLYPHS: dict[SessionActivity, Glyph] = {
    # Needing a person is what tells it from ``running``, so its shape differs
    # as well as its colour (ADR 0219).
    "asking": Glyph(
        "▲", "an Agent Session is asking a person for permission", ATTENTION_COLORS
    ),
    "running": Glyph("●", "an Agent Session is running", GOOD_COLORS),
    "waiting": Glyph("◐", "an Agent Session is waiting", ATTENTION_COLORS),
    "orphaned": Glyph(
        "◌", "an Orphaned Agent Run: its session ended unobserved", ATTENTION_COLORS
    ),
    "unknown": Glyph("○", "an Agent Session in an unknown state", MUTED_COLORS),
}
# The shared agent-activity column's Legend, ranked as ``liveliest`` ranks.
ACTIVITY_LEGEND = (
    ACTIVITY_COLUMN_GLYPH,
    *(SESSION_STATE_GLYPHS[state] for state in SESSION_STATE_ORDER),
)
# Between a symbol and its meaning on a Legend or tooltip line.
MEANING_GUTTER = "  "


def align_symbols(glyphs: Sequence[Glyph]) -> list[tuple[str, str]]:
    """Pair each symbol, padded to the widest, with its meaning."""
    width = max((len(glyph.symbol) for glyph in glyphs), default=0)
    return [(glyph.symbol.ljust(width), glyph.meaning) for glyph in glyphs]


def theme_colors(
    variables: Mapping[str, str], glyphs: Iterable[Glyph]
) -> dict[str, str]:
    """Resolve each theme variable these Glyphs name to its colour on ``$surface``.

    The stylesheet resolves ``auto 60%`` and alpha colours against the box
    behind them; what explains a Glyph sits on that surface. An ANSI theme names
    the terminal's own colours, such as ``ansi_default 50%``. Only the terminal
    knows what it draws for one, so that is left unmixed, its percentage
    dropped.
    """
    surface = Color.parse(variables["surface"])
    resolved: dict[str, str] = {}
    for glyph in glyphs:
        name = glyph.theme_color
        if name is None or name in resolved:
            continue
        value, opacity = variables[name], 1.0
        if value.endswith("%"):
            value, _, percent = value.rpartition(" ")
            opacity = float(percent.removesuffix("%")) / 100
        if value == "auto":
            color = surface.get_contrast_text(opacity)
        else:
            color = Color.parse(value).multiply_alpha(opacity)
        if color.ansi is None:
            resolved[name] = (surface + color).hex6
        else:
            resolved[name] = color.rich_color.name
    return resolved


def liveliest(states: Iterable[SessionActivity]) -> SessionActivity | None:
    """The liveliest of these Agent Session states, or None when there are none.

    Asking ranks before running, before waiting, before orphaned, before
    unknown: the order the Sessions pane lists them in, which every activity
    column summarizes by.
    """
    return min(states, key=SESSION_STATE_ORDER.__getitem__, default=None)


def activity_glyph_cell(state: SessionActivity | None, *, dark: bool) -> Text:
    """An Agent Session state as its Glyph in the theme's colour, or blank for none."""
    if state is None:
        return Text("")
    glyph = SESSION_STATE_GLYPHS[state]
    return Text(glyph.symbol, style=glyph.style(dark=dark))

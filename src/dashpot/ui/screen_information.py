"""What ``?`` explains on a screen of the dashboard, as the parts of its information screen.

The explanations are the Legend's own sections, and the keys those that the screens
declare. Nobody may ever ask, so the dashboard's start does not load this.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from textual.binding import Binding

from .glyphs import LegendSection
from .information_screen import InformationScreen, Line, Part, Passage
from .key_actions import EffectiveKeys
from .legend import KEYS_LABEL, KeyGroup, ScreenInformation, section_heading

OWN_KEYS = KeyGroup("This information", tuple(InformationScreen.BINDINGS))


def information_parts(
    about: ScreenInformation,
    shared: ScreenInformation,
    keys: EffectiveKeys,
    key_display: Callable[[Binding], str],
) -> tuple[Part, ...]:
    """The keys of a screen and what it shows, and then what it shares with others."""
    return tuple(
        part
        for one, groups in ((about, about.keys), (shared, (*shared.keys, OWN_KEYS)))
        for part in (
            keys_part(one.title, groups, keys, key_display),
            *(section_part(section, keys) for section in one.sections),
        )
    )


def keys_part(
    title: str,
    groups: Sequence[KeyGroup],
    keys: EffectiveKeys,
    key_display: Callable[[Binding], str],
) -> Part:
    """What each key does, by where it is pressed, those that do the same on one line.

    The heading names the first group, and each of the others has its own name.
    """
    passages = list[Passage]()
    for group in groups:
        lines: dict[str, list[str]] = {}
        for binding in group.listed(keys):
            held = lines.setdefault(binding.tooltip or binding.description, [])
            held.append(key_display(binding))
        told = tuple(Line(text, " ".join(held)) for text, held in lines.items())
        passages.append(Passage(told, group.label if passages else ""))
    return Part(f"{KEYS_LABEL} · {title}", tuple(passages))


def section_part(section: LegendSection, keys: EffectiveKeys) -> Part:
    """One section of the Legend: each Glyph in its colour, and then the note."""
    glyphs = tuple(Line(one.meaning, one.symbol, one) for one in section.glyphs)
    note = (Line(keys.fill(section.note)),) if section.note else ()
    # Apart, so that the note has the whole width.
    told = tuple(Passage(lines) for lines in (glyphs, note) if lines)
    return Part(section_heading(section, keys), told)

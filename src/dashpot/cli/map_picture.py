"""The lines ``dashpot map --draw`` shows of a Function Map: its picture, coloured."""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Iterable, Iterator, Mapping

from ..codeflow.canvas import Role, Span, Tint
from ..codeflow.model import CodeMapError, FunctionMap
from ..codeflow.picture import Picture, draw

# The width and height a picture has where its output is no terminal.
DRAWN_SIZE = (120, 40)

# How a terminal shows each kind of text, as SGR parameters. Nothing tells whether
# its background is light or dark, so each colour is one of the 256 that can be read
# on black and on white alike. A terminal's own yellow, or its faint text, often
# cannot be on one of them.
MUTED, GROUP, CLASS, VALUE = (f"38;5;{one}" for one in (243, 98, 131, 29))
_STYLES: Mapping[Role, str] = {
    "title": MUTED,
    "place": MUTED,
    "note": MUTED,
    "line": MUTED,
    "focus": "1",
    "group": GROUP,
    "more": GROUP,
}
_TINTS: Mapping[Tint, str] = {"class": CLASS, "value": VALUE, "module": MUTED}


def drawn_lines(found: FunctionMap, size: tuple[int, int] | None) -> list[str]:
    """A Function Map drawn in a size, or to fit standard output."""
    width, height = size or drawn_size()
    picture = draw(found, width=width, height=height)
    # Colour is for a terminal, and not where the person wants none.
    styled = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    lines = list(picture_lines(picture, styled=styled))
    refuse_unprintable(lines, sys.stdout.encoding, sys.stdout.errors)
    return lines


def drawn_size() -> tuple[int, int]:
    """The width and height to draw in: the terminal's, with a row for its prompt."""
    if not sys.stdout.isatty():
        return DRAWN_SIZE
    found = shutil.get_terminal_size(DRAWN_SIZE)
    return found.columns, max(found.lines - 1, 1)


def refuse_unprintable(
    lines: Iterable[str], encoding: str | None, errors: str | None = None
) -> None:
    """Refuse a picture that the output's encoding has no characters for.

    ``errors`` is what the output does with such a character, where it is told.
    """
    if encoding is None:
        return
    try:
        "".join(lines).encode(encoding, errors or "strict")
    except UnicodeEncodeError as exc:
        raise CodeMapError(
            f"the output's encoding, {encoding}, cannot show the picture; "
            "set PYTHONIOENCODING=utf-8 if yours can"
        ) from exc


def picture_lines(picture: Picture, *, styled: bool) -> Iterator[str]:
    """A picture as the lines ``--draw`` shows, with a terminal's codes if ``styled``."""
    return (_drawn_row(row, styled=styled) for row in picture.rows)


def _drawn_row(row: Iterable[Span], *, styled: bool) -> str:
    line, at = "", 0
    for one in row:
        codes = [_STYLES.get(one.role, ""), _TINTS[one.tint] if one.tint else ""]
        style = ";".join(code for code in codes if code)
        text = f"\x1b[{style}m{one.text}\x1b[0m" if styled and style else one.text
        line += " " * (one.column - at) + text
        at = one.end
    return line.rstrip()

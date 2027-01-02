"""The lines of a file that one entry of a map is about, made safe to draw.

A file is another person's text, and any size. However long it or a line of it
is, only so much is held, and no character of it can act on a terminal.
"""

from __future__ import annotations

import stat
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from .canvas import shortened, shown
from .model import CodeMapError, Symbol

# The most lines shown on either side of the one a passage is about, which is
# more than all but a few functions have.
MAX_AROUND = 1000
# The most cells shown of one line.
MAX_CELLS = 500
_TAB = 4


@dataclass(frozen=True, slots=True)
class Passage:
    """Which lines of a file to show. Lines are 1-based."""

    # Relative to the checkout.
    path: Path
    first: int
    last: int
    # The line that is to be in view.
    at: int
    # Those that make the link, where it is this file's.
    uses: tuple[int, ...] = ()
    # Those that only may.
    possible: tuple[int, ...] = ()

    @classmethod
    def of(
        cls,
        symbol: Symbol,
        at: int,
        uses: tuple[int, ...] = (),
        possible: tuple[int, ...] = (),
    ) -> Passage:
        """A Symbol's own lines, and any other of its file that makes the link."""
        lines = (symbol.first_line, symbol.last_line, at, *uses, *possible)
        return cls(symbol.path, min(lines), max(lines), at, uses, possible)

    @property
    def shown(self) -> range:
        """The lines that are read, of a passage of any length."""
        first = max(self.first, self.at - MAX_AROUND)
        return range(first, min(self.last, self.at + MAX_AROUND) + 1)


def read_passage(
    root: Path, passage: Passage, is_wanted: Callable[[], bool] = lambda: True
) -> tuple[str, ...]:
    """The lines of a passage as the file now has them, each safe to draw.

    It is given up as soon as it is not wanted any more, however long the file.
    """
    path, wanted = root / passage.path, passage.shown
    lines: list[str] = []
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            # Opening a pipe would wait for whoever writes to it.
            raise CodeMapError(f"{passage.path} is not a file any more")
        with path.open(encoding="utf-8-sig", errors="replace") as file:
            for number, line in enumerate(_lines(file, is_wanted), 1):
                if number in wanted:
                    lines.append(line)
                if number >= wanted[-1]:
                    break
    except OSError as exc:
        raise CodeMapError(f"cannot read {passage.path}: {exc.strerror}") from exc
    if not lines:
        raise CodeMapError(f"{passage.path} has no line {wanted[0]} any more")
    return tuple(lines)


def _lines(file: TextIO, is_wanted: Callable[[], bool]) -> Iterator[str]:
    """Each line of a file, holding no more of a long one than is shown."""
    while line := _read(file, MAX_CELLS + 1, is_wanted):
        rest, is_cut = line, False
        while not rest.endswith("\n") and (rest := _read(file, 65536, is_wanted)):
            is_cut = is_cut or rest != "\n"
        text = shown(line.rstrip("\n").expandtabs(_TAB))
        # Characters that take no cells can leave what is cut short enough.
        yield shortened(f"{text}…" if is_cut else text, MAX_CELLS)


def _read(file: TextIO, size: int, is_wanted: Callable[[], bool]) -> str:
    if not is_wanted():
        raise CodeMapError("nobody waits for this any more")
    return file.readline(size)

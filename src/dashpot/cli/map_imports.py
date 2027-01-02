"""The picture that ``dashpot map --draw`` prints of every import of a checkout."""

from __future__ import annotations

import sys
from collections.abc import Collection
from pathlib import Path

from ..codeflow.import_picture import draw_imports
from ..codeflow.imports import read_import_map
from ..codeflow.layers import Boxed, closed_to, first_opened
from ..codeflow.model import CodeMapError
from .map_picture import drawn_size, refuse_unprintable


def draw_import_map(
    root: Path,
    directory: Path | None,
    *,
    timeout: float,
    size: tuple[int, int] | None,
) -> list[str]:
    """Every import of a checkout as lines, with those of a directory drawn in.

    The directory is relative to ``root``, and is none of its own when it is the
    root itself. Tests are left out, unless there is nothing else to draw there.
    """
    found = read_import_map(root, timeout=timeout)
    selected = None if directory in (None, Path()) else directory

    def is_drawn(files: Collection[Path]) -> bool:
        return any(selected is None or selected in one.parents for one in files)

    tests = not is_drawn(found.shown(tests=False))
    files = found.shown(tests=tests)
    if not is_drawn(files):
        raise CodeMapError(f"the Code Map reads no file in {selected}")
    opened = first_opened(files)
    if selected is not None:
        opened = closed_to(selected, opened)
    width, height = size or drawn_size()
    picture = draw_imports(
        found,
        Boxed.put(found, opened, tests=tests),
        selected,
        width=width,
        height=height,
    )
    lines = picture.lines()
    refuse_unprintable(lines, sys.stdout.encoding, sys.stdout.errors)
    return lines

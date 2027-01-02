"""Finds the files and directories of an Import Map by any part of their path."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from .import_map import ImportMap

_TOP = Path()


@dataclass(frozen=True, slots=True)
class Matches:
    """What has a text in its path, best first, and how many more the map leaves out."""

    paths: tuple[Path, ...] = ()
    # Test files, where the tests are not shown.
    tests: int = 0
    # Files that are imported, and are on no map.
    undrawn: int = 0


class ImportSearch:
    """The paths of one Import Map as it is shown, ready to be looked through."""

    def __init__(self, found: ImportMap, *, tests: bool) -> None:
        imports = found.imports
        shown = [one for one in imports.files if tests or one not in found.tests]
        directories: set[Path] = set()
        for one in shown:
            around = one.parent
            while around != _TOP and around not in directories:
                directories.add(around)
                around = around.parent
        self._places = _folded([*shown, *directories])
        self._tests = [] if tests else _folded(found.tests)
        self._undrawn = _folded(imports.unlisted)

    def matches(self, text: str) -> Matches:
        """What has a text in its path, in any case, or nothing for no text.

        A name that is or starts with the text comes before one that has it further
        on, and that before a match in the directories around it.
        """
        wanted = text.casefold()
        if not wanted:
            return Matches()
        found = [(_rank(name, wanted), one) for one, name in self._places]
        ranked = sorted((rank, one) for rank, one in found if rank is not None)
        return Matches(
            tuple(one for _, one in ranked),
            sum(wanted in name for _, name in self._tests),
            sum(wanted in name for _, name in self._undrawn),
        )


def _folded(paths: Iterable[Path]) -> list[tuple[Path, str]]:
    return [(one, one.as_posix().casefold()) for one in paths]


def _rank(path: str, wanted: str) -> int | None:
    """How well a path matches, the best as 0, or None where it does not."""
    at = path.rfind(wanted)
    if at < 0:
        return None
    start = path.rfind("/") + 1
    name = path[start:]
    if wanted in (name, name.rpartition(".")[0]):
        return 0
    if name.startswith(wanted):
        return 1
    return 2 if at + len(wanted) > start else 3

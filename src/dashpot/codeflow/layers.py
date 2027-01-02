"""Puts the files of a checkout in boxes, and the boxes in layers by what they import.

A box is a directory, or a file of a directory that was opened.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from .import_map import Files, ImportMap

_TOP = Path()
# As many boxes as can be taken in at once, where nobody has opened any.
FIRST_BOXES = 40


def box_of(path: Path, opened: Collection[Path]) -> Path:
    """The box a file is in: its outermost directory that is not open, or itself."""
    for directory in reversed(path.parents):
        if directory != _TOP and directory not in opened:
            return directory
    return path


def boxes_of(files: Iterable[Path], opened: Collection[Path]) -> dict[Path, Path]:
    """The box of each of many files, looking only once at each directory."""
    # The closed directory that each is in or is, or None where there is none.
    closed: dict[Path, Path | None] = {_TOP: None}

    def around(directory: Path) -> Path | None:
        if directory not in closed:
            is_open = directory in opened
            closed[directory] = around(directory.parent) or (
                None if is_open else directory
            )
        return closed[directory]

    return {one: around(one.parent) or one for one in files}


def opened_with(
    files: Iterable[Path], opened: AbstractSet[Path], directory: Path
) -> frozenset[Path]:
    """What is open once a directory is, going through any that hold only one more."""
    held = [one for one in files if directory in one.parents]
    found = opened | {directory}
    while len(inner := {*boxes_of(held, found).values()}) == 1:
        (only,) = inner
        if only in held:
            break
        found |= {only}
    return frozenset(found)


def first_opened(files: Collection[Path]) -> frozenset[Path]:
    """What to open for a first look: what holds much of the code, while there is room."""
    opened: frozenset[Path] = frozenset()
    while True:
        sizes = Counter(boxes_of(files, opened).values())
        # A small one, opened because it fits, would stand out for no reason.
        closed = [
            one
            for one, held in sizes.items()
            if one not in files and held * 4 >= len(files)
        ]
        for one in sorted(closed, key=lambda one: (-sizes[one], one)):
            more = opened_with(files, opened, one)
            if len({*boxes_of(files, more).values()}) <= FIRST_BOXES:
                opened = more
                break
        else:
            return opened


def closed_to(directory: Path, opened: AbstractSet[Path]) -> frozenset[Path]:
    """What is open once a directory is a box of its own."""
    inside = {one for one in opened if one == directory or directory in one.parents}
    above = {one for one in directory.parents if one != _TOP}
    return frozenset((opened - inside) | above)


def opened_to(path: Path, opened: AbstractSet[Path]) -> frozenset[Path]:
    """What is open once a file can be seen."""
    return frozenset(opened | {one for one in path.parents if one != _TOP})


def reached(files: Files, start: Iterable[Path], *, deep: bool) -> set[Path]:
    """The files that some import, or with ``deep`` all those lead to in turn."""
    found: set[Path] = set()
    waiting = list(start)
    while waiting:
        fresh = files.get(waiting.pop(), frozenset()) - found
        found.update(fresh)
        if deep:
            waiting += fresh
    return found


def reversed_imports(files: Files) -> Files:
    """Which files import each file."""
    found: dict[Path, set[Path]] = {one: set() for one in files}
    for one, imported in files.items():
        for other in imported:
            found[other].add(one)
    return found


def box_imports(files: Files, boxes: Mapping[Path, Path]) -> dict[Path, set[Path]]:
    """Which box imports which other, by the box of each file."""
    found: dict[Path, set[Path]] = {one: set() for one in boxes.values()}
    for one, imported in files.items():
        found[boxes[one]].update(boxes[other] for other in imported)
    for box, others in found.items():
        others.discard(box)
    return found


@dataclass(frozen=True, slots=True)
class Boxed:
    """The files of an Import Map that are shown, and the box that each is in.

    Selecting another box changes none of it, and a checkout can have thousands of
    files, so whoever draws a map for each key keeps it.
    """

    tests: bool
    opened: frozenset[Path]
    files: Files
    # Which files import each.
    importers: Files
    # The box of each file, the files of each box, and which box imports which other.
    of: Mapping[Path, Path]
    held: Mapping[Path, list[Path]]
    imports: Files

    @classmethod
    def put(cls, found: ImportMap, opened: Collection[Path], *, tests: bool) -> Self:
        """Put the files of a map in boxes, the tests with them or not."""
        files = found.shown(tests=tests)
        return cls._put(tests, files, reversed_imports(files), frozenset(opened))

    def with_opened(self, opened: frozenset[Path]) -> Self:
        """The same files with other directories open."""
        return self._put(self.tests, self.files, self.importers, opened)

    @classmethod
    def _put(
        cls, tests: bool, files: Files, importers: Files, opened: frozenset[Path]
    ) -> Self:
        boxes = boxes_of(files, opened)
        held: dict[Path, list[Path]] = defaultdict(list)
        for one, box in boxes.items():
            held[box].append(one)
        imports = box_imports(files, boxes)
        return cls(tests, opened, files, importers, boxes, dict(held), imports)


def loops(imports: Files) -> dict[Path, frozenset[Path]]:
    """For each box, those it is in a loop with, itself among them.

    A loop comes after every one that it leads to.
    """
    number: dict[Path, int] = {}
    lowest: dict[Path, int] = {}
    held: list[Path] = []
    found: dict[Path, frozenset[Path]] = {}
    for start in sorted(imports):
        if start in number:
            continue
        # Tarjan's way, with its own stack since a chain of imports can be long.
        number[start] = lowest[start] = len(number)
        held.append(start)
        walk = [(start, iter(sorted(imports[start])))]
        while walk:
            box, further = walk[-1]
            for other in further:
                if other not in number:
                    number[other] = lowest[other] = len(number)
                    held.append(other)
                    walk.append((other, iter(sorted(imports[other]))))
                    break
                if other not in found:
                    lowest[box] = min(lowest[box], number[other])
            else:
                walk.pop()
                if walk:
                    above = walk[-1][0]
                    lowest[above] = min(lowest[above], lowest[box])
                if lowest[box] == number[box]:
                    together = {held.pop()}
                    while box not in together:
                        together.add(held.pop())
                    found |= dict.fromkeys(together, frozenset(together))
    return found


def layers(imports: Files) -> list[list[Path]]:
    """The boxes from those nothing imports down to those that import nothing."""
    together = loops(imports)
    height: dict[frozenset[Path], int] = {}
    for loop in dict.fromkeys(together.values()):
        below = {together[other] for one in loop for other in imports[one]} - {loop}
        height[loop] = 1 + max((height[one] for one in below), default=-1)
    found: dict[int, list[Path]] = defaultdict(list)
    for box in imports:
        found[height[together[box]]].append(box)
    return [found[one] for one in sorted(found, reverse=True)]

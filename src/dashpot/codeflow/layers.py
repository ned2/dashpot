"""Puts the files of a checkout in boxes, and the boxes in layers by what they import.

A box is a directory, or a file of a directory that was opened.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable
from collections.abc import Set as AbstractSet
from pathlib import Path

from .import_map import Files

_TOP = Path()
# As many boxes as can be taken in at once, where nobody has opened any.
FIRST_BOXES = 40


def box_of(path: Path, opened: Collection[Path]) -> Path:
    """The box a file is in: its outermost directory that is not open, or itself."""
    for directory in reversed(path.parents):
        if directory != _TOP and directory not in opened:
            return directory
    return path


def opened_with(
    files: Iterable[Path], opened: AbstractSet[Path], directory: Path
) -> frozenset[Path]:
    """What is open once a directory is, going through any that hold only one more."""
    held = [one for one in files if directory in one.parents]
    found = opened | {directory}
    while len(inner := {box_of(one, found) for one in held}) == 1:
        (only,) = inner
        if only in held:
            break
        found |= {only}
    return frozenset(found)


def first_opened(files: Collection[Path]) -> frozenset[Path]:
    """What to open for a first look: what holds much of the code, while there is room."""
    opened: frozenset[Path] = frozenset()
    while True:
        sizes = Counter(box_of(one, opened) for one in files)
        # A small one, opened because it fits, would stand out for no reason.
        closed = [
            one
            for one, held in sizes.items()
            if one not in files and held * 4 >= len(files)
        ]
        for one in sorted(closed, key=lambda one: (-sizes[one], one)):
            more = opened_with(files, opened, one)
            if len({box_of(file, more) for file in files}) <= FIRST_BOXES:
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


def box_imports(files: Files, opened: Collection[Path]) -> dict[Path, set[Path]]:
    """Which box imports which other."""
    boxes = {one: box_of(one, opened) for one in files}
    found: dict[Path, set[Path]] = {one: set() for one in boxes.values()}
    for one, imported in files.items():
        found[boxes[one]].update(boxes[other] for other in imported)
    for box, others in found.items():
        others.discard(box)
    return found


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

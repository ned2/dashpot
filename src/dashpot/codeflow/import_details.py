"""Says in words what one box of an Import Map imports and what imports it."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping
from pathlib import Path

from ..core.text import counted
from .canvas import shown
from .import_map import Files, ImportMap
from .import_picture import BoxRole
from .layers import box_imports, box_of, loops, reversed_imports

# Some words of one look, and a line of them.
type Words = tuple[str, BoxRole]
type Line = tuple[Words, ...]

# The most files named of one box at the other end, and the most that meet each.
MAX_NAMED = 8
# The most doubts told of one box.
MAX_DOUBTS = 20
_TOP = Path()


def files_in(files: Files, opened: Collection[Path], box: Path) -> list[Path]:
    """The files that a box stands for."""
    return [one for one in files if box_of(one, opened) == box]


def doubts_of(
    found: ImportMap, opened: Collection[Path], box: Path, *, tests: bool
) -> list[str]:
    """What is not known of a box, or is only supposed, in full."""
    files = found.shown(tests=tests)
    imports = found.imports
    said: list[str] = []
    for one in sorted(files_in(files, opened, box)):
        of = "" if one == box else f"{shown(one.relative_to(box).as_posix())}: "
        if one in imports.unread:
            said.append(f"{of}not all it imports could be read")
        said += (f"{of}{shown(doubt)}" for doubt in imports.doubts.get(one, ()))
    return said


def details(
    found: ImportMap,
    opened: Collection[Path],
    selected: Path,
    *,
    order: Iterable[Path] = (),
    tests: bool = False,
) -> list[Line]:
    """What a box imports and what imports it, with what is in doubt of it first.

    The boxes at the other end are in the order given, which is the picture's.
    """
    files = found.shown(tests=tests)
    own = frozenset(files_in(files, opened, selected))
    is_file = selected in files
    name = shown(selected.name)
    title: Line = ((name if is_file else f"{name}/", "heading"),)
    if not is_file:
        title += ((f"  {counted(len(own), 'file')}", "note"),)
    lines: list[Line] = [title, ((_in(selected.parent), "note"),)]
    loop = loops(box_imports(files, opened))[selected] - {selected}
    if loop:
        others = counted(len(loop), "other")
        lines += [(), ((f"in a loop with {others}", "loop"),)]
    doubts = doubts_of(found, opened, selected, tests=tests)
    if doubts:
        lines += [(), (("in doubt", "heading"),)]
        lines += (((f"  {one}", "note"),) for one in doubts[:MAX_DOUBTS])
        lines += _more(len(doubts) - MAX_DOUBTS, "  ")
    told = _Told(
        files, opened, selected, own, {one: at for at, one in enumerate(order)}
    )
    lines += told.imports(
        "imported by", reversed_imports(files), "imports", "importer line"
    )
    lines += told.imports("imports", files, "by", "imported line")
    return lines


def _in(directory: Path) -> str:
    return "./" if directory == _TOP else f"{shown(directory.as_posix())}/"


def _more(count: int, indent: str) -> Iterator[Line]:
    if count > 0:
        yield ((f"{indent}and {count} more", "note"),)


class _Told:
    """Tells the imports of one box both ways, those of each other box together."""

    def __init__(
        self,
        files: Files,
        opened: Collection[Path],
        selected: Path,
        own: Collection[Path],
        places: Mapping[Path, int],
    ) -> None:
        self._boxes = {one: box_of(one, opened) for one in files}
        self._sizes = Counter(self._boxes.values())
        self._selected = selected
        self._own = own
        self._places = places

    def imports(
        self, title: str, files: Files, how: str, role: BoxRole
    ) -> Iterator[Line]:
        """Every import one way, by the box at its other end."""
        # For each box, its files at the other end and which of the own each meets.
        found: dict[Path, dict[Path, list[Path]]] = defaultdict(dict)
        for one in sorted(self._own):
            for other in files[one]:
                if other not in self._own:
                    found[self._boxes[other]].setdefault(other, []).append(one)
        count = sum(map(len, found.values()))
        yield ()
        yield (
            (f"{title} {counted(count, 'file') if count else 'nothing here'}", role),
        )
        last = len(self._places)
        for box in sorted(found, key=lambda one: (self._places.get(one, last), one)):
            yield from self._box(box, found[box], how)

    def _box(
        self, box: Path, met: Mapping[Path, list[Path]], how: str
    ) -> Iterator[Line]:
        is_file = box in met
        words: Line = ((f"  {shown(box.name)}{'' if is_file else '/'}", "heading"),)
        if not is_file:
            words += ((f" {len(met)} of {self._sizes[box]}", "note"),)
        if box.parent != self._selected.parent:
            words += ((f"  in {_in(box.parent)}", "note"),)
        yield words
        for other in sorted(met)[:MAX_NAMED]:
            if not is_file:
                yield ((f"    {shown(other.relative_to(box).as_posix())}", "box"),)
            if self._selected not in self._own:
                names = [
                    shown(one.relative_to(self._selected).as_posix())
                    for one in met[other]
                ]
                said = ", ".join(names[:MAX_NAMED])
                more = len(names) - MAX_NAMED
                said += f" and {more} more" if more > 0 else ""
                yield ((f"      {how} {said}", "note"),)
        yield from _more(len(met) - MAX_NAMED, "    ")

"""Says in words what one box of an Import Map imports and what imports it."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..core.text import counted
from .canvas import shown
from .import_map import FileImport, Files, ImportMap
from .import_picture import BoxRole
from .layers import Boxed, loops

# Some words of one look.
type Words = tuple[str, BoxRole]

# The most files named of one box at the other end, and the most that meet each.
MAX_NAMED = 8
# The most doubts told of one box.
MAX_DOUBTS = 20
# The most lines named of those that make one import.
MAX_LINES = 4
_TOP = Path()


@dataclass(frozen=True, slots=True)
class Row:
    """What is said on one line of the list, or of one import on as many as it takes."""

    words: tuple[Words, ...] = ()
    file_import: FileImport | None = None

    @property
    def text(self) -> str:
        """The row without its looks."""
        return "".join(text for text, _ in self.words)


@dataclass(frozen=True, slots=True)
class ImportLines:
    """The lines found so far of the statements that make some imports."""

    of: Mapping[FileImport, Sequence[int]]
    # Those that were asked for. One of them without an entry could not be read.
    asked: frozenset[FileImport] = frozenset()

    def told(self, file_import: FileImport, name: str) -> str:
        """Where the statements of an import are, in the file of a name."""
        lines = self.of.get(file_import)
        if lines is None:
            return (
                f"{name}, which cannot be read"
                if file_import in self.asked
                else f"{name}…"
            )
        if not lines:
            return f"{name}, on no line that was found"
        more = len(lines) - MAX_LINES
        said = ", ".join(map(str, lines[:MAX_LINES]))
        return f"{name}:{said}" + (f" and {more} more" if more > 0 else "")


def doubts_of(found: ImportMap, boxed: Boxed, box: Path) -> list[str]:
    """What is not known of a box, or is only supposed, in full."""
    imports = found.imports
    said: list[str] = []
    # Few files have any, of what can be thousands in a box.
    doubted = (
        one for one in boxed.held[box] if one in imports.unread or one in imports.doubts
    )
    for one in sorted(doubted):
        of = "" if one == box else f"{shown(one.relative_to(box).as_posix())}: "
        if one in imports.unread:
            said.append(f"{of}not all it imports could be read")
        said += (f"{of}{shown(doubt)}" for doubt in imports.doubts.get(one, ()))
    return said


def details(
    found: ImportMap,
    boxed: Boxed,
    selected: Path,
    lines: ImportLines,
    *,
    order: Iterable[Path] = (),
) -> list[Row]:
    """What a box imports and what imports it, with what is in doubt of it first.

    The boxes at the other end are in the order given, which is the picture's.
    """
    own = boxed.held[selected]
    is_file = selected in boxed.files
    name = shown(selected.name)
    title: tuple[Words, ...] = ((name if is_file else f"{name}/", "heading"),)
    if not is_file:
        title += ((f"  {counted(len(own), 'file')}", "note"),)
    rows = [Row(title), Row(((_in(selected.parent), "note"),))]
    loop = loops(boxed.imports)[selected] - {selected}
    if loop:
        others = counted(len(loop), "other")
        rows += [Row(), Row(((f"in a loop with {others}", "loop"),))]
    doubts = doubts_of(found, boxed, selected)
    if doubts:
        rows += [Row(), Row((("in doubt", "heading"),))]
        rows += (Row(((f"  {one}", "note"),)) for one in doubts[:MAX_DOUBTS])
        rows += _more(len(doubts) - MAX_DOUBTS, "  ")
    places = {one: at for at, one in enumerate(order)}
    told = _Told(found, boxed, selected, lines, places)
    rows += told.imports(is_importer=False)
    rows += told.imports(is_importer=True)
    return rows


def _in(directory: Path) -> str:
    return "./" if directory == _TOP else f"{shown(directory.as_posix())}/"


def _more(count: int, indent: str) -> Iterator[Row]:
    if count > 0:
        yield Row(((f"{indent}and {count} more", "note"),))


class _Told:
    """Tells the imports of one box both ways, those of each other box together."""

    def __init__(
        self,
        found: ImportMap,
        boxed: Boxed,
        selected: Path,
        lines: ImportLines,
        places: Mapping[Path, int],
    ) -> None:
        self._supposed = found.imports.supposed
        self._boxed = boxed
        self._selected = selected
        self._own = frozenset(boxed.held[selected])
        self._lines = lines
        self._places = places

    def imports(self, *, is_importer: bool) -> Iterator[Row]:
        """Every import one way, by the box at its other end."""
        boxed = self._boxed
        files: Files = boxed.files if is_importer else boxed.importers
        # For each box, its files at the other end and which of the own each meets.
        found: dict[Path, dict[Path, list[Path]]] = defaultdict(dict)
        for one in sorted(self._own):
            for other in files[one]:
                if other not in self._own:
                    found[boxed.of[other]].setdefault(other, []).append(one)
        count = sum(map(len, found.values()))
        yield Row()
        title = "imports" if is_importer else "imported by"
        said = f"{title} {counted(count, 'file') if count else 'nothing here'}"
        yield Row(((said, "imported line" if is_importer else "importer line"),))
        last = len(self._places)
        for box in sorted(found, key=lambda one: (self._places.get(one, last), one)):
            yield from self._box(box, found[box], is_importer=is_importer)

    def _box(
        self, box: Path, met: Mapping[Path, list[Path]], *, is_importer: bool
    ) -> Iterator[Row]:
        is_file = box in met
        words: tuple[Words, ...] = (
            (f"  {shown(box.name)}{'' if is_file else '/'}", "heading"),
        )
        if not is_file:
            words += ((f" {len(met)} of {len(self._boxed.held[box])}", "note"),)
        if box.parent != self._selected.parent:
            words += ((f"  in {_in(box.parent)}", "note"),)
        is_one_file = self._selected in self._own
        if not (is_file and is_one_file):
            yield Row(words)
        for other in sorted(met)[:MAX_NAMED]:
            if not is_file:
                inner = shown(other.relative_to(box).as_posix())
                words = ((f"    {inner}", "box"),)
                if not is_one_file:
                    yield Row(words)
            for one in met[other][:MAX_NAMED]:
                file_import = FileImport(
                    *((one, other) if is_importer else (other, one))
                )
                where = self._lines.told(file_import, shown(file_import.importer.name))
                said = (*words, (f"\n      at {where}", "note"))
                if not is_one_file:
                    inner = shown(one.relative_to(self._selected).as_posix())
                    how = f"imports {inner} at {where}"
                    if is_importer:
                        how = f"by {self._lines.told(file_import, inner)}"
                    said = ((f"      {how}", "note"),)
                if file_import in self._supposed:
                    said += ((", only supposed", "note"),)
                yield Row(said, file_import)
            if not is_one_file:
                yield from _more(len(met[other]) - MAX_NAMED, "      ")
        yield from _more(len(met) - MAX_NAMED, "    ")

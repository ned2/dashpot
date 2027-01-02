"""Sorts what a map cannot show by itself into what it leaves out, doubts and notes.

Each is in full, and by what it means to a reader, for whoever explains a map. Beside
that it is counted, for whoever has room only for a number of each.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Self

from ..core.text import counted
from .canvas import shown
from .changes import Changes
from .changes_picture import how_compared, not_compared, not_listed
from .entries import (
    ALL,
    Listing,
    Side,
    git_warned,
    hidden,
    may_be_missing,
    not_resolved,
    not_shown,
    remarks_beside,
    server_passed_over,
)
from .import_map import ImportMap
from .import_picture import not_drawn, tests_left_out
from .layers import Boxed, reached, reversed_imports
from .model import FunctionMap
from .outline import LEFT_OUT, NO_MAP


@dataclass(frozen=True, slots=True)
class MapNotes:
    """All that is to be said of one map, each thing in full and once."""

    # What is not on the map.
    left_out: tuple[str, ...] = ()
    # What is on the map and may be wrong or incomplete.
    in_doubt: tuple[str, ...] = ()
    # Any other remark on this one map.
    notes: tuple[str, ...] = ()
    # What holds for every map of the kind, and so is no remark on this one.
    always: tuple[str, ...] = ()


def notes_of_imports(
    found: ImportMap, boxed: Boxed, selected: Path | None, *, unmarked: str = ""
) -> MapNotes:
    """What is to be said of an Import Map, with the doubts of the selection first.

    ``unmarked`` is what its picture leaves out as only what is marked is wanted.
    """
    imports = found.imports
    left_out = [unmarked] if unmarked else []
    if found.tests and not boxed.tests:
        left_out.append(tests_left_out(found))
    if imports.unlisted:
        left_out.append(not_drawn(found))
    own = frozenset(boxed.held.get(selected, ()) if selected is not None else ())
    apart = {*imports.always, *imports.summed}
    return MapNotes(
        _all_shown(left_out),
        _all_shown(_doubts(found, boxed, own)),
        _all_shown(one for one in imports.notes if one not in apart),
        _all_shown(imports.always),
    )


def _doubts(found: ImportMap, boxed: Boxed, own: Collection[Path]) -> Iterator[str]:
    """What is in doubt of each file by its path, those of the selection first."""
    imports = found.imports

    def place(path: Path) -> tuple[bool, bool, Path]:
        return path not in own, path not in boxed.files, path

    for path in sorted({*imports.unread, *imports.doubts}, key=place):
        # A test that has no box can be in doubt too, and what it imports with it.
        where = "" if path in boxed.files else " (not on the map)"
        name = f"{path.as_posix()}{where}"
        if path in imports.unread:
            yield f"{name}: not all it imports could be read"
        yield from (f"{name}: {one}" for one in imports.doubts.get(path, ()))


def doubted(found: ImportMap, files: Iterable[Path]) -> int:
    """How many of some files are in doubt, or were not read in full."""
    # Few files have any, of what can be thousands.
    return len({*found.imports.unread, *found.imports.doubts}.intersection(files))


def left_out_importers(found: ImportMap, own: Collection[Path], *, deep: bool) -> int:
    """How many tests import some files, or with ``deep`` lead to them."""
    importers = reversed_imports(found.shown(tests=True))
    return len((reached(importers, own, deep=deep) & found.tests).difference(own))


def notes_of_function(
    found: FunctionMap,
    beyond: Iterable[tuple[Side, FunctionMap]] = (),
    listing: Listing = ALL,
) -> MapNotes:
    """What is to be said of a Function Map, and of each map opened ``beyond`` it.

    Each of those is given with the side it was opened on, which is all that is drawn
    of it. What is said beside the boxes of the first map, such as the calls of
    libraries, stays there. An opened map has no room for that, so it is here, as is
    how much of it the ``listing`` filters out.
    """
    beyond = [*dict.fromkeys(beyond)]
    left_out = not_shown(found)
    may_lack = [*may_be_missing(found)]
    in_doubt = [*not_resolved(found), *may_lack, *_only_possible(found)]
    notes = [*server_passed_over(found), *git_warned(found)]
    # What was said of the first map in these words goes for an opened one too. A
    # count does not, as that is of other calls.
    told = {*left_out, *may_lack, *notes}
    for side, one in beyond:
        name = f"{one.focus.name} ({one.focus.place})"
        counts = not_resolved(one) if side == "outgoing" else _only_possible(one)
        for said, own, alike in (
            (left_out, _filtered(one, side, listing), not_shown(one)),
            (in_doubt, counts, may_be_missing(one)),
            (
                notes,
                remarks_beside(one, side),
                (*server_passed_over(one), *git_warned(one)),
            ),
        ):
            new = [*own, *(text for text in alike if text not in told)]
            lines = [f"{name}: {text}" for text in new]
            # The same function can be opened on both sides.
            said += [line for line in lines if line not in said]
    return MapNotes(_all_shown(left_out), _all_shown(in_doubt), _all_shown(notes))


def notes_of_entry(found: FunctionMap, past: FunctionMap) -> tuple[str, ...]:
    """What is to be said of the map past one entry that is not said of the first."""
    told = {*not_shown(found), *_in_the_way(found)}
    return _all_shown(
        (
            *remarks_beside(past, "incoming"),
            *remarks_beside(past, "outgoing"),
            *not_resolved(past),
            *_only_possible(past),
            *(one for one in _in_the_way(past) if one not in told),
            *(f"not shown: {one}" for one in not_shown(past) if one not in told),
        )
    )


def _in_the_way(found: FunctionMap) -> Iterator[str]:
    yield from may_be_missing(found)
    yield from server_passed_over(found)
    yield from git_warned(found)


def _filtered(found: FunctionMap, side: Side, listing: Listing) -> Iterator[str]:
    if number := sum(hidden(found, side, listing)):
        yield f"{number} hidden by the filter"


def _only_possible(found: FunctionMap) -> Iterator[str]:
    if unsure := _possible(found):
        yield f"{counted(unsure, 'use')} only possible, listed apart"


def _possible(found: FunctionMap) -> int:
    return sum(one.kind == "possible" for one in found.incoming)


def filtered_out(
    found: FunctionMap, beyond: Iterable[tuple[Side, FunctionMap]], listing: Listing
) -> int:
    """How many entries the ``listing`` filters out, of a map and those opened in it."""
    first: tuple[tuple[Side, FunctionMap], ...] = (
        ("incoming", found),
        ("outgoing", found),
    )
    drawn = dict.fromkeys((*first, *beyond))
    return sum(sum(hidden(one, side, listing)) for side, one in drawn)


@dataclass(frozen=True, slots=True)
class FunctionDoubts:
    """How much of a Function Map, and of those opened in it, is in doubt."""

    # The calls and names of which the server could not say what they are.
    not_resolved: int
    # The files that could not be read.
    not_read: int
    # What the server said is wrong, and what else may have a link that is not there.
    may_be_missing: int
    # The uses that are only possible.
    possible: int

    @classmethod
    def of(
        cls, found: FunctionMap, beyond: Iterable[tuple[Side, FunctionMap]] = ()
    ) -> Self:
        """Count what ``notes_of_function`` says in full, each thing once."""
        maps = {found, *(one for _, one in beyond)}
        after = {found, *(one for side, one in beyond if side == "outgoing")}
        before = {found, *(one for side, one in beyond if side == "incoming")}
        return cls(
            sum(one.unresolved + one.unresolved_names for one in after),
            len({path for one in maps for path in one.unread}),
            len({said for one in maps for said in one.checked.complaints})
            + len({symbol for one in maps for symbol in one.possibly_overridden_by}),
            sum(map(_possible, before)),
        )


def notes_of_changes(changes: Changes) -> MapNotes:
    """What is to be said of the list of what changed."""
    return MapNotes(
        _all_shown(not_listed(changes)),
        _all_shown(not_compared(changes)),
        _all_shown(changes.warnings),
        _all_shown(how_compared(changes)),
    )


def notes_of_outline() -> MapNotes:
    """What is to be said of the list of what a file defines."""
    return MapNotes(left_out=(LEFT_OUT,), always=(NO_MAP,))


def _all_shown(said: Iterable[str]) -> tuple[str, ...]:
    """Text that holds the names of files, safe to draw."""
    return tuple(map(shown, said))

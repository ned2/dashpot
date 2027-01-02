"""Sorts what a map cannot show by itself into what it leaves out, doubts and notes.

The pictures say the first few of each under the boxes. Here each is in full, and
by what it means to a reader, for whoever explains a map or counts what is said of it.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from ..core.text import counted
from .canvas import shown
from .changes import Changes
from .changes_picture import how_compared, not_compared, not_listed
from .entries import (
    Side,
    git_warned,
    may_be_missing,
    not_resolved,
    not_shown,
    remarks_beside,
    server_passed_over,
)
from .import_map import ImportMap
from .import_picture import not_drawn, tests_left_out
from .layers import Boxed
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

    ``unmarked`` is what its picture says is left out as only what is marked is wanted.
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


def notes_of_function(
    found: FunctionMap, beyond: Iterable[tuple[Side, FunctionMap]] = ()
) -> MapNotes:
    """What is to be said of a Function Map, and of each map opened ``beyond`` it.

    Each of those is given with the side it was opened on, which is all that is drawn
    of it. What is said beside the boxes of the first map, such as the calls of
    libraries, stays there. An opened map has no room for that, so it is here.
    """
    left_out = not_shown(found)
    may_lack = [*may_be_missing(found)]
    in_doubt = [*not_resolved(found), *may_lack, *_only_possible(found)]
    notes = [*server_passed_over(found), *git_warned(found)]
    # What was said of the first map in these words goes for an opened one too. A
    # count does not, as that is of other calls.
    told = {*left_out, *may_lack, *notes}
    for side, one in dict.fromkeys(beyond):
        name = f"{one.focus.name} ({one.focus.place})"
        counts = not_resolved(one) if side == "outgoing" else _only_possible(one)
        for said, own, alike in (
            (left_out, (), not_shown(one)),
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


def _only_possible(found: FunctionMap) -> Iterator[str]:
    if unsure := sum(one.kind == "possible" for one in found.incoming):
        yield f"{counted(unsure, 'use')} only possible, listed apart"


def notes_of_changes(changes: Changes) -> MapNotes:
    """What is to be said of the list of what changed."""
    return MapNotes(
        _all_shown(one.removeprefix("not listed: ") for one in not_listed(changes)),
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

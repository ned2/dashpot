"""Find the uses of a name that a language server leaves out without a word.

A server says nothing of a use where it cannot tell the type of what the name is
of, or where it takes the code to be unreachable. So every place that writes the
name is asked about by itself.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path

from .answers import Answers
from .language import Place, Source, is_in, name_place
from .model import Symbol


@dataclass(slots=True)
class LeftOut:
    """Places that write a symbol's name and that the server did not list."""

    # Those the server does say are the symbol, once asked about each.
    uses: set[tuple[Path, Place]] = field(default_factory=set)
    # Those it cannot say anything of, which may be.
    possible: set[tuple[Path, Place]] = field(default_factory=set)


def find_left_out(
    answers: Answers, focus: Symbol, listed: Collection[tuple[Path, Place]]
) -> LeftOut:
    """Ask about every place with a name of a symbol's that is not listed already.

    An import can give a symbol another name, which any file may then use.
    """
    found = LeftOut()
    source = answers.source_of(focus)
    own = {(focus.path, name_place(one)) for one in source.parts(focus)}
    # What is of a class is only reached through it, and has no other name.
    is_member = source.class_of(focus) is not None
    names, waiting = {focus.own_name}, [focus.own_name]
    while waiting:
        name = waiting.pop()
        for file in answers.naming(name):
            if not is_member:
                others = _other_names(answers, file, focus, name) - names
                names |= others
                waiting += sorted(others)
            for place in _written(file, name, focus, is_member=is_member):
                at = file.module.path, place
                if at in listed or at in own:
                    continue
                meaning = answers.meaning(file, place)
                if focus in meaning.symbols:
                    found.uses.add(at)
                elif not meaning.is_known:
                    found.possible.add(at)
    return found


def _other_names(
    answers: Answers, source: Source, focus: Symbol, name: str
) -> set[str]:
    """What a file's imports call a symbol, or what may be it, by another name."""
    found: set[str] = set()
    for place, other in source.renamed.get(name, ()):
        meaning = answers.meaning(source, place)
        if focus in meaning.symbols or not meaning.is_known:
            found.add(other)
    return found


def _written(
    source: Source, name: str, focus: Symbol, *, is_member: bool
) -> list[Place]:
    """Each place of a file that writes a name where it could be a use."""
    places = source.dotted.get(name, frozenset())
    if not is_member:
        places |= source.bare.get(name, frozenset())
    return [
        place
        for place in sorted(places)
        # Giving a name a value is a use of what is there only if that is a value.
        if (focus.is_value or place not in source.stored)
        and not is_in(source.declaring, place)
    ]

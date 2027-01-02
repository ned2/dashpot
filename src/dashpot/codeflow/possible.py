"""Find the uses of a name that a language server leaves out without a word.

A server says nothing of a use where it cannot tell the type of what the name is
of, or where it takes the code to be unreachable. So every place that writes the
name is asked about by itself.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator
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
    """Ask about every place with a symbol's name that is not listed already."""
    found = LeftOut()
    own = {name_place(one) for one in answers.source_of(focus).parts(focus)}
    for source in answers.naming(focus.own_name):
        path = source.module.path
        for place in _written(source, focus, answers):
            if (path, place) in listed or (path == focus.path and place in own):
                continue
            meaning = answers.meaning(source, place)
            if focus in meaning.symbols:
                found.uses.add((path, place))
            elif not meaning.is_known:
                found.possible.add((path, place))
    return found


def _written(source: Source, focus: Symbol, answers: Answers) -> Iterator[Place]:
    """Each place of a file that writes a symbol's name where it could be a use."""
    name = focus.own_name
    places = set(source.dotted.get(name, ()))
    if answers.source_of(focus).class_of(focus) is None:
        for one in {name, *source.renamed.get(name, ())}:
            places |= source.bare.get(one, frozenset())
    for place in sorted(places):
        # Setting a name is a use of what is there only where that is a value.
        is_other = place in source.stored and not focus.is_value
        if not is_other and not is_in(source.declaring, place):
            yield place

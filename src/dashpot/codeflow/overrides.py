"""Find what a method or field replaces in the classes its own builds on, and what replaces it."""

from __future__ import annotations

from dataclasses import dataclass

from .answers import Answers
from .language import name_place
from .model import Symbol


@dataclass(frozen=True, slots=True)
class Overrides:
    """Both ways that a member of a class and those of other classes stand in."""

    # The nearest one of each base class, and down each line of subclasses.
    above: tuple[Symbol, ...] = ()
    below: tuple[Symbol, ...] = ()
    # Whether a base class could not be read, as one of a library is not.
    has_unread_base: bool = False
    # Whether the code says that it replaces something that was not found.
    is_outside: bool = False
    # Whether the server cannot say what builds on a class.
    is_below_unknown: bool = False


def find_overrides(answers: Answers, focus: Symbol) -> Overrides:
    """What a symbol replaces and what replaces it; nothing unless it is a class's."""
    source = answers.source_of(focus)
    owner = source.class_of(focus)
    if owner is None or focus.kind == "class" or name_place(focus) in source.private:
        return Overrides()
    above, has_unread_base = _above(answers, owner, focus.own_name)
    is_marked = any(
        name_place(one) in source.claims_override for one in source.parts(focus)
    )
    return Overrides(
        above=above,
        below=_below(answers, owner, focus.own_name),
        has_unread_base=has_unread_base,
        is_outside=is_marked and not above,
        is_below_unknown=not answers.knows_subclasses,
    )


def _above(
    answers: Answers, owner: Symbol, name: str
) -> tuple[tuple[Symbol, ...], bool]:
    """The nearest member by a name up each line of bases, and if one is unread."""
    found: dict[Symbol, None] = {}
    has_unread = False
    seen = {owner}
    # Each class, and whether one below it already has the name.
    waiting = [(owner, False)]
    while waiting:
        one, is_replaced = waiting.pop(0)
        source = answers.source_of(one)
        has_unread = has_unread or name_place(one) in source.nameless_bases
        for place in source.bases.get(name_place(one), ()):
            meant = answers.meaning(source, place).symbols
            bases = [base for base in meant if base.kind == "class"]
            has_unread = has_unread or not bases
            for base in bases:
                if base in seen:
                    continue
                seen.add(base)
                member = answers.source_of(base).member(base, name)
                if member is not None and not is_replaced:
                    found[member] = None
                waiting.append((base, is_replaced or member is not None))
    return tuple(found), has_unread


def _below(answers: Answers, owner: Symbol, name: str) -> tuple[Symbol, ...]:
    """The nearest member by a name down each line of subclasses."""
    found: dict[Symbol, None] = {}
    seen = {owner}
    waiting = [owner] if answers.knows_subclasses else []
    while waiting:
        for one in answers.subclasses(waiting.pop(0)):
            if one in seen:
                continue
            seen.add(one)
            member = answers.source_of(one).member(one, name)
            if member is None:
                waiting.append(one)
            else:
                found[member] = None
    return tuple(found)

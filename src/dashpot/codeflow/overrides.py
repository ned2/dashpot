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
    # Members of classes that build on something the server cannot tell, which may
    # be the class itself or one below it.
    possibly_below: tuple[Symbol, ...] = ()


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
    below, possibly_below = _replacing(answers, owner, focus.own_name)
    return Overrides(
        above=above,
        below=below,
        possibly_below=possibly_below,
        has_unread_base=has_unread_base,
        is_outside=is_marked and not above,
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
            meaning = answers.meaning(source, place)
            bases = [base for base in meaning.symbols if base.kind == "class"]
            is_read = bool(bases) and len(bases) == len(meaning.symbols)
            has_unread = has_unread or meaning.is_missing or not is_read
            for base in bases:
                if base in seen:
                    continue
                seen.add(base)
                member = answers.source_of(base).member(base, name)
                if member is not None and not is_replaced:
                    found[member] = None
                waiting.append((base, is_replaced or member is not None))
    return tuple(found), has_unread


def _replacing(
    answers: Answers, owner: Symbol, name: str
) -> tuple[tuple[Symbol, ...], tuple[Symbol, ...]]:
    """The nearest member by a name down each line of subclasses, and any that may be.

    A server says nothing of a subclass where it cannot tell what that builds on,
    and some say nothing of subclasses at all. So the bases of every class that has
    a member by the name are read too.
    """
    found = dict.fromkeys(_below(answers, owner, name))
    possible: dict[Symbol, None] = {}
    for source in answers.naming(name):
        for one in source.symbols:
            if one.kind != "class" or one == owner:
                continue
            member = source.member(one, name)
            if member is None or member in found:
                continue
            is_below = _is_below(answers, one, owner, name)
            if is_below is None:
                possible[member] = None
            elif is_below:
                found[member] = None
    return tuple(found), tuple(possible)


def _is_below(answers: Answers, one: Symbol, owner: Symbol, name: str) -> bool | None:
    """Whether a class builds on another, with none between that has the name.

    ``None`` is where that cannot be told.
    """
    is_known = True
    seen = {one}
    waiting = [one]
    while waiting:
        at = waiting.pop()
        source = answers.source_of(at)
        is_known = is_known and name_place(at) not in source.nameless_bases
        for place in source.bases.get(name_place(at), ()):
            meaning = answers.meaning(source, place)
            bases = [base for base in meaning.symbols if base.kind == "class"]
            if owner in bases:
                return True
            # A name can be given a class in one place and something else in another.
            is_told = len(bases) == len(meaning.symbols) and not meaning.is_missing
            is_known = is_known and is_told
            for base in bases:
                if base in seen or answers.source_of(base).member(base, name):
                    continue
                seen.add(base)
                waiting.append(base)
    return False if is_known else None


def _below(answers: Answers, owner: Symbol, name: str) -> tuple[Symbol, ...]:
    """Those of them that the server itself can tell of."""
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

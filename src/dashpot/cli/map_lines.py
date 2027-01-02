"""The lines ``dashpot map --print`` shows of a Function Map."""

from __future__ import annotations

from collections.abc import Iterator

from ..codeflow.languages import language_of
from ..codeflow.model import FunctionMap, Link, LinkKind, NotSought, Symbol
from ..core.text import counted

# What the links of each kind are headed with, in the order they are shown.
_INCOMING: tuple[tuple[LinkKind, str], ...] = (
    ("calls", "called by"),
    ("writes", "set by"),
    ("reads", "read by"),
    ("mentions", "named by"),
    ("possible", "possibly used by"),
)
_OUTGOING: tuple[tuple[LinkKind, str], ...] = (
    ("calls", "calls"),
    ("writes", "sets"),
    ("reads", "reads"),
    ("mentions", "names"),
)
_NOT_SOUGHT: dict[NotSought, str] = {
    "unnamed": "uses that do not write its name in code, as by a string or a framework",
    "declarations": (
        "imports of it, lists or statements that only name it, as an export does, and code that "
        "puts something else in its place"
    ),
    "by-shape": "uses through a class that its own fits without naming it as a base",
    "keywords": "places that give or match a value by its name, and that the server does not list",
    "outside-bases": (
        "uses through a base class that is outside this checkout or could not be told"
    ),
    "parameters": "parameters that a framework fills by their name, as pytest does with a fixture",
}


def function_map_lines(found: FunctionMap) -> Iterator[str]:
    """A Function Map as text: each link in and out, and what could not be told.

    Finding none is said as what was found, never as there being none.
    """
    focus = found.focus
    yield f"{focus.name}  {focus.place}"
    for decorator in found.decorators:
        yield f"decorated with {decorator}"
    yield from _replaced(found)
    yield ""
    yield from _incoming(found)
    yield ""
    yield from _outgoing(found)
    yield from _after_a_blank(_not_listed(found))
    yield from _after_a_blank(_in_the_way(found))
    yield ""
    yield _asked(found)
    yield ""
    yield "Not shown:"
    for reason in found.checked.not_sought:
        yield f"  {_NOT_SOUGHT[reason]}"
    yield "  what it names only as a type or to reach something in it, and fields it gives a value by keyword"
    suffixes = ", ".join(language_of(found.focus.path).suffixes)
    yield f"  anything in a file whose name does not end in {suffixes}"


def _asked(found: FunctionMap) -> str:
    """Which language server answered, and which of the project's own did not."""
    asked = f"{found.checked.server} was asked"
    if (passed_over := found.checked.passed_over) is None:
        return asked
    own = " and ".join(passed_over.programs)
    return f"{asked}, and not the project's own {own}: {passed_over.reason}"


def _replaced(found: FunctionMap) -> Iterator[str]:
    for one in found.overrides:
        yield f"overrides {_named(one)}"
    if found.overrides_outside:
        yield "overrides one that was not found in this checkout"
    for one in found.overridden_by:
        yield f"overridden by {_named(one)}"
    for one in found.possibly_overridden_by:
        yield (
            f"possibly overridden by {_named(one)}: {found.checked.server} cannot "
            "tell what its class builds on"
        )


def _incoming(found: FunctionMap) -> Iterator[str]:
    if not found.is_found_used:
        yield f"{found.checked.server} found no use of it in the files that the Code Map reads"
    for kind, heading in _INCOMING:
        links = [link for link in found.incoming if link.kind == kind]
        if links:
            yield f"{heading} ({len(links)})"
        for link in links:
            user = link.source
            yield f"  {user.name}  {user.path.as_posix()}:{_used_at(link)}"
    if any(link.kind == "possible" or link.possible_lines for link in found.incoming):
        yield f"Where a use is only possible, {found.checked.server} cannot tell."
    if found.run_unseen is not None:
        yield f"{found.run_unseen}."


def _outgoing(found: FunctionMap) -> Iterator[str]:
    if not found.outgoing:
        yield (
            f"{found.checked.server} found nothing that it uses in the rest of "
            "this checkout"
        )
    for kind, heading in _OUTGOING:
        links = [link for link in found.outgoing if link.kind == kind]
        if links:
            yield f"{heading} ({len(links)})"
        for link in links:
            yield f"  {_named(link.target)}"


def _not_listed(found: FunctionMap) -> Iterator[str]:
    if found.within:
        yield f"{counted(found.within, 'use')} of its own code, not listed"
    if found.outside:
        yield (
            f"{counted(found.outside, 'call')} of libraries, or of files that "
            "the Code Map does not read"
        )
    if found.unresolved:
        yield f"{counted(found.unresolved, 'call')} that could not be followed"
    if found.unresolved_names:
        yield (
            f"{counted(found.unresolved_names, 'name')} that it reads or sets and "
            f"{found.checked.server} cannot tell the meaning of"
        )


def _in_the_way(found: FunctionMap) -> Iterator[str]:
    for path in found.unread:
        yield f"could not be read: {path.as_posix()}"
    for warning in found.listing_warnings:
        yield f"git said while listing the files: {warning}"
    for complaint in found.checked.complaints:
        yield f"{found.checked.server} said: {complaint}"


def _after_a_blank(lines: Iterator[str]) -> Iterator[str]:
    """Some lines after a blank one; nothing where there are none."""
    for index, line in enumerate(lines):
        if index == 0:
            yield ""
        yield line


def _used_at(link: Link) -> str:
    """The lines of a link, those of another or a doubtful use told apart."""
    parts = [_listed(link.lines)]
    if link.other_lines:
        parts.append(f"also {_listed(link.other_lines)}")
    if link.possible_lines:
        parts.append(f"possibly {_listed(link.possible_lines)}")
    return "; ".join(parts)


def _listed(lines: tuple[int, ...]) -> str:
    return ", ".join(str(line) for line in lines)


def _named(symbol: Symbol) -> str:
    return f"{symbol.name}  {symbol.place}"

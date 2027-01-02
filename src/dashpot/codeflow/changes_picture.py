"""Draws what changed in a checkout: each file, and under it what changed in it.

It is a picture as a Function Map's is, so that one widget can show both. The files
of tests are in one group, which is closed at first, and only so many of the rest are
opened by themselves, so a change of thousands is never drawn whole unasked.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from rich.cells import cell_len

from ..core.text import counted
from .canvas import Role, Span, Tint, in_rows, shown, wrapped
from .changes import ChangedSymbol, Changes, FileChanges
from .entries import tint_of
from .picture import Node, Picture

# The key of the group of tests. No file has it, as its name ends in no suffix.
TESTS = "tests"
# The most that files open by themselves together, and that one of them may have.
MOST_OPENED = 200
MOST_IN_ONE = 40
# The most cells that names take before what they are, unless one name is longer.
_NAMES = 44
# The cells between a name and what it is.
_BETWEEN = 2
# The fewest cells that what is said under the list is given.
_NOTE = 20
# The most paths that one note names.
_NAMED = 20
# What a row that can be opened starts with, open and closed.
_OPEN, _CLOSED = "▾ ", "▸ "


@dataclass(frozen=True, slots=True)
class ChangeRow:
    """One row of the list: a file, something changed in one, or the tests."""

    key: str
    indent: int
    name: str
    about: str
    # None for the group of tests.
    file: FileChanges | None = None
    changed: ChangedSymbol | None = None
    # Whether what is in it is listed; None where nothing is.
    is_open: bool | None = None


def rows_of(changes: Changes, toggled: Mapping[str, bool]) -> tuple[ChangeRow, ...]:
    """What is listed, where ``toggled`` has what a person opened or closed."""
    code = [one for one in changes.files if not one.in_tests]
    tests = [one for one in changes.files if one.in_tests]
    rows = [*_file_rows(code, toggled, 0)]
    if tests:
        # With nothing else to see, they are what there is to see.
        is_open = toggled.get(TESTS, not code)
        told = f"{counted(len(tests), 'file')}, {_tally(tests)}"
        rows.append(ChangeRow(TESTS, 0, "tests", told, is_open=is_open))
        if is_open:
            rows += _file_rows(tests, toggled, 1)
    return tuple(rows)


def _file_rows(
    files: Sequence[FileChanges], toggled: Mapping[str, bool], indent: int
) -> Iterator[ChangeRow]:
    left = MOST_OPENED
    for one in files:
        key, held = one.path.as_posix(), len(one.symbols)
        is_open = held <= min(left, MOST_IN_ONE)
        left -= held if is_open else 0
        is_open = toggled.get(key, is_open)
        yield ChangeRow(
            key,
            indent,
            shown(key),
            about_file(one),
            one,
            is_open=is_open if held else None,
        )
        if is_open:
            yield from _symbol_rows(one, indent + 1)


def _symbol_rows(one: FileChanges, indent: int) -> Iterator[ChangeRow]:
    times: dict[str, int] = {}
    for changed in one.symbols:
        name = changed.symbol.name
        times[name] = times.get(name, 0) + 1
        key = f"{one.path.as_posix()}:{name}:{times[name]}"
        about = f"{_state(changed)} {changed.symbol.kind} :{changed.symbol.name_line}"
        yield ChangeRow(key, indent, shown(name), about, one, changed)


def _state(changed: ChangedSymbol) -> str:
    return "new" if changed.is_new else "changed"


def about_file(one: FileChanges) -> str:
    """What differs in a file, in a few words."""
    said: list[str] = []
    if one.is_new:
        said.append("new file")
    if one.former is not None:
        said.append(f"moved from {shown(one.former.as_posix())}")
    new = sum(changed.is_new for changed in one.symbols)
    for count, state in (
        (len(one.symbols) - new, "changed"),
        (0 if one.is_new else new, "new"),
        (one.deleted, "deleted"),
    ):
        if count:
            said.append(f"{count} {state}")
    if one.is_new:
        # All of it is new, so what is outside is no news unless there is no more.
        said.append(f"{len(one.symbols)} in it" if one.symbols else "nothing to list")
    elif one.outside:
        said.append("code outside" if one.symbols else "only code outside")
    elif one.is_same_text:
        said.append("same text" if one.former else "only its mode")
    elif not one.symbols and not one.deleted:
        said.append("only its order or blank lines")
    return ", ".join(said)


def _tally(files: Sequence[FileChanges]) -> str:
    return f"{sum(len(one.symbols) for one in files)} new or changed"


def draw_changes(changes: Changes, rows: Sequence[ChangeRow], *, width: int) -> Picture:
    """The rows that are listed of some changes, and the notes under them."""
    spans: list[Span] = []

    def say(text: str, role: Role = "note") -> None:
        for line in wrapped(shown(text), max(width, _NOTE)):
            row = spans[-1].row + 1 if spans else 0
            spans.append(Span(row, 0, line, role))

    code = [one for one in changes.files if not one.in_tests]
    tests = [one for one in changes.files if one.in_tests]
    said = "nothing that the Code Map reads is new or changed outside tests"
    if code:
        said = f"{_tally(code)} in {counted(len(code), 'file')} outside tests"
    if tests:
        said += f", and {_tally(tests)} in {counted(len(tests), 'file')} of tests"
    say(f"what changed in {changes.title}", "title")
    say(said, "place")
    nodes: list[Node] = []
    names = [_drawn_name(one) for one in rows]
    reach = [
        2 * one.indent + cell_len(name) for one, name in zip(rows, names, strict=True)
    ]
    place = max((one for one in reach if one <= _NAMES), default=0) + _BETWEEN
    top = spans[-1].row + 2
    for row, (one, name, end) in enumerate(zip(rows, names, reach, strict=True), top):
        role: Role = "name" if one.changed else "group"
        tint: Tint | None = tint_of(one.changed.symbol) if one.changed else None
        column = 2 * one.indent
        spans.append(Span(row, column, name, role, one.key, tint))
        beside = max(place, end + _BETWEEN)
        spans.append(Span(row, beside, one.about, "place", one.key))
        nodes.append(Node(one.key, None, None, "", 0, row, column, cell_len(name)))
    # A blank row, which the notes come after.
    spans.append(Span(spans[-1].row + 1, 0, "", "note"))
    start = spans[-1].row + 1
    for text in notes_of(changes):
        say(text)
    height = spans[-1].row + 1
    return Picture(
        max(one.end for one in spans),
        in_rows(spans, height),
        tuple(nodes),
        range(start, height),
    )


def _drawn_name(one: ChangeRow) -> str:
    if one.changed is not None:
        return f"  {one.name}"
    if one.is_open is None:
        return f"  {one.name}"
    return (_OPEN if one.is_open else _CLOSED) + one.name


def notes_of(changes: Changes) -> Iterator[str]:
    """What the list leaves out, or could not tell."""
    yield from not_listed(changes, _NAMED)
    yield from not_compared(changes, _NAMED)
    yield from changes.warnings
    yield from how_compared(changes)


def not_listed(changes: Changes, most: int | None = None) -> Iterator[str]:
    """What changed and is in no row, of which ``most`` are named, or every one."""
    gone = [(one.path, one.deleted) for one in changes.files if one.deleted]
    gone += [(one.path, one.deleted) for one in changes.deleted if one.deleted]
    if gone:
        number = sum(count for _, count in gone)
        held = [f"{count} in {path.as_posix()}" for path, count in gone]
        said = counted(number, "deleted function, class or value")
        if number != 1:
            said = f"{number} deleted functions, classes and values"
        yield f"not listed: {said}: {_some(held, most)}"
    if changes.deleted:
        paths = _some([one.path.as_posix() for one in changes.deleted], most)
        yield f"{counted(len(changes.deleted), 'deleted file')}: {paths}"
    if changes.others:
        paths = _some([one.as_posix() for one in changes.others], most)
        number = counted(len(changes.others), "changed file")
        yield f"{number} that the Code Map does not read: {paths}"


def not_compared(changes: Changes, most: int | None = None) -> Iterator[str]:
    """The files that may have changed in more than is listed, and why."""
    if changes.unread:
        held = [f"{path.as_posix()} ({why})" for path, why in changes.unread]
        yield f"{counted(len(held), 'file')} not compared: {_some(held, most)}"


def how_compared(changes: Changes) -> Iterator[str]:
    """What the words of the list mean, and what it can never tell."""
    if any(one.outside and not one.is_new for one in changes.files):
        yield (
            '"code outside" is code in no function, class or value, such as an '
            "import, which has no entry of its own"
        )
    yield (
        "compared by name within each file: what was renamed is new and deleted, and "
        "what only moved within its file is not listed"
    )


def _some(held: Sequence[str], most: int | None) -> str:
    more = 0 if most is None else len(held) - most
    return ", ".join(held[:most]) + (f" and {more} more" if more > 0 else "")


def key_near(
    rows: Sequence[ChangeRow], key: str, before: Sequence[ChangeRow] = ()
) -> str:
    """The key itself where it is listed still, else what holds or held it, or is near.

    ``before`` is what was listed when it was selected.
    """
    keys = [one.key for one in rows]
    if key in keys or not keys:
        return key if key in keys else ""
    was = next((one for one in before if one.key == key), None)
    if was is not None and was.file is not None:
        path = was.file.path.as_posix()
        if path in keys:
            return path
        if was.file.in_tests and TESTS in keys:
            return TESTS
        at = [one.key for one in before].index(key)
        return keys[min(at, len(keys) - 1)]
    return keys[0]

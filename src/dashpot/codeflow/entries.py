"""What a Function Map's picture lists on each side, and says of it in words.

It is the one place where the picture reads what kind a link is. Where
everything goes is ``picture``'s.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from rich.cells import cell_len

from ..core.text import counted
from .canvas import Tint, shown
from .languages import language_of
from .model import MODULE, FunctionMap, Link, LinkKind, NotSought, Symbol

Side = Literal["incoming", "outgoing"]

# Above this many entries a side shows its functions by file, then its files
# by directory.
GROUP_ABOVE = 12
# The most files, or warnings, that the picture names one by one.
_NAMED = 5


@dataclass(frozen=True, slots=True)
class Entry:
    """One thing beside the Focus: a Symbol, or a group that opens in place."""

    key: str
    label: str
    # Its file and the line to read it at, with what there is to say of the link.
    place: str = ""
    symbol: Symbol | None = None
    line: int = 0
    # Every line that makes the link, in the file of what uses the other, and
    # those that only may.
    uses: tuple[int, ...] = ()
    possible_uses: tuple[int, ...] = ()
    # Whether it is linked other than by a call, which dashes its line.
    is_dashed: bool = False
    # Whether the link is only possible.
    is_unsure: bool = False
    # How deep inside opened groups it is.
    indent: int = 0
    members: tuple[Entry, ...] = ()
    is_open: bool = False
    # Whether it is what this path came through already, the Focus included.
    is_repeat: bool = False
    label_width: int = field(init=False)
    place_width: int = field(init=False)

    def __post_init__(self) -> None:
        """Measure the text once, as every step of placing asks for it."""
        object.__setattr__(self, "label_width", cell_len(self.spelled))
        object.__setattr__(self, "place_width", cell_len(self.place))

    @property
    def is_group(self) -> bool:
        """Whether it stands for several entries rather than one Symbol."""
        return bool(self.members)

    @property
    def spelled(self) -> str:
        """Its label, with the mark of an open or folded group."""
        mark = ""
        if self.is_group:
            mark = "▾ " if self.is_open else "▸ "
        return mark + self.label

    @property
    def tint(self) -> Tint | None:
        """How its name is coloured."""
        return None if self.symbol is None else tint_of(self.symbol)


@dataclass(frozen=True, slots=True)
class Listing:
    """How a person has chosen to see what a side lists."""

    # The keys of the groups to open; None opens every one.
    opened: Collection[str] | None = ()
    # What a name or path must hold, in lower case. Then every group is open but
    # those ``folded``, as what it finds may be in any.
    matching: str = ""
    folded: Collection[str] = ()
    # Whether what the Focus uses is by file, and not in the order of use.
    by_file: bool = False

    def is_open(self, key: str) -> bool:
        """Whether the group with a key is open."""
        if self.matching:
            return key not in self.folded
        return self.opened is None or key in self.opened

    def keeps(self, symbol: Symbol) -> bool:
        """Whether the filter lets a Symbol be listed."""
        texts = (symbol.name, symbol.path.as_posix())
        return any(self.matching in one.lower() for one in texts)


# Everything, with each group folded.
ALL = Listing()


@dataclass(frozen=True, slots=True)
class Paths:
    """How a picture writes the path of a file, as short as says which it is."""

    # The ``src/<name>/`` that is left off, or nothing.
    shared: str = ""
    # Files, and a name in each directory, that would be written as another is,
    # and so are written in full.
    alike: frozenset[Path] = frozenset()
    # Whether a file is given by its name alone, to save width.
    bare: bool = False

    @classmethod
    def around(cls, found: FunctionMap, beyond: Iterable[FunctionMap] = ()) -> Paths:
        """Leave off ``src/<name>/`` where only one such directory is in a map.

        ``beyond`` has the maps drawn with it, whose files must be told apart too.
        """
        tops = {
            path.parts[1]
            for path in _files_of(found)
            if len(path.parts) > 2 and path.parts[0] == "src"
        }
        paths = cls(f"src/{tops.pop()}/" if len(tops) == 1 else "")
        written: dict[str, set[Path]] = defaultdict(set)
        for one in (found, *beyond):
            for path in _files_of(one):
                # A directory can head a group, and is told from others too.
                for named in (path, _in_directory(path.parent)):
                    written[paths.short(named)].add(named)
        alike = [held for held in written.values() if len(held) > 1]
        return replace(paths, alike=frozenset().union(*alike))

    def short(self, path: Path) -> str:
        """A path without what every file of its source directory shares."""
        name = path.as_posix()
        if path in self.alike:
            return shown(name)
        if self.shared and name.startswith(self.shared):
            return shown(name.removeprefix(self.shared))
        if "src" in path.parts[:-2]:
            # The name after ``src`` says which of several directories it is.
            return shown("/".join(path.parts[path.parts.index("src") + 1 :]))
        return shown(name)

    def at(self, path: Path) -> str:
        """A path as it is given beside a name."""
        return shown(path.name) if self.bare else self.short(path)


def _in_directory(directory: Path) -> Path:
    """A path in a directory, which is shortened as its files are."""
    return directory / "_"


def _files_of(found: FunctionMap) -> set[Path]:
    symbols = [found.focus, *found.overrides, *found.overridden_by]
    symbols += [one.source for one in found.incoming]
    symbols += [one.target for one in found.outgoing]
    return {one.path for one in symbols}


def tint_of(symbol: Symbol) -> Tint | None:
    """How the name of a Symbol is coloured."""
    if symbol.is_value:
        return "value"
    if symbol.kind == "class":
        return "class"
    return "module" if symbol.name == MODULE else None


def symbols_in(entries: Iterable[Entry]) -> int:
    """How many Symbols entries stand for, those inside groups included."""
    return sum(symbols_in(one.members) if one.is_group else 1 for one in entries)


# --- What a kind of link means to the picture --------------------------------

# Where a link is listed: among the rest, or in a group of its own.
_Section = Literal["near", "values", "overriding", "possible"]


@dataclass(frozen=True, slots=True)
class _Reading:
    """How one kind of link is shown: where, with which line, in which words."""

    section: _Section = "near"
    is_dashed: bool = True
    # What is said of it after its place.
    remark: str = ""


def _reading(kind: LinkKind, side: Side) -> _Reading:
    match kind:
        case "calls":
            return _Reading(is_dashed=False)
        case "mentions":
            return _Reading(remark="mentioned")
        case "possible":
            return _Reading("possible", remark="possible")
        case "reads" if side == "incoming":
            return _Reading(is_dashed=False)
        case "writes" if side == "incoming":
            return _Reading(is_dashed=False, remark="sets it")
        case "reads":
            return _Reading("values")
        case "writes":
            return _Reading("values", remark="set here")


def _entry(
    symbol: Symbol,
    side: Side,
    line: int,
    reading: _Reading,
    paths: Paths,
    *,
    also: str = "",
    uses: tuple[int, ...] = (),
    possible_uses: tuple[int, ...] = (),
) -> Entry:
    section = reading.section
    # A colour never says it alone, unless the group it is in says it too.
    kind = "" if section == "values" else _kind_said(symbol)
    said = ", ".join(one for one in (kind, reading.remark) if one)
    place = f"{paths.at(symbol.path)}:{line}"
    place += f" ({said})" if said else ""
    # Nothing else has both its place and its name.
    what = f"{symbol.path.as_posix()}:{symbol.name_line}:{symbol.column}:{symbol.name}"
    return Entry(
        key=f"{side}:{section}:{what}",
        label=shown(symbol.name),
        place=place + also,
        symbol=symbol,
        line=line,
        uses=uses,
        possible_uses=possible_uses,
        is_dashed=reading.is_dashed,
        is_unsure=section == "possible",
    )


def _linked(link: Link, side: Side, paths: Paths) -> Entry:
    symbol = link.source if side == "incoming" else link.target
    # A caller is read at its call, and a callee where it is defined.
    at_use = side == "incoming" and link.lines
    line = link.lines[0] if at_use else symbol.name_line
    unsure = len(link.possible_lines)
    also = f" (+{unsure} possible)" if unsure else ""
    sure, possible = {*link.other_lines}, {*link.possible_lines}
    # The lines are of the link's own kind, which can itself be only possible.
    (possible if link.kind == "possible" else sure).update(link.lines)
    return _entry(
        symbol,
        side,
        line,
        _reading(link.kind, side),
        paths,
        also=also,
        uses=tuple(sorted(sure)),
        possible_uses=tuple(sorted(possible - sure)),
    )


def _kind_said(symbol: Symbol) -> str:
    """The kind of a Symbol whose name is coloured for it, as ``<module>`` says its own."""
    return symbol.kind if tint_of(symbol) in ("class", "value") else ""


# --- What each side lists ----------------------------------------------------


def leads_on(found: FunctionMap, side: Side) -> bool:
    """Whether a map has any entry on a side, a filter aside."""
    if side == "incoming":
        return bool(found.incoming or found.overrides)
    return bool(found.outgoing or found.overridden_by)


def _hidden(found: FunctionMap, side: Side, listing: Listing) -> tuple[int, int]:
    """How many entries of a side the filter hides, and how many possible ones."""
    if side == "incoming":
        links = [(one.source, one.kind) for one in found.incoming]
        replaced = found.overrides
    else:
        links = [(one.target, one.kind) for one in found.outgoing]
        replaced = found.overridden_by
    lost = [kind for symbol, kind in links if not listing.keeps(symbol)]
    unsure = lost.count("possible")
    others = sum(not listing.keeps(one) for one in replaced)
    return len(lost) - unsure + others, unsure


def entries_beside(
    found: FunctionMap,
    side: Side,
    paths: Paths,
    listing: Listing = ALL,
    prefix: str = "",
) -> list[Entry]:
    """The entries of one side, from the top, with those of each opened group.

    Callers are nearest the Focus's own file first, and callees in the order
    they are used unless the ``listing`` has them by file. Tests, values and
    possible uses each have a group, as has each file, then each directory, where
    there are many. Every key starts with ``prefix``.
    """
    focus = found.focus
    links = found.incoming if side == "incoming" else found.outgoing
    sections: dict[_Section, list[Entry]] = defaultdict(list)
    for link in links:
        if not listing.keeps(link.source if side == "incoming" else link.target):
            continue
        section = _reading(link.kind, side).section
        sections[section].append(_linked(link, side, paths))
    if side == "incoming" or listing.by_file:
        for held in sections.values():
            held.sort(key=lambda one: _nearness(one, focus))
    near, tests = sections["near"], []
    # What a test calls is what it does, whether or not that is in the tests too.
    if side == "incoming" or not focus.in_tests:
        near, tests = _parted(near)
    listed: list[Entry] = []
    if side == "incoming":
        # Callers may name these in place of the Focus, so they are never folded.
        replaced = _Reading("overriding", remark="overridden")
        listed = [
            _entry(one, side, one.name_line, replaced, paths)
            for one in found.overrides
            if listing.keeps(one)
        ]
    listed += _gathered(near, side, paths)
    if side == "outgoing":
        listed += _overriding(found, paths, listing)
    if tests:
        label = counted(len(tests), "test")
        listed.append(_group(f"{side}:tests", label, _by_file(tests, side, paths)))
    if values := sections["values"]:
        label = f"{counted(len(values), 'value')} used"
        listed.append(_group(f"{side}:values", label, _by_file(values, side, paths)))
    if unsure := sections["possible"]:
        # Apart from the rest, and never counted with it: these are not links yet.
        noun = "possible use" if focus.is_value else "possible caller"
        label = counted(len(unsure), noun)
        listed.append(_group(f"{side}:possible", label, _by_file(unsure, side, paths)))
    return list(_opened(listed, listing, prefix, 0))


def _overriding(found: FunctionMap, paths: Paths, listing: Listing) -> Iterator[Entry]:
    """What replaces the Focus in a subclass, which may run in its place."""
    reading = _Reading("overriding", remark="overrides it")
    entries = [
        _entry(one, "outgoing", one.name_line, reading, paths)
        for one in found.overridden_by
        if listing.keeps(one)
    ]
    entries.sort(key=lambda one: _nearness(one, found.focus))
    tests: list[Entry] = []
    if not found.focus.in_tests:
        entries, tests = _parted(entries)
    for held, where, most in ((entries, "", GROUP_ABOVE), (tests, " in tests", 1)):
        if len(held) <= most:
            yield from held
            continue
        label = f"{counted(len(held), 'override')}{where}"
        key = f"outgoing:overriding{where}"
        yield _group(key, label, _by_file(held, "outgoing", paths))


def _parted(entries: Iterable[Entry]) -> tuple[list[Entry], list[Entry]]:
    """Entries outside tests, and those in them."""
    near: list[Entry] = []
    tests: list[Entry] = []
    for one in entries:
        (tests if _symbol(one).in_tests else near).append(one)
    return near, tests


def _symbol(entry: Entry) -> Symbol:
    """An entry's Symbol, or the first of a group's."""
    return entry.symbol or _symbol(entry.members[0])


def _nearness(entry: Entry, focus: Symbol) -> tuple[int, str, int]:
    """The Focus's own file first, then by how little of the path is shared."""
    path = _symbol(entry).path
    if path == focus.path:
        return (-1, "", entry.line)
    shared = 0
    for mine, other in zip(focus.path.parts[:-1], path.parts[:-1], strict=False):
        if mine != other:
            break
        shared += 1
    away = len(focus.path.parts) + len(path.parts) - 2 - 2 * shared
    return (away, path.as_posix(), entry.line)


def _group(key: str, label: str, members: Iterable[Entry]) -> Entry:
    held = tuple(members)
    return Entry(
        key=key,
        label=label,
        members=held,
        is_dashed=all(one.is_dashed for one in held),
        is_unsure=all(one.is_unsure for one in held),
    )


def _gathered(entries: list[Entry], side: Side, paths: Paths) -> list[Entry]:
    """Entries as they are, or where they are many by file, then by directory."""
    if len(entries) <= GROUP_ABOVE:
        return entries
    files = _by_file(entries, side, paths)
    return _by_directory(files, side, paths) if len(files) > GROUP_ABOVE else files


def _by_file(entries: Sequence[Entry], side: Side, paths: Paths) -> list[Entry]:
    """Entries under their files, each file where its first entry would be."""
    held: dict[Path, list[Entry]] = defaultdict(list)
    for one in entries:
        held[_symbol(one).path].append(one)
    files: list[Entry] = []
    for path, members in held.items():
        if len(members) == 1:
            files += members
            continue
        # Under its file's own heading, a place is only a line.
        above = paths.at(path)
        members = [replace(one, place=one.place.removeprefix(above)) for one in members]
        section = members[0].key.split(":", 2)[1]
        # A test's entries are of the same section as what is not a test's.
        key = f"{side}:{section}:file:{path.as_posix()}"
        files.append(_group(key, f"{paths.short(path)}  {len(members)}", members))
    return files


def _by_directory(files: Sequence[Entry], side: Side, paths: Paths) -> list[Entry]:
    held: dict[Path, list[Entry]] = defaultdict(list)
    for one in files:
        held[_symbol(one).path.parent].append(one)
    groups: list[Entry] = []
    for directory, members in held.items():
        if len(members) == 1:
            groups += members
            continue
        name = paths.short(_in_directory(directory)).removesuffix("_") or "./"
        key = f"{side}:directory:{directory.as_posix()}"
        groups.append(_group(key, f"{name}  {symbols_in(members)}", members))
    return groups


def _opened(
    entries: Iterable[Entry], listing: Listing, prefix: str, indent: int
) -> Iterator[Entry]:
    for one in entries:
        key = prefix + one.key
        is_open = one.is_group and listing.is_open(key)
        yield replace(one, key=key, indent=indent, is_open=is_open)
        if is_open:
            yield from _opened(one.members, listing, prefix, indent + 1)


# --- What is said in words ---------------------------------------------------


def titles(found: FunctionMap) -> tuple[str, str]:
    """The heading of each side."""
    return ("USED BY", "USES") if found.focus.is_value else ("CALLERS", "CALLEES")


def focus_text(found: FunctionMap, paths: Paths) -> tuple[str, str, Tint | None]:
    """The Focus's name, its place, and how the name is coloured."""
    focus = found.focus
    said = _kind_said(focus)
    place = f"{paths.at(focus.path)}:{focus.name_line}"
    return shown(focus.name), place + (f" ({said})" if said else ""), tint_of(focus)


def notes_beside(found: FunctionMap, side: Side, listing: Listing = ALL) -> list[str]:
    """What is said under a side: that it is empty, or what it does not list.

    What the filter hides comes first, so that nothing looks absent that is not.
    """
    hidden, unsure = _hidden(found, side, listing)
    notes = [f"+ {hidden} hidden by the filter"] if hidden else []
    notes += [f"+ {unsure} possible hidden by the filter"] if unsure else []
    return [*notes, *_notes_of(found, side)]


def _notes_of(found: FunctionMap, side: Side) -> list[str]:
    unresolved = not_resolved(found) if side == "outgoing" else ()
    return [*remarks_beside(found, side), *(f"+ {one}" for one in unresolved)]


def not_resolved(found: FunctionMap) -> Iterator[str]:
    """How much of the code of the Focus could not be told what it uses."""
    if found.unresolved:
        yield f"{counted(found.unresolved, 'call')} not resolved"
    if found.unresolved_names:
        yield f"{counted(found.unresolved_names, 'name')} not resolved"


def remarks_beside(found: FunctionMap, side: Side) -> list[str]:
    """What is said under a side, but for what the filter hides or is not resolved."""
    focus, server = found.focus, found.checked.server
    if side == "outgoing":
        # A class that it only names as a type is not listed, and can be there.
        which = "none but its own" if found.within else "none here"
        notes = [] if found.outgoing else [f"{server} found {which}, types aside"]
        if found.outside:
            # Libraries, and files not read, which can be the checkout's own.
            calls = counted(found.outside, "call")
            notes.append(f"+ {calls} outside what is read")
        if found.within:
            notes.append(f"+ {counted(found.within, 'use')} of its own code")
        return notes
    notes = []
    if not found.is_found_used:
        notes.append(f"{server} found no uses in the files read")
    if found.run_unseen is not None:
        notes.append(shown(found.run_unseen))
    elif not found.is_found_used and focus.kind in ("function", "method"):
        if found.overrides or found.overrides_outside:
            notes.append("may be called as what it overrides")
        else:
            notes.append("may still be called by name")
    if found.overrides_outside:
        notes.append("overrides one that was not found")
    return notes


# In words short enough to go under a picture, one for every code.
NOT_SOUGHT: Mapping[NotSought, str] = {
    "unnamed": "uses that do not write its name in code",
    "declarations": "imports, exports and code that only names or replaces it",
    "by-shape": "uses through a class that its own fits but does not name as a base",
    "keywords": "some values given or matched by its name",
    "outside-bases": "uses through a base class outside this checkout or not resolved",
    "parameters": "parameters that a framework fills by their name",
}
# What the side it uses never lists, whatever was looked for.
_NOT_USED = (
    "classes it names only as types or to reach into",
    "fields it gives by keyword",
)


def not_shown(found: FunctionMap) -> list[str]:
    """Each kind of link that was not looked for, or is never listed."""
    suffixes = ", ".join(language_of(found.focus.path).suffixes)
    return [
        *(NOT_SOUGHT[one] for one in found.checked.not_sought),
        *_NOT_USED,
        f"files not ending in {suffixes}",
    ]


def _in_the_way(found: FunctionMap) -> Iterator[str]:
    """Which server was not asked, and what kept links from being found."""
    yield from server_passed_over(found)
    yield from may_be_missing(found, _NAMED)
    yield from git_warned(found, _NAMED)


def server_passed_over(found: FunctionMap) -> Iterator[str]:
    """That another language server was asked than the project's own, if so."""
    server = found.checked.server
    if (passed_over := found.checked.passed_over) is not None:
        own = shown(" and ".join(passed_over.programs))
        yield (
            f"{server} was asked, and not the project's own {own}: "
            f"{shown(passed_over.reason)}"
        )


def may_be_missing(found: FunctionMap, most: int | None = None) -> Iterator[str]:
    """What kept links from being found, each kind ``most`` times, or every one."""
    server = found.checked.server
    yield from _told(
        f"possibly overridden, as {server} cannot tell what the class builds on, by ",
        [f"{one.name} ({one.place})" for one in found.possibly_overridden_by],
        most,
    )
    yield from _told(
        f"links may be missing, as {server} says: ",
        [" ".join(one.split()) for one in found.checked.complaints],
        most,
    )
    unread = [one.as_posix() for one in found.unread]
    yield from _told("could not be read: ", unread, most)


def git_warned(found: FunctionMap, most: int | None = None) -> Iterator[str]:
    """What Git said beside its list of files, ``most`` times, or every one."""
    yield from _told(
        "git said while listing the files: ",
        [" ".join(one.split()) for one in found.listing_warnings],
        most,
    )


def notes_below(found: FunctionMap) -> Iterator[str]:
    """What is said under the whole picture: what was not checked or read."""
    yield f"not shown: {'; '.join(not_shown(found))}"
    yield from _in_the_way(found)


def notes_added(found: FunctionMap, past: FunctionMap) -> Iterator[str]:
    """What is to be said of a map gone on to that is not said of the first."""
    known = not_shown(found)
    if added := [one for one in not_shown(past) if one not in known]:
        yield f"not shown: {'; '.join(added)}"
    told = set(_in_the_way(found))
    yield from (one for one in _in_the_way(past) if one not in told)


def notes_further(
    found: FunctionMap,
    further: Iterable[tuple[Side, FunctionMap]],
    paths: Paths,
    listing: Listing = ALL,
) -> Iterator[str]:
    """What the maps gone on to from one could not tell, each thing said once.

    A column further out has no room under it, as others are beside it.
    """
    told = set(_in_the_way(found))
    known = set(not_shown(found))
    # Each thing not shown, with every map it goes for.
    lacking: dict[str, dict[str, None]] = defaultdict(dict)
    # One function can be gone on to from several entries.
    for side, one in dict.fromkeys(further):
        at = f"{paths.short(one.focus.path)}:{one.focus.name_line}"
        name = f"{shown(one.focus.name)} ({at})"
        new = [note for note in _in_the_way(one) if note not in told]
        told.update(new)
        if said := [*notes_beside(one, side, listing), *new]:
            yield f"{name}: {'; '.join(said)}"
        for note in not_shown(one):
            if note not in known:
                lacking[note][name] = None
    alike: dict[tuple[str, ...], list[str]] = defaultdict(list)
    for note, names in lacking.items():
        alike[tuple(names)].append(note)
    for names, notes in alike.items():
        yield f"not shown of {', '.join(names)}: {'; '.join(notes)}"


def _told(before: str, said: Sequence[str], most: int | None) -> Iterator[str]:
    """The first ``most`` of many, each on its own, and how many more there are."""
    for one in said[:most]:
        yield before + shown(one)
    if most is not None and len(said) > most:
        yield f"{before}{len(said) - most} more, which --print names"

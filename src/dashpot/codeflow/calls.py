"""Find the calls in and out of one function, from what a language server answers.

A call hierarchy can leave out a call that the same server lists among a name's
references, so both are read, and the syntax at each place says whether it is a
call.
"""

from __future__ import annotations

import os
import stat
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

from ..core.commands import nonzero_exit_fails, recording_command
from ..core.git import Git, GitError
from ..core.urls import without_credentials
from .language import Language, Place, Source
from .languages import language_of
from .lsp import LanguageServer, from_server, path_of, to_server
from .model import Checked, CodeMapError, FunctionMap, Link, Symbol
from .programs import find_server
from .protocol import CallHierarchyItem, Location, Position, Range

# How many files are held parsed at once. A large checkout has tens of
# thousands, and a common name is used in many of them.
MAX_SOURCES = 256


def map_function(
    root: Path, path: Path, line: int, *, checkouts: Collection[Path], timeout: float
) -> FunctionMap:
    """The calls in and out of the innermost function or class around a line.

    ``path`` is relative to ``root``, a checkout's. No program is run from any
    of ``checkouts``, and each question to the language server has ``timeout``
    seconds.
    """
    language = language_of(path)
    # Git may ignore the file, which is asked for by name all the same.
    listed = source_files(root, language, timeout)
    files = listed.files | {path}
    focus = language.read(root, path).enclosing(line)
    if focus.kind == "module":
        raise CodeMapError(f"no function or class at {path.as_posix()}:{line}")
    command = find_server(language.server, {root, *checkouts})
    with (
        recording_command(command),
        LanguageServer(
            language.server.name,
            command,
            root,
            timeout=timeout,
            settings=language.settings({one.parent for one in files}),
        ) as server,
    ):
        found = _CallFinder(root, language, files, server).around(focus)
    return replace(
        found,
        unread=tuple(sorted({*found.unread, *listed.unread})),
        listing_warnings=listed.warnings,
    )


@dataclass(frozen=True, slots=True)
class SourceFiles:
    """The files of one language in one checkout, and what is known to be missing."""

    files: frozenset[Path]
    # Listed, but not to be opened.
    unread: frozenset[Path]
    # What Git said beside its list: a line for each directory it could not look
    # in, for one.
    warnings: tuple[str, ...]


def source_files(root: Path, language: Language, timeout: float) -> SourceFiles:
    """Every file of a language that Git tracks or would, in one checkout."""
    patterns = [f"*{suffix}" for suffix in language.suffixes]
    # Not ``text``, which would strip a space that starts the first path.
    args = ("ls-files", "-z", "-co", "--exclude-standard", "--", *patterns)
    with nonzero_exit_fails(GitError):
        listed = Git(root, timeout).run(*args)
    if listed.returncode != 0:
        raise GitError(args, root, returncode=listed.returncode, stderr=listed.stderr)
    files: set[Path] = set()
    unread: set[Path] = set()
    for name in filter(None, listed.stdout.split("\0")):
        readable = _is_readable(root / name)
        if readable is not None:
            (files if readable else unread).add(Path(name))
    said = without_credentials(listed.stderr).splitlines()
    warnings = tuple(line.strip() for line in said if line.strip())
    return SourceFiles(frozenset(files), frozenset(unread), warnings)


def _is_readable(path: Path) -> bool | None:
    """Whether a listed file can be opened; ``None`` where there is no file."""
    try:
        mode = path.stat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        # Git lists a tracked file that has been deleted.
        return None
    except OSError:
        return False
    return os.access(path, os.R_OK) if stat.S_ISREG(mode) else None


class _CallFinder:
    """What one server says of the calls between the symbols of one checkout."""

    def __init__(
        self,
        root: Path,
        language: Language,
        files: frozenset[Path],
        server: LanguageServer,
    ) -> None:
        self._root = root
        self._language = language
        self._files = files
        self._server = server
        self._parsed = lru_cache(MAX_SOURCES)(self._parse)
        self._unread: set[Path] = set()

    def around(self, focus: Symbol) -> FunctionMap:
        """Every call in and out of one symbol that the server knows of."""
        source = self._source(focus.path)
        assert source is not None
        path = self._root / focus.path
        text = "\n".join(source.lines)
        self._server.open(path, self._language.document_kind, text)
        items: list[CallHierarchyItem] = []
        used: dict[Path, set[Place]] = defaultdict(set)
        for part in source.parts(focus):
            place = _position(source, (part.name_line, part.column))
            items += self._server.call_items(path, place)[:1]
            for one in self._server.references(path, place):
                self._note(used, one.uri, [one.range])
        for item in items:
            for call in self._server.incoming_calls(item):
                self._note(used, call.caller.uri, call.from_ranges)
        targets = self._targets(focus, source, items)
        return FunctionMap(
            focus=focus,
            checked=Checked(self._server.name),
            incoming=self._callers(focus, used),
            outgoing=self._callees(focus, source, targets),
            outside=sum(target == () for target in targets.values()),
            within=self._within(focus, source, targets),
            unresolved=sum(target is None for target in targets.values())
            + source.nameless_calls_of(focus),
            unread=tuple(sorted(self._unread)),
        )

    def _callers(
        self, focus: Symbol, used: Mapping[Path, set[Place]]
    ) -> tuple[Link, ...]:
        found: dict[Symbol, set[int]] = defaultdict(set)
        for file, places in used.items():
            source = self._source(file)
            assert source is not None
            # A server can count ``partial(focus)`` as a call; the syntax decides.
            for place in places & source.called.keys():
                found[source.called[place]].add(place[0])
        calls = [
            Link("calls", caller, focus, tuple(sorted(lines)))
            for caller, lines in found.items()
        ]
        return tuple(sorted(calls, key=lambda one: (one.source.path, one.lines)))

    def _targets(
        self, focus: Symbol, source: Source, items: Iterable[CallHierarchyItem]
    ) -> dict[Place, tuple[Symbol, ...] | None]:
        """What each call the focus makes leads to, in the order of its code.

        Empty for a call of code that is not read, and None for one that cannot
        be followed.
        """
        calls = source.calls_of(focus)
        leads: dict[Place, list[Location]] = defaultdict(list)
        for item in items:
            for call in self._server.outgoing_calls(item):
                for place in calls & _places(source, call.from_ranges):
                    leads[place].append(
                        Location(uri=call.to.uri, range=call.to.selection_range)
                    )
        for place in calls - leads.keys():
            leads[place] = self._server.definitions(
                self._root / focus.path, _position(source, place)
            )
        return {place: self._led_to(leads[place]) for place in sorted(leads)}

    def _led_to(self, leads: list[Location]) -> tuple[Symbol, ...] | None:
        defined = (self._defined(one.uri, one.range) for one in leads)
        # Calling a property runs what it gives, which is not known here.
        found = dict.fromkeys(
            one for one in defined if one is not None and one.kind != "property"
        )
        is_outside = bool(leads) and all(self._inside(one.uri) is None for one in leads)
        return tuple(found) if found or is_outside else None

    def _callees(
        self,
        focus: Symbol,
        source: Source,
        targets: Mapping[Place, tuple[Symbol, ...] | None],
    ) -> tuple[Link, ...]:
        found: dict[Symbol, set[int]] = defaultdict(set)
        for place, symbols in targets.items():
            for target in symbols or ():
                if not _is_within(target, focus, source, place):
                    found[target].add(place[0])
        return tuple(
            Link("calls", focus, target, tuple(sorted(lines)))
            for target, lines in found.items()
        )

    def _within(
        self,
        focus: Symbol,
        source: Source,
        targets: Mapping[Place, tuple[Symbol, ...] | None],
    ) -> int:
        return sum(
            any(_is_within(one, focus, source, place) for one in symbols or ())
            for place, symbols in targets.items()
        )

    def _note(
        self, used: dict[Path, set[Place]], uri: str, spans: Iterable[Range]
    ) -> None:
        """Keep the places of a file of the checkout that use the focus."""
        file = self._inside(uri)
        if file is not None and (source := self._source(file)) is not None:
            used[file] |= _places(source, spans)

    def _defined(self, uri: str, span: Range) -> Symbol | None:
        """The checkout's symbol whose name a range starts at."""
        file = self._inside(uri)
        source = None if file is None else self._source(file)
        if source is None:
            return None
        return source.defined_at(from_server(source.lines, span.start))

    def _inside(self, uri: str) -> Path | None:
        """A file of the checkout by its relative path; None for any other."""
        path = path_of(uri)
        if not path.is_relative_to(self._root):
            return None
        relative = path.relative_to(self._root)
        return relative if relative in self._files else None

    def _source(self, path: Path) -> Source | None:
        """A file's syntax; one that cannot be read is told of, and not fatal."""
        found = self._parsed(path)
        if found is None:
            self._unread.add(path)
        return found

    def _parse(self, path: Path) -> Source | None:
        try:
            return self._language.read(self._root, path)
        except CodeMapError:
            return None


def _is_within(target: Symbol, focus: Symbol, source: Source, place: Place) -> bool:
    """Whether a call the focus makes stays inside it.

    A function that calls itself is its own callee, but one inside it that does
    is a caller of its own.
    """
    if target == focus and source.called[place] == focus:
        return False
    return target.path == focus.path and source.holds(focus, target)


def _position(source: Source, place: Place) -> Position:
    line, column = place
    return to_server(source.lines[line - 1], line, column)


def _places(source: Source, spans: Iterable[Range]) -> frozenset[Place]:
    return frozenset(from_server(source.lines, span.start) for span in spans)

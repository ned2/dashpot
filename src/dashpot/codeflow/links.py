"""Build the Function Map of a Focus from what a language server answers.

The server says what a name stands for. The syntax at each place says what is
done with it there: whether it is called, read, set or only named.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from ..core.commands import recording_command
from .answers import Answers, Meaning
from .checkout import Checkout, source_files
from .language import Language, Place, Source, is_in, name_place
from .languages import language_of
from .lsp import LanguageServer
from .model import (
    Checked,
    CodeMapError,
    FunctionMap,
    Link,
    LinkKind,
    NotSought,
    PassedOver,
    Symbol,
)
from .overrides import Overrides, find_overrides
from .possible import find_left_out
from .programs import Choice
from .protocol import CallHierarchyItem

# The kind of a link is the first of these that any of its places has.
_FIRST: tuple[LinkKind, ...] = ("calls", "writes", "reads", "mentions")


def map_function(
    root: Path,
    path: Path,
    line: int,
    choose: Callable[[Language], Choice],
    *,
    timeout: float,
) -> FunctionMap:
    """Every link of what is at a line: a value, or the function or class around it.

    ``path`` is relative to ``root``, a checkout's. ``choose`` says which server to
    ask, once there is something to ask about, and each question to it has
    ``timeout`` seconds.
    """
    language = language_of(path)
    checkout = Checkout(root, language, source_files(root, language, timeout), path)
    focus = checkout.read(path).symbol_at(line)
    if focus.kind == "module":
        raise CodeMapError(f"no function, class or value at {path.as_posix()}:{line}")
    choice = choose(language)
    program = choice.required(root)
    with (
        recording_command(program.command),
        LanguageServer(
            program.server,
            program.command,
            root,
            timeout=timeout,
            path=choice.search_path,
            settings=language.settings(
                program.server.name, {one.parent for one in checkout.files}
            ),
        ) as server,
    ):
        return links_around(checkout, server, focus, choice.passed_over(root))


def links_around(
    checkout: Checkout,
    server: LanguageServer,
    focus: Symbol,
    passed_over: PassedOver | None,
) -> FunctionMap:
    """Every link in and out of one symbol, asked of a server that is running.

    ``passed_over`` holds the project's own servers that were not asked instead.
    """
    answers = Answers(checkout, server)
    source = answers.source_of(focus)
    answers.show(source)
    answers.show_users(focus)
    # A server can have calls to give for a property, but for no other value.
    has_calls = focus.kind not in ("constant", "field")
    items = answers.call_items(focus) if has_calls else []
    incoming = _incoming(answers, focus, items)
    outgoing = _Outgoing(answers, focus, source)
    outgoing.read(answers.calls_out(source, items))
    overrides = find_overrides(answers, focus)
    places = [name_place(one) for one in source.parts(focus)]
    written = (source.decorated.get(place, ()) for place in places)
    return FunctionMap(
        focus=focus,
        checked=Checked(
            server.name,
            _not_sought(server, source, focus, overrides),
            server.complaints,
            passed_over,
        ),
        incoming=incoming,
        outgoing=tuple(outgoing.links()),
        decorators=tuple(dict.fromkeys(one for names in written for one in names)),
        overrides=overrides.above,
        overrides_outside=overrides.is_outside,
        overridden_by=overrides.below,
        possibly_overridden_by=overrides.possibly_below,
        run_unseen=source.used_unseen.get(places[0]),
        outside=outgoing.outside,
        within=outgoing.within,
        unresolved=outgoing.unresolved,
        unresolved_names=outgoing.unresolved_names,
        unread=tuple(sorted(answers.unread | checkout.listed.unread)),
        listing_warnings=checkout.listed.warnings,
    )


def _not_sought(
    server: LanguageServer, source: Source, focus: Symbol, overrides: Overrides
) -> tuple[NotSought, ...]:
    found: list[NotSought] = ["unnamed", "declarations"]
    if focus.kind != "class" and source.class_of(focus) is not None:
        if name_place(focus) not in source.private:
            found.append("by-shape")
        if focus.kind == "field":
            found.append("keywords")
    if overrides.has_unread_base:
        found.append("outside-bases")
    is_decorated = focus.kind in ("function", "method") and any(
        source.decorated.get(name_place(one)) for one in source.parts(focus)
    )
    if is_decorated and not server.knows_filled_parameters:
        found.append("parameters")
    return tuple(found)


def _incoming(
    answers: Answers, focus: Symbol, items: list[CallHierarchyItem]
) -> tuple[Link, ...]:
    """What uses a symbol, and what may."""
    sources: dict[Path, Source] = {}
    listed: set[tuple[Path, Place]] = set()
    for source, place in answers.uses(focus, items):
        sources[source.module.path] = source
        listed.add((source.module.path, place))
    left_out = find_left_out(answers, focus, listed)
    own = {name_place(one) for one in answers.source_of(focus).parts(focus)}
    used: dict[Symbol, dict[LinkKind, set[int]]] = defaultdict(lambda: defaultdict(set))
    for file, place in listed | left_out.uses | left_out.possible:
        source = sources.get(file) or answers.source(file)
        if source is None:
            # It is gone since it was first read, and is told of as unread.
            continue
        if is_in(source.declaring, place) or (file == focus.path and place in own):
            continue
        is_possible = (file, place) in left_out.possible
        kind = "possible" if is_possible else _kind(source, place, focus)
        used[source.user_at(place)][kind].add(place[0])
    links = [_link(user, focus, lines) for user, lines in used.items()]
    return tuple(
        sorted(
            links,
            key=lambda one: (
                one.source.in_tests,
                one.source.path,
                min(one.lines),
                one.source.name_line,
            ),
        )
    )


def _kind(source: Source, place: Place, target: Symbol) -> LinkKind:
    """What is done at a place with what its name stands for."""
    if target.is_value:
        # Calling a value reads it, and runs what it holds.
        is_set = place in source.stored or place in source.set_on_self
        return "writes" if is_set else "reads"
    # A server can count ``partial(focus)`` as a call; the syntax decides.
    return "calls" if place in source.called else "mentions"


def _link(source: Symbol, target: Symbol, lines: Mapping[LinkKind, set[int]]) -> Link:
    """One link for two symbols, whatever ways the one uses the other."""
    possible = lines.get("possible", set[int]())
    kind = next((one for one in _FIRST if one in lines), None)
    if kind is None:
        return Link("possible", source, target, tuple(sorted(possible)))
    own = lines[kind]
    other = {line for one in _FIRST for line in lines.get(one, ())} - own
    return Link(
        kind,
        source,
        target,
        tuple(sorted(own)),
        other_lines=tuple(sorted(other)),
        possible_lines=tuple(sorted(possible - own - other)),
    )


@dataclass(slots=True)
class _Outgoing:
    """What a symbol's code uses, and how much of it cannot be named."""

    answers: Answers
    focus: Symbol
    source: Source
    used: dict[Symbol, dict[LinkKind, set[int]]] = field(default_factory=dict)
    # Where each is first used in each way. A call counts where it ends, since
    # what is called to give it its arguments runs before it.
    first: dict[tuple[Symbol, LinkKind], Place] = field(default_factory=dict)
    outside: int = 0
    within: int = 0
    unresolved: int = 0
    unresolved_names: int = 0

    def read(self, calls: Mapping[Place, Meaning]) -> None:
        """Follow each name the code writes; ``calls`` is what is known of some."""
        for place in self.source.calls_of(self.focus):
            meaning = calls.get(place)
            # What the server leads to can be of no name, and then it is asked.
            if meaning is None or not (meaning.symbols or meaning.is_outside):
                meaning = self.answers.meaning(self.source, place)
            self._call(place, meaning)
        self.unresolved += self.source.nameless_calls_of(self.focus)
        for place in self.source.names_of(self.focus):
            meaning = self.answers.meaning(self.source, place)
            self.unresolved_names += not meaning.is_known
            targets = [one for one in meaning.symbols if self._is_listed(one, place)]
            self._use(place, targets)

    def links(self) -> Iterator[Link]:
        """What it uses, in the order it first does what each link says."""
        links = [_link(self.focus, one, lines) for one, lines in self.used.items()]
        yield from sorted(links, key=lambda one: self.first[one.target, one.kind])

    def _call(self, place: Place, meaning: Meaning) -> None:
        self.outside += meaning.is_outside
        # What a value holds, and calling it runs, is not known here.
        is_followed = any(not one.is_value for one in meaning.symbols)
        self.unresolved += not (is_followed or meaning.is_outside)
        self._use(place, meaning.symbols)

    def _use(self, place: Place, targets: Iterable[Symbol]) -> None:
        found = list(targets)
        here = (self.focus.path, place)
        if any((one.path, name_place(one)) == here for one in found):
            # This is where it is defined, which is a use of it only where a
            # method sets a field of its object.
            self.within += place in self.source.set_on_self
            return
        listed = [one for one in found if not self._is_within(one, place)]
        self.within += len(listed) < len(found)
        for target in listed:
            kind = _kind(self.source, place, target)
            lines = self.used.setdefault(target, {})
            lines.setdefault(kind, set()).add(place[0])
            at = self.source.call_ends.get(place, place) if kind == "calls" else place
            self.first[target, kind] = min(at, self.first.get((target, kind), at))

    def _is_listed(self, target: Symbol, place: Place) -> bool:
        """Whether naming a symbol is told of, as a class named in passing is not.

        Most names of classes are of types, and would hide what the code does.
        """
        return target.kind != "class" or place not in self.source.in_passing

    def _is_within(self, target: Symbol, place: Place) -> bool:
        """Whether what the code uses is its own.

        A function that uses itself is its own callee, but one inside it that
        does is a caller of its own.
        """
        if target.path != self.focus.path:
            return False
        if target == self.focus and not target.is_value:
            user = self.source.called.get(place) or self.source.named.get(place)
            return user != self.focus
        return self.source.holds(self.focus, target)

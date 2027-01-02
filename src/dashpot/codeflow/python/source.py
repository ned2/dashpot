"""Read one Python file's symbols, calls and names from its syntax."""

from __future__ import annotations

import ast
import re
import warnings
from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..language import Place, Source, Span, is_in, name_place
from ..model import MODULE, CodeMapError, Symbol, SymbolKind

type _Function = ast.FunctionDef | ast.AsyncFunctionDef
# Syntax that says where it is.
type _Placed = ast.stmt | ast.expr | ast.alias
# What gives a value to what stands before it, or after ``as``.
type _Setting = (
    ast.Assign
    | ast.AnnAssign
    | ast.AugAssign
    | ast.TypeAlias
    | ast.For
    | ast.AsyncFor
    | ast.withitem
)
# What comes before the name of a function or class, on however many lines.
_BEFORE_NAME = re.compile(r"(?:async[\s\\]+)?(?:def|class)[\s\\]+")
# What a property's own decorators end with, where one adds to it.
_ADDS_TO = ("getter", "setter", "deleter")


def read_source(root: Path, path: Path, *, in_tests: bool = False) -> Source:
    """Parse one file of the checkout; ``path`` is relative to its root."""
    try:
        text = (root / path).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise CodeMapError(f"cannot read {path}: {exc.strerror}") from exc
    except ValueError as exc:
        raise CodeMapError(f"cannot read {path} as Python: {exc}") from exc
    return parse_source(path, text, in_tests=in_tests)


def parse_source(path: Path, text: str, *, in_tests: bool = False) -> Source:
    """Parse what a file says, or said, where every line ends in a newline alone."""
    try:
        # Python warns on standard error of a file's odd string escapes.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
        # Only a newline ends a line for ``ast`` and a server, unlike ``splitlines``.
        found = _Found(path, tuple(text.split("\n")), in_tests)
        found.collect(tree)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        raise CodeMapError(f"cannot read {path} as Python: {exc}") from exc
    return found.source()


@dataclass(slots=True)
class _Scope:
    """One function or class, or the file, whose code is being read."""

    kind: SymbolKind
    prefix: str = ""
    # Where the name of its symbol is; None for the file.
    place: Place | None = None
    around: _Scope | None = None
    # What a method calls the object it is of, if it is given one.
    receiver: str | None = None
    # The last symbol each name was defined as, and whether the next function of
    # that name is one more overload of it.
    latest: dict[str, tuple[Symbol, bool]] = field(default_factory=dict)
    # Names a function gives a value itself, and those that ``global``, an import
    # or a definition gives a meaning beyond it.
    own: set[str] = field(default_factory=set)
    shared: set[str] = field(default_factory=set)

    @property
    def is_function(self) -> bool:
        """Whether its names are its own, and its class's or file's are not."""
        return self.kind not in ("class", "module")

    def keeps(self, name: str) -> bool:
        """Whether a bare name here can only be a value of a function's own."""
        scope: _Scope | None = self
        while scope is not None:
            if scope.is_function:
                if name in scope.shared:
                    return False
                if name in scope.own:
                    return True
            scope = scope.around
        return False

    def method(self) -> _Scope | None:
        """The innermost method around its code, or None."""
        scope: _Scope | None = self
        while scope is not None and scope.receiver is None:
            scope = scope.around
        return scope


@dataclass(frozen=True, slots=True)
class _Within:
    """What one piece of syntax is part of."""

    # Whose code runs it, and whose text it is in. What is between the brackets
    # of a function or class is of its text, and is run where that is defined.
    runs: _Scope
    written: _Scope
    # Whether it names what a comprehension goes through, which is its own.
    is_comprehended: bool = False


@dataclass(slots=True)
class _Found:
    """What has been read of one file so far."""

    path: Path
    lines: tuple[str, ...]
    in_tests: bool
    symbols: list[Symbol] = field(default_factory=list)
    joined: dict[Place, tuple[Symbol, ...]] = field(default_factory=dict)
    called: dict[Place, Place | None] = field(default_factory=dict)
    nameless: dict[Place, Place | None] = field(default_factory=dict)
    # Each name that is not called, with what it is part of; a bare one's text.
    named: dict[Place, tuple[_Within, str | None]] = field(default_factory=dict)
    call_ends: dict[Place, Place] = field(default_factory=dict)
    in_passing: set[Place] = field(default_factory=set)
    stored: set[Place] = field(default_factory=set)
    bare: dict[str, set[Place]] = field(default_factory=lambda: defaultdict(set))
    dotted: dict[str, set[Place]] = field(default_factory=lambda: defaultdict(set))
    renamed: dict[str, list[tuple[Place, str]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    declaring: list[Span] = field(default_factory=list)
    imported: list[Span] = field(default_factory=list)
    # Where the name of the class whose body has each method and field is.
    owners: dict[Place, Place | None] = field(default_factory=dict)
    # Each field set through the object: its class, where it is set, and the
    # statement, if that can be where it is defined.
    set_on_self: list[tuple[_Scope, ast.Attribute, Span | None]] = field(
        default_factory=list
    )
    statements: dict[Place, Span] = field(default_factory=dict)
    decorated: dict[Place, tuple[str, ...]] = field(default_factory=dict)
    bases: dict[Place, tuple[Place, ...]] = field(default_factory=dict)
    nameless_bases: set[Place] = field(default_factory=set)
    private: set[Place] = field(default_factory=set)
    claims_override: set[Place] = field(default_factory=set)
    used_unseen: dict[Place, str] = field(default_factory=dict)

    def collect(self, tree: ast.Module) -> None:
        """Add every symbol, call and name of a file, in the order of its text.

        This keeps its own stack, since a long ``elif`` chain is nested deeper
        than Python lets a function call itself.
        """
        module = _Scope("module")
        pending: list[tuple[ast.AST, _Within]] = [(tree, _Within(module, module))]
        while pending:
            node, within = pending.pop()
            inside: dict[int, _Within] = {}
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                # Decorators, defaults, annotations and bases run where a function
                # or class is defined, and only its body is its own.
                inner = self._define(node, within.runs)
                own = _Within(inner, inner)
                inside = {id(one): own for one in node.body}
                inside |= {id(one): within for one in node.decorator_list}
                within = _Within(within.runs, inner)
            elif isinstance(node, ast.comprehension):
                inside[id(node.target)] = replace(within, is_comprehended=True)
            else:
                self._read(node, within)
            pending += reversed(
                [
                    (child, inside.get(id(child), within))
                    for child in ast.iter_child_nodes(node)
                ]
            )

    def source(self) -> Source:
        """All that was read."""
        set_on_self = self._fields_set_on_self()
        module = Symbol(
            MODULE, "module", self.path, 1, len(self.lines), 1, 0, self.in_tests
        )
        wholes: dict[Place | None, Symbol] = {
            name_place(one): one for one in self.symbols
        }
        wholes[None] = module
        return Source(
            lines=self.lines,
            module=module,
            symbols=tuple(sorted(self.symbols, key=name_place)),
            called={place: wholes[by] for place, by in self.called.items()},
            nameless={place: wholes[by] for place, by in self.nameless.items()},
            joined=self.joined,
            named={
                place: wholes[within.written.place]
                for place, (within, bare) in self.named.items()
                if place not in self.called
                and not (bare is not None and within.runs.keeps(bare))
                and not is_in(self.declaring, place)
            },
            call_ends=self.call_ends,
            in_passing=frozenset(self.in_passing),
            stored=frozenset(self.stored),
            bare=_frozen(self.bare),
            dotted=_frozen(self.dotted),
            renamed={name: tuple(given) for name, given in self.renamed.items()},
            declaring=tuple(self.declaring),
            imported=tuple(self.imported),
            set_on_self=set_on_self,
            statements=self.statements,
            decorated=self.decorated,
            bases=self.bases,
            nameless_bases=frozenset(self.nameless_bases),
            private=frozenset(self.private),
            claims_override=frozenset(self.claims_override),
            used_unseen=self.used_unseen,
        )

    def _read(self, node: ast.AST, within: _Within) -> None:
        """Add what one piece of syntax says, apart from what is inside it."""
        scope = within.runs
        match node:
            case ast.Call():
                self._call(node, scope)
                if _gives_out(node.func):
                    self._give_out(node)
            case ast.arg() if node.annotation is not None:
                self._annotate(node.annotation)
            case ast.TypeVar() if node.bound is not None:
                self._annotate(node.bound)
            case ast.keyword(arg=str()):
                # ``Point(x=1)`` gives a field its value.
                self.stored.add(self._place(node.lineno, node.col_offset))
            case ast.Name():
                place = self._place(node.lineno, node.col_offset)
                self.bare[node.id].add(place)
                self.named[place] = within, node.id
                if not isinstance(node.ctx, ast.Load):
                    self.stored.add(place)
                    if not within.is_comprehended:
                        scope.own.add(node.id)
            case ast.Attribute():
                place = self._attribute_place(node)
                if (reached := self._name_place(node.value)) is not None:
                    self.in_passing.add(reached)
                self.dotted[node.attr].add(place)
                self.named[place] = within, None
                if not isinstance(node.ctx, ast.Load):
                    self.stored.add(place)
            case ast.Import() | ast.ImportFrom():
                self._import(node, scope)
            case ast.Global() | ast.Nonlocal():
                self.declaring.append(self._span(node, node))
                if isinstance(node, ast.Global):
                    scope.shared.update(node.names)
            case (
                ast.Assign()
                | ast.AnnAssign()
                | ast.AugAssign()
                | ast.TypeAlias()
                | ast.For()
                | ast.AsyncFor()
                | ast.withitem()
            ):
                self._set(node, scope)
            case _:
                pass

    def _import(self, node: ast.Import | ast.ImportFrom, scope: _Scope) -> None:
        self.declaring.append(self._span(node, node))
        for one in node.names:
            self.imported.append(self._span(one, one))
            scope.shared.add(one.asname or one.name.partition(".")[0])
            if isinstance(node, ast.ImportFrom) and one.asname is not None:
                place = self._place(one.lineno, one.col_offset)
                self.renamed[one.name].append((place, one.asname))

    def _set(self, node: _Setting, scope: _Scope) -> None:
        """Add the constants and fields that one statement sets."""
        targets, end = _set_by(node)
        if not targets:
            return
        if isinstance(node, ast.AnnAssign):
            self._annotate(node.annotation)
        elif isinstance(node, ast.TypeAlias):
            self._annotate(node.value)
        if any(_gives_out(one) for one in targets):
            self._give_out(node)
        is_plain = isinstance(node, ast.Assign | ast.AnnAssign | ast.TypeAlias)
        first = node.context_expr if isinstance(node, ast.withitem) else targets[0]
        span = self._span(node if is_plain else first, end)
        for target in (one for whole in targets for one in _targets_in(whole)):
            if isinstance(target, ast.Name):
                if not is_plain or scope.is_function:
                    continue
                kind: SymbolKind = "constant" if scope.kind == "module" else "field"
                place = self._place(target.lineno, target.col_offset)
                self._value(scope.prefix + target.id, kind, place, span)
                if scope.kind == "class":
                    self.owners[place] = scope.place
            elif (
                (method := scope.method()) is not None
                and isinstance(target.value, ast.Name)
                and target.value.id == method.receiver
                and method.around is not None
            ):
                # ``self.count += 1`` needs the field to be there already.
                can_define = not isinstance(node, ast.AugAssign)
                self.set_on_self.append(
                    (method.around, target, span if can_define else None)
                )

    def _fields_set_on_self(self) -> dict[Place, Symbol]:
        """Add each field that methods set and their class's body does not declare."""
        members = {
            (self.owners[place], one.own_name): one
            for one in reversed(self.symbols)
            if (place := name_place(one)) in self.owners
        }
        found: dict[Place, Symbol] = {}
        for owner, target, span in self.set_on_self:
            place = self._attribute_place(target)
            key = owner.place, target.attr
            if key not in members:
                if span is None:
                    continue
                name = owner.prefix + target.attr
                members[key] = self._value(name, "field", place, span)
            symbol = members[key]
            found[place] = symbol
            found[self._place(target.lineno, target.col_offset)] = symbol
        return found

    def _value(self, name: str, kind: SymbolKind, place: Place, span: Span) -> Symbol:
        """Add a constant or field that a statement sets."""
        (first, _), (last, _) = span
        symbol = Symbol(name, kind, self.path, first, last, *place, self.in_tests)
        self.symbols.append(symbol)
        self.statements[place] = span
        self._note_name(symbol)
        return symbol

    def _note_name(self, symbol: Symbol) -> None:
        """Keep what Python makes of a name that starts with two underscores."""
        name, place = symbol.own_name, name_place(symbol)
        if name.startswith("__") and name.endswith("__"):
            use = "read" if symbol.is_value else "call"
            self.used_unseen[place] = f"Python itself may {use} it"
        elif name.startswith("__"):
            self.private.add(place)

    def _define(self, node: _Function | ast.ClassDef, scope: _Scope) -> _Scope:
        """Add the symbol a statement defines, and give the scope of its body."""
        kind: SymbolKind = "function"
        if isinstance(node, ast.ClassDef):
            kind = "class"
        elif scope.kind == "class":
            kind = "property" if _is_property(node) else "method"
        symbol = self._symbol(scope.prefix + node.name, kind, node)
        place = name_place(symbol)
        self._note_name(symbol)
        written = [ast.unparse(one) for one in node.decorator_list]
        self.decorated[place] = tuple(f"@{one}" for one in written)
        if any(one.rpartition(".")[2] == "override" for one in written):
            self.claims_override.add(place)
        scope.shared.add(node.name)
        if scope.kind == "class":
            self.owners[place] = scope.place
        whole, is_overloaded = scope.latest.get(node.name, (None, False))
        if whole is not None and (
            (is_overloaded and kind == whole.kind)
            or (whole.kind == "property" and _adds_to_property(node))
        ):
            symbol = self._join(whole, symbol)
            # ``@size.setter`` only says what it is one more part of.
            self.declaring += [
                self._span(one, one)
                for one in node.decorator_list
                if _names_part_of(one, node.name)
            ]
        else:
            self.symbols.append(symbol)
        scope.latest[node.name] = symbol, _is_overload(node)
        inner = _Scope(kind, f"{symbol.name}.", name_place(symbol), scope)
        if isinstance(node, ast.ClassDef):
            named = (_without_brackets(one) for one in node.bases)
            places = [self._name_place(one) for one in named]
            self.bases[place] = tuple(filter(None, places))
            if None in places:
                self.nameless_bases.add(place)
            return inner
        if node.returns is not None:
            self._annotate(node.returns)
        taken = [*node.args.posonlyargs, *node.args.args]
        if scope.kind == "class" and taken and "staticmethod" not in written:
            inner.receiver = taken[0].arg
        rest = (node.args.vararg, node.args.kwarg)
        inner.own = {
            one.arg for one in (*taken, *node.args.kwonlyargs, *rest) if one is not None
        }
        return inner

    def _annotate(self, annotation: ast.expr) -> None:
        """Note each name of a type in an annotation, and none given to a call."""
        waiting: list[ast.AST] = [annotation]
        while waiting:
            one = waiting.pop()
            if isinstance(one, ast.Call):
                continue
            if isinstance(one, ast.expr) and (place := self._name_place(one)):
                self.in_passing.add(place)
            waiting += ast.iter_child_nodes(one)

    def _give_out(self, node: ast.AST) -> None:
        """Note the strings that ``__all__`` lists, which are no use of a name."""
        self.declaring += [
            self._span(one, one)
            for one in ast.walk(node)
            if isinstance(one, ast.Constant) and isinstance(one.value, str)
        ]

    def _call(self, node: ast.Call, scope: _Scope) -> None:
        # ``Stack[int]()`` calls ``Stack``.
        called = _without_brackets(node.func)
        place = self._name_place(called)
        if place is not None:
            self.called[place] = scope.place
            self.call_ends[place] = self._span(node, node)[1]
            return
        line = called.end_lineno or called.lineno
        end = self._column(line, called.end_col_offset or 0)
        self.nameless[line, end] = scope.place

    def _symbol(
        self, name: str, kind: SymbolKind, node: _Function | ast.ClassDef
    ) -> Symbol:
        line, column = self._name_of(node)
        last = node.end_lineno or node.lineno
        first = min([node.lineno, *(one.lineno for one in node.decorator_list)])
        return Symbol(name, kind, self.path, first, last, line, column, self.in_tests)

    def _name_of(self, node: _Function | ast.ClassDef) -> Place:
        """Where the name a statement defines is; its syntax tree does not say."""
        text = "\n".join(self.lines[node.lineno - 1 : node.body[0].lineno])
        start = self._column(node.lineno, node.col_offset)
        before = _BEFORE_NAME.match(text, start)
        assert before is not None
        above, _, beside = text[: before.end()].rpartition("\n")
        return node.lineno + (above.count("\n") + 1 if above else 0), len(beside)

    def _join(self, whole: Symbol, part: Symbol) -> Symbol:
        """Make one more function part of a symbol, which then reaches to its end."""
        place = name_place(whole)
        longer = replace(whole, last_line=part.last_line)
        self.joined[place] = (*self.joined.get(place, (whole,)), part)
        self.symbols[self.symbols.index(whole)] = longer
        return longer

    def _name_place(self, node: ast.expr) -> Place | None:
        """Where the last name of ``a.b.c`` is, or a bare name."""
        if isinstance(node, ast.Name):
            return self._place(node.lineno, node.col_offset)
        return self._attribute_place(node) if isinstance(node, ast.Attribute) else None

    def _attribute_place(self, node: ast.Attribute) -> Place:
        line, end = self._place(
            node.end_lineno or node.lineno, node.end_col_offset or 0
        )
        return line, end - len(node.attr)

    def _span(self, first: _Placed, last: _Placed) -> Span:
        """From where one piece of syntax starts to where another ends."""
        end = last.end_lineno or last.lineno, last.end_col_offset or 0
        return self._place(first.lineno, first.col_offset), self._place(*end)

    def _place(self, line: int, offset: int) -> Place:
        return line, self._column(line, offset)

    def _column(self, line: int, offset: int) -> int:
        """A byte offset, as ``ast`` counts, as a character offset."""
        text = self.lines[line - 1]
        return offset if text.isascii() else len(text.encode()[:offset].decode())


def _is_property(node: _Function) -> bool:
    names = {ast.unparse(one).rpartition(".")[2] for one in node.decorator_list}
    return not names.isdisjoint({"property", "cached_property", *_ADDS_TO})


def _adds_to_property(node: _Function | ast.ClassDef) -> bool:
    """Whether a function adds to the property its class already has by its name."""
    return any(_names_part_of(one, node.name) for one in node.decorator_list)


def _is_overload(node: _Function | ast.ClassDef) -> bool:
    return any(
        ast.unparse(one).rpartition(".")[2] == "overload" for one in node.decorator_list
    )


def _names_part_of(decorator: ast.expr, name: str) -> bool:
    """Whether a decorator is an attribute of what its function is a part of."""
    return ast.unparse(decorator) in {f"{name}.{one}" for one in _ADDS_TO}


def _gives_out(node: ast.expr) -> bool:
    """Whether it is ``__all__``, or something of it, as ``__all__.extend`` is."""
    inner = node.value if isinstance(node, ast.Attribute) else node
    return isinstance(inner, ast.Name) and inner.id == "__all__"


def _without_brackets(node: ast.expr) -> ast.expr:
    """What is before any ``[...]``."""
    while isinstance(node, ast.Subscript):
        node = node.value
    return node


def _set_by(node: _Setting) -> tuple[list[ast.expr], ast.expr | ast.stmt]:
    """What a statement gives a value, and the last piece of it that says so."""
    match node:
        case ast.Assign():
            return node.targets, node
        case ast.AnnAssign() | ast.AugAssign():
            return [node.target], node
        case ast.TypeAlias():
            return [node.name], node
        case ast.For() | ast.AsyncFor():
            return [node.target], node.iter
        case ast.withitem():
            target = node.optional_vars
            return ([], node.context_expr) if target is None else ([target], target)


def _targets_in(node: ast.expr) -> Iterator[ast.Name | ast.Attribute]:
    """Each name given a value by ``a, (b.c, *d) = ...``."""
    if isinstance(node, ast.Name | ast.Attribute):
        yield node
    elif isinstance(node, ast.Starred):
        yield from _targets_in(node.value)
    elif isinstance(node, ast.Tuple | ast.List):
        for one in node.elts:
            yield from _targets_in(one)


def _frozen[T](found: Mapping[str, Collection[T]]) -> dict[str, frozenset[T]]:
    return {name: frozenset(places) for name, places in found.items()}

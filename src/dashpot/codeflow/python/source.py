"""Read one Python file's symbols and calls from its syntax."""

from __future__ import annotations

import ast
import re
import warnings
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..language import Place, Source
from ..model import MODULE, CodeMapError, Symbol, SymbolKind

type _Function = ast.FunctionDef | ast.AsyncFunctionDef
# What comes before the name of a function or class, on however many lines.
_BEFORE_NAME = re.compile(r"(?:async[\s\\]+)?(?:def|class)[\s\\]+")
# What a property's own decorators end with, where one adds to it.
_ADDS_TO = ("getter", "setter", "deleter")


def read_source(root: Path, path: Path) -> Source:
    """Parse one file of the checkout; ``path`` is relative to its root."""
    try:
        text = (root / path).read_text(encoding="utf-8-sig")
        # Python warns on standard error of a file's odd string escapes.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
        # Only a newline ends a line for ``ast`` and a server, unlike ``splitlines``.
        found = _Found(path, tuple(text.split("\n")))
        found.collect(tree)
    except OSError as exc:
        raise CodeMapError(f"cannot read {path}: {exc.strerror}") from exc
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
    # The last symbol each name was defined as, and whether the next function of
    # that name is one more overload of it.
    latest: dict[str, tuple[Symbol, bool]] = field(default_factory=dict)


@dataclass(slots=True)
class _Found:
    """What has been read of one file so far."""

    path: Path
    lines: tuple[str, ...]
    symbols: list[Symbol] = field(default_factory=list)
    joined: dict[Place, tuple[Symbol, ...]] = field(default_factory=dict)
    called: dict[Place, Place | None] = field(default_factory=dict)
    nameless: dict[Place, Place | None] = field(default_factory=dict)

    def collect(self, tree: ast.Module) -> None:
        """Add every function, class and call of a file, in the order of its text.

        This keeps its own stack, since a long ``elif`` chain is nested deeper
        than Python lets a function call itself.
        """
        pending: list[tuple[ast.AST, _Scope]] = [(tree, _Scope("module"))]
        while pending:
            node, scope = pending.pop()
            inner = scope
            own: list[ast.stmt] = []
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                inner, own = self._define(node, scope), node.body
            elif isinstance(node, ast.Call):
                self._call(node.func, scope)
            # Decorators, defaults, annotations and bases run where a function or
            # class is defined, and only its body is its own.
            held = {id(one) for one in own}
            pending += reversed(
                [
                    (child, inner if id(child) in held else scope)
                    for child in ast.iter_child_nodes(node)
                ]
            )

    def source(self) -> Source:
        """All that was read."""
        module = Symbol(MODULE, "module", self.path, 1, len(self.lines), 1, 0)
        wholes: dict[Place | None, Symbol] = {
            (one.name_line, one.column): one for one in self.symbols
        }
        wholes[None] = module
        return Source(
            lines=self.lines,
            module=module,
            symbols=tuple(self.symbols),
            called={place: wholes[by] for place, by in self.called.items()},
            nameless={place: wholes[by] for place, by in self.nameless.items()},
            joined=self.joined,
        )

    def _define(self, node: _Function | ast.ClassDef, scope: _Scope) -> _Scope:
        """Add the symbol a statement defines, and give the scope of its body."""
        kind: SymbolKind = "function"
        if isinstance(node, ast.ClassDef):
            kind = "class"
        elif scope.kind == "class":
            kind = "property" if _is_property(node) else "method"
        symbol = self._symbol(scope.prefix + node.name, kind, node)
        whole, is_overloaded = scope.latest.get(node.name, (None, False))
        if whole is not None and (
            (is_overloaded and kind == whole.kind)
            or (whole.kind == "property" and _adds_to_property(node))
        ):
            symbol = self._join(whole, symbol)
        else:
            self.symbols.append(symbol)
        scope.latest[node.name] = symbol, _is_overload(node)
        place = symbol.name_line, symbol.column
        return _Scope(kind, f"{symbol.name}.", place)

    def _call(self, called: ast.expr, scope: _Scope) -> None:
        # ``Stack[int]()`` calls ``Stack``.
        while isinstance(called, ast.Subscript):
            called = called.value
        place = self._name_place(called)
        if place is not None:
            self.called[place] = scope.place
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
        return Symbol(name, kind, self.path, first, last, line, column)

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
        place = whole.name_line, whole.column
        longer = replace(whole, last_line=part.last_line)
        self.joined[place] = (*self.joined.get(place, (whole,)), part)
        self.symbols[self.symbols.index(whole)] = longer
        return longer

    def _name_place(self, node: ast.expr) -> Place | None:
        """Where the last name of ``a.b.c`` is, or a bare name."""
        if isinstance(node, ast.Name):
            return node.lineno, self._column(node.lineno, node.col_offset)
        if isinstance(node, ast.Attribute):
            line = node.end_lineno or node.lineno
            end = self._column(line, node.end_col_offset or 0)
            return line, end - len(node.attr)
        return None

    def _column(self, line: int, offset: int) -> int:
        """A byte offset, as ``ast`` counts, as a character offset."""
        text = self.lines[line - 1]
        return offset if text.isascii() else len(text.encode()[:offset].decode())


def _is_property(node: _Function) -> bool:
    names = {ast.unparse(one).rpartition(".")[2] for one in node.decorator_list}
    return not names.isdisjoint({"property", "cached_property", *_ADDS_TO})


def _adds_to_property(node: _Function | ast.ClassDef) -> bool:
    """Whether a function adds to the property its class already has by its name."""
    adding = {f"{node.name}.{one}" for one in _ADDS_TO}
    return any(ast.unparse(one) in adding for one in node.decorator_list)


def _is_overload(node: _Function | ast.ClassDef) -> bool:
    return any(
        ast.unparse(one).rpartition(".")[2] == "overload" for one in node.decorator_list
    )

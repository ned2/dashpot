"""What the Code Map reads of a Python file's own syntax."""

from __future__ import annotations

import re
import warnings
from pathlib import Path

import pytest

from dashpot.codeflow.model import CodeMapError
from dashpot.codeflow.python.source import read_source

CODE = '''\
import functools


@functools.cache
def outer(given=dict()):
    """Calls in strings() are none."""

    async \\
        def inner():
        return given.get(1).é().last()

    return inner


if outer:

    class Shape:
        @property
        def size(self):
            return len(self.sides())

        @size.setter
        def size(self, value):
            value.check()

        def sides(self): return []


try:
    pass
except ValueError:

    def fallback():
        é = "é"; outer(é)
'''


def written(root: Path, text: str) -> Path:
    (root / "code.py").write_text(text, encoding="utf-8")
    return Path("code.py")


def test_each_function_and_class_has_its_place_and_kind(tmp_path: Path) -> None:
    source = read_source(tmp_path, written(tmp_path, CODE))

    assert [
        (one.name, one.kind, one.first_line, one.last_line, one.name_line)
        for one in source.symbols
    ] == [
        ("outer", "function", 4, 12, 5),
        ("outer.inner", "function", 8, 10, 9),
        ("Shape", "class", 17, 26, 17),
        ("Shape.size", "property", 18, 24, 19),
        ("Shape.sides", "method", 26, 26, 26),
        ("fallback", "function", 33, 34, 33),
    ]
    for one in source.symbols:
        name = one.name.rpartition(".")[2]
        assert source.lines[one.name_line - 1][one.column :].startswith(name)


def test_a_symbol_calls_what_its_body_calls_and_not_what_defining_it_does(
    tmp_path: Path,
) -> None:
    source = read_source(tmp_path, written(tmp_path, CODE))
    calls = {
        one.name: sorted(
            re.split(r"\W", source.lines[line - 1][column:])[0]
            for line, column in source.calls_of(one)
        )
        for one in source.symbols
    }

    assert calls == {
        "outer": ["get", "last", "é"],
        "outer.inner": ["get", "last", "é"],
        "Shape": ["check", "len", "sides"],
        # Both functions of the property.
        "Shape.size": ["check", "len", "sides"],
        "Shape.sides": [],
        "fallback": ["outer"],
    }


def test_what_defining_a_function_or_class_calls_is_called_around_it(
    tmp_path: Path,
) -> None:
    text = (
        "@deco()\n"
        "def run(one=default(), *, two: kind()) -> back(): body()\n"
        "class Box(base(), metaclass=meta()):\n"
        "    @inner()\n"
        "    def go(self): body()\n"
    )
    source = read_source(tmp_path, written(tmp_path, text))

    calls = {
        source.lines[line - 1][column:].partition("(")[0]: by.name
        for (line, column), by in sorted(source.called.items())
        if line != 5
    }
    assert calls == {
        "deco": "<module>",
        "default": "<module>",
        "kind": "<module>",
        "back": "<module>",
        "body": "run",
        "base": "<module>",
        "meta": "<module>",
        "inner": "Box",
    }


def test_a_call_of_what_has_no_name_is_counted(tmp_path: Path) -> None:
    text = (
        "def run(a, b):\n"
        "    a()()\n"
        "    (a or b)()\n"
        "    (lambda: 1)()\n"
        "    Stack[int]()\n"
        "    b[0]()\n"
        "def other(): pass\n"
    )
    source = read_source(tmp_path, written(tmp_path, text))
    run, other = source.symbols

    assert source.calls_of(run) == {(2, 4), (5, 4), (6, 4)}
    assert source.nameless_calls_of(run) == 3
    assert source.nameless_calls_of(other) == 0


def test_a_symbol_on_the_first_line_does_not_make_the_files_own_calls(
    tmp_path: Path,
) -> None:
    text = "def first(): pass\ndef second(): pass\nsecond()\nsecond()()\n"
    source = read_source(tmp_path, written(tmp_path, text))
    first = source.symbols[0]

    assert source.calls_of(first) == frozenset()
    assert source.nameless_calls_of(first) == 0
    assert set(source.called.values()) == {source.module}


def test_the_overloads_of_a_function_are_one_symbol(tmp_path: Path) -> None:
    text = (
        "@overload\n"
        "def run(a: int) -> int: ...\n"
        "@typing.overload\n"
        "def run(a: str) -> str: ...\n"
        "def run(a):\n"
        "    return body()\n"
        "def run(): pass\n"
    )
    source = read_source(tmp_path, written(tmp_path, text))

    assert [(one.name, one.first_line, one.last_line) for one in source.symbols] == [
        ("run", 1, 6),
        ("run", 7, 7),
    ]
    assert source.called[6, 11] == source.defined_at((5, 4)) == source.symbols[0]


def test_a_long_chain_of_branches_can_be_read(tmp_path: Path) -> None:
    branches = "".join(f"    elif a == {n}: run()\n" for n in range(1500))
    text = f"def pick(a):\n    if a: pass\n{branches}"

    source = read_source(tmp_path, written(tmp_path, text))

    assert len(source.calls_of(source.symbols[0])) == 1500


def test_a_line_is_in_the_innermost_code_around_it(tmp_path: Path) -> None:
    source = read_source(tmp_path, written(tmp_path, CODE))

    found = {line: source.enclosing(line).name for line in (1, 4, 10, 12, 17, 22, 24)}

    assert found == {
        1: "<module>",
        4: "outer",
        10: "outer.inner",
        12: "outer",
        17: "Shape",
        22: "Shape.size",
        24: "Shape.size",
    }


@pytest.mark.parametrize("text", ["def broken(:\n", "x = '\0'\n"])
def test_a_file_that_does_not_parse_is_refused(tmp_path: Path, text: str) -> None:
    with pytest.raises(CodeMapError, match=r"cannot read code\.py as Python"):
        read_source(tmp_path, written(tmp_path, text))


def test_a_file_that_is_gone_is_refused(tmp_path: Path) -> None:
    with pytest.raises(CodeMapError, match=r"cannot read code\.py: No such file"):
        read_source(tmp_path, Path("code.py"))


def test_a_files_own_warnings_are_not_shown(tmp_path: Path) -> None:
    path = written(tmp_path, "def run():\n    return '\\d'\n")

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        source = read_source(tmp_path, path)

    assert [one.name for one in source.symbols] == ["run"]

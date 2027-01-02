"""The lines of a file that the Code Map shows: whose they are, and how safe."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from dashpot.codeflow.model import CodeMapError, Symbol
from dashpot.codeflow.passage import MAX_AROUND, MAX_CELLS, Passage, read_passage

FILE = Path("a.py")


def passage(first: int, last: int, at: int | None = None) -> Passage:
    return Passage(FILE, first, last, at or first)


def read(root: Path, text: str | bytes, wanted: Passage) -> tuple[str, ...]:
    data = text.encode() if isinstance(text, str) else text
    (root / FILE).write_bytes(data)
    return read_passage(root, wanted)


def test_a_passage_is_a_symbols_lines_and_those_that_make_the_link() -> None:
    symbol = Symbol("one", "function", FILE, 5, 9, 6, 4)
    assert Passage.of(symbol, 6) == Passage(FILE, 5, 9, 6)
    # A base class or a default is used outside the lines of the body.
    found = Passage.of(symbol, 12, (3, 12))
    assert (found.first, found.last, found.uses) == (3, 12, (3, 12))


def test_only_its_own_lines_are_read_as_the_file_now_has_them(tmp_path: Path) -> None:
    assert read(tmp_path, "one\ntwo\r\n\n\tfour", passage(2, 4)) == (
        "two",
        "",
        "    four",
    )
    # A file that has become shorter has fewer.
    assert read(tmp_path, "one\ntwo\n", passage(2, 4)) == ("two",)
    with pytest.raises(CodeMapError, match=r"a\.py has no line 2 any more"):
        read(tmp_path, "one\n", passage(2, 4))


def test_nothing_in_a_file_can_act_on_a_terminal(tmp_path: Path) -> None:
    nasty = "\ufeffa\x1b[31mb\x07\x9b2Jc\u202ed\x00e\rf\x85g\u2028h\n"
    (line,) = read(tmp_path, nasty, passage(1, 1))
    assert line.isprintable()
    assert line.startswith("a")
    (line,) = read(tmp_path, b"caf\xe9 \xff\n", passage(1, 1))
    assert line.isprintable()
    assert line.startswith("caf")


def test_a_long_line_or_file_is_cut(tmp_path: Path) -> None:
    started = time.monotonic()
    long = "x" * 5_000_000 + "\nnext\n"
    first, second = read(tmp_path, long, passage(1, 2))
    assert len(first) == MAX_CELLS
    assert second == "next"

    # Characters that take no cells are cut by how many they are, and say so.
    (line,) = read(tmp_path, "x" + "\u0301" * 600 + "END\n", passage(1, 1))
    assert line.endswith("\N{HORIZONTAL ELLIPSIS}")
    (line,) = read(tmp_path, "x" * MAX_CELLS + "\n", passage(1, 1))
    assert line == "x" * MAX_CELLS

    at = 3 * MAX_AROUND
    lines = read(tmp_path, "y\n" * 200_000, passage(1, 200_000, at))
    assert len(lines) == 2 * MAX_AROUND + 1
    assert time.monotonic() - started < 5


def test_a_read_ends_as_soon_as_nobody_waits_for_it(tmp_path: Path) -> None:
    asked: list[bool] = []

    def is_wanted() -> bool:
        asked.append(True)
        return len(asked) < 5

    (tmp_path / FILE).write_text("x" * 5_000_000)
    with pytest.raises(CodeMapError, match="nobody waits"):
        read_passage(tmp_path, passage(1, 1), is_wanted)
    assert len(asked) == 5


def test_what_cannot_be_read_is_said(tmp_path: Path) -> None:
    with pytest.raises(CodeMapError, match=r"cannot read a\.py: No such file"):
        read_passage(tmp_path, passage(1, 1))
    os.mkfifo(tmp_path / FILE)
    with pytest.raises(CodeMapError, match="is not a file any more"):
        read_passage(tmp_path, passage(1, 1))

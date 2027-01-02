"""What a file defines, in its order, and what the list of it leaves out."""

from __future__ import annotations

from pathlib import Path

from dashpot.codeflow.model import Symbol
from dashpot.codeflow.outline import Outline, draw_outline, read_outline

CODE = """\
import os
from typing import overload

LIMIT = 1
for number in range(3):
    pass


class Box:
    kind: str = "box"

    def __init__(self):
        self.size = LIMIT

    @property
    def area(self):
        side = self.size
        return side

    @area.setter
    def area(self, value):
        pass

    class Lid:
        def lift(self):
            pass


def go():
    def inner():
        pass
"""


def outline(tmp_path: Path, code: str = CODE) -> Outline:
    (tmp_path / "a.py").write_text(code)
    return read_outline(tmp_path, Path("a.py"))


def lines(found: Outline, width: int = 80) -> list[str]:
    """The drawn rows as text."""
    drawn: list[str] = []
    for row in draw_outline(found, width=width).rows:
        line = ""
        for one in row:
            line = line.ljust(one.column) + one.text
        drawn.append(line)
    return drawn


def test_what_a_file_defines_is_listed_in_its_order_under_its_class(
    tmp_path: Path,
) -> None:
    assert lines(outline(tmp_path)) == [
        "a.py",
        "",
        "LIMIT       constant :4",
        "Box         class :9",
        "  kind      field :10",
        "  __init__  method :12",
        "  size      field :13",
        "  area      property :16",
        "  Lid       class :24",
        "    lift    method :25",
        "go          function :29",
        "  inner     function :30",
        "",
        "not listed: what the file imports, values local to a function, what sets or",
        "deletes a property, and what is set other than by a plain assignment",
        "code in no function or class has no map of its own",
    ]


def test_every_name_has_a_node_and_the_notes_their_rows(tmp_path: Path) -> None:
    found = outline(tmp_path)
    picture = draw_outline(found, width=80)

    assert [found.symbol(one.key) for one in picture.nodes] == list(found.symbols)
    assert picture.notes == range(13, 16)
    (first, second, *_) = picture.nodes
    assert picture.neighbour(first, "down") == second
    assert picture.neighbour(first, "up") is None


def test_a_long_name_moves_no_other(tmp_path: Path) -> None:
    long = "n" * 60
    (one, other) = lines(outline(tmp_path, f"a = 1\n{long} = 2\n"))[2:4]

    assert one == "a  constant :1"
    assert other == f"{long}  constant :2"


def test_a_symbol_is_found_again_where_an_edit_moved_it(tmp_path: Path) -> None:
    before = outline(tmp_path)

    def named(name: str) -> Symbol:
        return next(one for one in before.symbols if one.name == name)

    after = outline(tmp_path, "import os\n" + CODE.replace("LIMIT = 1\n", ""))

    moved = after.symbol(after.key_of(named("Box.area")))
    assert moved is not None and (moved.name, moved.name_line) == ("Box.area", 16)
    # One that is gone gives the nearest.
    nearest = after.symbol(after.key_of(named("LIMIT")))
    assert nearest is not None and nearest.name == "Box"
    assert after.key_of(None) == "0"


def test_a_file_that_defines_nothing_says_so(tmp_path: Path) -> None:
    empty = outline(tmp_path, "print()\n")

    assert empty.key_of(None) == ""
    assert empty.symbol("") is None
    assert "this file defines no function, class or value" in lines(empty)

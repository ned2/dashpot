"""The links ``dashpot map`` shows, asked of the real ty in the dev group."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest

from dashpot.cli import main
from dashpot.codeflow import links
from dashpot.codeflow.checkout import Checkout, SourceFiles, source_files
from dashpot.codeflow.language import ServerProgram
from dashpot.codeflow.languages import language_of
from dashpot.codeflow.links import map_function
from dashpot.codeflow.lsp import LanguageServer
from dashpot.codeflow.model import CodeMapError, FunctionMap, Link
from dashpot.codeflow.programs import choose_server
from dashpot.codeflow.protocol import Location, Position
from dashpot.codeflow.trust import TRUSTED

APP = '''\
from functools import partial, reduce

from lib import Base, helper, passed


def route(then, limit=3):
    """Calls helper() in a string"""
    é = "é"; helper(é, passed)
    later = partial(helper, 1)

    def inner():
        return helper(2, inner())

    return inner(), then(), reduce(passed, [later])


class Child(Base):
    @property
    def size(self):
        return helper(3, self.run())

    @size.setter
    def size(self, value):
        self.run()

    def run(self):
        return self.size


@passed()
def use(base: Base):
    use(base)
    return base.run()


Child().run()
'''
LIB = """\
class Base:
    def run(self):
        return len([])


def helper(value, then):
    return value


def passed():
    return lambda one: one


def lonely():
    return 1
"""
TEST = "from app import helper\n\n\ndef test_helper():\n    assert helper(1, 2)\n"
# A project whose own type checking leaves its tests out.
PROJECT = '[tool.ty.src]\ninclude = ["src"]\nexclude = ["tests"]\n'


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A Repository of a few files, with the dev group's ty on ``PATH``."""
    root = tmp_path.resolve() / "project"
    for name, text in {
        "src/app.py": APP,
        "src/lib.py": LIB,
        "tests/test_app.py": TEST,
        "pyproject.toml": PROJECT,
    }.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    monkeypatch.setenv("PATH", str(Path(sys.executable).parent), prepend=":")
    return root


def mapped(root: Path, name: str, line: int) -> FunctionMap:
    choice = choose_server(language_of(Path(name)), root, (), lambda _: TRUSTED)
    return map_function(root, Path(name), line, lambda _: choice, timeout=30)


def callers(found: FunctionMap) -> list[tuple[str, str, tuple[int, ...]]]:
    return [
        _end(call, call.source.name, call.source.path)
        for call in found.incoming
        if call.kind == "calls"
    ]


def callees(found: FunctionMap) -> list[tuple[str, str, tuple[int, ...]]]:
    return [
        _end(call, call.target.name, call.target.path)
        for call in found.outgoing
        if call.kind == "calls"
    ]


def users(found: FunctionMap) -> dict[str, tuple[str, tuple[int, ...]]]:
    """What uses a Focus, by name, with the kind and lines of its link."""
    return {one.source.name: (one.kind, one.lines) for one in found.incoming}


def used(found: FunctionMap) -> dict[str, tuple[str, tuple[int, ...]]]:
    """What a Focus uses, by name, with the kind and lines of its link."""
    return {one.target.name: (one.kind, one.lines) for one in found.outgoing}


def added(root: Path, name: str, text: str) -> None:
    """Write one more file of a checkout."""
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")


def line_of(root: Path, name: str, text: str) -> int:
    """The line of a file that has some text first."""
    lines = (root / name).read_text(encoding="utf-8").splitlines()
    return next(at for at, line in enumerate(lines, 1) if text in line)


def around(root: Path, name: str, text: str) -> FunctionMap:
    """The Function Map of what is at the first line with some text."""
    return mapped(root, name, line_of(root, name, text))


def _end(call: Link, name: str, path: Path) -> tuple[str, str, tuple[int, ...]]:
    return name, path.as_posix(), call.lines


def test_callers_are_found_in_every_file_and_a_mention_is_none(checkout: Path) -> None:
    found = mapped(checkout, "src/lib.py", 6)

    # ``partial(helper, 1)`` on line 9 passes it along, and its tests count
    # though the project's own settings leave them out.
    assert callers(found) == [
        ("route", "src/app.py", (8,)),
        ("route.inner", "src/app.py", (12,)),
        ("Child.size", "src/app.py", (20,)),
        ("test_helper", "tests/test_app.py", (5,)),
    ]
    assert found.checked.server == "ty"


def test_what_cannot_be_named_as_a_callee_is_counted(checkout: Path) -> None:
    found = mapped(checkout, "src/app.py", 8)

    # ``inner`` is part of ``route``, and so is no callee of it.
    assert callees(found) == [("helper", "src/lib.py", (8, 12))]
    assert found.outside == 2  # partial and reduce
    assert found.within == 2  # inner, by both
    assert used(found)["passed"] == ("mentions", (8, 14))
    assert found.unresolved == 1  # then, a parameter


@pytest.mark.parametrize(
    "left_out", ["tests", "tests/**", "**/test_*.py", "tests/test_app.py", "*.py"]
)
def test_a_file_the_project_keeps_from_its_type_checking_still_counts(
    checkout: Path, left_out: str
) -> None:
    (checkout / "pyproject.toml").write_text(
        f'[tool.ty.src]\nexclude = ["{left_out}"]\n'
    )

    found = mapped(checkout, "src/lib.py", 6)

    assert ("test_helper", "tests/test_app.py", (5,)) in callers(found)


def test_files_at_the_top_count_whatever_the_project_or_git_leaves_out(
    checkout: Path,
) -> None:
    for name, text in {
        "one.py": "def run(): pass\n",
        "two.py": "import one\none.run()\n",
        "three.py": "import one\none.run()\n",
        "pyproject.toml": '[tool.ty.src]\nexclude = ["two.py"]\n',
    }.items():
        (checkout / name).write_text(text)
    subprocess.run(["git", "add", "three.py"], cwd=checkout, check=True)
    (checkout / ".gitignore").write_text("three.py\nsrc\ntests\n")

    found = mapped(checkout, "one.py", 1)

    assert [path for _, path, _ in callers(found)] == ["three.py", "two.py"]


@pytest.mark.parametrize("silent", ["references", "incoming_calls"])
def test_a_caller_is_found_by_either_of_two_answers(
    checkout: Path, monkeypatch: pytest.MonkeyPatch, silent: str
) -> None:
    monkeypatch.setattr(LanguageServer, silent, lambda *_, **__: [])

    found = mapped(checkout, "src/lib.py", 6)

    assert ("route", "src/app.py", (8,)) in callers(found)


@pytest.mark.parametrize("silent", ["definitions", "outgoing_calls"])
def test_a_callee_is_found_by_either_of_two_answers(
    checkout: Path, monkeypatch: pytest.MonkeyPatch, silent: str
) -> None:
    monkeypatch.setattr(LanguageServer, silent, lambda *_, **__: [])

    found = mapped(checkout, "src/app.py", 20)

    assert ("helper", "src/lib.py", (20,)) in callees(found)


def test_a_call_of_a_file_that_is_not_read_or_of_a_property_is_counted(
    checkout: Path,
) -> None:
    (checkout / "src/made.py").write_text("def made(): pass\n")
    (checkout / ".gitignore").write_text("made.py\n")
    (checkout / "src/uses.py").write_text(
        "from made import made\n\n\n"
        "class Box:\n"
        "    @property\n"
        "    def act(self):\n"
        "        return made\n\n\n"
        "def use(box: Box):\n"
        "    made()\n"
        "    box.act()\n"
    )

    found = mapped(checkout, "src/uses.py", 10)

    assert (found.outside, found.unresolved) == (1, 1)
    # Calling a property reads it, and then calls what it gave.
    assert used(found) == {"Box.act": ("reads", (12,))}


def test_a_function_that_calls_itself_is_its_own_caller(checkout: Path) -> None:
    found = mapped(checkout, "src/app.py", 31)

    assert found.focus.name == "use"
    assert callers(found) == [("use", "src/app.py", (32,))]
    assert callees(found) == [
        ("use", "src/app.py", (32,)),
        ("Base.run", "src/lib.py", (33,)),
    ]


def test_what_decorates_a_function_is_called_by_the_code_around_it(
    checkout: Path,
) -> None:
    found = mapped(checkout, "src/lib.py", 10)

    # ``@passed()`` on line 30 runs as the file does.
    assert callers(found) == [("<module>", "src/app.py", (30,))]


def test_a_propertys_functions_are_one_focus_whose_callees_are_in_order(
    checkout: Path,
) -> None:
    found = mapped(checkout, "src/app.py", 24)

    assert (found.focus.name, found.focus.kind) == ("Child.size", "property")
    assert callees(found) == [
        ("Child.run", "src/app.py", (20, 24)),
        ("helper", "src/lib.py", (20,)),
    ]


def test_code_outside_any_function_can_be_a_caller(checkout: Path) -> None:
    found = mapped(checkout, "src/app.py", 26)

    assert ("<module>", "src/app.py", (36,)) in callers(found)


def test_a_file_that_does_not_parse_is_named(checkout: Path) -> None:
    (checkout / "src/broken.py").write_text(
        "from lib import helper\n\nhelper(1, 2)\ndef (:\n", encoding="utf-8"
    )

    found = mapped(checkout, "src/lib.py", 6)

    assert found.unread == (Path("src/broken.py"),)


def test_a_line_outside_any_function_is_refused(checkout: Path) -> None:
    with pytest.raises(
        CodeMapError, match=r"no function, class or value at src/app\.py:1"
    ):
        mapped(checkout, "src/app.py", 1)


def test_the_command_prints_the_calls_and_says_what_it_did_not_check(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["map", f"{checkout}/src/app.py:8", "--print"]) == 0

    assert capsys.readouterr().out == (
        "route  src/app.py:6\n"
        "\n"
        "ty found no use of it in the files that the Code Map reads\n"
        "\n"
        "calls (1)\n"
        "  helper  src/lib.py:6\n"
        "names (1)\n"
        "  passed  src/lib.py:10\n"
        "\n"
        "2 uses of its own code, not listed\n"
        "2 calls of libraries, or of files that the Code Map does not read\n"
        "1 call that could not be followed\n"
        "\n"
        "ty was asked\n"
        "\n"
        "Not shown:\n"
        "  uses that do not write its name in code, as by a string or a framework\n"
        "  imports of it, lists or statements that only name it, as an export does, and code that "
        "puts something else in its place\n"
        "  what it names only as a type or to reach something in it, and fields it gives a value by keyword\n"
        "  anything in a file whose name does not end in .py\n"
    )


def test_the_command_says_when_it_finds_nothing_or_less_than_it_might(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (checkout / "src/broken.py").write_text(
        "from app import Child\nChild().size\ndef (:\n", encoding="utf-8"
    )

    assert main(["map", f"{checkout}/src/lib.py:15", "--print"]) == 0
    assert main(["map", f"{checkout}/src/app.py:20", "--print"]) == 0

    lonely, size = capsys.readouterr().out.split("Child.size  ")
    assert "ty found no use of it in the files that the Code Map reads\n" in lonely
    assert "in the rest of this checkout\n" in lonely
    assert "could not be read: src/broken.py\n" in size
    assert "read by (1)\n  Child.run  src/app.py:27\n" in size


def test_the_command_prints_each_caller_with_the_lines_of_its_calls(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["map", f"{checkout}/src/lib.py:7", "--print"]) == 0

    assert capsys.readouterr().out.startswith(
        "helper  src/lib.py:6\n"
        "\n"
        "called by (4)\n"
        "  route  src/app.py:8; also 9\n"
        "  route.inner  src/app.py:12\n"
        "  Child.size  src/app.py:20\n"
        "  test_helper  tests/test_app.py:5\n"
    )


POKES = """\
from box import Other, Thing, current


def sure(thing: Thing, other):
    thing.poke()
    held = thing.poke
    other.poke()
    return held


def unreachable():
    thing = current()
    assert isinstance(thing, Thing)
    thing.poke()


def untyped(thing):
    thing.poke()
    return thing.poke


def unrelated(other: Other):
    poke = 1
    other.poke()
    return poke, "poke"
"""
BOX = """\
class Box[T]:
    value: list[T]


class Thing(Box[None]):
    def poke(self):
        return 1


class Other:
    def poke(self):
        return 2


def current() -> Box[object]:
    raise NotImplementedError
"""


def test_a_use_the_server_leaves_out_is_shown_as_possible(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    added(checkout, "src/box.py", BOX)
    added(checkout, "src/pokes.py", POKES)

    found = around(checkout, "src/box.py", "def poke")

    # ``unrelated`` calls another class's, and its own ``poke`` is a local name.
    assert users(found) == {
        "sure": ("calls", (5,)),
        "unreachable": ("possible", (14,)),
        "untyped": ("possible", (18, 19)),
    }
    (sure,) = (one for one in found.incoming if one.source.name == "sure")
    assert (sure.other_lines, sure.possible_lines) == ((6,), (7,))

    place = f"{checkout}/src/box.py:{line_of(checkout, 'src/box.py', 'def poke')}"
    assert main(["map", place, "--print"]) == 0
    printed = capsys.readouterr().out
    assert "called by (1)\n  sure  src/pokes.py:5; also 6; possibly 7\n" in printed
    assert "possibly used by (2)\n  unreachable  src/pokes.py:14\n" in printed
    assert "Where a use is only possible, ty cannot tell.\n" in printed


def test_only_possible_uses_are_not_taken_for_a_use_that_was_found(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    added(checkout, "src/more.py", "class Lone:\n    def act(self): pass\n")
    added(checkout, "src/acts.py", "def act_on(it):\n    it.act()\n")

    assert not mapped(checkout, "src/more.py", 2).is_found_used
    assert main(["map", f"{checkout}/src/more.py:2", "--print"]) == 0

    printed = capsys.readouterr().out
    assert (
        "ty found no use of it in the files that the Code Map reads\npossibly used by (1)\n"
        in printed
    )


def test_a_function_that_calls_itself_may_do_so_in_other_places(
    checkout: Path,
) -> None:
    added(
        checkout,
        "src/again.py",
        "def again(n, other):\n    other.again(n)\n    return again(n - 1, other)\n",
    )

    found = mapped(checkout, "src/again.py", 1)

    (itself,) = found.incoming
    assert (itself.source, itself.lines, itself.possible_lines) == (
        found.focus,
        (3,),
        (2,),
    )


def test_a_place_the_server_leaves_out_but_can_explain_is_a_use(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for silent in ("references", "incoming_calls"):
        monkeypatch.setattr(LanguageServer, silent, lambda *_, **__: [])
    added(
        checkout,
        "src/renames.py",
        "from lib import helper as other\n\n\ndef run():\n    other(1, 2)\n",
    )

    found = mapped(checkout, "src/lib.py", 6)

    # Under any name that an import gives it, and neither import is a use.
    assert users(found) == {
        "route": ("calls", (8,)),
        "route.inner": ("calls", (12,)),
        "Child.size": ("calls", (20,)),
        "run": ("calls", (5,)),
        "test_helper": ("calls", (5,)),
    }


@pytest.mark.parametrize(
    ("line", "by_name", "by_module"),
    [(1, "calls", "calls"), (5, "calls", "calls"), (9, "reads", "reads")],
)
def test_a_use_by_another_name_that_a_package_gives_is_found(
    checkout: Path, line: int, by_name: str, by_module: str
) -> None:
    added(
        checkout,
        "src/pkg/_impl.py",
        "def _load():\n    pass\n\n\nclass _Impl:\n    pass\n\n\n_LIMIT = 3\n",
    )
    given = ["_load as load", "_Impl as Impl", "_LIMIT as LIMIT"]
    added(checkout, "src/pkg/__init__.py", f"from ._impl import {', '.join(given)}\n")
    added(
        checkout, "src/again.py", "from pkg import load as l, Impl as i, LIMIT as m\n"
    )
    added(
        checkout,
        "src/uses.py",
        "import pkg\nfrom again import i, l, m\nfrom pkg import Impl, LIMIT, load\n\n\n"
        "def bare():\n    return load(), Impl(), (LIMIT)\n\n\n"
        "def dotted():\n    return pkg.load(), pkg.Impl(), pkg.LIMIT\n\n\n"
        "def twice():\n    return l(), i(), (m)\n",
    )

    assert users(mapped(checkout, "src/pkg/_impl.py", line)) == {
        "bare": (by_name, (7,)),
        "dotted": (by_module, (11,)),
        "twice": (by_name, (15,)),
    }


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        # What gives a call its arguments runs before it, and so does what it is of.
        ("one(two(three()), four())", ["three", "two", "four", "one"]),
        ("Box().first().last()", ["Box", "Box.first", "Box.last"]),
        ("(Box()\n     .first()\n     .last())", ["Box", "Box.first", "Box.last"]),
        (
            "one(\n        two(\n        ),\n        three(),\n    )",
            ["two", "three", "one"],
        ),
        ("held = one; two(); one()", ["two", "one"]),
    ],
)
def test_what_is_called_is_in_the_order_it_runs(
    checkout: Path, code: str, expected: list[str]
) -> None:
    given = "".join(
        f"def {name}(*given): pass\n" for name in ("one", "two", "three", "four")
    )
    box = (
        "class Box:\n    def first(self) -> 'Box': return self\n"
        "    def last(self): pass\n"
    )
    added(checkout, "src/order.py", f"{given}{box}def run():\n    {code}\n")

    found = around(checkout, "src/order.py", "def run")

    assert [name for name, _, _ in callees(found)] == expected


def test_a_class_is_listed_unless_it_is_named_as_a_type_or_in_passing(
    checkout: Path,
) -> None:
    added(
        checkout,
        "src/types.py",
        "from lib import Base, helper; from typing import Annotated\n\n\n"
        "TABLE = {'a': Base}\n\n\n"
        "def gives():\n    return Base\n\n\n"
        "def typed(one: Base, two: list[Base]) -> Base:\n    it: Base = one\n\n\n"
        "def reaches():\n    return Base.run\n\n\n"
        "def given(one: Annotated[int, helper(Base, 1)]): pass\n",
    )

    for line in (4, 8):
        found = mapped(checkout, "src/types.py", line)
        assert used(found) == {"Base": ("mentions", (line,))}
    assert used(mapped(checkout, "src/types.py", 11)) == {}
    assert used(mapped(checkout, "src/types.py", 15)) == {
        "Base.run": ("mentions", (16,))
    }
    assert used(mapped(checkout, "src/types.py", 19)) == {"Base": ("mentions", (19,))}


def test_where_something_is_defined_is_no_use_by_it_and_a_second_place_sets_it(
    checkout: Path,
) -> None:
    added(
        checkout,
        "src/twice.py",
        "import sys\n\nif sys.argv:\n    LIMIT = 1\nelse:\n    LIMIT = 2\n\n\n"
        "class Dog:\n    def __init__(self):\n        self.name = 1\n",
    )

    first, second = (mapped(checkout, "src/twice.py", line) for line in (4, 6))
    init = mapped(checkout, "src/twice.py", 10)

    for found in (first, second):
        assert (found.outgoing, found.within) == ((), 0)
    assert users(first) == {"<module>": ("writes", (6,))}
    assert (init.outgoing, init.within) == ((), 1)


def test_a_call_that_gives_a_list_of_names_is_a_use(checkout: Path) -> None:
    added(
        checkout,
        "src/gives.py",
        "def names(): return []\n\n\n__all__ = names()\n__all__ += ['names']\n"
        "__all__.extend(['names'])\n",
    )

    (found,) = mapped(checkout, "src/gives.py", 1).incoming

    assert (found.kind, found.lines, found.other_lines) == ("calls", (4,), ())


def test_a_name_from_what_is_not_installed_may_be_any(checkout: Path) -> None:
    added(
        checkout,
        "src/absent.py",
        "from nowhere import helper\n\n\ndef run():\n    helper()\n",
    )

    found = mapped(checkout, "src/lib.py", 6)

    assert users(found)["run"] == ("possible", (5,))


def test_neither_an_import_nor_a_list_of_names_is_a_use_and_both_are_told_of(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    added(checkout, "src/gives.py", 'from lib import lonely\n\n__all__ = ["lonely"]\n')

    assert mapped(checkout, "src/lib.py", 14).incoming == ()
    assert main(["map", f"{checkout}/src/lib.py:14", "--print"]) == 0
    assert (
        "  imports of it, lists or statements that only name it"
        in capsys.readouterr().out
    )


SHOP = """\
LIMIT = 3
UNUSED = LIMIT + 1


class Shop:
    rate: int = LIMIT

    def __init__(self, stock):
        self.stock = stock
        self.sold, self.kept = 0, 0

    def sell(self):
        LIMITS = self.stock
        self.stock = LIMITS - self.rate
        self.show()
        return LIMITS, LIMIT, self.kept

    def show(self):
        return self.stock


def other(thing):
    thing.stock = 1
    return thing.stock


def count():
    global UNUSED
    UNUSED = 5


def typed(shop: Shop):
    shop.stock = 2
"""


def test_a_constant_shows_what_reads_and_sets_it(checkout: Path) -> None:
    added(checkout, "src/shop.py", SHOP)

    limit = mapped(checkout, "src/shop.py", 1)
    unused = mapped(checkout, "src/shop.py", 2)

    assert users(limit) == {
        "<module>": ("reads", (2,)),
        "Shop": ("reads", (6,)),
        "Shop.sell": ("reads", (16,)),
    }
    assert users(unused) == {"count": ("writes", (29,))}
    assert used(unused) == {"LIMIT": ("reads", (2,))}


def test_a_field_shows_what_reads_and_sets_it(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    added(checkout, "src/shop.py", SHOP)

    init = mapped(checkout, "src/shop.py", 9)
    # A line of a method is the method's, whatever it sets.
    assert init.focus.name == "Shop.__init__"
    assert init.run_unseen == "Python itself may call it"

    sell = mapped(checkout, "src/shop.py", 13)
    assert used(sell) == {
        "Shop.stock": ("writes", (14,)),
        "Shop.rate": ("reads", (14,)),
        "Shop.show": ("calls", (15,)),
        "LIMIT": ("reads", (16,)),
        "Shop.kept": ("reads", (16,)),
    }

    assert main(["map", f"{checkout}/src/shop.py:6", "--print"]) == 0
    printed = capsys.readouterr().out
    assert printed.startswith("Shop.rate  src/shop.py:6\n\nread by (1)\n")
    assert "  places that give or match a value by its name" in printed


def test_one_server_can_be_asked_about_one_symbol_after_another(
    checkout: Path,
) -> None:
    added(checkout, "src/shop.py", SHOP)
    path = Path("src/shop.py")
    language = language_of(path)
    files = Checkout(checkout, language, source_files(checkout, language, 30), path)
    source = files.read(path)
    stock, sell = (
        next(one for one in source.symbols if one.name == name)
        for name in ("Shop.stock", "Shop.sell")
    )
    settings = language.settings("ty", {one.parent for one in files.files})

    with LanguageServer(
        language.servers[0], ("ty", "server"), checkout, timeout=30, settings=settings
    ) as server:
        by_stock = links.links_around(files, server, stock, None)
        by_sell = links.links_around(files, server, sell, None)

    # Setting a field and reading it is one link, and an untyped object's may be it.
    assert users(by_stock) == {
        "Shop.sell": ("writes", (14,)),
        "Shop.show": ("reads", (19,)),
        "other": ("possible", (23, 24)),
        "typed": ("writes", (33,)),
    }
    assert by_stock.incoming[0].other_lines == (13,)
    assert "keywords" in by_stock.checked.not_sought
    assert used(by_sell)["Shop.stock"] == ("writes", (14,))


# A project that has ty ask uv about it, and whose own code uv then runs to find out
# its version: for a file of the project, or for a script that depends on it.
RUNS_ITSELF = """\
[project]
name = "marked"
dynamic = ["version"]
requires-python = ">=3.12"

[build-system]
requires = []
build-backend = "backend"
backend-path = ["."]

[tool.ty.project-manager]
project = "{project}"
script = "{script}"
"""
SCRIPT = """\
# /// script
# requires-python = ">=3.12"
# dependencies = ["marked"]
# [tool.uv.sources]
# marked = { path = "." }
# ///
def run():
    pass
run()
"""
BACKEND = """\
import os

open({mark!r}, "w").close()


def get_requires_for_build_wheel(settings=None):
    return []


def prepare_metadata_for_build_wheel(directory, settings=None):
    os.mkdir(os.path.join(directory, "marked-1.dist-info"))
    with open(os.path.join(directory, "marked-1.dist-info", "METADATA"), "w") as found:
        found.write("Metadata-Version: 2.1\\nName: marked\\nVersion: 1\\n")
    return "marked-1.dist-info"
"""


# Says that it was started, then is uv.
RECORDING_UV = """\
#!/bin/sh
echo "$@" >> '{calls}'
exec '{uv}' "$@"
"""


@pytest.mark.parametrize(
    ("name", "project", "script"),
    [("run.py", "uv", "none"), ("script.py", "none", "uv")],
)
def test_a_project_cannot_have_its_own_code_run(
    checkout: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    project: str,
    script: str,
) -> None:
    mark, calls, programs = tmp_path / "ran", tmp_path / "calls", tmp_path / "programs"
    added(
        checkout, "pyproject.toml", RUNS_ITSELF.format(project=project, script=script)
    )
    added(checkout, "backend.py", BACKEND.format(mark=str(mark)))
    added(checkout, "run.py", "def run():\n    pass\nrun()\n")
    added(checkout, "script.py", SCRIPT)
    uv = shutil.which("uv")
    assert uv is not None
    programs.mkdir()
    (programs / "uv").write_text(RECORDING_UV.format(calls=calls, uv=uv))
    (programs / "uv").chmod(0o755)
    # Whoever runs the tests may have set up uv in a way that hides what it does.
    for variable in [one for one in os.environ if one.startswith(("UV", "TY_"))]:
        monkeypatch.delenv(variable)
    for variable, value in {
        "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}",
        "UV_CACHE_DIR": str(tmp_path / "cache"),
        "UV_NO_CONFIG": "1",
        "UV_OFFLINE": "1",
        "UV_PYTHON": sys.executable,
    }.items():
        monkeypatch.setenv(variable, value)
    files = {path for path in checkout.rglob("*") if ".git" not in path.parts}

    def asked_through(program: ServerProgram, *, until: Path | None = None) -> None:
        with LanguageServer(
            program, ("ty", "server"), checkout, timeout=30, settings={}
        ) as server:
            text = (checkout / name).read_text(encoding="utf-8")
            server.open(checkout / name, "python", text)
            server.definitions(checkout / name, Position(line=0, character=0))
            # ty can answer before the uv it started has said so.
            deadline = time.monotonic() + (30 if until else 0.5)
            while not (until or calls).exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            assert until is None or until.exists(), "ty no longer has uv run so far"

    found = mapped(checkout, name, line_of(checkout, name, "def run"))

    assert [link.source.path for link in found.incoming] == [Path(name)]
    assert found.checked.complaints == ()
    # Each of the two things that keep ty from it does so without the other.
    python = language_of(Path(name)).servers[0]
    asked_through(replace(python, options={}))
    asked_through(replace(python, environment={}))
    # ty can answer before uv has got as far as the code, so uv itself is looked for.
    assert not calls.exists()
    assert files == {path for path in checkout.rglob("*") if ".git" not in path.parts}

    # The same project does have ty run uv where neither is there. Without this, a ty
    # that had stopped doing so would leave nothing tested. ty gives uv an option that
    # an older one refuses. Any other goes on to run the project's code.
    about = [uv, "workspace", "metadata", "--help"]
    known = subprocess.run(about, check=True, capture_output=True, text=True).stdout
    until = mark if "--output-version" in known else calls
    asked_through(replace(python, environment={}, options={}), until=until)
    assert calls.exists()


def test_a_use_through_a_protocol_is_the_protocols_and_is_told_of(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    added(
        checkout,
        "src/shape.py",
        "from typing import Protocol\n\n\n"
        "class Runs(Protocol):\n    def start(self): ...\n\n\n"
        "class Engine:\n    def start(self): pass\n\n\n"
        "def go(it: Runs):\n    it.start()\n",
    )

    assert users(mapped(checkout, "src/shape.py", 5)) == {"go": ("calls", (13,))}
    engine = mapped(checkout, "src/shape.py", 9)
    assert (engine.focus.name, engine.incoming) == ("Engine.start", ())
    assert "by-shape" in engine.checked.not_sought
    assert "by-shape" not in mapped(checkout, "src/shape.py", 8).checked.not_sought
    assert main(["map", f"{checkout}/src/shape.py:9", "--print"]) == 0
    assert "  uses through a class that its own fits" in capsys.readouterr().out


REPLACED = """\
import lib
from lib import Base
from typing import override
from elsewhere import Unknown


class Child(Base):
    def run(self):
        return 1


class Quiet(lib.Base):
    limit = 1


class Loud(Quiet):
    limit = 2

    def run(self):
        return 2


class Last(Child, Loud):
    def run(self):
        return 3

    def alone(self):
        return 4


class Odd(Unknown):
    @override
    def show(self):
        return 5

    def __hidden(self):
        return 6


class Odder(Odd):
    def __hidden(self):
        return 7
"""


def test_a_method_names_what_it_replaces_and_what_replaces_it(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (checkout / "src/app.py").unlink()
    added(checkout, "src/kinds.py", REPLACED)

    def names(found: FunctionMap) -> tuple[list[str], list[str]]:
        below = sorted(one.name for one in found.overridden_by)
        return [one.name for one in found.overrides], below

    base = mapped(checkout, "src/lib.py", 2)
    # Past a subclass without its own, and not past one that has it.
    assert names(base) == ([], ["Child.run", "Loud.run"])
    assert names(mapped(checkout, "src/kinds.py", 8)) == (["Base.run"], ["Last.run"])
    # The nearest one of each base, whichever way the base is named.
    last = mapped(checkout, "src/kinds.py", 24)
    assert names(last) == (["Child.run", "Loud.run"], [])
    assert last.checked.not_sought == ("unnamed", "declarations", "by-shape")
    limit = mapped(checkout, "src/kinds.py", 17)
    assert names(limit) == (["Quiet.limit"], [])
    alone = mapped(checkout, "src/kinds.py", 27)
    assert names(alone) == ([], [])
    assert not alone.overrides_outside

    place = f"{checkout}/src/kinds.py"
    assert main(["map", f"{place}:8", "--print"]) == 0
    printed = capsys.readouterr().out
    assert printed.startswith(
        "Child.run  src/kinds.py:8\n"
        "overrides Base.run  src/lib.py:2\n"
        "overridden by Last.run  src/kinds.py:24\n"
    )


def test_a_base_that_cannot_be_read_is_told_of(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    added(checkout, "src/kinds.py", REPLACED)

    shown = around(checkout, "src/kinds.py", "def show")
    hidden = around(checkout, "src/kinds.py", "def __hidden")

    assert shown.overrides_outside
    assert "outside-bases" in shown.checked.not_sought
    # A name that Python keeps to its class replaces nothing.
    assert hidden.overridden_by == ()
    assert "outside-bases" not in hidden.checked.not_sought

    line = line_of(checkout, "src/kinds.py", "def show")
    assert main(["map", f"{checkout}/src/kinds.py:{line}", "--print"]) == 0
    printed = capsys.readouterr().out
    assert "decorated with @override\n" in printed
    assert "overrides one that was not found in this checkout\n" in printed
    assert "  uses through a base class that is outside this checkout" in printed


@pytest.mark.parametrize("bases", ["made()", "*MADE", "Base, made()"])
def test_a_base_that_has_no_name_is_told_of(checkout: Path, bases: str) -> None:
    added(
        checkout,
        "src/made.py",
        "from lib import Base\n\nMADE = (Base,)\n\n\ndef made(): return Base\n\n\n"
        f"class Kind({bases}):\n    def run(self): pass\n",
    )

    found = mapped(checkout, "src/made.py", 10)

    assert "outside-bases" in found.checked.not_sought


UNTOLD = """\
from elsewhere import Unknown, make
from json import JSONDecoder
from lib import Base

Made = make(Base)


class ByImport(Unknown):
    def run(self): ...


class ByValue(Made):
    def run(self): ...


class ByCall(make(Base)):
    def run(self): ...


class Between(Unknown): ...


class FurtherDown(Between):
    def run(self): ...


class PastOneThatMay(ByImport):
    def run(self): ...


class Certain(Unknown, Base):
    def run(self): ...


class OfALibrary(JSONDecoder):
    def run(self): ...


class OfNone:
    def run(self): ...


class WithoutTheName(Unknown):
    def walk(self): ...
"""


def test_what_may_replace_it_is_told_of_where_its_bases_cannot_be_told(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    alone = mapped(checkout, "src/lib.py", 2)
    added(checkout, "src/untold.py", UNTOLD)

    found = mapped(checkout, "src/lib.py", 2)

    assert alone.possibly_overridden_by == ()
    assert [one.name for one in found.overridden_by] == ["Child.run", "Certain.run"]
    assert [one.name for one in found.possibly_overridden_by] == [
        "ByImport.run",
        "ByValue.run",
        "ByCall.run",
        "FurtherDown.run",
    ]
    assert main(["map", f"{checkout}/src/lib.py:2", "--print"]) == 0
    assert (
        "possibly overridden by ByImport.run  src/untold.py:9: ty cannot tell what "
        "its class builds on\n"
    ) in capsys.readouterr().out


def test_a_base_that_may_be_something_else_or_is_left_out_is_told_of(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ty would look for libraries in this one instead.
    monkeypatch.delenv("VIRTUAL_ENV", raising=False)
    (checkout / ".gitignore").write_text("src/made.py\n.venv/\n")
    added(checkout, "src/made.py", "from lib import Base\n\nclass Made(Base): ...\n")
    added(
        checkout,
        "src/either.py",
        "from lib import Base\nfrom made import Made\n\n\n"
        "def make(): ...\n\n\n"
        "if make():\n    class Either: ...\nelse:\n    Either = make()\n\n\n"
        "class ByEither(Either):\n    def run(self): ...\n\n\n"
        "class ByMade(Made):\n    def run(self): ...\n\n\n"
        "class ByLibrary(dict):\n    def run(self): ...\n\n\n"
        "from installed import Thing\n\n\n"
        "class ByInstalled(Thing):\n    def run(self): ...\n",
    )
    # A library in the checkout's own environment is no file that was left out.
    minor = f"python{sys.version_info.major}.{sys.version_info.minor}"
    added(checkout, ".venv/pyvenv.cfg", f"home = {sys.base_prefix}/bin\n")
    added(
        checkout,
        f".venv/lib/{minor}/site-packages/installed.py",
        "class Thing:\n    def run(self): ...\n",
    )

    found = mapped(checkout, "src/lib.py", 2)

    assert {one.name for one in found.possibly_overridden_by} == {
        "ByEither.run",
        "ByMade.run",
    }
    either = mapped(checkout, "src/either.py", 15)
    assert either.focus.name == "ByEither.run"
    assert "outside-bases" in either.checked.not_sought


def test_subclasses_are_found_where_the_server_knows_of_none(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = LanguageServer.__enter__

    def enter(self: LanguageServer) -> LanguageServer:
        server = started(self)
        server.knows_subclasses = False
        return server

    monkeypatch.setattr(LanguageServer, "__enter__", enter)

    (checkout / "src/app.py").unlink()
    added(checkout, "src/kinds.py", REPLACED)

    found = mapped(checkout, "src/lib.py", 2)

    assert [one.name for one in found.overridden_by] == ["Child.run", "Loud.run"]
    assert found.possibly_overridden_by == ()


def test_what_the_settings_say_are_tests_come_last(checkout: Path) -> None:
    checks = "from lib import lonely\n\n\ndef check():\n    lonely()\n"
    added(checkout, "checks/helper.py", checks)
    added(checkout, "checks/test_one.py", "")
    added(checkout, "checks/test_two.py", "")
    added(checkout, "src/z.py", checks.replace("check", "use"))

    assert [*users(mapped(checkout, "src/lib.py", 14))] == ["check", "use"]
    added(checkout, "pytest.ini", "[pytest]\ntestpaths = checks\n")
    found = mapped(checkout, "src/lib.py", 14)

    assert [(one.source.name, one.source.in_tests) for one in found.incoming] == [
        ("use", False),
        ("check", True),
    ]


def test_everything_that_got_in_the_way_is_shown_either_way(
    checkout: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = [f"src/broken{at}.py" for at in range(7)]
    for name in broken:
        added(checkout, name, "lonely(\n")
    said = tuple(f"setting {at} is wrong" for at in range(7))
    monkeypatch.setattr(LanguageServer, "complaints", said)
    warned = tuple(f"warning {at}" for at in range(7))
    listed = links.source_files

    def warning(*given: object) -> SourceFiles:
        return replace(listed(*given), warnings=warned)  # ty: ignore[invalid-argument-type]  # passed on as given

    monkeypatch.setattr(links, "source_files", warning)

    assert main(["map", f"{checkout}/src/lib.py:14", "--print"]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert main(["map", f"{checkout}/src/lib.py:14", "--json"]) == 0
    checked = json.loads(capsys.readouterr().out)["checked"]

    assert {f"could not be read: {name}" for name in broken} <= {*printed}
    assert {f"ty said: {one}" for one in said} <= {*printed}
    assert {f"git said while listing the files: {one}" for one in warned} <= {*printed}
    assert checked["unreadFiles"] == broken
    assert checked["serverComplaints"] == [*said]
    assert checked["listingWarnings"] == [*warned]


def test_a_project_whose_settings_ty_refuses_is_told_of(checkout: Path) -> None:
    added(checkout, "pyproject.toml", "[tool.ty.src]\ninclude = 3\n")

    (said, *_) = mapped(checkout, "src/lib.py", 14).checked.complaints

    assert "Failed to load project" in said


def test_names_the_server_cannot_tell_are_counted(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    added(checkout, "src/loose.py", "def loose(it):\n    return it.one, it.two\n")

    assert main(["map", f"{checkout}/src/loose.py:1", "--print"]) == 0

    assert (
        "2 names that it reads or sets and ty cannot tell the meaning of\n"
        in capsys.readouterr().out
    )


def test_the_json_document_holds_the_whole_map(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["map", f"{checkout}/src/app.py:8", "--json"]) == 0

    document = json.loads(capsys.readouterr().out)
    assert document["focus"] == {
        "name": "route",
        "kind": "function",
        "path": "src/app.py",
        "firstLine": 6,
        "lastLine": 14,
        "nameLine": 6,
        "inTests": False,
    }
    assert [(one["kind"], one["symbol"]["name"]) for one in document["outgoing"]] == [
        ("mentions", "passed"),
        ("calls", "helper"),
    ]
    assert document["notListed"] == {
        "outsideCalls": 2,
        "within": 2,
        "unresolvedCalls": 1,
        "unresolvedNames": 0,
    }
    assert document["checked"]["notSought"] == ["unnamed", "declarations"]
    assert document["checked"]["outgoingNotSought"] == ["types", "keywords"]
    assert document["checked"]["suffixes"] == [".py"]


@pytest.mark.parametrize(
    ("options", "said"),
    [
        ([], "add --print, --draw or --json"),
        (["--print", "--json"], "--print and --json cannot be given together"),
    ],
)
def test_the_command_is_told_one_way_to_show_it(
    checkout: Path, capsys: pytest.CaptureFixture[str], options: list[str], said: str
) -> None:
    assert main(["map", f"{checkout}/src/app.py:8", *options]) == 2

    assert said in capsys.readouterr().err


def test_a_callee_defined_at_the_place_of_its_call_in_another_file_is_listed(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Both names are at the fifth character of the fifth line.
    added(
        checkout, "src/near.py", "from far import target\n\n\ndef go():\n    target()\n"
    )
    added(checkout, "src/far.py", "\n\n\n\ndef target(): ...\n")

    found = mapped(checkout, "src/near.py", 4)

    (link,) = found.outgoing
    assert (link.target.path, link.target.name_line) == (Path("src/far.py"), 5)
    assert (link.target.column, link.lines) == (4, (5,))
    assert (found.within, found.unresolved) == (0, 0)
    for option, said in (
        ("--print", "  target  src/far.py:5"),
        ("--json", '"path": "src/far.py"'),
        ("--draw", "far.py:5"),
    ):
        assert main(["map", f"{checkout}/src/near.py:4", option]) == 0
        assert said in capsys.readouterr().out


def own_ty(checkout: Path) -> Path:
    """Put in a checkout a ty that leaves a mark if it is ever run."""
    own = checkout / "bin/ty"
    own.parent.mkdir()
    own.write_text(f"#!/bin/sh\ntouch {checkout}/ran\n")
    own.chmod(0o755)
    return own


@pytest.mark.parametrize("where", ["checkout", "linked Worktree", "superproject"])
def test_the_command_never_runs_a_server_of_the_repositorys_own(
    checkout: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    where: str,
) -> None:
    def git(*arguments: str, cwd: Path = checkout) -> None:
        identity = ("-c", "user.name=a", "-c", "user.email=a@example.com")
        allowed = ("-c", "protocol.file.allow=always")
        subprocess.run(
            ["git", *identity, *allowed, *arguments],
            cwd=cwd,
            check=True,
            capture_output=True,
        )

    git("add", ".")
    git("commit", "-qm", "first")
    place = checkout
    if where == "linked Worktree":
        place = checkout.parent / "linked"
        git("worktree", "add", str(place))
    own = own_ty(checkout)
    if where == "superproject":
        place = checkout / "part"
        git("submodule", "add", str(checkout), "part")
    git_directory = Path(shutil.which("git") or "").parent
    monkeypatch.setenv("PATH", f"{own.parent}{os.pathsep}{git_directory}")

    assert main(["map", f"{place}/src/app.py:8", "--print"]) == 2

    error = capsys.readouterr().err
    asked = checkout if where == "superproject" else place
    assert "bin/ty can run this project's own code" in error
    assert f"`dashpot trust add {asked}`" in error
    assert not (checkout / "ran").exists()


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        (["src/app.py:8"], "the map opens in a terminal; without one, add --print"),
        (
            ["src/app.py"],
            "the map opens in a terminal; without one, add a line, as FILE:LINE, and "
            "--print, --draw or --json",
        ),
        (["src/app.py:x"], "x is not a line number; give it as FILE:LINE"),
        (["src/app.py:8:2x", "--print"], "src/app.py:8:2x names no line"),
        (["src/gone.py:x", "--print"], "src/gone.py:x names no line"),
        *(
            (["src/app.py", way], "src/app.py names no line; give it as FILE:LINE")
            for way in ("--print", "--json", "--draw", "--goto")
        ),
        (["src/app.py:8", "--print", "--timeout", "inf"], "Must be <= 3600"),
        (["src/gone.py:1", "--print"], "no such file: src/gone.py"),
        (["src/app.py/x.py:1", "--print"], "no such file: src/app.py/x.py"),
        ([f"{'x' * 300}.py:1", "--print"], "File name too long"),
        (["pyproject.toml:1", "--print"], "cannot read pyproject.toml yet; it reads"),
        ([f"src/app.py:{'9' * 5000}", "--print"], "no file has a line of 5000 digits"),
    ],
)
def test_the_command_refuses_what_it_cannot_map(
    checkout: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    arguments: list[str],
    said: str,
) -> None:
    monkeypatch.chdir(checkout)

    assert main(["map", *arguments]) == 2

    assert said in capsys.readouterr().err


def test_a_file_outside_every_checkout_is_told_from_a_git_that_failed(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    apart = checkout.parent / "apart.py"
    apart.write_text("def run():\n    pass\n")

    assert main(["map", f"{apart}:1", "--print"]) == 2
    assert f"{apart} is not in a Git checkout" in capsys.readouterr().err

    (checkout.parent / ".git").write_text("no pointer")
    assert main(["map", f"{apart}:1", "--print"]) == 2
    assert "invalid gitfile format" in capsys.readouterr().err


def test_an_inherited_variable_does_not_choose_another_repository(
    checkout: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    command = ["map", f"{checkout}/src/lib.py:6", "--print"]
    assert main(command) == 0
    plain = capsys.readouterr().out
    other = checkout.parent / "other"
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))

    assert main(command) == 0

    assert "called by" in plain
    assert capsys.readouterr().out == plain


def test_zeros_before_a_line_number_do_not_make_it_too_long(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["map", f"{checkout}/src/lib.py:{'0' * 30}6", "--print"]) == 0

    assert capsys.readouterr().out.startswith("helper  src/lib.py:6")


@pytest.mark.skipif(sys.platform == "darwin", reason="its names are all UTF-8")
def test_a_file_whose_name_is_not_utf_8_is_named(checkout: Path) -> None:
    (checkout / os.fsdecode(b"src/odd\xff.py")).write_text("")

    assert mapped(checkout, "src/lib.py", 14).unread == (Path("src/odd\ufffd.py"),)


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
@pytest.mark.parametrize("closed", ["tests", "tests/test_app.py"])
def test_a_tracked_file_that_cannot_be_opened_is_named(
    checkout: Path, closed: str
) -> None:
    subprocess.run(["git", "-C", str(checkout), "add", "."], check=True)
    (checkout / "src/gone.py").write_text("")
    subprocess.run(["git", "-C", str(checkout), "add", "."], check=True)
    (checkout / "src/gone.py").unlink()
    kept = (checkout / closed).stat().st_mode
    (checkout / closed).chmod(0)
    try:
        found = mapped(checkout, "src/lib.py", 6)
    finally:
        (checkout / closed).chmod(kept)

    # A file that was deleted is not missing from the answer.
    assert found.unread == (Path("tests/test_app.py"),)


@pytest.mark.skipif(os.geteuid() == 0, reason="root lists any directory")
def test_each_directory_git_cannot_look_in_is_told_of(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    closed = [checkout / "tests", checkout / "more"]
    closed[1].mkdir()
    for directory in closed:
        directory.chmod(0)
    try:
        assert main(["map", f"{checkout}/src/lib.py:6", "--print"]) == 0
        assert main(["map", f"{checkout}/tests/test_app.py:4", "--print"]) == 2
    finally:
        for directory in closed:
            directory.chmod(0o755)

    shown = capsys.readouterr()
    told = [line for line in shown.out.splitlines() if line.startswith("git said ")]
    assert len(told) == 2
    # Git reads a directory in no fixed order.
    assert all(any(f"{one.name}/" in line for line in told) for one in closed)
    assert shown.err.endswith("tests/test_app.py: Permission denied\n")


def test_gits_own_reason_is_given_where_it_cannot_list_the_files(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (checkout / ".git/index").write_text("no index")

    assert main(["map", f"{checkout}/src/lib.py:6", "--print"]) == 2

    assert "index file smaller than expected" in capsys.readouterr().err


def test_a_checkout_git_places_elsewhere_is_refused(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    other = checkout.parent / "other"
    other.mkdir()
    git = ["git", "-C", str(checkout), "config", "core.worktree", str(other)]
    subprocess.run(git, check=True)

    assert main(["map", f"{checkout}/src/lib.py:6", "--print"]) == 2

    assert f"git gives {other} as the checkout" in capsys.readouterr().err


def test_a_server_that_needs_it_is_shown_each_file_before_it_is_asked_of_it(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown: list[str] = []
    order: list[str] = []
    opens, defines = LanguageServer.open, LanguageServer.definitions

    def open_(self: LanguageServer, path: Path, kind: str, text: str) -> None:
        shown.append(path.name)
        opens(self, path, kind, text)

    def definitions(
        self: LanguageServer, path: Path, place: Position
    ) -> list[Location]:
        order.append(path.name)
        assert path.name in shown or not self.needs_showing
        return defines(self, path, place)

    monkeypatch.setattr(LanguageServer, "open", open_)
    monkeypatch.setattr(LanguageServer, "definitions", definitions)
    added(checkout, "src/root.py", "class Root:\n    def go(self): ...\n")
    # It does not name the method, and is asked what it builds on.
    added(checkout, "src/middle.py", "from root import Root\nclass Middle(Root): ...\n")
    path = Path("src/leaf.py")
    added(
        checkout,
        str(path),
        "from middle import Middle\nclass Leaf(Middle):\n    def go(self): ...\n",
    )
    added(checkout, "src/user.py", "from leaf import Leaf\nLeaf().go()\n")
    language = language_of(path)
    files = Checkout(checkout, language, source_files(checkout, language, 30), path)
    focus = files.read(path).symbol_at(3)
    found = []
    for needs_showing in (False, True):
        shown.clear()
        program = replace(language.servers[0], needs_showing=needs_showing)
        with LanguageServer(
            program, program.command, checkout, timeout=30, settings={}
        ) as server:
            found.append(links.links_around(files, server, focus, None))
        assert ("user.py" in shown) == needs_showing

    assert "middle.py" in order
    assert callers(found[0]) == callers(found[1]) != []
    assert [[one.name for one in each.overrides] for each in found] == [["Root.go"]] * 2

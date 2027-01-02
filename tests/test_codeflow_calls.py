"""The calls ``dashpot map`` prints, asked of the real ty in the dev group."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from dashpot.cli import main
from dashpot.codeflow.calls import map_function
from dashpot.codeflow.lsp import LanguageServer
from dashpot.codeflow.model import CodeMapError, FunctionMap, Link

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
    return map_function(root, Path(name), line, checkouts=(), timeout=30)


def callers(found: FunctionMap) -> list[tuple[str, str, tuple[int, ...]]]:
    return [_end(call, call.source.name, call.source.path) for call in found.incoming]


def callees(found: FunctionMap) -> list[tuple[str, str, tuple[int, ...]]]:
    return [_end(call, call.target.name, call.target.path) for call in found.outgoing]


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
    monkeypatch.setattr(LanguageServer, silent, lambda *_: [])

    found = mapped(checkout, "src/lib.py", 6)

    assert ("route", "src/app.py", (8,)) in callers(found)


@pytest.mark.parametrize("silent", ["definitions", "outgoing_calls"])
def test_a_callee_is_found_by_either_of_two_answers(
    checkout: Path, monkeypatch: pytest.MonkeyPatch, silent: str
) -> None:
    monkeypatch.setattr(LanguageServer, silent, lambda *_: [])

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

    assert (callees(found), found.outside, found.unresolved) == ([], 1, 1)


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
        ("helper", "src/lib.py", (20,)),
        ("Child.run", "src/app.py", (20, 24)),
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
    with pytest.raises(CodeMapError, match=r"no function or class at src/app\.py:1"):
        mapped(checkout, "src/app.py", 1)


def test_the_command_prints_the_calls_and_says_what_it_did_not_check(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["map", f"{checkout}/src/app.py:8", "--print"]) == 0

    assert capsys.readouterr().out == (
        "route  src/app.py:6\n"
        "\n"
        "ty found no calls of it\n"
        "\n"
        "calls (1)\n"
        "  helper  src/lib.py:6\n"
        "\n"
        "2 calls of its own code, not listed\n"
        "2 calls of libraries, or of files that the Code Map does not read\n"
        "1 call that could not be followed\n"
        "\n"
        "Only calls were checked, and only those that ty can tell.\n"
        "Not looked for: uses as a value or a decorator, calls where the type is "
        "unknown, and calls that the language itself makes.\n"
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
    assert "ty found no calls of it\n" in lonely
    assert "ty found no calls from it to the rest of this checkout\n" in lonely
    assert "could not be read: src/broken.py\n" in size
    assert "This is a property: what reads or sets it was not looked for.\n" in size


def test_the_command_prints_each_caller_with_the_lines_of_its_calls(
    checkout: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["map", f"{checkout}/src/lib.py:7", "--print"]) == 0

    assert capsys.readouterr().out.startswith(
        "helper  src/lib.py:6\n"
        "\n"
        "called by (4)\n"
        "  route  src/app.py:8\n"
        "  route.inner  src/app.py:12\n"
        "  Child.size  src/app.py:20\n"
        "  test_helper  tests/test_app.py:5\n"
    )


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

    assert "ty on PATH is the project's own" in capsys.readouterr().err
    assert not (checkout / "ran").exists()


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        (["src/app.py:8"], "can only be printed so far; add --print"),
        (["src/app.py", "--print"], "src/app.py names no line; give it as FILE:LINE"),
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

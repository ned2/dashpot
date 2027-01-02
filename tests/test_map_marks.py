"""The one definition of what a Code Map marks things with, held to its pictures."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

from dashpot.codeflow import changes_picture, import_picture, picture
from dashpot.ui import map_marks
from dashpot.ui.map_marks import (
    FUNCTION_MARKS,
    IMPORT_MARKS,
    LIST_MARKS,
    MARK_GROUPS,
    SELECTED,
    MarkGroup,
)

# What draws each kind of map, and so what its marks are held to.
_CODEFLOW = Path(import_picture.__file__).parent
_UI = Path(map_marks.__file__).parent
_DRAWN_BY = (
    (
        IMPORT_MARKS,
        (
            _CODEFLOW / "import_picture.py",
            _UI / "layers_view.py",
            _UI / "import_list.py",
        ),
        # The lines of boxes and of imports, and where text is cut or joined.
        " ─│┌┐└┘├┤┬┴┼╭╮╰╯╴╵╶╷" + "·…",
    ),
    (
        FUNCTION_MARKS,
        (
            _CODEFLOW / "picture.py",
            _CODEFLOW / "canvas.py",
            _CODEFLOW / "entries.py",
            _UI / "picture_view.py",
        ),
        "│┌┐└┘├┤┬┴┼" + "…\N{REPLACEMENT CHARACTER}",
    ),
    (
        LIST_MARKS,
        (
            _CODEFLOW / "changes_picture.py",
            _CODEFLOW / "outline.py",
            _UI / "picture_view.py",
        ),
        "",
    ),
)


# What is no mark where it stands alone: it only parts or joins what is written.
_PUNCTUATION = set(" \n,./:;()_+>")


def symbols_written_in(path: Path) -> set[str]:
    """Every character in the text of a module that can be a mark.

    That is any beyond ASCII, and others where a text holds no letter or digit, as a
    sentence can have any of them. Docstrings are left out.
    """
    tree = ast.parse(path.read_text())
    documented = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    docstrings = {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, documented)
        and node.body
        and isinstance(node.body[0], ast.Expr)
    }
    return {
        character
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in docstrings
        for character in node.value
        if not character.isascii() or not any(map(str.isalnum, node.value))
    } - _PUNCTUATION


@pytest.mark.parametrize(("group", "modules", "lines"), _DRAWN_BY)
def test_a_picture_draws_no_symbol_that_has_no_meaning(
    group: MarkGroup, modules: tuple[Path, ...], lines: str
) -> None:
    drawn = set[str]().union(*map(symbols_written_in, modules))
    explained = {
        character
        for one in group.marks
        if not any(map(str.isalnum, one.symbol))
        for character in one.symbol.replace(" ", "")
    }
    assert drawn - set(lines) == explained


def test_the_marks_are_those_that_the_pictures_name() -> None:
    def symbols(group: MarkGroup) -> set[str]:
        return {part for one in group.marks for part in one.symbol.split()}

    assert symbols(IMPORT_MARKS) >= {
        import_picture._START,
        import_picture._UNREAD,
        *import_picture._MARKS.values(),
        *import_picture._BRACKETS,
    }
    assert symbols(FUNCTION_MARKS) >= {picture._REPEAT, "[", "]"}
    assert symbols(LIST_MARKS) >= {
        changes_picture._OPEN.strip(),
        changes_picture._CLOSED.strip(),
    }


def test_each_mark_of_a_map_means_one_thing_and_the_words_are_short() -> None:
    for group in MARK_GROUPS:
        symbols = [one.symbol for one in group.marks]
        assert len({*symbols}) == len(symbols)
        assert all(one.meaning for one in group.marks)
        # What goes as the row gets narrower is decided for each that is in it.
        assert all(one.rank > 0 for one in group.in_title)
    assert [one.symbol for one in IMPORT_MARKS.in_title] == ["◆", "←", "→", "↔", "!"]
    assert not LIST_MARKS.in_title
    assert all(SELECTED not in one.meaning for one in IMPORT_MARKS.marks)


def test_neither_app_loads_what_only_the_other_needs() -> None:
    probe = """
import sys
import dashpot.ui.map_marks, dashpot.ui.map_title, dashpot.ui.map_footer
import dashpot.ui.information_screen, dashpot.ui.map_information
print([one for one in sys.modules if one.startswith("dashpot.codeflow")])
import dashpot.ui.map_app
print([one for one in sys.modules if one == "dashpot.ui.legend"])
"""
    ran = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    )
    assert ran.stdout.splitlines() == ["[]", "[]"]

"""What there is to say of a map, each thing in full, by what it means to a reader."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from dashpot.codeflow.changes import Changes, DeletedFile, FileChanges
from dashpot.codeflow.changes_picture import notes_of
from dashpot.codeflow.entries import Paths, Side, notes_below, notes_further
from dashpot.codeflow.import_map import ImportMap, Imports
from dashpot.codeflow.import_picture import draw_imports
from dashpot.codeflow.map_notes import (
    MapNotes,
    notes_of_changes,
    notes_of_function,
    notes_of_imports,
    notes_of_outline,
)
from test_codeflow_import_picture import boxed, files
from test_codeflow_picture import called_by, symbol, told

IMPORTS = ImportMap(
    Imports(
        files(app="lib", lib="", core__x="lib", core__y="", tests__test_app="app"),
        unread=frozenset({Path("lib.py"), Path("tests/test_app.py")}),
        unlisted=frozenset({Path("made.py"), Path("also.py")}),
        notes=("ruff said so", "two files are only supposed", "where it is guessed"),
        always=("where it is guessed",),
        summed=("two files are only supposed",),
        doubts={Path("core/x.py"): ("supposed", "twice"), Path("app.py"): ("why",)},
    ),
    frozenset({Path("tests/test_app.py")}),
)


def everything(notes: MapNotes) -> list[str]:
    return [*notes.left_out, *notes.in_doubt, *notes.notes, *notes.always]


def test_the_notes_of_the_imports_are_by_kind_with_those_of_the_selection_first() -> (
    None
):
    notes = notes_of_imports(IMPORTS, boxed(IMPORTS), Path("core"))

    assert notes == MapNotes(
        left_out=(
            "1 test file, and what they import",
            "imported and not drawn, since Git ignores them or the Code Map does not "
            "read them: also.py, made.py",
        ),
        in_doubt=(
            "core/x.py: supposed",
            "core/x.py: twice",
            "app.py: why",
            "lib.py: not all it imports could be read",
            "tests/test_app.py (not on the map): not all it imports could be read",
        ),
        notes=("ruff said so",),
        always=("where it is guessed",),
    )


def test_what_is_not_marked_is_left_out_and_tests_are_not_as_they_are_shown() -> None:
    shown = boxed(IMPORTS, tests=True)
    picture = draw_imports(
        IMPORTS, shown, width=80, height=0, selected=Path("lib.py"), only=True
    )
    assert picture.unmarked

    notes = notes_of_imports(IMPORTS, shown, None, unmarked=picture.unmarked)

    assert notes.left_out[0] == picture.unmarked
    assert not any("test file" in one for one in notes.left_out)
    assert not any("not on the map" in one for one in notes.in_doubt)


def test_nothing_that_the_picture_of_a_function_says_under_it_is_missing() -> None:
    found = told()
    notes = notes_of_function(found)

    for one in notes_below(found):
        said = one.removeprefix("not shown: ").split("; ")
        assert all(any(part in held for held in everything(notes)) for part in said)
    assert {"1 call not resolved", "4 names not resolved"} <= {*notes.in_doubt}
    assert "1 use only possible, listed apart" in notes.in_doubt
    assert any("no such module" in one for one in notes.in_doubt)
    assert any("src/broken.py" in one for one in notes.in_doubt)
    assert any("not the project's own" in one for one in notes.notes)


def test_every_one_of_many_is_named_and_none_is_sent_elsewhere() -> None:
    found = replace(
        called_by(symbol("one")),
        unread=tuple(Path(f"bad{number}.py") for number in range(30)),
    )
    assert any("more, which --print names" in one for one in notes_below(found))

    notes = notes_of_function(found)

    assert sum("could not be read" in one for one in notes.in_doubt) == 30
    assert not any("--print" in one for one in everything(notes))


def test_a_map_that_is_gone_on_to_says_by_name_only_what_is_new_of_it() -> None:
    found = replace(called_by(symbol("one")), unread=(Path("bad.py"),))
    past = replace(found, focus=symbol("past", "b.py", 7), unresolved=2)

    notes = notes_of_function(found, (("outgoing", past), ("outgoing", past)))

    assert notes.left_out == notes_of_function(found).left_out
    assert notes.in_doubt == (
        "could not be read: bad.py",
        "past (b.py:7): 2 calls not resolved",
    )


def test_all_that_is_said_of_an_opened_map_under_the_picture_is_there_by_its_name() -> (
    None
):
    found = told()
    # As much is unresolved in it as in the first map, which is of other calls.
    past = replace(found, focus=symbol("past", "b.py", 7))
    sides: tuple[Side, ...] = ("incoming", "outgoing")
    paths = Paths.around(found, (past,))

    for side in sides:
        notes = notes_of_function(found, ((side, past),))
        held = everything(notes)
        for line in notes_further(found, ((side, past),), paths):
            name, _, said = line.partition(": ")
            assert name == "past (b.py:7)"
            for one in said.split("; "):
                assert f"{name}: {one.removeprefix('+ ')}" in held or (
                    f"{name}: {one}" in held
                )
    both = notes_of_function(found, [(side, past) for side in sides])
    assert "past (b.py:7): 1 call not resolved" in both.in_doubt
    assert "past (b.py:7): 1 use only possible, listed apart" in both.in_doubt
    assert "past (b.py:7): + 3 calls outside what is read" in both.notes
    assert len({*everything(both)}) == len(everything(both))


def test_the_notes_of_what_changed_name_every_file() -> None:
    changes = Changes(
        "x since main",
        (FileChanges(Path("app.py"), False, outside=True),),
        deleted=tuple(DeletedFile(Path(f"gone{number}.py"), 1) for number in range(9)),
        unread=((Path("bad.py"), "it is no text"),),
        others=(Path("a.toml"),),
        warnings=("git warned",),
    )
    notes = notes_of_changes(changes)

    assert notes.left_out[0].startswith("9 deleted functions, classes and values: ")
    assert "gone8.py" in " ".join(notes.left_out)
    assert any("a.toml" in one for one in notes.left_out)
    assert notes.in_doubt == ("1 file not compared: bad.py (it is no text)",)
    assert notes.notes == ("git warned",)
    assert len(everything(notes)) == len([*notes_of(changes)])


def test_the_list_of_a_file_says_what_it_leaves_out() -> None:
    notes = notes_of_outline()
    assert "what the file imports" in notes.left_out[0]
    assert notes.always


def test_a_name_that_would_steer_the_terminal_is_made_safe() -> None:
    found = replace(called_by(symbol("one")), listing_warnings=("bad \x1b[31m",))
    assert not any("\x1b" in one for one in everything(notes_of_function(found)))

"""What there is to say of a map, each thing in full, by what it means to a reader."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from dashpot.codeflow.changes import Changes, DeletedFile, FileChanges
from dashpot.codeflow.entries import Listing, Side, notes_below
from dashpot.codeflow.import_map import ImportMap, Imports
from dashpot.codeflow.import_picture import draw_imports
from dashpot.codeflow.map_notes import (
    FunctionDoubts,
    MapNotes,
    doubted,
    filtered_out,
    left_out_importers,
    notes_of_changes,
    notes_of_entry,
    notes_of_function,
    notes_of_imports,
    notes_of_outline,
)
from dashpot.codeflow.model import FunctionMap
from test_codeflow_import_picture import boxed, files
from test_codeflow_picture import called_by, calling, symbol, told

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


def test_nothing_that_the_picture_of_the_imports_says_under_it_is_missing() -> None:
    whole = boxed(IMPORTS)
    explained, bare = (
        draw_imports(
            IMPORTS, whole, Path("lib.py"), width=900, height=0, is_explained=shown
        ).lines()
        for shown in (True, False)
    )
    (*_, last) = [line for line in bare if line]
    under = [line for line in explained[explained.index(last) + 1 :] if line]
    assert len(under) == 7
    held = everything(notes_of_imports(IMPORTS, whole, None))

    for line in under:
        kind, colon, name = line.partition(": ")
        if kind == "not all it imports could be read":
            assert any(one.startswith(name) and kind in one for one in held)
        elif line in IMPORTS.imports.summed:
            # Each of the files that it sums up is there by its own name.
            assert "core/x.py: supposed" in held
        else:
            assert {line, line.removeprefix(f"left out{colon}")} & {*held}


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


def test_all_there_is_to_say_of_an_opened_map_is_there_by_its_name() -> None:
    found = told()
    # As much is unresolved in it as in the first map, which is of other calls.
    past = replace(found, focus=symbol("past", "b.py", 7))
    sides: tuple[Side, ...] = ("incoming", "outgoing")
    name = "past (b.py:7): "
    # What goes for the first map as well, such as a file not read, is not said again.
    said: dict[Side, list[str]] = {
        "incoming": [
            "1 use only possible, listed apart",
            "the language itself may call it",
            "overrides one that was not found",
        ],
        "outgoing": [
            "1 call not resolved",
            "4 names not resolved",
            "ty found none but its own, types aside",
            "+ 3 calls outside what is read",
            "+ 2 uses of its own code",
        ],
    }

    for side in sides:
        held = everything(notes_of_function(found, ((side, past),)))
        assert [one.removeprefix(name) for one in held if one.startswith(name)] == said[
            side
        ]
    both = notes_of_function(found, [(side, past) for side in sides])
    assert "past (b.py:7): 1 call not resolved" in both.in_doubt
    assert "past (b.py:7): 1 use only possible, listed apart" in both.in_doubt
    assert "past (b.py:7): + 3 calls outside what is read" in both.notes
    assert len({*everything(both)}) == len(everything(both))


def test_what_a_filter_hides_past_an_opened_entry_is_counted_by_its_name() -> None:
    found = calling(symbol("out"), symbol("aside"))
    past = calling(symbol("deep", "src/pkg/b.py"), focus=symbol("out"))
    beyond: tuple[tuple[Side, FunctionMap], ...] = (("outgoing", past),)
    listing = Listing(matching="out")

    notes = notes_of_function(found, beyond, listing)

    assert "out (src/pkg/a.py:1): 1 hidden by the filter" in notes.left_out
    assert filtered_out(found, beyond, listing) == 2
    assert filtered_out(found, (), listing) == 1
    assert not any("hidden" in one for one in notes_of_function(found, beyond).left_out)


def test_every_doubt_of_a_function_and_of_what_is_opened_in_it_is_counted() -> None:
    found = told()
    first = FunctionDoubts.of(found)
    notes = notes_of_function(found)

    # Each number is that of what is said in full.
    assert f"{first.possible} use only possible, listed apart" in notes.in_doubt
    assert first.not_resolved == found.unresolved + found.unresolved_names
    assert first.not_read == sum("could not be read" in one for one in notes.in_doubt)
    assert first.may_be_missing == sum(
        "may be missing" in one or "possibly overridden" in one
        for one in notes.in_doubt
    )
    # The same files and complaints are counted once, and only what its side says.
    past = replace(found, focus=symbol("past", "b.py", 7))
    after = FunctionDoubts.of(found, (("outgoing", past),))
    assert after == replace(first, not_resolved=2 * first.not_resolved)
    before = FunctionDoubts.of(found, (("incoming", past),))
    assert before == replace(first, possible=2 * first.possible)


def test_the_map_past_an_entry_says_only_what_the_first_does_not() -> None:
    found = replace(called_by(symbol("one")), unread=(Path("bad.py"),))
    past = replace(
        found,
        focus=symbol("one"),
        unread=(Path("bad.py"), Path("worse.py")),
        run_unseen="it may run",
    )
    said = " | ".join(notes_of_entry(found, past))
    assert "it may run" in said
    assert "could not be read: worse.py" in said
    assert "bad.py" not in said
    assert "not shown" not in said


def test_files_in_doubt_and_tests_that_import_are_counted() -> None:
    assert doubted(IMPORTS, boxed(IMPORTS).files) == 3
    assert doubted(IMPORTS, [Path("core/x.py"), Path("core/y.py")]) == 1
    app, lib = {Path("app.py")}, {Path("lib.py")}
    assert left_out_importers(IMPORTS, app, deep=False) == 1
    assert left_out_importers(IMPORTS, lib, deep=False) == 0
    assert left_out_importers(IMPORTS, lib, deep=True) == 1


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


def test_the_list_of_a_file_says_what_it_leaves_out() -> None:
    notes = notes_of_outline()
    assert "what the file imports" in notes.left_out[0]
    assert notes.always


def test_a_name_that_would_steer_the_terminal_is_made_safe() -> None:
    found = replace(called_by(symbol("one")), listing_warnings=("bad \x1b[31m",))
    assert not any("\x1b" in one for one in everything(notes_of_function(found)))

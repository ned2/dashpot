"""The layers and the picture of an Import Map, from imports made up here."""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path

import pytest
from rich.cells import cell_len

from dashpot.codeflow.import_details import ImportLines, Row, details, doubts_of
from dashpot.codeflow.import_map import FileImport, Files, ImportMap, Imports
from dashpot.codeflow.import_picture import ImportPicture, draw_imports
from dashpot.codeflow.layers import (
    Boxed,
    box_of,
    boxes_of,
    closed_to,
    first_opened,
    layers,
    loops,
    opened_with,
)


def files(**imported: str) -> Files:
    """Files named with ``__`` for ``/``, and what each imports."""

    def path(name: str) -> Path:
        return Path(f"{name.replace('__', '/')}.py")

    return {
        path(one): {path(to) for to in held.split()} for one, held in imported.items()
    }


def boxed(found: ImportMap, *opened: str, tests: bool = False) -> Boxed:
    return Boxed.put(found, {Path(one) for one in opened}, tests=tests)


def draw(
    found: Files,
    *opened: str,
    selected: str | None = None,
    size: tuple[int, int] = (60, 0),
    deep: bool = False,
    only: bool = False,
) -> ImportPicture:
    chosen = None if selected is None else Path(selected)
    whole = ImportMap(Imports(found))
    return draw_imports(
        whole,
        boxed(whole, *opened),
        chosen,
        width=size[0],
        height=size[1],
        deep=deep,
        only=only,
    )


LOOPED = files(
    app="ui__a core__x far__away",
    ui__a="ui__b core__x",
    ui__b="ui__a core__y",
    core__x="",
    core__y="core__x",
    far__away="",
    alone="",
)


def test_a_layer_is_above_all_it_imports_and_a_loop_is_in_one() -> None:
    closed = dict(boxed(ImportMap(Imports(LOOPED))).imports)
    del closed[Path("alone.py")]
    assert layers(closed) == [
        [Path("app.py")],
        [Path("ui")],
        [Path("core"), Path("far")],
    ]

    opened = boxed(ImportMap(Imports(LOOPED)), "ui").imports

    both = {Path("ui/a.py"), Path("ui/b.py")}
    assert loops(opened)[Path("ui/a.py")] == both
    assert both in [set(one) for one in layers(opened)]


def test_a_long_chain_and_a_long_loop_are_followed() -> None:
    count = 5000
    chain = {Path(f"{n}"): {Path(f"{n + 1}")} for n in range(count)}
    chain[Path(f"{count}")] = set()
    assert len(layers(chain)) == count + 1

    chain[Path(f"{count}")] = {Path("0")}

    assert len(layers(chain)) == 1


def test_what_a_selected_box_is_linked_to_is_marked() -> None:
    lines = draw(LOOPED, "ui", selected="ui/a.py").lines()

    assert any("a.py" in one and "↔ b.py" in one for one in lines)
    assert any("a loop: these import each other" in one for one in lines)
    assert any("← app.py" in one for one in lines)
    assert any("→ core/ 2" in one for one in lines)
    assert not any("→ far/ 1" in one or "← far/ 1" in one for one in lines)


def test_the_selected_box_is_told_by_brackets_and_moves_no_other() -> None:
    plain, chosen = draw(LOOPED).lines(), draw(LOOPED, selected="alone.py").lines()

    assert any("[alone.py]" in one for one in chosen)
    assert [one.replace("[", " ").replace("]", "").rstrip() for one in chosen] == plain


CHAIN = files(
    top="mid__a",
    mid__a="low",
    mid__b="far",
    low="last",
    last="",
    far="",
    user="mid__b",
    other="far",
)


def marked(picture: ImportPicture) -> dict[str, str]:
    """The role of each box, by its path."""
    return {
        box.path.as_posix(): piece.role
        for box in picture.boxes
        for piece in picture.rows[box.row]
        if piece.column <= box.column + 2 < piece.end
    }


def test_all_levels_are_followed_from_file_to_file() -> None:
    near = marked(draw(CHAIN, selected="low.py"))
    assert near == {
        "low.py": "selected",
        "mid": "importer",
        "last.py": "imported",
        **dict.fromkeys(("top.py", "user.py", "other.py", "far.py"), "aside"),
    }

    far = marked(draw(CHAIN, selected="low.py", deep=True))

    # ``user`` leads to the directory between, and not to the file of it that matters.
    assert far == near | {"top.py": "importer"}


@pytest.mark.parametrize("deep", [False, True])
def test_only_what_is_linked_is_drawn_and_the_rest_is_counted(deep: bool) -> None:
    picture = draw(CHAIN, selected="low.py", deep=deep, only=True)
    lines = picture.lines()

    assert "aside" not in marked(picture).values()
    left_out = 3 if deep else 4
    link = "way along imports" if deep else "import"
    assert picture.hidden == left_out
    assert (
        picture.unmarked == f"{left_out} other files, with no {link} to or from low.py"
    )
    assert any("these import nothing else that is shown" in one for one in lines)
    # What imports it is not drawn, and it is still no place to start.
    assert not any("mid/ 2 ◆" in one for one in lines)
    assert loose_ends(lines) == []


def test_all_the_files_of_a_directory_that_is_not_drawn_are_counted() -> None:
    picture = draw(CHAIN, selected="top.py", only=True)
    assert set(marked(picture)) == {"top.py", "mid"}
    assert picture.hidden == 5
    picture = draw(CHAIN, selected="other.py", only=True)
    assert set(marked(picture)) == {"other.py", "far.py"}
    # Both files of ``mid`` are among them.
    assert picture.hidden == 6


def test_a_picture_that_something_else_explains_is_boxes_alone() -> None:
    whole = ImportMap(Imports(CHAIN, notes=("ruff said so",)))
    drawn = [
        draw_imports(
            whole,
            boxed(whole),
            Path("low.py"),
            width=60,
            height=0,
            is_explained=is_explained,
        ).lines()
        for is_explained in (True, False)
    ]
    explained, bare = drawn
    first = next(at for at, line in enumerate(explained) if line == bare[0])
    assert first > 0
    assert explained[first : first + len(bare)] == bare
    assert "ruff said so" in explained[-1]


def test_a_box_without_links_can_be_shown_alone() -> None:
    picture = draw(LOOPED, selected="alone.py", only=True)

    assert [one.path for one in picture.boxes] == [Path("alone.py")]


NO_LINES = ImportLines({})


def words(rows: list[Row]) -> str:
    return "\n".join(one.text for one in rows)


def test_the_links_of_a_box_are_told_down_to_the_files() -> None:
    found = ImportMap(Imports(LOOPED))
    app, one, other = Path("app.py"), Path("ui/a.py"), Path("ui/b.py")
    x, y = Path("core/x.py"), Path("core/y.py")
    of = {
        FileImport(app, one): (3, 41),
        FileImport(one, x): (),
        FileImport(other, y): (1, 2, 3, 4, 5, 6),
    }
    lines = ImportLines(of, frozenset(of))

    rows = details(
        found, boxed(found), Path("ui"), lines, order=[Path("far"), Path("core")]
    )

    assert (
        words(rows)
        == """\
ui/  2 files
./

imported by 1 file
  app.py
      imports a.py at app.py:3, 41

imports 2 files
  core/ 2 of 2
    x.py
      by a.py, on no line that was found
    y.py
      by b.py:1, 2, 3, 4 and 2 more"""
    )
    assert [one.file_import for one in rows if one.file_import] == [*of]

    # What is still being read is not said to be missing, and what cannot be is.
    asked = ImportLines({}, frozenset({FileImport(app, one)}))
    told = words(details(found, boxed(found, "ui"), one, asked))

    assert "a.py\nui/\n\nin a loop with 1 other" in told
    assert "  app.py  in ./\n      at app.py, which cannot be read" in told
    assert "imports 2 files\n  core/ 1 of 2  in ./\n    x.py\n      at a.py…" in told
    assert "  b.py\n      at a.py…" in told


def test_an_import_that_is_only_supposed_is_said_so_where_it_is_listed() -> None:
    held = files(app="lib other", lib="", other="")
    app, lib = Path("app.py"), Path("lib.py")
    found = ImportMap(
        Imports(held, supposed={FileImport(app, lib): "if it is installed"})
    )

    told = words(
        details(found, boxed(found), app, ImportLines({FileImport(app, lib): (2,)}))
    )

    assert "  lib.py\n      at app.py:2, only supposed\n" in told
    assert told.count("supposed") == 1


def test_long_lists_of_links_say_how_many_more_there_are() -> None:
    many = " ".join(f"low__m{n}" for n in range(12))
    users = {f"top__u{n}": "low__m0" for n in range(10)}
    held = files(one="", top__a=many, **users)
    held = {**held, **{Path(f"low/m{n}.py"): set[Path]() for n in range(12)}}
    found = ImportMap(
        Imports(held, doubts={Path("top/a.py"): tuple(map(str, range(30)))})
    )

    told = words(details(found, boxed(found), Path("top"), NO_LINES))

    assert "    and 4 more" in told
    assert "      by a.py…\n      by u0.py…" in told
    assert "      by u6.py…\n      and 3 more\n" in told
    assert "  a.py: 19\n  and 10 more" in told
    assert "imported by nothing here" in told


@pytest.mark.parametrize("opened", [(), ("a",), ("a", "a/b"), ("a/b", "c"), ("c",)])
def test_the_boxes_of_many_files_are_those_of_each(opened: tuple[str, ...]) -> None:
    held = [*files(top="", a__one="", a__b__two="", a__b__c__three="", c__four="")]
    directories = {Path(one) for one in opened}

    found = boxes_of(held, directories)

    assert found == {one: box_of(one, directories) for one in held}


def test_what_is_doubtful_of_a_box_is_that_of_its_files() -> None:
    found = ImportMap(
        Imports(
            files(a="", b__c="", b__d=""),
            unread=frozenset({Path("b/d.py"), Path("a.py")}),
            doubts={Path("b/c.py"): ("guessed",)},
        ),
        frozenset({Path("b/c.py")}),
    )

    def doubts(*opened: str, box: str, tests: bool = True) -> list[str]:
        return doubts_of(found, boxed(found, *opened, tests=tests), Path(box))

    unread = "not all it imports could be read"
    assert doubts(box="a.py") == [unread]
    assert doubts(box="b") == ["c.py: guessed", f"d.py: {unread}"]
    assert doubts(box="b", tests=False) == [f"d.py: {unread}"]
    assert doubts("b", box="b/c.py") == ["guessed"]


def test_opening_goes_through_directories_that_hold_only_one() -> None:
    held = files(src__app__a="", src__app__b="", src__app__in__c="", tool="")

    assert opened_with(held, frozenset(), Path("src")) == {Path("src"), Path("src/app")}
    assert first_opened(held) == {Path("src"), Path("src/app"), Path("src/app/in")}


def test_a_directory_with_too_many_to_take_in_is_left_closed() -> None:
    held = {Path(f"src/m{n}.py"): set[Path]() for n in range(41)}

    assert first_opened(held) == frozenset()
    del held[Path("src/m0.py")]
    assert first_opened(held) == {Path("src")}


def test_a_directory_is_closed_to_be_one_box() -> None:
    opened = frozenset({Path("src"), Path("src/app"), Path("src/app/in"), Path("lib")})

    assert closed_to(Path("src/app"), opened) == {Path("src"), Path("lib")}
    assert closed_to(Path("a/b"), opened) == opened | {Path("a")}


# Where each piece of a line leads, in rows and columns. Half a piece is the end of
# a line that reaches nothing.
ARMS = {
    "│": ((-1, 0), (1, 0)),
    "─": ((0, -1), (0, 1)),
    "┌": ((1, 0), (0, 1)),
    "┐": ((1, 0), (0, -1)),
    "└": ((-1, 0), (0, 1)),
    "┘": ((-1, 0), (0, -1)),
    **dict.fromkeys("╴╵╶╷", ((-1000, 0),)),
}


def loose_ends(lines: list[str]) -> list[tuple[int, int]]:
    """Where a piece of a line or frame leads to nothing."""
    drawn = {
        (r, c) for r, one in enumerate(lines) for c, x in enumerate(one) if x != " "
    }
    return [
        (row, column)
        for row, column in sorted(drawn)
        # The top of a frame can have a directory's name in it.
        if "/ ─" not in lines[row]
        for down, along in ARMS.get(lines[row][column], ())
        if (row + down, column + along) not in drawn
    ]


@pytest.mark.parametrize("height", [0, 30, 90])
@pytest.mark.parametrize("width", [24, 60, 110])
def test_lines_join_boxes_without_going_through_one(width: int, height: int) -> None:
    opened = ("ui", "core")
    boxes = {box_of(one, {Path("ui"), Path("core")}) for one in LOOPED}
    placed = set()
    for selected in sorted(boxes):
        picture = draw(
            LOOPED, *opened, selected=selected.as_posix(), size=(width, height)
        )
        lines = picture.lines()
        assert {one.path for one in picture.boxes} == boxes
        # Every name is whole, so no line was drawn over it.
        for box in picture.boxes:
            name = lines[box.row][box.column : box.column + box.width]
            whole = box.path.name if box.path in LOOPED else f"{box.path.name}/"
            assert whole in name
        assert max(map(len, lines)) <= width
        placed.add(picture.boxes)
        assert loose_ends(lines) == []
    # Selecting moves no box.
    assert len(placed) == 1


@pytest.mark.parametrize("width", [40, 70, 110])
def test_a_line_past_several_layers_reaches_its_box(width: int) -> None:
    wide = " ".join(f"m{n}" for n in range(9))
    middle = {f"m{n}": "low" for n in range(9)}
    held = files(top=f"{wide} low last", low="last", last="", **middle)
    for height in (0, 90):
        for selected in ("top.py", "last.py", "low.py"):
            lines = draw(held, selected=selected, size=(width, height)).lines()
            assert loose_ends(lines) == []


def test_a_line_leaves_the_space_in_a_name_alone() -> None:
    picture = draw(files(a="b__c", b__c=""), selected="a.py")
    row = next(one for one in picture.lines() if "b/" in one)

    assert "→ b/ 1" in row


@pytest.mark.parametrize("height", [0, 90])
def test_a_long_directory_leaves_room_for_the_box(height: int) -> None:
    held = files(
        packages__terminal__src__components__a_rather_long_name="other",
        other="packages__terminal__src__components__a_rather_long_name last",
        last="",
    )
    opened = ("packages", "packages/terminal", "packages/terminal/src")
    opened = (*opened, "packages/terminal/src/components")
    for width in range(38, 70):
        picture = draw(held, *opened, selected="last.py", size=(width, height))
        lines = picture.lines()
        assert max(map(len, lines)) <= width
        for box in picture.boxes:
            assert box.path.name in lines[box.row][box.column :][: box.width]


def test_a_column_holds_the_boxes_of_one_directory() -> None:
    held = files(
        tools__run="src__app",
        tools__check="src__core",
        src__app="src__one src__two src__three",
        src__one="src__core",
        src__two="src__core",
        src__three="src__core",
        src__core="",
        tools__alone="",
    )
    for width in range(44, 100):
        for height in (0, 90):
            picture = draw(held, "src", "tools", size=(width, height))
            assert picture.heading is not None
            heading = picture.lines()[picture.heading]
            assert heading.split() == ["src/", "tools/"]
            middle = heading.index("tools/")
            for box in picture.boxes:
                is_right = box.path.parent == Path("tools")
                assert (box.column >= middle) == is_right
                assert is_right or box.column + box.width <= middle
    # Where they do not fit, each row says its directories as it has them.
    narrow = draw(held, "src", "tools", size=(30, 0))
    assert narrow.heading is None
    assert any("tools/" in one and "run.py" in one for one in narrow.lines())


def test_what_nothing_imports_is_marked() -> None:
    held = files(app="low", tool="low", low="", mid="other", other="", up="mid")
    lines = draw(held, size=(90, 0)).lines()

    marked = {one for one in held if any(f"{one.name} ◆" in line for line in lines)}

    assert marked == {Path("app.py"), Path("tool.py"), Path("up.py")}


def test_what_could_not_be_read_is_never_said_to_import_nothing() -> None:
    held = files(app="low far__one", low="", far__one="", lone="", bad="", new__x="")
    unread = frozenset({Path("low.py"), Path("bad.py"), Path("new/x.py")})
    found = ImportMap(
        Imports(held, unread, frozenset({Path("made.py")}), ("a tool said so",)),
        frozenset({Path("new/x.py")}),
    )

    lines = draw_imports(found, boxed(found), width=200, height=0).lines()

    assert "! not all it imports could be read" in " ".join(lines)
    assert any("low.py !" in one and "far/ 1  " in one for one in lines)
    assert "these import nothing else here, as far as they could be read" in lines
    apart = lines.index("no imports to or from the rest")
    unknown = lines.index("not read in full, so what they import is not known")
    assert "lone.py" in lines[apart + 1]
    assert "bad.py !" in lines[unknown + 1]
    # Named even where its box is closed, or is a test's and left out.
    assert [one for one in lines if one.startswith("not all it imports")] == [
        "not all it imports could be read: bad.py",
        "not all it imports could be read: low.py",
        "not all it imports could be read: new/x.py",
    ]
    assert "left out: 1 test file, and what they import" in lines
    assert any(one.endswith(": made.py") for one in lines)
    assert lines[-1] == "a tool said so"


def test_a_name_no_terminal_shows_or_a_wide_one_keeps_its_place() -> None:
    held = {
        Path("日本\n.py"): {Path("e\u0301.py")},
        Path("e\u0301.py"): set[Path](),
    }
    for height in (0, 90):
        picture = draw(held, selected="日本\n.py", size=(40, height))
        lines = picture.lines()
        assert any("日本\N{REPLACEMENT CHARACTER}.py" in one for one in lines)
        assert any("→ e\u0301.py" in one for one in lines)
        boxed = [one for one in lines if one.startswith("    ") and "─" in one]
        assert height == 0 or boxed
        for row in picture.rows:
            for before, after in pairwise(row):
                assert before.column + cell_len(before.text) <= after.column


def test_nothing_to_draw_is_an_empty_picture() -> None:
    assert draw({}).lines() == []

"""The Code Map's picture: what it lists, where that goes, and what it says."""

from __future__ import annotations

import io
import random
import subprocess
import sys
from collections.abc import Collection, Mapping
from dataclasses import replace
from pathlib import Path
from typing import get_args

import pytest
from rich._palettes import EIGHT_BIT_PALETTE
from rich.cells import cell_len
from rich.color import Color
from rich.style import Style

from dashpot.cli import main
from dashpot.cli.map_picture import (
    CLASS,
    GROUP,
    MUTED,
    VALUE,
    picture_lines,
    refuse_unprintable,
)
from dashpot.codeflow.canvas import shortened, shown, wrapped
from dashpot.codeflow.entries import NOT_SOUGHT, Entry
from dashpot.codeflow.model import (
    MODULE,
    Checked,
    CodeMapError,
    FunctionMap,
    Link,
    LinkKind,
    NotSought,
    PassedOver,
    Symbol,
    SymbolKind,
)
from dashpot.codeflow.picture import FOCUS, Node, Picture, draw
from helpers import contrast, required


def symbol(
    name: str, path: str = "src/pkg/a.py", line: int = 1, kind: SymbolKind = "function"
) -> Symbol:
    in_tests = path.startswith("tests/")
    return Symbol(name, kind, Path(path), line, line + 3, line, 4, in_tests)


FOCUSED = symbol("focus", "src/pkg/core/focus.py")


def called_by(*callers: Symbol, kind: LinkKind = "calls") -> FunctionMap:
    """A map of what uses ``focus``, each on its line 7."""
    links = tuple(Link(kind, one, FOCUSED, (7,)) for one in callers)
    return FunctionMap(FOCUSED, Checked("ty"), incoming=links)


def calling(
    *callees: Symbol, focus: Symbol = FOCUSED, kind: LinkKind = "calls"
) -> FunctionMap:
    links = tuple(Link(kind, focus, one, (2,)) for one in callees)
    return FunctionMap(focus, Checked("ty"), outgoing=links)


def drawn(
    found: FunctionMap,
    width: int = 120,
    height: int = 40,
    *,
    opened: Collection[str] = (),
    beyond: Mapping[str, FunctionMap] | None = None,
    ahead: Mapping[str, FunctionMap] | None = None,
    scrolls: bool = False,
) -> str:
    picture = draw(
        found,
        width=width,
        height=height,
        opened=opened,
        beyond=beyond,
        ahead=ahead,
        scrolls=scrolls,
    )
    return text_of(picture)


def text_of(picture: Picture) -> str:
    return "\n".join(picture_lines(picture, styled=False))


def entries(picture: Picture, side: str = "incoming") -> list[Entry]:
    return [one.entry for one in picture.nodes if one.entry and one.side == side]


def named(picture: Picture, label: str) -> Node:
    (found,) = [one for one in picture.nodes if one.entry and one.entry.label == label]
    return found


def test_callers_the_focus_and_callees_are_joined_from_left_to_right() -> None:
    found = replace(
        called_by(symbol("one", line=3), symbol("two", line=9)),
        outgoing=calling(symbol("out", "src/pkg/b.py", 5)).outgoing,
    )

    assert drawn(found).splitlines() == [
        "CALLERS    FOCUS               CALLEES",
        "",
        "   one ─┐",
        "a.py:7  │",
        "        ├─ focus ───────────── out",
        "   two ─┘  core/focus.py:1     b.py:5",
        "a.py:7",
        "",
        "not shown: classes it names only as types or to reach into; "
        "fields it gives by keyword; files not ending in .py",
    ]


def test_tests_fold_and_many_callers_group_by_file_nearest_first() -> None:
    callers = [symbol(f"far{n}", "src/pkg/ui/far.py", n) for n in range(1, 11)]
    callers += [symbol(f"near{n}", "src/pkg/core/near.py", n) for n in range(1, 4)]
    callers += [symbol(f"test_{n}", "tests/test_it.py", n) for n in range(1, 60)]
    found = called_by(*callers)
    picture = draw(found, width=120, height=40)
    folded = entries(picture)
    assert [one.spelled for one in folded] == [
        "▸ core/near.py  3",
        "▸ ui/far.py  10",
        "▸ 59 tests",
    ]

    opened = draw(found, width=120, height=40, opened={folded[0].key}, scrolls=True)

    assert [one.spelled for one in entries(opened)] == [
        "▾ core/near.py  3",
        "near1",
        "near2",
        "near3",
        "▸ ui/far.py  10",
        "▸ 59 tests",
    ]
    # Under its file's own heading, a place is only a line.
    assert entries(opened)[1].place == ":7"


def test_many_files_group_by_directory() -> None:
    callers = [symbol("run", f"src/pkg/ui/{n}.py") for n in range(10)]
    callers += [symbol("run", f"src/pkg/{n}.py") for n in range(4)]
    callers.append(symbol("run", "src/pkg/core/only.py"))

    assert [
        one.label for one in entries(draw(called_by(*callers), width=90, height=40))
    ] == [
        "run",
        "./  4",
        "ui/  10",
    ]


def test_callees_are_in_the_order_they_are_used() -> None:
    found = calling(
        symbol("late", "src/pkg/z.py", 90),
        symbol("own", "src/pkg/core/focus.py", 50),
        symbol("early", "src/pkg/core/b.py", 1),
    )

    listed = entries(draw(found, width=120, height=40), "outgoing")

    assert [one.label for one in listed] == ["late", "own", "early"]


def test_what_a_test_calls_in_the_tests_is_not_folded() -> None:
    helper = symbol("helper", "tests/helpers.py")
    test = symbol("test_it", "tests/test_it.py")

    assert "▸ 1 test" in drawn(calling(helper))
    assert "── helper" in drawn(calling(helper, focus=test))


def test_a_link_that_is_no_call_is_dashed_and_says_what_it_is() -> None:
    table = symbol("table")
    assert "table ┄── focus" in drawn(called_by(table, kind="mentions"))
    assert "a.py:7 (mentioned)" in drawn(called_by(table, kind="mentions"))

    possible = called_by(table, kind="possible")
    assert "▸ 1 possible caller ┄── focus" in drawn(possible)
    # Something possible is not something found.
    assert "ty found no uses in the files read" in drawn(possible)


def test_a_value_has_uses_and_says_which_of_them_set_it() -> None:
    limit = symbol("LIMIT", "src/pkg/b.py", 2, "constant")
    used = replace(
        called_by(symbol("reader")),
        focus=limit,
        incoming=(
            Link("reads", symbol("reader"), limit, (3,)),
            Link("writes", symbol("setter", line=9), limit, (12,), other_lines=(10,)),
        ),
    )
    text = drawn(used)
    assert text.startswith("USED BY")
    assert "b.py:2 (constant)" in text
    assert "a.py:12 (sets it)" in text
    assert "▸ 1 value used" in drawn(calling(limit, kind="reads"))

    unused = drawn(FunctionMap(limit, Checked("ty")))
    assert "ty found no uses" in unused
    # A value is not called, by name or otherwise.
    assert "may still" not in unused


def test_a_link_says_how_many_more_uses_are_only_possible() -> None:
    found = called_by(symbol("one"))
    link = replace(found.incoming[0], possible_lines=(8, 9))

    assert "a.py:7 (+2 possible)" in drawn(replace(found, incoming=(link,)))


def test_overrides_are_shown_both_ways() -> None:
    base = symbol("Base.run", kind="method")
    children = tuple(symbol(f"Child{n}.run", line=n, kind="method") for n in (5, 9))
    found = FunctionMap(
        FOCUSED, Checked("ty"), overrides=(base,), overridden_by=children
    )
    text = drawn(found)
    assert "a.py:1 (overridden)" in text
    assert text.count("(overrides it)") == 2
    assert "may be called as what it overrides" in text

    fakes = tuple(symbol(f"Fake{n}.run", "tests/fakes.py", n) for n in (1, 2))
    many = tuple(symbol(f"C{n}.run", line=n) for n in range(1, 15))
    found = replace(found, overridden_by=(*many, *fakes))
    listed = entries(draw(found, width=120, height=40), "outgoing")
    assert [one.label for one in listed] == ["14 overrides", "2 overrides in tests"]


def test_each_kind_of_name_has_its_colour_and_says_it_in_words_too() -> None:
    found = calling(symbol("Shop", kind="class"), symbol("sell", line=4, kind="method"))
    found = replace(
        found,
        incoming=(
            *called_by(symbol(MODULE, kind="module")).incoming,
            *called_by(symbol("Shop.cost", line=8, kind="property")).incoming,
        ),
    )
    picture = draw(found, width=120, height=40)

    tints = {one.text: one.tint for row in picture.rows for one in row if one.tint}
    assert tints == {"Shop": "class", MODULE: "module", "Shop.cost": "value"}
    assert "a.py:1 (class)" in text_of(picture)
    assert "a.py:7 (property)" in text_of(picture)


def test_the_name_is_nearest_the_focus_and_spacing_gives_way_to_height() -> None:
    found = replace(
        called_by(*(symbol(f"in{n}", line=n) for n in range(1, 7))),
        outgoing=calling(symbol("out", "src/pkg/b.py", 3)).outgoing,
    )
    airy = drawn(found).splitlines()
    first = next(n for n, line in enumerate(airy) if "in1 ─┐" in line)
    assert "a.py:7  │" in airy[first + 1]
    assert "in2 ─┤" in airy[first + 3]
    # The blank row goes first when the height runs short.
    compact = drawn(found, height=16).splitlines()
    assert "in2 ─┤" in compact[4]
    # Too short even for that, both sides have their places beside instead.
    short = drawn(found, height=9)
    assert "a.py:7  in1 ─┐" in short
    assert "── out  b.py:3" in short


def test_a_narrow_map_keeps_names_whole_and_gives_files_by_name_alone() -> None:
    long = "a_function_whose_name_alone_fills_half_of_the_whole_map"
    found = called_by(symbol(long, "src/pkg/some/deep/place/module.py"))

    assert "some/deep/place/module.py:7" in drawn(found)
    narrow = drawn(found, width=60)
    assert long in narrow
    assert "module.py:7" in narrow
    assert "place/module.py" not in narrow


def test_a_path_leaves_off_what_every_file_of_a_source_directory_shares() -> None:
    def places(*callers: Symbol) -> list[str]:
        listed = entries(draw(called_by(*callers), width=120, height=40))
        return [one.place for one in listed]

    near, far = symbol("near"), symbol("far", "src/other/a.py")
    nested = symbol("nested", "tools/it/src/it/a.py")

    assert places(near, nested) == ["a.py:7", "it/a.py:7"]
    # Where there are two beside each other, each says which it is in.
    assert places(near, far) == ["pkg/a.py:7", "other/a.py:7"]
    # One that is not in a directory of its own has nothing to leave off.
    assert places(symbol("flat", "src/a.py")) == ["src/a.py:7"]


def test_a_decorator_gives_way_to_the_name_it_is_over() -> None:
    found = replace(
        called_by(), decorators=("@short", "@long_" + "x" * 90), unresolved=1
    )
    lines = drawn(found).splitlines()
    at = next(n for n, line in enumerate(lines) if "@short" in line)
    assert lines[at + 1].endswith("x…")
    assert cell_len(lines[at + 1].strip()) == 24
    assert "focus" in lines[at + 2]


def told() -> FunctionMap:
    """A map with everything that it can have to say."""
    return replace(
        called_by(*(symbol(f"in{n}", line=n) for n in range(1, 30))),
        incoming=(
            *called_by(
                *(symbol(f"in{n}", f"src/pkg/{n}.py") for n in range(12))
            ).incoming,
            *called_by(symbol("maybe"), kind="possible").incoming,
        ),
        checked=Checked(
            "ty",
            ("unnamed", "parameters"),
            ("no such module",),
            PassedOver((".venv/bin/ty",), "not yet"),
        ),
        overrides_outside=True,
        possibly_overridden_by=(symbol("Fake.run", "src/fake.py", 9),),
        decorators=tuple(f"@mark{n}" for n in range(20)),
        run_unseen="the language itself may call it",
        outside=3,
        within=2,
        unresolved=1,
        unresolved_names=4,
        unread=(Path("src/broken.py"),),
        listing_warnings=("could not open directory 'kept'",),
    )


@pytest.mark.parametrize("size", [(120, 40), (80, 12), (30, 3), (1, 1)])
def test_what_was_not_checked_or_read_is_said_in_any_space(
    size: tuple[int, int],
) -> None:
    said = " ".join(drawn(told(), *size).split())
    for one in (
        "1 possible caller",
        "the language itself may call it",
        "overrides one that was not found",
        "+ 3 calls outside what is read",
        "+ 2 uses of its own code",
        "+ 1 call not resolved",
        "+ 4 names not resolved",
        "not shown: uses that do not write its name in code; "
        "parameters that a framework fills by their name; classes it names only as types or to reach into; fields it gives by keyword; "
        "files not ending in .py",
        "ty was asked, and not the project's own .venv/bin/ty: not yet",
        "possibly overridden, as ty cannot tell what the class builds on, by "
        "Fake.run (src/fake.py:9)",
        "links may be missing, as ty says: no such module",
        "could not be read: src/broken.py",
        "git said while listing the files: could not open directory 'kept'",
    ):
        assert one in said


def test_a_map_keeps_to_its_height_and_says_how_much_it_leaves_out() -> None:
    found = told()
    for height in range(17, 40):
        assert draw(found, width=120, height=height).height <= height
    callers = [symbol(f"one{n}", line=n) for n in range(1, 10)]
    callers += [symbol(f"test_{n}", "tests/test_it.py", n) for n in range(1, 60)]

    # The nine and the tests' group need ten rows, and there are five.
    listed = entries(draw(called_by(*callers), width=120, height=9))

    assert [one.label for one in listed][-1] == "64 more"
    assert len(listed) == 5


@pytest.mark.parametrize("group", [0, 1])
def test_what_is_left_out_of_an_opened_group_is_counted(group: int) -> None:
    callers = [
        symbol(f"{at}{n}", f"src/pkg/{at}.py", n) for at in "ab" for n in range(10)
    ]
    found = called_by(*callers)
    key = entries(draw(found, width=120, height=40))[group].key

    picture = draw(found, width=120, height=8, opened={key})

    listed = entries(picture)
    shown_ones = sum(one.symbol is not None for one in listed)
    folded = sum(len(one.members) for one in listed if one.is_group and not one.is_open)
    assert listed[-1].label == f"{20 - shown_ones - folded} more"
    assert picture.height <= 8


def test_an_opened_group_of_possible_uses_folds_before_anything_is_left_out() -> None:
    sure = called_by(symbol("sure", line=90))
    maybe = called_by(*(symbol(f"m{n}", line=n) for n in range(9)), kind="possible")
    found = replace(sure, incoming=(*sure.incoming, *maybe.incoming))

    picture = draw(found, width=120, height=6, opened={"incoming:possible"})

    assert [one.spelled for one in entries(picture)] == ["sure", "▸ 9 possible callers"]


def test_what_an_entry_gone_on_from_could_not_tell_is_said() -> None:
    near = symbol("near", line=3)
    found = called_by(near)
    key = named(draw(found, width=120, height=40), "near").key
    further = FunctionMap(
        near, Checked("ty"), run_unseen="it may run", unread=(Path("bad.py"),)
    )
    plain = draw(found, width=120, height=40, scrolls=True)

    went = draw(found, width=120, height=40, beyond={key: further}, scrolls=True)

    assert (
        "near (a.py:3): ty found no uses in the files read; it may run; could not be read: bad.py"
        in text_of(went)
    )
    assert went.nodes == plain.nodes
    # What is said of the whole already is not said again.
    both = replace(found, unread=further.unread)
    text = drawn(both, beyond={key: further}, scrolls=True)
    assert text.count("bad.py") == 1


def test_what_several_entries_do_not_show_is_said_once_for_all_of_them() -> None:
    one, two, out = symbol("one", line=3), symbol("two", line=9), symbol("out")
    found = replace(
        called_by(one, two),
        outgoing=calling(out).outgoing,
        checked=Checked("ty", ("unnamed",)),
    )
    plain = draw(found, width=200, height=40)
    missing: dict[str, tuple[NotSought, ...]] = {
        "one": ("unnamed", "parameters", "keywords"),
        "two": ("unnamed", "parameters"),
        "out": ("unnamed", "parameters", "keywords"),
    }
    beyond = {
        named(plain, name).key: FunctionMap(
            one, Checked("ty", missing[one.name], ("no such module",))
        )
        for name, one in (("one", one), ("two", two), ("out", out))
    }

    text = text_of(draw(found, width=200, height=40, beyond=beyond, scrolls=True))

    assert "not shown of one (a.py:3), two (a.py:9), out (a.py:" in text
    for said in (*NOT_SOUGHT.values(), "files not ending in", "no such module"):
        assert text.count(said) == (said in text)
    assert text.count(NOT_SOUGHT["parameters"]) == 1
    # What goes for only some of them names only those.
    (keywords,) = [row for row in text.split("\n") if NOT_SOUGHT["keywords"] in row]
    assert "two" not in keywords


def test_files_that_would_look_alike_have_their_whole_paths() -> None:
    top = symbol("top", "a.py")
    listed = entries(draw(called_by(symbol("one"), top), width=120, height=40))

    assert {one.place for one in listed} == {"src/pkg/a.py:7", "a.py:7"}


def test_directories_that_would_look_alike_have_their_whole_paths() -> None:
    callers = [
        symbol("one", f"{top}/src/core/m{n}.py") for top in ("a", "b") for n in range(8)
    ]
    listed = entries(draw(called_by(*callers), width=120, height=40))

    assert [one.label for one in listed] == ["a/src/core/  8", "b/src/core/  8"]


def test_every_reason_for_showing_less_has_words() -> None:
    assert set(NOT_SOUGHT) == set(get_args(NotSought))


def test_finding_only_its_own_code_is_not_said_as_finding_none() -> None:
    assert "ty found none here, types aside" in drawn(called_by())
    assert "ty found none but its own, types aside" in drawn(
        replace(called_by(), within=2)
    )


def test_only_the_first_of_many_unread_files_are_named() -> None:
    unread = tuple(Path(f"bad{n}.py") for n in range(8))
    text = drawn(replace(called_by(), unread=unread))

    assert "bad4.py" in text
    assert "bad5.py" not in text
    assert "could not be read: 3 more, which --print names" in text


def test_what_is_gone_on_from_opens_a_further_column_on_its_own_side() -> None:
    near, far = symbol("near", line=3), symbol("far", "src/pkg/b.py", 9)
    found = called_by(near)
    key = named(draw(found, width=120, height=40), "near").key
    further = replace(
        found, focus=near, incoming=(Link("calls", far, near, (9,)),), unresolved=4
    )

    picture = draw(found, width=120, height=40, beyond={key: further}, scrolls=True)

    assert "far ───── near ─── focus" in text_of(picture)
    focus, out, end = picture.node(FOCUS), named(picture, "near"), named(picture, "far")
    assert (out.owner, end.owner) == (FOCUS, key)
    assert (out.distance, end.distance) == (1, 2)
    # An arrow goes out, and the other one comes back.
    assert picture.neighbour(required(focus), "left") == out
    assert picture.neighbour(out, "left") == end
    assert picture.neighbour(end, "left") is None
    assert picture.neighbour(end, "right") == out
    assert picture.neighbour(out, "right") == focus
    assert picture.neighbour(required(focus), "right") is None


def test_up_and_down_go_through_a_column_whatever_it_hangs_from() -> None:
    found = called_by(symbol("one", line=3), symbol("two", line=9))
    first = draw(found, width=120, height=40)
    beyond = {
        named(first, name).key: called_by(symbol(f"over_{name}", line=line))
        for name, line in (("one", 30), ("two", 40))
    }
    picture = draw(found, width=120, height=40, beyond=beyond, scrolls=True)
    above, below = named(picture, "over_one"), named(picture, "over_two")

    assert picture.neighbour(above, "down") == below
    assert picture.neighbour(below, "up") == above
    assert picture.neighbour(above, "up") is None
    assert picture.neighbour(below, "down") is None


def test_an_entry_that_leads_further_is_marked_and_nothing_moves_as_it_is_read() -> (
    None
):
    found = replace(
        called_by(symbol("one", line=3), symbol("end", line=9)),
        outgoing=calling(symbol("out")).outgoing,
    )
    plain = draw(found, width=120, height=40, ahead={}, scrolls=True)
    leads = called_by(symbol("more"))
    ahead = {
        named(plain, "one").key: leads,
        named(plain, "end").key: calling(symbol("other")),
        named(plain, "out").key: calling(symbol("more")),
    }

    marked = draw(found, width=120, height=40, ahead=ahead, scrolls=True)

    assert marked.nodes == plain.nodes
    marks = {
        one.key: one.text for row in marked.rows for one in row if one.role == "more"
    }
    assert marks == {
        named(plain, "one").key: "\N{SINGLE LEFT-POINTING ANGLE QUOTATION MARK}",
        # It is used by nothing, so there is nothing further on its side.
        named(plain, "end").key: " ",
        named(plain, "out").key: "\N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK}",
    }


def test_what_the_path_came_through_is_marked_and_opens_no_further() -> None:
    other = symbol("other", line=9)
    found = replace(called_by(FOCUSED, other), outgoing=calling(FOCUSED).outgoing)
    picture = draw(found, width=120, height=40)
    assert "↺ focus ─" in text_of(picture)
    assert "focus ↺" in text_of(picture)
    # ``other`` is called by the Focus too, and by itself.
    onward = replace(called_by(FOCUSED, other), focus=other)
    back = {one.key: onward for one in picture.nodes if one.entry}

    opened = draw(found, width=120, height=40, beyond=back, scrolls=True)

    listed = [(one.label, one.is_repeat) for one in entries(opened)]
    assert listed == [
        ("focus", True),
        ("other", False),
        ("other", True),
        ("focus", True),
    ]


def test_an_unopened_note_is_under_all_that_is_opened_over_it() -> None:
    found = replace(called_by(symbol("one")), overrides_outside=True)
    key = named(draw(found, width=120, height=40), "one").key
    beyond = {key: called_by(*(symbol(f"far{n}", line=n) for n in range(1, 9)))}

    picture = draw(found, width=120, height=40, beyond=beyond, scrolls=True)

    note = next(
        one for row in picture.rows for one in row if "overrides one" in one.text
    )
    assert note.row > max(one.row for one in picture.nodes)


NAMES = ("run", "日本語の関数", "e\u0301t", "x" * 130, "a", "Shop.sell")
PATHS = (
    "src/pkg/core/focus.py",
    "src/pkg/漢字/モジュール.py",
    "src/pkg/new\nline.py",
    "tests/test_it.py",
    "top.py",
    "src/pkg/" + "deep/" * 12 + "end.py",
)
KINDS: tuple[SymbolKind, ...] = ("function", "class", "constant", "property", "module")
LINKS: tuple[LinkKind, ...] = ("calls", "mentions", "reads", "writes")


def made_up(chance: random.Random, count: int) -> FunctionMap:
    def any_symbol(line: int) -> Symbol:
        return symbol(
            chance.choice(NAMES), chance.choice(PATHS), line, chance.choice(KINDS)
        )

    focus = any_symbol(1)
    into = [any_symbol(n + 2) for n in range(chance.randrange(count))]
    out = [any_symbol(n + 2) for n in range(chance.randrange(count))]
    return FunctionMap(
        focus,
        Checked("ty", ("unnamed",) if chance.random() < 0.5 else ()),
        incoming=tuple(
            Link(chance.choice((*LINKS, "possible")), one, focus, (5,)) for one in into
        ),
        outgoing=tuple(Link(chance.choice(LINKS), focus, one, (5,)) for one in out),
        decorators=("@" + chance.choice(NAMES),) * chance.randrange(3),
        overrides=tuple(any_symbol(n + 50) for n in range(chance.randrange(3))),
        overridden_by=tuple(any_symbol(n + 60) for n in range(chance.randrange(4))),
        outside=chance.randrange(3),
        within=chance.randrange(3),
        unresolved=chance.randrange(3),
        unread=(Path(chance.choice(PATHS)),) * chance.randrange(2),
    )


def mixed() -> FunctionMap:
    """A map with entries near, in tests, possible and overriding, on both sides."""
    near = called_by(
        symbol("one"), symbol("two", "src/pkg/b.py"), symbol("test_it", "tests/a.py")
    )
    unsure = called_by(symbol("one", "src/pkg/c.py"), kind="possible")
    right = calling(
        symbol("far", "src/pkg/ui/z.py"), symbol("close", FOCUSED.path.as_posix(), 50)
    )
    return replace(
        near,
        incoming=near.incoming + unsure.incoming,
        outgoing=right.outgoing,
        overridden_by=(symbol("other", "src/pkg/d.py"),),
    )


def test_a_filter_opens_groups_and_counts_all_that_it_hides() -> None:
    found = mixed()
    picture = draw(found, width=120, height=40, matching="ONE", scrolls=True)

    assert [one.spelled for one in entries(picture)] == [
        "one",
        "▾ 1 possible caller",
        "one",
    ]
    assert not entries(picture, "outgoing")
    text = text_of(picture)
    assert "+ 2 hidden by the filter" in text
    assert "+ 3 hidden by the filter" in text
    assert "found none" not in text

    # A path matches too, and a possible caller is counted as no more than that.
    text = drawn_matching(found, "tests/")
    assert "test_it" in text
    assert "+ 2 hidden by the filter" in text
    assert "+ 1 possible hidden by the filter" in text


def drawn_matching(found: FunctionMap, matching: str) -> str:
    return text_of(draw(found, width=120, height=40, matching=matching, scrolls=True))


def test_what_a_filter_hides_past_an_entry_is_counted_under_its_name() -> None:
    found = calling(symbol("out"))
    past = calling(symbol("deep", "src/pkg/b.py"), focus=symbol("out"))
    key = named(draw(found, width=120, height=40), "out").key

    picture = draw(
        found,
        width=120,
        height=40,
        beyond={key: past},
        ahead={key: past},
        matching="out",
        scrolls=True,
    )

    text = text_of(picture)
    assert "deep" not in text
    assert "out (a.py:1): + 1 hidden by the filter" in text
    # It still leads on, whatever the filter hides of that.
    assert "\N{SINGLE RIGHT-POINTING ANGLE QUOTATION MARK}" in text


def test_a_group_can_be_folded_while_a_filter_opens_the_rest() -> None:
    picture = draw(mixed(), width=120, height=40, matching="one", scrolls=True)
    (group,) = [one for one in entries(picture) if one.is_group]

    folded = draw(
        mixed(), width=120, height=40, matching="one", folded={group.key}, scrolls=True
    )

    assert [one.spelled for one in entries(folded)] == ["one", "▸ 1 possible caller"]
    member = group.members[0].key
    assert required(folded.holder(member)).key == group.key
    assert folded.holder(FOCUS) is None


def test_callees_can_be_by_file_with_the_nearest_first() -> None:
    def order(*, by_file: bool) -> list[str]:
        picture = draw(mixed(), width=120, height=40, by_file=by_file)
        return [one.label for one in entries(picture, "outgoing")]

    assert order(by_file=False) == ["far", "close", "other"]
    assert order(by_file=True) == ["close", "far", "other"]


def test_a_picture_that_is_asked_for_nothing_more_is_as_it_was() -> None:
    """What ``--draw`` prints, with something on every part of both sides."""
    assert drawn(mixed(), width=60).splitlines() == [
        "CALLERS                 FOCUS          CALLEES",
        "",
        "                one ─┐",
        "             a.py:7  │              ┌─ far",
        "                     │              │  z.py:1",
        "                two ─┤              │",
        "             b.py:7  ├─ focus ──────┼─ close",
        "                     │  focus.py:1  │  focus.py:50",
        "           ▸ 1 test ─┤              │",
        "                     │              └┄ other",
        "▸ 1 possible caller ┄┘                 d.py:1 (overrides it)",
        "",
        "not shown: classes it names only as types or to reach into;",
        "fields it gives by keyword; files not ending in .py",
    ]


def test_a_picture_says_which_rows_are_about_the_whole_map() -> None:
    found = replace(mixed(), checked=Checked("ty", ("unnamed",)))
    picture = draw(found, width=60, height=40)
    rows = text_of(picture).split("\n")
    assert rows[picture.notes.start].startswith("not shown: ")
    assert picture.notes.stop == len(rows)
    assert "not shown" not in "\n".join(rows[: picture.notes.start])


def test_an_entry_has_every_line_that_makes_its_link() -> None:
    link = Link(
        "calls", symbol("one"), FOCUSED, (9,), other_lines=(3,), possible_lines=(12,)
    )
    found = FunctionMap(FOCUSED, Checked("ty"), incoming=(link,))
    (entry,) = entries(draw(found, width=120, height=40))
    assert (entry.uses, entry.possible_uses) == ((3, 9), (12,))
    unsure = called_by(symbol("one"), kind="possible")
    picture = draw(unsure, width=120, height=40, opened={"incoming:possible"})
    assert [(one.uses, one.possible_uses) for one in entries(picture)][1:] == [
        ((), (7,))
    ]


@pytest.mark.parametrize("seed", range(60))
def test_nothing_overlaps_in_a_picture_of_any_map_in_any_space(seed: int) -> None:
    chance = random.Random(seed)
    count = chance.choice((2, 6, 40))
    found = made_up(chance, count)
    for width, height in ((1, 1), (7, 4), (40, 9), (120, 40), (400, 200)):
        beyond: dict[str, FunctionMap] = {}
        opened: set[str] = set()
        for scrolls in (False, True, True, False):
            picture = draw(
                found,
                width=width,
                height=height,
                opened=opened,
                beyond=beyond,
                ahead={},
                scrolls=scrolls,
            )
            assert_sound(picture)
            for node in picture.nodes:
                if node.entry and chance.random() < 0.3:
                    opened.add(node.key)
                    beyond[node.key] = made_up(chance, 4)


def assert_sound(picture: Picture) -> None:
    assert len({one.key for one in picture.nodes}) == len(picture.nodes)
    for number, row in enumerate(picture.rows):
        at = 0
        for one in row:
            assert one.row == number
            assert one.column >= at, (number, one)
            assert one.text.isprintable()
            at = one.end
        assert at <= picture.width
    for line, row in zip(
        picture_lines(picture, styled=False), picture.rows, strict=True
    ):
        assert cell_len(line) <= (row[-1].end if row else 0)
    for node in picture.nodes:
        at = [one for one in picture.rows[node.row] if one.key == node.key]
        assert (node.column, node.width) in {(one.column, one.width) for one in at}


def test_text_is_cut_and_wrapped_by_the_cells_it_takes() -> None:
    assert shortened("日本語", 6) == "日本語"
    assert shortened("日本語", 5) == "日本…"
    assert shortened("日本語", 4) == "日…"
    assert list(wrapped("one two three", 7)) == ["one two", "three"]
    assert list(wrapped("a  b", 9)) == ["a  b"]
    assert list(wrapped("日本語 a", 4)) == ["日本", "語 a"]
    assert shown("a\x1b[31m\n\udcff") == "a�[31m��"


@pytest.fixture
def place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """A line of a checkout whose map is made up, so that no server is asked."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "app.py").write_text("def focus(): pass\n", encoding="utf-8")
    found = calling(symbol("Shop", kind="class"))
    monkeypatch.setattr("dashpot.cli.map.map_function", lambda *_, **__: found)
    monkeypatch.delenv("NO_COLOR", raising=False)
    return f"{tmp_path / 'app.py'}:1"


def test_draw_prints_plain_text_where_there_is_no_terminal(
    place: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["map", place, "--draw"]) == 0

    printed = capsys.readouterr().out
    assert printed == drawn(calling(symbol("Shop", kind="class"))) + "\n"
    assert "── Shop" in printed
    assert "\x1b" not in printed


def test_draw_colours_a_terminal_that_wants_it_and_fits_it(
    place: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setenv("COLUMNS", "40")
    monkeypatch.setenv("LINES", "20")

    assert main(["map", place, "--draw"]) == 0
    coloured = capsys.readouterr().out
    assert "\x1b[38;5;131mShop\x1b[0m" in coloured
    assert "\x1b[1mfocus\x1b[0m" in coloured
    # There is no room for the whole path in 40 columns.
    assert "core/focus.py" not in coloured

    monkeypatch.setenv("NO_COLOR", "1")
    assert main(["map", place, "--draw", "--size", "120", "40"]) == 0
    plain = capsys.readouterr().out
    assert "\x1b" not in plain
    assert "core/focus.py" in plain


def test_draw_is_refused_where_the_output_cannot_show_it() -> None:
    lines = ["a ─ b"]
    refuse_unprintable(lines, "utf-8")
    with pytest.raises(CodeMapError, match="ascii, cannot show the picture"):
        refuse_unprintable(lines, "ascii")
    # The person, or a stream with no encoding, can have settled it already.
    refuse_unprintable(lines, "ascii", "replace")
    refuse_unprintable(lines, None)


def test_the_command_prints_nothing_where_the_output_cannot_show_it(
    place: str, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    written = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(written, encoding="ascii"))

    assert main(["map", place, "--draw"]) == 2

    assert written.getvalue() == b""
    assert "ascii, cannot show the picture" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("arguments", "said"),
    [
        ([], "add --print, --draw or --json"),
        (["--print", "--draw"], "--print and --draw cannot be given together"),
        (["--draw", "--json"], "--draw and --json cannot be given together"),
        (["--print", "--size", "80", "24"], "--size is for --draw"),
        (["--draw", "--size", "0", "24"], "Must be >= 1"),
    ],
)
def test_the_command_refuses_options_that_do_not_go_together(
    place: str,
    arguments: list[str],
    said: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["map", place, *arguments]) == 2

    assert said in capsys.readouterr().err


def test_the_colours_of_a_printed_picture_can_be_read_on_black_and_on_white() -> None:
    # A command does not know what its terminal has behind the text.
    for code in (MUTED, GROUP, CLASS, VALUE):
        number = int(code.removeprefix("38;5;"))
        ink = Style(color=Color.from_triplet(EIGHT_BIT_PALETTE[number]))
        for ground in ("#000000", "#ffffff"):
            assert contrast(ink + Style(bgcolor=ground)) >= 4.5, number

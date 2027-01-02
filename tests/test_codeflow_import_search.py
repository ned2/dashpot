"""Finding the files and directories of an Import Map by part of their path."""

from __future__ import annotations

from pathlib import Path

import pytest

from dashpot.codeflow.import_map import ImportMap, Imports
from dashpot.codeflow.import_search import ImportSearch

NAMES = ("app.py", "ui/app.py", "ui/app_view.py", "ui/map.py", "core/Snap.py")
TESTS = ("tests/test_app.py", "tests/test_map.py")
FOUND = ImportMap(
    Imports(
        {Path(one): frozenset[Path]() for one in (*NAMES, *TESTS)},
        unlisted=frozenset({Path("made/app.py")}),
    ),
    frozenset(map(Path, TESTS)),
)


@pytest.mark.parametrize(
    ("text", "paths"),
    [
        ("", ""),
        # A whole name, the start of one, some of one, and what is around one.
        ("app", "app.py ui/app.py ui/app_view.py core/Snap.py:no"),
        ("APP.PY", "app.py ui/app.py"),
        ("snap", "core/Snap.py"),
        ("ap", "app.py ui/app.py ui/app_view.py core/Snap.py ui/map.py"),
        ("ui", "ui ui/app.py ui/app_view.py ui/map.py"),
        ("ui/", "ui/app.py ui/app_view.py ui/map.py"),
        ("i/ma", "ui/map.py"),
        ("nowhere", ""),
    ],
)
def test_any_part_of_a_path_finds_it_with_the_best_first(text: str, paths: str) -> None:
    found = ImportSearch(FOUND, tests=False).matches(text)

    expected = [one for one in paths.split() if not one.endswith(":no")]
    assert [one.as_posix() for one in found.paths] == expected


def test_what_the_map_leaves_out_is_counted() -> None:
    left_out = ImportSearch(FOUND, tests=False)
    shown = ImportSearch(FOUND, tests=True)

    found = left_out.matches("test_")
    assert (found.paths, found.tests, found.undrawn) == ((), 2, 0)
    found = shown.matches("test_")
    assert (len(found.paths), found.tests) == (2, 0)
    found = left_out.matches("made")
    assert (found.paths, found.tests, found.undrawn) == ((), 0, 1)

"""Which files a project's own pytest settings say are its tests, and where imports start.

A project can keep its tests in a directory no name gives away, and its
``testpaths`` setting then says which. Settings that cannot be read say nothing:
the map is still right without them, and only lists such tests as other code.
"""

from __future__ import annotations

import configparser
import os
import shlex
import tomllib
from collections import defaultdict
from collections.abc import Collection
from pathlib import Path, PurePosixPath
from typing import cast

# Where pytest looks for its settings, in its order, and the table each holds
# them in. The first file with such a table is the only one it reads.
_TABLES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("pytest.toml", ("pytest",)),
    (".pytest.toml", ("pytest",)),
    ("pytest.ini", ("pytest",)),
    (".pytest.ini", ("pytest",)),
    ("pyproject.toml", ("tool", "pytest", "ini_options")),
    ("pyproject.toml", ("tool", "pytest")),
    ("tox.ini", ("pytest",)),
    ("setup.cfg", ("tool:pytest",)),
)
# These hold nothing but pytest's settings, so pytest looks no further than one
# of them, whatever it lacks.
_ONLY_PYTEST = frozenset({"pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini"})


def configured_tests(root: Path, files: Collection[Path]) -> frozenset[Path]:
    """The files under the directories ``testpaths`` names.

    A directory counts only where most of its files are named as tests. The
    setting may as well name a package that keeps its tests beside its code.
    """
    named = _paths(root, "testpaths")
    patterns = [PurePosixPath(one).as_posix() for one in named]
    directories: dict[Path, list[Path]] = defaultdict(list)
    for path in files:
        for directory in path.parents:
            directories[directory].append(path)
    tests: set[Path] = set()
    for directory, held in directories.items():
        if any(directory.full_match(one) for one in patterns) and (
            2 * sum(is_test_path(path) for path in held) > len(held)
        ):
            tests.update(held)
    return frozenset(tests)


def configured_path(root: Path) -> tuple[Path, ...]:
    """The directories of the checkout that ``pythonpath`` has imports start from.

    One outside it is left out, also where a link leads there, so that this setting
    has nothing looked at but the project.
    """
    named = (Path(os.path.normpath(one)) for one in _paths(root, "pythonpath"))
    return tuple(one for one in named if _is_inside(root, one))


def _is_inside(root: Path, directory: Path) -> bool:
    if directory.is_absolute() or ".." in directory.parts:
        return False
    try:
        return (root / directory).resolve().is_relative_to(root.resolve())
    # A ``ValueError`` is a name that no path can have.
    except (OSError, ValueError):
        return False


def _paths(root: Path, setting: str) -> list[str]:
    for name, table in _TABLES:
        settings = _table(root / name, table)
        if settings is None:
            if name in _ONLY_PYTEST and (root / name).is_file():
                return []
            continue
        named = settings.get(setting, [])
        try:
            listed = (
                shlex.split(named, comments=True) if isinstance(named, str) else named
            )
        except ValueError:
            return []
        if not isinstance(listed, list):
            return []
        return [one for one in listed if isinstance(one, str) and one]
    return []


def _table(path: Path, names: tuple[str, ...]) -> dict[str, object] | None:
    try:
        text = path.read_text("utf-8")
        if path.suffix == ".toml":
            held: object = tomllib.loads(text)
        else:
            parser = configparser.ConfigParser(interpolation=None, strict=False)
            parser.read_string(text)
            held = {section: dict(parser[section]) for section in parser.sections()}
    # A ``ValueError`` is bad text, bad TOML or a number too long to read.
    except (OSError, ValueError, RecursionError, configparser.Error):
        return None
    for name in names:
        held = held.get(name) if isinstance(held, dict) else None
    # Every key of TOML and of an INI file is text.
    return cast("dict[str, object]", held) if isinstance(held, dict) else None


def is_test_path(path: Path) -> bool:
    """Whether a file is a test's by its directory or its name."""
    pure = PurePosixPath(path.as_posix())
    return (
        "tests" in pure.parts[:-1]
        or pure.name == "conftest.py"
        or pure.name.startswith("test_")
        or pure.name.endswith("_test.py")
    )

"""Read every import of a checkout, each language's by its own tool."""

from __future__ import annotations

from collections.abc import Collection
from collections.abc import Set as AbstractSet
from pathlib import Path

from .checkout import source_files
from .import_map import ImportMap, Imports
from .languages import LANGUAGES
from .model import CodeMapError


def read_import_map(
    root: Path, *, checkouts: Collection[Path], timeout: float
) -> ImportMap:
    """Every import between the files that Git tracks or would, in one checkout.

    No program is run from ``root`` or any of ``checkouts``, and each command has
    ``timeout`` seconds.
    """
    files: dict[Path, AbstractSet[Path]] = {}
    unread: set[Path] = set()
    unlisted: set[Path] = set()
    tests: set[Path] = set()
    notes: list[str] = []
    for language in LANGUAGES:
        listed = source_files(root, language, timeout)
        notes += (f"git said while listing the files: {one}" for one in listed.warnings)
        # A file that cannot be opened is on the map all the same, as others import it.
        named = listed.files | listed.unread
        if named:
            found = language.imports(root, named, checkouts=checkouts, timeout=timeout)
            files |= found.files
            unread |= found.unread
            unlisted |= found.unlisted
            notes += found.notes
        unread |= listed.unread
        tests |= language.tests(root, named)
    if not files:
        known = ", ".join(one.name for one in LANGUAGES)
        said = "".join(f"; {one}" for one in notes)
        raise CodeMapError(
            f"no files in {root} that the Code Map reads; it reads {known}{said}"
        )
    return ImportMap(
        Imports(files, frozenset(unread), frozenset(unlisted - unread), tuple(notes)),
        frozenset(tests),
    )

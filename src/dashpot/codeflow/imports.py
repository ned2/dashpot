"""Read every import of a checkout, each language's by its own tool."""

from __future__ import annotations

import shutil
from collections.abc import Collection
from collections.abc import Set as AbstractSet
from pathlib import Path

from .checkout import source_files
from .git import checkout_git, project_checkouts
from .import_map import ImportMap, Imports
from .language import Language
from .languages import LANGUAGES
from .model import CodeMapError
from .places import search_path, shown_path
from .programs import find_program


def read_import_map(root: Path, *, timeout: float) -> ImportMap:
    """Every import between the files that Git tracks or would, in one checkout.

    No program of the project's is run, whether its Repository is trusted or not,
    and each command has ``timeout`` seconds.
    """
    checkouts = project_checkouts(root, checkout_git(root, timeout))
    path = search_path(root, checkouts, LANGUAGES)
    files: dict[Path, AbstractSet[Path]] = {}
    unread: set[Path] = set()
    unlisted: set[Path] = set()
    tests: set[Path] = set()
    notes: list[str] = []
    doubts: dict[Path, tuple[str, ...]] = {}
    for language in LANGUAGES:
        listed = source_files(root, language, timeout)
        notes += (f"git said while listing the files: {one}" for one in listed.warnings)
        # A file that cannot be opened is on the map all the same, as others import it.
        named = listed.files | listed.unread
        if named:
            command, passed_over = _reader(language, root, checkouts)
            notes += passed_over
            found = language.imports(
                root, named, command=command, search_path=path, timeout=timeout
            )
            files |= found.files
            unread |= found.unread
            unlisted |= found.unlisted
            notes += found.notes
            doubts |= found.doubts
        unread |= listed.unread
        tests |= language.tests(root, named)
    if not files:
        known = ", ".join(one.name for one in LANGUAGES)
        said = "".join(f"; {one}" for one in notes)
        raise CodeMapError(
            f"no files in {root} that the Code Map reads; it reads {known}{said}"
        )
    return ImportMap(
        Imports(
            files,
            frozenset(unread),
            frozenset(unlisted - unread),
            tuple(notes),
            doubts,
        ),
        frozenset(tests),
    )


def _reader(
    language: Language, root: Path, checkouts: Collection[Path]
) -> tuple[tuple[str, ...], list[str]]:
    """The command of a person's own import reader, and what was passed over for it."""
    name, *arguments = language.import_reader.command
    found, own = find_program(name, root, checkouts)
    if own is None and (held := shutil.which(name, path=root / language.own_programs)):
        own = Path(held)
    advice = f"install it with `{language.import_reader.install}`"
    if own is None:
        if found is None:
            raise CodeMapError(f"{name} is not on PATH; {advice}")
        return (str(found), *arguments), []
    shown = shown_path(own.relative_to(root) if own.is_relative_to(root) else own)
    why = f"the project's own {name}, {shown}, is not used to read imports"
    if found is None:
        raise CodeMapError(f"{why}, and no other is on PATH; {advice}")
    if found.resolve() == own.resolve():
        # The project's ``.venv`` is a link to where the person's programs are.
        return (str(found), *arguments), []
    return (str(found), *arguments), [f"{why}; yours was"]

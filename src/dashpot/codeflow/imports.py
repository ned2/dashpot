"""Read every import of a checkout, each language's by its own tool."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Collection
from collections.abc import Set as AbstractSet
from pathlib import Path

from .checkout import source_files
from .git import checkout_git, project_checkouts
from .import_map import FileImport, ImportMap, Imports
from .language import Language
from .languages import LANGUAGES, language_of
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
    always: list[str] = []
    summed: list[str] = []
    doubts: dict[Path, tuple[str, ...]] = {}
    supposed: dict[FileImport, str] = {}
    is_partial = False
    for language in LANGUAGES:
        listed = source_files(root, language, timeout)
        is_partial |= bool(listed.warnings)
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
            always += found.always
            summed += found.summed
            doubts |= found.doubts
            supposed |= found.supposed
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
            always=tuple(always),
            summed=tuple(summed),
            doubts=doubts,
            is_partial=is_partial,
            supposed=supposed,
        ),
        frozenset(tests),
    )


def read_import_lines(
    root: Path,
    found: ImportMap,
    file_imports: Collection[FileImport],
    is_wanted: Callable[[], bool] = lambda: True,
) -> dict[FileImport, tuple[int, ...]]:
    """The lines that the statements of some imports of a map start on, as files now are.

    An import has none where no statement is found for it, and is left out where its
    file cannot be read or nobody wants the rest any more.
    """
    lines: dict[FileImport, tuple[int, ...]] = {}
    by_language: dict[Language, list[FileImport]] = {}
    for one in file_imports:
        by_language.setdefault(language_of(one.importer), []).append(one)
    for language, its in by_language.items():
        files = [one for one in found.imports.files if one.suffix in language.suffixes]
        lines |= language.import_lines(root, files, found.tests, its, is_wanted)
    return lines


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

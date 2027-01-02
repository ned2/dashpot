"""Which files of a checkout import which, in no one language's terms."""

from __future__ import annotations

from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from pathlib import Path

# The files each file imports. All are relative to the checkout's root.
type Files = Mapping[Path, AbstractSet[Path]]


@dataclass(frozen=True, slots=True)
class FileImport:
    """That one file imports another, in however many statements."""

    importer: Path
    imported: Path


@dataclass(frozen=True, slots=True)
class Imports:
    """What some files import of each other, and what is not known of that.

    ``files`` has every file that was asked about, even one that imports nothing
    or could not be read, and no other is imported in it.
    """

    files: Files
    # The files that may import more than is said here.
    unread: frozenset[Path] = frozenset()
    # Files of the checkout that are imported and were not asked about.
    unlisted: frozenset[Path] = frozenset()
    # What a person has to know to read the rest rightly: what the tools that were
    # asked complained of, and what was guessed.
    notes: tuple[str, ...] = ()
    # Those of ``notes`` that hold for every map, whatever is in it.
    always: tuple[str, ...] = ()
    # Those of ``notes`` that say of all files together what ``doubts`` says of each.
    summed: tuple[str, ...] = ()
    # What is doubtful of one file.
    doubts: Mapping[Path, tuple[str, ...]] = field(default_factory=dict)
    # Whether Git warned of something as it listed the files, such as a directory it
    # could not look in, so that there can be more. ``notes`` says what it said.
    is_partial: bool = False
    # Why an import that is among ``files`` is only supposed to lead where it does.
    supposed: Mapping[FileImport, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ImportMap:
    """Every import between the files of one checkout, and which files are tests."""

    imports: Imports
    tests: frozenset[Path] = frozenset()

    def shown(self, *, tests: bool) -> Files:
        """The files to draw, with the tests or without them."""
        files = self.imports.files
        if tests:
            return files
        return {
            one: imported - self.tests
            for one, imported in files.items()
            if one not in self.tests
        }

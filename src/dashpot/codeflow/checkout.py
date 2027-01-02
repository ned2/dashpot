"""The files of one language in one checkout: which there are, and what each says."""

from __future__ import annotations

import os
import re
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from ..core.commands import nonzero_exit_fails
from ..core.git import GitError
from ..core.urls import without_credentials
from .git import checkout_git
from .language import Language, Source
from .model import CodeMapError

# How many files are held parsed at once. A large checkout has tens of
# thousands, and a common name is used in many of them.
MAX_SOURCES = 256


@dataclass(frozen=True, slots=True)
class SourceFiles:
    """The files of one language in one checkout, and what is known to be missing."""

    files: frozenset[Path]
    # Listed, but not to be opened.
    unread: frozenset[Path]
    # What Git said beside its list: a line for each directory it could not look
    # in, for one.
    warnings: tuple[str, ...]


def source_files(root: Path, language: Language, timeout: float) -> SourceFiles:
    """Every file of a language that Git tracks or would, in one checkout."""
    patterns = [f"*{suffix}" for suffix in language.suffixes]
    # Not ``text``, which would strip a space that starts the first path.
    args = ("ls-files", "-z", "-co", "--exclude-standard", "--", *patterns)
    with nonzero_exit_fails(GitError):
        listed = checkout_git(root, timeout).run(*args)
    if listed.returncode != 0:
        raise GitError(args, root, returncode=listed.returncode, stderr=listed.stderr)
    files: set[Path] = set()
    unread: set[Path] = set()
    for name in filter(None, listed.stdout.split("\0")):
        # Git gives a name that is not UTF-8 with this in place of some of it,
        # by which no file can be opened.
        readable = False if "\ufffd" in name else _is_readable(root / name)
        if readable is not None:
            (files if readable else unread).add(Path(name))
    said = without_credentials(listed.stderr).splitlines()
    warnings = tuple(line.strip() for line in said if line.strip())
    return SourceFiles(frozenset(files), frozenset(unread), warnings)


def _is_readable(path: Path) -> bool | None:
    """Whether a listed file can be opened; ``None`` where there is no file."""
    try:
        mode = path.stat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        # Git lists a tracked file that has been deleted.
        return None
    except OSError:
        return False
    return os.access(path, os.R_OK) if stat.S_ISREG(mode) else None


class Checkout:
    """The source files of one checkout, each read when it is first asked for."""

    def __init__(
        self, root: Path, language: Language, listed: SourceFiles, asked_for: Path
    ) -> None:
        self.root = root
        self.language = language
        # Git may ignore the file asked for, which is one of them all the same.
        self.files = listed.files | {asked_for}
        self.listed = listed
        self._tests = language.tests(root, self.files)
        self._parsed = lru_cache(MAX_SOURCES)(self._parse)

    def source(self, path: Path) -> Source | None:
        """A file's syntax, or None for one that cannot be read."""
        return self._parsed(path)

    def read(self, path: Path) -> Source:
        """A file's syntax, or an error that says why it cannot be read."""
        return self.language.read(self.root, path, in_tests=path in self._tests)

    def naming(self, name: str) -> Iterator[Path]:
        """Each file with a name in its text, as a whole word.

        A file's text is looked at before it is parsed, since most have no use
        of a name. One that cannot be opened may have it.
        """
        word = re.compile(rf"(?<!\w){re.escape(name)}(?!\w)")
        written = name.encode()
        for path in sorted(self.files):
            try:
                text = (self.root / path).read_bytes()
            except OSError:
                yield path
                continue
            if written in text and word.search(text.decode(errors="replace")):
                yield path

    def _parse(self, path: Path) -> Source | None:
        try:
            return self.read(path)
        except CodeMapError:
            return None

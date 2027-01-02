"""What differs between a commit and a checkout as it is now, as functions.

It needs Git and the syntax of the files alone, and no language server. Each
function, class and value is compared by its name with the one that the commit has,
so what only moved within its file has not changed
([ADR 0308](../../../docs/adr/0308-compare-changed-code-by-name-and-run-no-filter.md)).
"""

from __future__ import annotations

import hashlib
import os
import stat
from collections import defaultdict
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from ..core.commands import CommandResult, nonzero_exit_fails
from ..core.git import Git, GitError, last_stderr_line
from ..core.urls import without_credentials
from .checkout import source_files
from .git import checkout_git
from .language import Language, Source
from .languages import LANGUAGES
from .model import CodeMapError, Symbol

# How often a reader is told how far it has come, in files.
_TOLD_EVERY = 10
# The mode Git gives a file that is not there, and the start of a regular file's.
_NO_FILE = "000000"
_REGULAR = "100"
# What is read in place of a byte that is not UTF-8, so that the name is lost.
_LOST = "\ufffd"


@dataclass(frozen=True, slots=True)
class ChangedSymbol:
    """A function, class or value with lines of its own that the commit has not."""

    symbol: Symbol
    # Whether the commit has none of its name in the file.
    is_new: bool


@dataclass(frozen=True, slots=True)
class FileChanges:
    """What differs in one file that is there now."""

    path: Path
    in_tests: bool
    is_new: bool = False
    # Where the commit has it, if that is elsewhere.
    former: Path | None = None
    symbols: tuple[ChangedSymbol, ...] = ()
    # How many functions, classes and values the commit has and this has not.
    deleted: int = 0
    # Whether code in no function, class or value differs, an import for one.
    outside: bool = False
    # Whether its text is the same, so that only its place or its mode differs.
    is_same_text: bool = False


@dataclass(frozen=True, slots=True)
class DeletedFile:
    """A file that only the commit has."""

    path: Path
    deleted: int


@dataclass(frozen=True, slots=True)
class Changes:
    """Everything that differs between a commit and a checkout."""

    # What is compared, in a person's words.
    title: str
    # Those with the most in them first.
    files: tuple[FileChanges, ...] = ()
    deleted: tuple[DeletedFile, ...] = ()
    # Those that could not be compared, and why.
    unread: tuple[tuple[Path, str], ...] = ()
    # Those that are in no language the Code Map reads.
    others: tuple[Path, ...] = ()
    # What Git warned of, with what that means for the list.
    warnings: tuple[str, ...] = ()

    @property
    def is_nothing(self) -> bool:
        """Whether nothing at all is known to differ."""
        return not (
            self.files or self.deleted or self.unread or self.others or self.warnings
        )


@dataclass(frozen=True, slots=True)
class _Difference:
    """One path that Git says differs, and what the commit has there."""

    path: Path
    # Of a file that the commit has not, both are of no use.
    mode: str = _NO_FILE
    blob: str = ""
    former: Path | None = None
    # Whether its mode is the same, where Git keeps modes here.
    is_same_mode: bool = True
    # Whether Git takes it to be there, which a sparse checkout's need not be.
    is_expected: bool = False

    @property
    def was_file(self) -> bool:
        return self.mode.startswith(_REGULAR)


def read_changes(
    root: Path,
    commit: str,
    title: str,
    *,
    timeout: float,
    is_wanted: Callable[[], bool] = lambda: True,
    tell: Callable[[int, int], None] = lambda _done, _of: None,
) -> Changes:
    """What differs between a commit and a checkout, its untracked files included.

    Nothing of the checkout's is run. Each command has ``timeout`` seconds. It ends
    with an error once it is not wanted, and ``tell`` is given how many files it has
    compared, and of how many.
    """
    git = checkout_git(root, timeout)
    differences, warnings = _differences(git, commit)
    tests = _tests(root, [one.path for one in differences], timeout)
    files: list[FileChanges] = []
    deleted: list[DeletedFile] = []
    unread: list[tuple[Path, str]] = []
    others: list[Path] = []
    for number, one in enumerate(differences):
        if not is_wanted():
            raise CodeMapError("what changed is no longer wanted")
        if number % _TOLD_EVERY == 0:
            tell(number, len(differences))
        try:
            found = _compared(git, one, in_tests=one.path in tests)
        except CodeMapError as exc:
            unread.append((one.path, str(exc)))
            continue
        if isinstance(found, FileChanges):
            files.append(found)
        elif isinstance(found, DeletedFile):
            deleted.append(found)
        elif found is not None:
            others.append(found)
    files.sort(key=lambda one: (-len(one.symbols), one.path))
    return Changes(
        title, tuple(files), tuple(deleted), tuple(unread), tuple(others), warnings
    )


# --- Which files -----------------------------------------------------------------


def _differences(git: Git, commit: str) -> tuple[list[_Difference], tuple[str, ...]]:
    """Every path that differs, in order, and what Git warned of.

    ``git diff`` itself would run programs that the Repository's configuration names
    to show a file. Its plumbing runs none but the filters, which are turned off.
    """
    unfiltered = _without_filters(git)

    def asked(*args: str) -> CommandResult:
        # Not ``text``, which would strip a space that starts the first path.
        with nonzero_exit_fails(GitError):
            return git.run(*args, environment=unfiltered)

    def listed(*args: str) -> CommandResult:
        result = asked(*args)
        if result.returncode != 0:
            raise GitError(
                args, git.root, returncode=result.returncode, stderr=result.stderr
            )
        return result

    raw = ("-z", "--raw", "--no-abbrev", "--ignore-submodules=dirty")
    tracked = listed("diff-index", *raw, "--no-renames", commit, "--")
    found: dict[Path, _Difference] = {}
    fields = tracked.stdout.split("\0")
    for about, name in zip(fields[::2], fields[1::2], strict=False):
        mode, mode_now, blob, _, _ = about.removeprefix(":").split(" ")
        found[Path(name)] = _Difference(
            Path(name),
            mode,
            blob,
            is_same_mode=mode_now in (mode, _NO_FILE),
            is_expected=mode_now != _NO_FILE,
        )
    others = listed("ls-files", "-z", "--others", "--exclude-standard")
    for name in filter(None, others.stdout.split("\0")):
        # One that is no longer tracked is still a file that the commit has.
        found.setdefault(Path(name), _Difference(Path(name)))
    said = _warned("git said while listing the files", others)
    # A file that was moved without telling Git is an untracked one to it, and no move.
    moved = asked("diff-index", *raw, "-M", "--diff-filter=R", commit, "--")
    if moved.returncode != 0:
        # It reads what the files were, which a partial clone need not have.
        said += _warned("moved files are listed as new and deleted ones", moved)
    fields = moved.stdout.split("\0") if moved.returncode == 0 else []
    for former, name in zip(fields[1::3], fields[2::3], strict=False):
        was, now = found.get(Path(former)), found.get(Path(name))
        if was is None or now is None or now.mode != _NO_FILE:
            continue
        try:
            is_gone = _mode_of(git.root, was) is None
        except CodeMapError:
            # Each of the two is then listed for itself, with why it was not read.
            continue
        if is_gone:
            found[now.path] = replace(
                now, mode=was.mode, blob=was.blob, former=was.path
            )
            del found[was.path]
    return sorted(found.values(), key=lambda one: one.path), said


def _warned(about: str, result: CommandResult) -> tuple[str, ...]:
    said = without_credentials(result.stderr).splitlines()
    return tuple(f"{about}: {line.strip()}" for line in said if line.strip())


def _without_filters(git: Git) -> Mapping[str, str]:
    """What has Git run no filter, whatever its configuration names for one.

    Git reads a file through its filter to see whether it changed, where its time
    does not tell.
    """
    listed = git.run("config", "-z", "--name-only", "--get-regexp", r"^filter\.")
    if _LOST in listed.stdout:
        raise CodeMapError(
            "the Git configuration names a filter that cannot be kept from running, "
            "as its name is not UTF-8"
        )
    names = {
        key.removeprefix("filter.").rpartition(".")[0]
        for key in listed.stdout.split("\0")
        if key
    }
    settings = [
        (f"filter.{name}.{setting}", value)
        for name in sorted(names)
        for setting, value in (("clean", ""), ("process", ""), ("required", "false"))
    ]
    given = {"GIT_CONFIG_COUNT": str(len(settings))}
    for number, (key, value) in enumerate(settings):
        given[f"GIT_CONFIG_KEY_{number}"] = key
        given[f"GIT_CONFIG_VALUE_{number}"] = value
    return given


def _language(path: Path) -> Language | None:
    return next((one for one in LANGUAGES if path.suffix in one.suffixes), None)


def _tests(root: Path, paths: list[Path], timeout: float) -> frozenset[Path]:
    """Which of some files are tests, as the whole checkout tells."""
    tests: set[Path] = set()
    for language in LANGUAGES:
        own = {one for one in paths if _language(one) is language}
        if own:
            files = source_files(root, language, timeout).files | own
            tests |= own & language.tests(root, files)
    return frozenset(tests)


# --- What differs in a file ------------------------------------------------------


def _compared(
    git: Git, one: _Difference, *, in_tests: bool
) -> FileChanges | DeletedFile | Path | None:
    """What differs in a file, its path where no language reads it, or nothing."""
    place = git.root / one.path
    language = _language(one.path)
    if language is not None and _LOST in one.path.as_posix():
        raise CodeMapError("cannot find it, as its name is not UTF-8")
    mode = _mode_of(git.root, one)
    if mode is None:
        if language is not None and one.is_expected:
            raise CodeMapError("it is not checked out here")
        if language is None or not one.was_file:
            return one.path
        was = _parsed(language, one.path, _blob(git, one), in_tests, is_former=True)
        return DeletedFile(one.path, len(_Pieces.of(was).symbols))
    if not stat.S_ISREG(mode):
        # A submodule, or a link, which Git compares by where it leads.
        return None if _is_same_link(place, mode, one) else one.path
    if language is None and not one.was_file:
        return one.path
    try:
        content = place.read_bytes()
    except OSError as exc:
        raise CodeMapError(f"cannot read it: {exc.strerror}") from exc
    is_in_place = one.was_file and one.is_same_mode and one.former is None
    if is_in_place and _is_blob(content, one.blob):
        # Git only saw that the file was written again.
        return None
    if language is None:
        return one.path
    try:
        text = _with_newlines(content.decode("utf-8-sig"))
    except ValueError as exc:
        raise CodeMapError(f"cannot read it: {exc}") from exc
    former = _blob(git, one) if one.was_file else None
    if former == text:
        # Only the ends of its lines can differ, which Git may not count either.
        if is_in_place:
            return None
        return FileChanges(one.path, in_tests, former=one.former, is_same_text=True)
    now = _Pieces.of(_parsed(language, one.path, text, in_tests))
    if former is None:
        symbols = tuple(ChangedSymbol(symbol, True) for symbol, _ in now.symbols)
        return FileChanges(
            one.path, in_tests, is_new=True, symbols=symbols, outside=bool(now.outside)
        )
    was = _Pieces.of(_parsed(language, one.path, former, in_tests, is_former=True))
    symbols, deleted = _changed(was, now)
    return FileChanges(
        one.path,
        in_tests,
        former=one.former,
        symbols=symbols,
        deleted=deleted,
        outside=was.outside != now.outside,
    )


def _mode_of(root: Path, one: _Difference) -> int | None:
    """What kind of file is at a path now; None where the commit's is gone."""
    above = [root / parent for parent in one.path.parents if parent.name]
    if any(parent.is_symlink() for parent in above):
        # What is at the other end is not of the checkout, as Git has it too.
        return None
    try:
        mode = (root / one.path).lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError) as exc:
        raise CodeMapError(f"cannot read it: {exc}") from exc
    is_replaced = stat.S_ISDIR(mode) and one.was_file and not one.is_expected
    return None if is_replaced else mode


def _is_same_link(place: Path, mode: int, one: _Difference) -> bool:
    if not stat.S_ISLNK(mode) or one.mode != "120000":
        return False
    return _is_blob(os.fsencode(os.readlink(place)), one.blob)


def _is_blob(content: bytes, blob: str) -> bool:
    """Whether a file's content is what Git names so, which needs no filter."""
    kind = hashlib.sha256 if len(blob) == 64 else hashlib.sha1
    header = b"blob %d\0" % len(content)
    return kind(header + content, usedforsecurity=False).hexdigest() == blob


def _blob(git: Git, one: _Difference) -> str:
    """What the commit has for a file."""
    found = git.run("cat-file", "blob", one.blob)
    if found.returncode != 0:
        why = last_stderr_line(found.stderr)
        raise CodeMapError(f"cannot read it as it was: {why}")
    return _with_newlines(found.stdout.removeprefix("\ufeff"))


def _with_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _parsed(
    language: Language,
    path: Path,
    text: str,
    in_tests: bool,
    *,
    is_former: bool = False,
) -> Source:
    try:
        return language.parse(path, text, in_tests=in_tests)
    except CodeMapError as exc:
        when = "as it was, " if is_former else ""
        raise CodeMapError(f"{when}{exc}") from exc


@dataclass(frozen=True, slots=True)
class _Pieces:
    """The text of a file by what it is of, where each line is the innermost's."""

    symbols: tuple[tuple[Symbol, str], ...]
    outside: str

    @classmethod
    def of(cls, source: Source) -> _Pieces:
        """Share the lines of a file out."""
        symbols = source.symbols
        # The place among them of the function or class that each line is of.
        owners: list[int | None] = [None] * (len(source.lines) + 1)
        parts = [
            (part.first_line, -part.last_line, at)
            for at, symbol in enumerate(symbols)
            if symbol.kind not in ("constant", "field")
            for part in source.parts(symbol)
        ]
        # What is inside another starts later, or ends sooner.
        for first, last, at in sorted(parts):
            owners[first : 1 - last] = [at] * (1 - last - first)
        own: dict[int | None, list[str]] = {at: [] for _, _, at in parts}
        own[None] = []
        taken: set[int] = set()
        for at, symbol in enumerate(symbols):
            # A line that sets a field in a method is the method's.
            if at not in own and _holds_values(symbols, owners[symbol.name_line]):
                lines = range(symbol.first_line, symbol.last_line + 1)
                own[at] = [source.lines[line - 1] for line in lines]
                taken.update(lines)
        for line, text in enumerate(source.lines, 1):
            owner = owners[line]
            # Blank lines between functions come and go with those.
            if not _holds_values(symbols, owner) or (
                line not in taken and text.strip()
            ):
                own[owner].append(text)
        return cls(
            tuple(
                (symbol, "\n".join(own[at]))
                for at, symbol in enumerate(symbols)
                if at in own
            ),
            "\n".join(own[None]),
        )


def _holds_values(symbols: tuple[Symbol, ...], owner: int | None) -> bool:
    """Whether what is set there is a symbol: in a class, or in no function at all."""
    return owner is None or symbols[owner].kind == "class"


def _changed(was: _Pieces, now: _Pieces) -> tuple[tuple[ChangedSymbol, ...], int]:
    """What is new or changed, in the order of the file, and how many are gone.

    A name can be defined more than once. Those that are the same are paired first.
    """
    left: dict[str, list[str]] = defaultdict(list)
    for symbol, text in was.symbols:
        left[symbol.name].append(text)
    differing: list[Symbol] = []
    for symbol, text in now.symbols:
        if text in left[symbol.name]:
            left[symbol.name].remove(text)
        else:
            differing.append(symbol)
    return tuple(_paired(left, differing)), sum(map(len, left.values()))


def _paired(
    left: Mapping[str, list[str]], differing: list[Symbol]
) -> Iterator[ChangedSymbol]:
    for symbol in differing:
        former = left[symbol.name]
        yield ChangedSymbol(symbol, is_new=not former)
        if former:
            former.pop(0)

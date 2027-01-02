"""Which Python files import which, as ``ruff analyze graph`` resolves them.

ruff has to be told the import roots, the directories where absolute imports
start, which are guessed from where the files are. It looks in all of them for
every file alike, where Python looks in few, so an import that it may have
followed to the wrong file is settled by the syntax of the one that has it.
"""

from __future__ import annotations

import ast
import glob
import json
import sys
import warnings
from collections import defaultdict
from collections.abc import (
    Callable,
    Collection,
    Generator,
    Iterator,
    Mapping,
    Sequence,
)
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import chain
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import TypeAdapter, ValidationError

from ...core.commands import nonzero_exit_fails, run_command
from ..import_map import FileImport, Imports
from ..model import CodeMapError
from .tests_setting import configured_path

# How many bytes of file names one ruff is given. All the arguments of a command
# have 1 MiB on macOS, its environment included.
MAX_NAMED = 200_000
# How many names a note has, as a checkout of many projects can have thousands.
MAX_TOLD = 20
_GUESSED = (
    "where imports start is guessed from where the files are, so an import can be "
    "missing or lead to the wrong file; only import statements were read"
)
# What it takes for Python to find what is only supposed to be imported.
_FROM_ABOVE = (
    "if it is run from a directory above the file, or the file adds to sys.path"
)
_INSTALLED = "if its project is installed, and not a library of the name"
_GRAPH: TypeAdapter[dict[str, list[str]]] = TypeAdapter(dict[str, list[str]])
_TOP = Path()
_SRC = Path("src")
_STANDARD = sys.stdlib_module_names
# What says that a directory holds a project, with packages to install.
_PROJECT_FILES = ("pyproject.toml", "setup.py", "setup.cfg")

# The parts of a dotted name.
type Dotted = tuple[str, ...]


def read_imports(
    root: Path,
    files: Collection[Path],
    tests: frozenset[Path],
    *,
    command: Sequence[str],
    search_path: str,
    timeout: float,
) -> Imports:
    """What each of some Python files of a checkout imports."""
    layout = _Layout.of(frozenset(files), tests, configured_path(root))
    found: dict[Path, frozenset[Path]] = {}
    complaints: list[str] = []
    # Given settings of Dashpot's own, ruff reads none of the project's, which could
    # leave files out or stop it. A large checkout has too many directories to name
    # on a command line, and nothing is written in the checkout.
    with _written(layout.settings(root)) as settings:
        for named in _batches(sorted(f"./{one.as_posix()}" for one in files)):
            asked = [*command, "--config", str(settings), "--", *named]
            with nonzero_exit_fails(CodeMapError):
                ended = run_command(
                    asked, root, timeout, environment={"PATH": search_path}
                )
            said = [one.strip() for one in ended.stderr.splitlines() if one.strip()]
            if ended.returncode != 0:
                why = " ".join(said) or f"it ended with status {ended.returncode}"
                raise CodeMapError(f"ruff could not read the imports: {why}")
            found |= layout.graph(ended.stdout)
            complaints += said
    # ruff gives a file that it cannot parse no imports, and one that it cannot open
    # either none or no entry, which depends on its release. It warns of both.
    unread = {path for path in files if path not in found}
    notes: list[str] = []
    for line in complaints:
        blamed = _blamed(line, root, layout.files)
        if blamed is None:
            notes.append(f"ruff said: {line}")
        else:
            unread.add(blamed)
    settled = _Settled(root, layout)
    imports = {path: settled.of(path, found.get(path, frozenset())) for path in files}
    summed = tuple(settled.notes())
    return Imports(
        imports,
        frozenset(unread),
        frozenset(settled.unlisted),
        (*notes, *summed, _GUESSED),
        always=(_GUESSED,),
        summed=summed,
        doubts=settled.doubts(),
        supposed={
            FileImport(one, to): f"Python finds it only {why}"
            for links, why in (
                (settled.supposed, _FROM_ABOVE),
                (settled.installed, _INSTALLED),
            )
            for one, to in links
        },
    )


def read_import_lines(
    root: Path,
    files: Collection[Path],
    tests: frozenset[Path],
    file_imports: Collection[FileImport],
    is_wanted: Callable[[], bool],
) -> dict[FileImport, tuple[int, ...]]:
    """The lines of the statements that make some imports, as the files now are.

    One of a file that Python cannot read is left out, as is what comes after it is
    wanted no more.
    """
    settled = _Settled(root, _Layout.of(frozenset(files), tests, configured_path(root)))
    targets: dict[Path, set[Path]] = defaultdict(set)
    for one in file_imports:
        targets[one.importer].add(one.imported)
    found: dict[FileImport, tuple[int, ...]] = {}
    for path, known in targets.items():
        if not is_wanted():
            break
        statements = _imported(path, _text(root / path))
        if statements is not None:
            lines = settled.lines(path, known, statements)
            found |= {FileImport(path, to): tuple(sorted(lines[to])) for to in known}
    return found


def _some(names: Collection[str]) -> str:
    """The first of some names, and how many more there are."""
    shown = ", ".join(sorted(names)[:MAX_TOLD])
    more = len(names) - MAX_TOLD
    return f"{shown} and {more} more" if more > 0 else shown


def _by(links: Collection[tuple[Path, Path]]) -> str:
    """Files that are imported, each with the file that does, or how many do."""
    users: dict[Path, list[Path]] = {}
    for one, to in links:
        users.setdefault(to, []).append(one)
    return _some(
        [
            f"{to.as_posix()} by "
            + (by[0].as_posix() if len(by) == 1 else f"{len(by)} files")
            for to, by in users.items()
        ]
    )


def _batches(names: Sequence[str]) -> Iterator[Sequence[str]]:
    """Names in lists that each fit on a command line."""
    start = size = 0
    for at, name in enumerate(names):
        length = len(name.encode(errors="surrogateescape")) + 1
        if at > start and size + length > MAX_NAMED:
            yield names[start:at]
            start, size = at, 0
        size += length
    yield names[start:]


def _blamed(line: str, root: Path, files: Collection[Path]) -> Path | None:
    """The file a warning is about: ``Failed to … for <path>: <why>``."""
    _, _, rest = line.partition(f"{root}/")
    parts = rest.split(": ")
    for end in range(1, len(parts) + 1):
        path = Path(": ".join(parts[:end]))
        if path in files:
            return path
    return None


@dataclass(frozen=True, slots=True)
class _Layout:
    """Where the Python files of a checkout are, and where imports may start."""

    files: frozenset[Path]
    tests: frozenset[Path]
    # The directories with an ``__init__.py``, and those with files but none.
    packages: frozenset[Path]
    loose: frozenset[Path]
    # Where the project's own settings have imports start.
    configured: tuple[Path, ...]
    # Each file by its name, and the import root of each directory of them. They are
    # asked for with every import, of which a large checkout has hundreds of
    # thousands.
    named: Mapping[str, Path]
    roots: Mapping[Path, Path]

    @classmethod
    def of(
        cls,
        files: frozenset[Path],
        tests: frozenset[Path],
        configured: tuple[Path, ...],
    ) -> _Layout:
        """Tell the packages from the directories that are none."""
        holding = {path.parent for path in files}
        packages = frozenset(path.parent for path in files if path.stem == "__init__")
        roots = {one: _outside(one, packages) for one in holding}
        named = {path.as_posix(): path for path in files}
        loose = frozenset(holding - packages)
        return cls(files, tests, packages, loose, configured, named, roots)

    def root_of(self, path: Path) -> Path:
        """The directory that holds a file's outermost package, or the file itself."""
        return self.roots[path.parent]

    def graph(self, answer: str) -> dict[Path, frozenset[Path]]:
        """What ruff says that each file imports."""
        try:
            graph = _GRAPH.validate_json(answer)
        except ValidationError as exc:
            raise CodeMapError("ruff's answer could not be read") from exc
        # One Path for each file, however often it is imported.
        return {
            self.named.get(name) or Path(name): frozenset(
                self.named.get(one) or Path(one) for one in imported
            )
            for name, imported in graph.items()
        }

    def settings(self, root: Path) -> str:
        """The settings that give ruff every import root there may be.

        It looks only in the checkout's root and ``src`` by itself, and takes a
        directory without an ``__init__.py`` for no package at all.
        """
        first = (_TOP, _SRC, *self.configured)
        starts = {self.root_of(path) for path in self.files}
        # A directory of packages that is none itself may be part of their names.
        # What is in a package has its name too, so no import starts there.
        above = starts.union(*(one.parents for one in starts)) - self.packages
        others = above.difference(first)
        roots = [*dict.fromkeys(first), *sorted(others)]
        # ruff takes each of these for a pattern, and the root of the checkout
        # with them if it has to add that itself.
        src = _toml(glob.escape(str(root / one)) for one in roots)
        loose = _toml(one.as_posix() for one in sorted(self.loose - {_TOP}))
        return f"src = {src}\nnamespace-packages = {loose}\n"

    def roots_for(self, path: Path) -> tuple[Path, ...]:
        """Where a file's own place has Python look first for what it imports.

        A script's own directory comes first. pytest adds the directory of each
        ``conftest.py`` above a test, and those that its settings name.
        """
        roots = [self.root_of(path)]
        if path in self.tests:
            conftests = (one / "conftest.py" for one in path.parents)
            roots += (self.root_of(one) for one in conftests if one in self.files)
            roots += self.configured
        return tuple(dict.fromkeys(roots))

    def look_up(self, roots: Collection[Path], name: Dotted) -> Path | None:
        """The file Python finds for a module, looking in import roots in order.

        The first root with a package or file of the name's first part is the only
        one that counts, even if it lacks the rest. A directory that is no package
        comes after all of those, and after the standard library.
        """
        for root in roots:
            found = self._module(root, name[:1])
            for length in range(2, len(name) + 1):
                if found is None or found.stem != "__init__":
                    break
                found = self._module(root, name[:length]) or found
            if found is not None:
                return found
        if name[0] in _STANDARD:
            return None
        return next(filter(None, (self._module(root, name) for root in roots)), None)

    def above(self, path: Path, name: Dotted) -> Path | None:
        """The package's file by a name that is nearest above a file, if any is.

        In a checkout of several projects, each can have a package of that name. A
        loose script there is found only by the files beside it.
        """
        for root in (root for one in path.parents for root in (one, one / _SRC)):
            found = None if root in self.packages else self.look_up([root], name)
            if found is not None and (
                found.parent in self.packages
                or (len(name) > 1 and _dotted(found)[-len(name) :] == name)
            ):
                return found
        return None

    def _module(self, root: Path, name: Dotted) -> Path | None:
        whole = "/".join(name if root == _TOP else (root.as_posix(), *name))
        # Python prefers a package to a file of the same name.
        return self.named.get(f"{whole}/__init__.py") or self.named.get(f"{whole}.py")


@contextmanager
def _written(settings: str) -> Generator[Path]:
    """A file of settings for ruff, outside the checkout, until it is done with."""
    try:
        held = TemporaryDirectory(prefix="dashpot-map-", ignore_cleanup_errors=True)
    except OSError as exc:
        raise CodeMapError(f"cannot write ruff's settings: {exc}") from exc
    with held:
        path = Path(held.name, "ruff.toml")
        try:
            path.write_text(settings, encoding="utf-8")
        except OSError as exc:
            raise CodeMapError(f"cannot write ruff's settings: {exc}") from exc
        yield path


def _toml(names: Iterator[str]) -> str:
    # ruff puts the environment's values in a path: ``$$`` is a plain ``$``. TOML's
    # strings are JSON's, but for the last character.
    plain = [one.replace("$", "$$") for one in names]
    return json.dumps(plain, ensure_ascii=False).replace("\x7f", "\\u007f")


def _outside(directory: Path, packages: Collection[Path]) -> Path:
    """The first directory from one upwards that is no package."""
    while directory in packages and directory != _TOP:
        directory = directory.parent
    return directory


@dataclass(slots=True)
class _Settled:
    """Puts right what ruff followed to a file that Python would not have."""

    root: Path
    layout: _Layout
    # Files that have the name of what was imported, and were not taken for it.
    passed_over: set[Path] = field(default_factory=set)
    # Imports that only some ways of running the file with them can find.
    supposed: set[tuple[Path, Path]] = field(default_factory=set)
    # Imports of a package that only a project elsewhere in the checkout installs.
    installed: set[tuple[Path, Path]] = field(default_factory=set)
    # Files that may import another, and whose import statements Python cannot read.
    unsettled: set[tuple[Path, Path]] = field(default_factory=set)
    # Files that are imported, and that Git ignores or the Code Map does not read.
    unlisted: set[Path] = field(default_factory=set)
    # The directories from the top down to each one, kept as they are asked for so often.
    starts: dict[Path, tuple[Path, ...]] = field(default_factory=dict)
    # Where the packages of each name that a project installs are.
    installs: dict[str, list[Path]] = field(init=False)
    # Packages with a ``pyproject.toml`` in them, where ruff has imports start too,
    # whatever its settings are.
    within: frozenset[Path] = field(init=False)

    def __post_init__(self) -> None:
        """Find the packages that lie beside a project's file, or in its ``src``.

        Any file can import those. A package elsewhere, such as a stand-in for a
        library among the tests, only has the name of what is imported.
        """
        self.within = frozenset(
            one
            for one in self.layout.packages
            if (self.root / one / "pyproject.toml").is_file()
        )
        self.installs = {}
        held: dict[Path, bool] = {}
        for package in sorted(self.layout.packages - {_TOP}):
            start = package.parent
            if start in self.layout.packages:
                continue
            place = self.root / (start.parent if start.name == "src" else start)
            if place not in held:
                held[place] = any((place / one).is_file() for one in _PROJECT_FILES)
            if held[place]:
                self.installs.setdefault(package.name, []).append(start)

    def notes(self) -> Iterator[str]:
        """What is in doubt, drawn or not."""
        if self.passed_over:
            named = _some([one.as_posix() for one in self.passed_over])
            yield (
                "not drawn as imported, though they have a name that is, as it may "
                f"be a library's or another file's: {named}"
            )
        if self.unsettled:
            named = _some(
                [f"{one.as_posix()} of {to.as_posix()}" for one, to in self.unsettled]
            )
            yield (
                "may be imports, and are not drawn, as the Python that runs Dashpot "
                f"cannot read the file that has them: {named}"
            )
        if self.supposed:
            yield (
                "drawn as imported, though Python finds them only if it is run from a "
                "directory above the file, or the file adds to sys.path: "
                + _by(self.supposed)
            )
        if self.installed:
            yield (
                "drawn as imported, though Python finds them only if their project is "
                f"installed, and not a library of the name: {_by(self.installed)}"
            )

    def doubts(self) -> dict[Path, tuple[str, ...]]:
        """The same for each file by itself, at either end of an import."""
        found: dict[Path, list[str]] = defaultdict(list)
        for one in sorted(self.passed_over):
            found[one].append(
                "it has a name that is imported, and is not drawn as that, as it may "
                "be a library's or another file's"
            )
        kinds = (
            (
                self.unsettled,
                "may import",
                "the Python that runs Dashpot cannot read the file that would",
            ),
            (
                self.supposed,
                "is taken to import",
                f"Python finds it only {_FROM_ABOVE}",
            ),
            (
                self.installed,
                "is taken to import",
                f"Python finds it only {_INSTALLED}",
            ),
        )
        for links, does, why in kinds:
            for one, to in sorted(links):
                found[one].append(f"it {does} {to.as_posix()}: {why}")
                found[to].append(f"{one.as_posix()} {does} it: {why}")
        return {one: tuple(said) for one, said in found.items()}

    def of(self, path: Path, targets: Collection[Path]) -> frozenset[Path]:
        """What a file imports, of what ruff says it does."""
        layout = self.layout
        near, roots = self._roots(path) if targets else ((), ())

        def find(name: Dotted) -> Path | None:
            return layout.look_up(near if name[0] in _STANDARD else roots, name)

        def above(name: Dotted) -> Path | None:
            return None if name[0] in _STANDARD else layout.above(path, name)

        def installs(name: Dotted) -> list[Path]:
            return self.installs.get(name[0], [])

        text: bytes | None = None
        named: _Named | None = None
        found: set[Path] = set()
        passed_over: set[Path] = set()
        for one in sorted(targets):
            # A stub stands for the module beside it.
            target = one.with_suffix(".py") if one.suffix == ".pyi" else one
            if target not in layout.files:
                self.unlisted.add(one)
                continue
            names = self._names(target, roots)
            leads = [find(name) for name in names]
            # ruff does not say which name the file has, so one in doubt is read. It
            # takes long to parse, and seldom has the first part of a doubtful name.
            doubted = {
                name[0] for name, to in zip(names, leads, strict=True) if to != target
            }
            if doubted and text is None:
                text = _text(self.root / path)
            if not any(_may_name(text, one) for one in doubted):
                found.add(target)
                continue
            named = named or _named(path, text)
            if not named.is_read:
                leads += map(above, names)
                self.unsettled |= {(path, to) for to in (*leads, target) if to}
                continue
            meant = [name for name in names if name in named.absolute]
            is_beside = target in named.relative
            if is_beside:
                found.add(target)
            elif not meant:
                # Only ruff can tell why it would be imported.
                passed_over.add(target)
            for name in meant:
                if to := find(name):
                    found.add(to)
                elif name[0] in _STANDARD:
                    continue
                elif to := above(name):
                    found.add(to)
                    # The project nearest above can have installed the same file.
                    same = (layout.look_up([one], name) for one in installs(name))
                    if to != path and to not in same:
                        self.supposed.add((path, to))
                elif is_beside:
                    # The absolute name can be a library's.
                    continue
                elif named.changes_path and len(installs(name)) < 2:
                    found.add(target)
                    self.supposed.add((path, target))
                elif len(installs(name)) == 1:
                    (start,) = installs(name)
                    # The package may lack the rest of the name.
                    if to := layout.look_up([start], name):
                        found.add(to)
                        self.installed.add((path, to))
                else:
                    # Nothing tells which of several is installed.
                    several = (layout.look_up([one], name) for one in installs(name))
                    passed_over |= {target, *(to for to in several if to)}
        # A file can be imported by another of its names.
        self.passed_over |= passed_over - found
        return frozenset(found - {path})

    def lines(
        self, path: Path, known: Collection[Path], statements: Collection[_Import]
    ) -> dict[Path, set[int]]:
        """The lines of a file's statements that lead to each of some files it imports."""
        near, roots = self._roots(path)
        by_name: dict[Dotted, list[Path]] = defaultdict(list)
        for target in sorted(known):
            for name in self._names(target, roots):
                by_name[name].append(target)

        def meant(name: Dotted) -> Path | None:
            # Of several files with the name, it is the one Python would find.
            is_standard = name[0] in _STANDARD
            found = self.layout.look_up(near if is_standard else roots, name)
            if found not in known and not is_standard:
                found = self.layout.above(path, name)
            return found if found in known else None

        lines: dict[Path, set[int]] = {one: set() for one in known}
        others: list[_Import] = []
        for one in statements:
            # A name that is a module's own is that, and else its package's.
            beside = (to for to in one.relative if to in known)
            named = (to for name in one.absolute if (to := meant(name)) is not None)
            if (to := next(chain(beside, named), None)) is not None:
                lines[to].add(one.line)
            else:
                others.append(one)
        reached = {to for to, found in lines.items() if found}
        # A name that is found nowhere can still be that of a file with no statement
        # so far, if only one has it. One with a statement may share it with a library.
        for one in others:
            for name in one.absolute:
                alike = [] if name[0] in _STANDARD else by_name.get(name, [])
                if len(alike) == 1 and alike[0] not in reached:
                    lines[alike[0]].add(one.line)
                    break
        return lines

    def _roots(self, path: Path) -> tuple[tuple[Path, ...], tuple[Path, ...]]:
        """Where a file's own imports start, and with them where any file's may."""
        near = self.layout.roots_for(path)
        # A program can be run from the last two, whichever files it has.
        return near, tuple(dict.fromkeys((*near, *self.layout.configured, _TOP, _SRC)))

    def _names(self, target: Path, roots: Collection[Path]) -> list[Dotted]:
        """Each name that could have led ruff to a file.

        Within a package, only an import root has a name start, and a directory that
        ruff takes for one.
        """
        whole = _dotted(target)
        return [
            whole[at:]
            for at, start in enumerate(self._starts(target.parent))
            if at < len(whole)
            and (
                start in roots
                or start not in self.layout.packages
                or start in self.within
            )
        ]

    def _starts(self, directory: Path) -> tuple[Path, ...]:
        """Where a name of a file in a directory can start, from the top down."""
        if directory not in self.starts:
            self.starts[directory] = (*reversed(directory.parents), directory)
        return self.starts[directory]


@dataclass(frozen=True, slots=True)
class _Named:
    """What the import statements of one file name."""

    absolute: frozenset[Dotted] = frozenset()
    # Relative ones, as the files they may lead to.
    relative: frozenset[Path] = frozenset()
    # Whether it says ``sys.path``, and so may add import roots of its own.
    changes_path: bool = False
    is_read: bool = True


def _text(path: Path) -> bytes | None:
    """What a file holds, if it can be opened."""
    try:
        return path.read_bytes()
    except OSError:
        return None


def _may_name(text: bytes | None, name: str) -> bool:
    """Whether a file can have a name, which Python reads alike in several forms."""
    return text is None or not text.isascii() or name.encode() in text


@dataclass(frozen=True, slots=True)
class _Import:
    """One thing that an import statement names, and the line the statement starts on."""

    line: int
    # What it may be, the longest name first: a module, or else something of its
    # package. Those of a relative import are the files it may lead to.
    absolute: tuple[Dotted, ...] = ()
    relative: tuple[Path, ...] = ()


def _named(path: Path, text: bytes | None) -> _Named:
    found = _imported(path, text)
    if found is None or text is None:
        return _Named(is_read=False)
    return _Named(
        frozenset(name for one in found for name in one.absolute),
        frozenset(to for one in found for to in one.relative),
        b"sys.path" in text,
    )


def _imported(path: Path, text: bytes | None) -> list[_Import] | None:
    """What the import statements of a file name, or None if Python cannot read it."""
    if text is None:
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
    found: list[_Import] = []
    for node in _statements(tree):
        if isinstance(node, ast.Import):
            found += (
                _Import(node.lineno, absolute=(tuple(one.name.split(".")),))
                for one in node.names
            )
        elif isinstance(node, ast.ImportFrom):
            base = tuple(node.module.split(".")) if node.module else ()
            for names in (((*base, one.name), base) for one in node.names):
                if node.level:
                    above = Path(*path.parts[: max(len(path.parts) - node.level, 0)])
                    modules = [above.joinpath(*one) for one in names]
                    files = (
                        file
                        for one in modules
                        for file in (one / "__init__.py", one.parent / f"{one.name}.py")
                    )
                    found.append(_Import(node.lineno, relative=tuple(files)))
                else:
                    found.append(_Import(node.lineno, absolute=names))
    return found


def _statements(tree: ast.Module) -> Iterator[ast.AST]:
    """Every statement of a file, without the expressions that most of it is."""
    pending: list[ast.AST] = [tree]
    while pending:
        node = pending.pop()
        yield node
        for name in ("body", "orelse", "finalbody", "handlers", "cases"):
            held = getattr(node, name, None)
            # The body of a ``lambda`` or a conditional expression is no list.
            if isinstance(held, list):
                pending += held


def _dotted(path: Path) -> Dotted:
    """A file as the parts of its module's name."""
    parts = path.with_suffix("").parts
    return parts[:-1] if parts[-1] == "__init__" else parts

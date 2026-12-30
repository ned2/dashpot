"""Refuse code that ty skips because it takes it to be unreachable.

ty reports nothing in code it infers can never run, so a wrong inference turns
its checking off there without a word. Two causes are common here. A check of
``app.screen`` against one of Dashpot's screens looks impossible, because
Textual types it as ``Screen[object]`` and ``Screen`` is invariant. And what
one assertion proves about an attribute is kept until a later assertion of the
opposite, however long the test waited in between.

    uv run --locked python scripts/check_unreachable.py

The check copies the Python that ``ty check`` covers to a temporary directory,
puts ``reveal_type(__file__)`` before each statement, and runs ty on the copy:
a skipped statement reveals ``Never``. The checkout is only read. Code that is
rightly unreachable to ty is listed in ``EXEMPTIONS``.

The check must not pass because it stopped measuring. It therefore fails when
ty's answer lacks one of its probes or has a form it does not know, when ty no
longer skips a statement added to the copy to be skipped, and when an exemption
matches nothing.

It sees whole statements only. Where a check narrows a value to ``Never`` and
ty still visits the statements that follow, any use of that value goes
unchecked and is not reported here: after ``isinstance(app.screen,
IssueScreen)``, ty accepts ``app.screen.misspelt()``. A statement that shares its
line with another is not probed, nor is one that a ``__future__`` import follows.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
# Not `__name__`, which a check for `"__main__"` narrows.
PROBE = "reveal_type(__file__)"
REVEALED = re.compile(r"Revealed type: `(?P<type>str|Never)`$")
ADVICE = """\
ty type-checks nothing in these statements. The usual causes and their fixes:
- A check of `app.screen`: look the screen up with `current_screen(app)` from
  src/dashpot/ui/app.py, or in a test `current(app, <screen class>)` from
  tests/app_harness.py.
- State that changed since an earlier assertion about it: read it again with
  `reread(lambda: ...)` from tests/helpers.py.
If ty is right that the code cannot run where it checks, add the function to
EXEMPTIONS in scripts/check_unreachable.py with the reason."""


@dataclass(frozen=True, slots=True)
class Exemption:
    """A function with statements that ty rightly skips, and why it does.

    ``function`` names what ``Statement.function`` does.
    """

    path: str
    function: str
    reason: str


EXEMPTIONS = (
    Exemption(
        "src/dashpot/core/issue_profile.py",
        "conform_issue",
        "refuses a value of the wrong type from a caller nothing type-checked",
    ),
    Exemption(
        "src/dashpot/core/state_paths.py",
        "machine_state_directory",
        "holds a branch for macOS, and this check asks ty about Linux",
    ),
    Exemption(
        "src/dashpot/issues/github_issues.py",
        "normalize_github_issue",
        "refuses a value of the wrong type from a caller nothing type-checked",
    ),
    Exemption(
        "src/dashpot/issues/source_factories.py",
        "build_issue_source",
        "guards against an Issue Source kind added later and not handled",
    ),
    Exemption(
        "src/dashpot/sessions/processes.py",
        "_names_own_terminal",
        "holds a branch for other platforms, and this check asks ty about Linux",
    ),
)

# Added to the copy: ty must skip the marked statement and no other.
CONTROL_NAME = "unreachable_control.py"
CONTROL = """\
def control(value: int) -> None:
    assert not isinstance(value, int)
    print(value)
"""
CONTROL_SKIPPED_LINE = 3


class UnknownAnswerError(Exception):
    """An answer from ty that this check cannot read, so it measured nothing."""


class TyFailedError(Exception):
    """A run of ty that ended without checking anything."""


@dataclass(frozen=True, slots=True, order=True)
class Statement:
    """One probed statement, by its line in the checkout.

    ``function`` is the qualified name of the function or class that holds it,
    or ``<module>``.
    """

    path: str
    line: int
    function: str


def _statements(tree: ast.Module, lines: Sequence[str]) -> Iterator[tuple[int, str]]:
    """Each statement a probe can precede: its first line, and what holds it."""
    # Python refuses a `__future__` import that follows other code.
    start = max(
        (
            statement.lineno
            for statement in tree.body
            if isinstance(statement, ast.ImportFrom)
            and statement.module == "__future__"
        ),
        default=0,
    )

    def visit(node: ast.AST, scope: str) -> Iterator[tuple[int, str]]:
        for child in ast.iter_child_nodes(node):
            # An expression holds no statement, and most of the tree is
            # expressions: walking them would double the time this takes.
            if isinstance(child, ast.expr):
                continue
            definition = (
                child
                if isinstance(
                    child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
                )
                else None
            )
            if isinstance(child, ast.stmt) and child.lineno > start:
                text = lines[child.lineno - 1]
                shares_its_line = bool(text.encode()[: child.col_offset].strip())
                # An `elif` parses as an `if` statement, and nothing can go
                # before its line.
                is_elif = isinstance(child, ast.If) and text.lstrip().startswith("elif")
                if not shares_its_line and not is_elif:
                    decorators = definition.decorator_list if definition else []
                    yield (
                        min([child.lineno, *(one.lineno for one in decorators)]),
                        scope or "<module>",
                    )
            if definition is None:
                yield from visit(child, scope)
            else:
                name = f"{scope}.{definition.name}" if scope else definition.name
                yield from visit(definition, name)

    yield from visit(tree, "")


def probed(source: str, path: str) -> tuple[str, dict[int, Statement]]:
    """The source with its probes, and the statement each probe's line precedes."""
    lines = source.split("\n")
    functions = dict(_statements(ast.parse(source, path), lines))
    written: list[str] = []
    probes: dict[int, Statement] = {}
    for number, line in enumerate(lines, 1):
        if number in functions:
            written.append(line[: len(line) - len(line.lstrip())] + PROBE)
            probes[len(written)] = Statement(path, number, functions[number])
        written.append(line)
    return "\n".join(written), probes


def checked_files(root: Path) -> list[str]:
    """The Python files ``ty check`` covers, new ones included."""
    settings = tomllib.loads((root / "pyproject.toml").read_text())
    listed = subprocess.check_output(
        [
            *("git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"),
            "--",
            *settings["tool"]["ty"]["src"]["include"],
        ],
        cwd=root,
    )
    names = dict.fromkeys(os.fsdecode(name) for name in listed.split(b"\0") if name)
    return [
        name
        for name in names
        if name.endswith((".py", ".pyi")) and (root / name).is_file()
    ]


def run_ty(project: Path) -> str:
    """What ty reports on a project, as GitLab's JSON, in this environment."""
    result = subprocess.run(
        [
            *(sys.executable, "-m", "ty", "check", "--project", str(project)),
            *("--python", sys.prefix, "--output-format", "gitlab"),
            # The exemptions depend on the platform, so every machine asks alike.
            *("--python-platform", "linux"),
            *("--exit-zero", "--ignore", "undefined-reveal"),
        ],
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise TyFailedError(
            f"ty exited with code {result.returncode}: {result.stderr.strip()}"
        )
    return result.stdout


def revealed(answer: str) -> dict[tuple[str, int], str]:
    """The type ty revealed at each place, by path and line."""
    types: dict[tuple[str, int], str] = {}
    try:
        for item in json.loads(answer):
            if item["check_name"] != "revealed-type":
                continue
            location: Mapping[str, Any] = item["location"]
            place = location["path"], location["positions"]["begin"]["line"]
            match = REVEALED.search(item["description"])
            if match is not None:
                types[place] = match["type"]
    except (ValueError, TypeError, KeyError) as error:
        raise UnknownAnswerError(f"cannot read it: {error!r}") from error
    return types


def skipped_statements(
    root: Path, ask: Callable[[Path], str] = run_ty
) -> list[Statement]:
    """Every statement of the checkout that ty skips, in order.

    ``ask`` returns ty's report on the probed copy.
    """
    probes: dict[tuple[str, int], Statement] = {}
    with TemporaryDirectory(prefix="dashpot-unreachable-") as directory:
        # ty reports resolved paths, and macOS's temporary directory is a link.
        copy = Path(directory).resolve()
        (copy / "pyproject.toml").write_bytes((root / "pyproject.toml").read_bytes())
        files = checked_files(root)
        control = str(Path(files[0]).parent / CONTROL_NAME)
        sources = {name: (root / name).read_text(encoding="utf-8") for name in files}
        for name, source in {**sources, control: CONTROL}.items():
            text, places = probed(source, name)
            target = copy / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
            probes |= {(name, line): place for line, place in places.items()}
        types = revealed(ask(copy))

    unanswered = [place for key, place in probes.items() if key not in types]
    if unanswered:
        first = min(unanswered)
        raise UnknownAnswerError(
            f"{len(unanswered)} of {len(probes)} probes have no type in it, "
            f"the first at {first.path}:{first.line}"
        )
    skipped = [place for key, place in probes.items() if types[key] == "Never"]
    known = [place.line for place in skipped if place.path == control]
    if known != [CONTROL_SKIPPED_LINE]:
        raise UnknownAnswerError(
            "ty no longer skips the statement this check adds to be skipped"
        )
    return sorted(place for place in skipped if place.path != control)


def problems(
    skipped: Sequence[Statement], exemptions: Sequence[Exemption] = EXEMPTIONS
) -> list[str]:
    """What is wrong: each function with unlisted skipped code, each stale exemption."""
    found: list[str] = []
    exempt = {(one.path, one.function) for one in exemptions}
    in_functions: set[tuple[str, str]] = set()
    for (path, function), group in groupby(
        skipped, key=lambda place: (place.path, place.function)
    ):
        in_functions.add((path, function))
        if (path, function) in exempt:
            continue
        lines = [place.line for place in group]
        more = f" and {len(lines) - 1} more after it" if len(lines) > 1 else ""
        found.append(f"{path}:{lines[0]}: ty skips this statement{more}, in {function}")
    found.extend(
        f"{one.path}: ty skips nothing in {one.function} any more: remove its "
        "entry from EXEMPTIONS in scripts/check_unreachable.py"
        for one in exemptions
        if (one.path, one.function) not in in_functions
    )
    return found


def main(
    root: Path = PROJECT_ROOT,
    *,
    ask: Callable[[Path], str] = run_ty,
    exemptions: Sequence[Exemption] = EXEMPTIONS,
) -> int:
    """Check one checkout and say what to do about each problem."""
    try:
        skipped = skipped_statements(root, ask)
    except TyFailedError as error:
        print(f"Skipped code was not checked: {error}", file=sys.stderr)
        return 1
    except UnknownAnswerError as error:
        print(
            f"ty's output changed, so skipped code was not checked: {error}.\n"
            "Bring scripts/check_unreachable.py up to date with this ty release.",
            file=sys.stderr,
        )
        return 1
    found = problems(skipped, exemptions)
    if not found:
        return 0
    print("\n".join(found), file=sys.stderr)
    if any("ty skips this statement" in one for one in found):
        print(f"\n{ADVICE}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

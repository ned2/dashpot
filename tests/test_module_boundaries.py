"""The headless, hook, and Issue-resolution paths load only their own layers.

The package-level runtime import graph is also acyclic and no module reaches
into another's private names, so the layering ADR 0042 records cannot regress
silently: Python resolves modules, never packages, so a package cycle raises
nothing at import time.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterable, Iterator
from itertools import pairwise
from pathlib import Path
from typing import TypeGuard

import pytest

import dashpot

SOURCE_DIR = Path(dashpot.__file__).parent
SOURCE_MODULES = sorted(SOURCE_DIR.rglob("*.py"))
# The ADR 0042 packages; a root module is not one of them. Nor is the
# ``cli`` entry point: a package only to keep one module per command group,
# it sits in the root layer with ``__main__`` and ``composition``.
PACKAGES = frozenset(
    path.parent.name for path in SOURCE_DIR.glob("*/__init__.py") if path.is_file()
) - {"cli"}
# What the CLI, the hook lifecycle and the observation store import; none of
# it needs a terminal.
HEADLESS_MODULES = (
    "dashpot.sessions.work",
    "dashpot.sessions.session_identity",
    "dashpot.sessions.worker_assignments",
    "dashpot.repository.worktrees.create",
    "dashpot.repository.worktrees.removability",
    "dashpot.observation.collect",
    "dashpot.repository.cleanup",
    "dashpot.observation.observation_store",
    "dashpot.observation.paged_store",
    "dashpot.queries.markdown_queries",
    "dashpot.observation",
    "dashpot.observation.keys",
    "dashpot.observation.related_rows",
    "dashpot.observation.list_result",
    "dashpot.observation.issue_list",
    "dashpot.observation.session_list",
    "dashpot.observation.branch_list",
    "dashpot.observation.worktree_list",
    "dashpot.observation.pull_request_list",
)


# The coordinator and the gateway only observing a Project needs, and the
# dashboard only opening one does.
OBSERVING = (
    "dashpot.composition",
    "dashpot.github.github",
    "dashpot.observation.collect",
    "dashpot.serialization",
)
DASHBOARD = ("textual", "dashpot.ui")
# Every command group's module, which ``cli.root`` loads by its path when the
# command is chosen (ADR 0190).
COMMAND_GROUPS = tuple(
    f"dashpot.cli.{group}"
    for group in (
        "events",
        "init",
        "integrate",
        "map",
        "preflight",
        "sources",
        "work",
        "worktrees",
    )
)
# Standard-library modules costly enough to import that a hook, which runs on
# every prompt, leaves them to the paths that use them.
HOOK_FREE_MODULES = ("concurrent.futures", "logging", "platform", "tomllib")


def without(*loaded: str) -> tuple[str, ...]:
    """The command groups' modules other than ``loaded``."""
    return tuple(group for group in COMMAND_GROUPS if group not in loaded)


# What each path leaves unloaded, so that its start-up time stays its own
# (ADR 0190); CI checks these imports rather than times. Importing the
# package builds no model. A lifecycle hook event runs on every prompt, and
# resolving an Issue Hint serves ``work`` and ``worktree``. Neither observes
# a Project, so neither loads the coordinator, and the hook never loads the
# GitHub gateway, the read model, or another harness's publisher.
# Composition wires the headless entry points, so it loads neither the CLI
# nor Textual. The command line loads Textual only to open the dashboard, the
# coordinator only to observe, and a command group only for its own commands,
# so ``dashpot work``, run constantly by agents, never pays for another's.
# A module several groups share can still bring in what only one of them runs:
# ``composition`` loads Cleanup for a query command too.
LIGHT_PATHS = (
    ("dashpot", ("pydantic", "dashpot.core")),
    ("dashpot.entry", ("pydantic", "dashpot.core")),
    # The dashboard's start, which pays nothing for a Code Map not shown (ADR 0298).
    (
        "dashpot.ui.launch",
        (
            "tree_sitter",
            "dashpot.codeflow",
            "dashpot.repository.editor_launcher",
            "dashpot.ui.changes_view",
            "dashpot.ui.code_map",
            "dashpot.ui.import_map",
            "dashpot.ui.map_app",
            "dashpot.ui.mapped_checkout",
        ),
    ),
    # What Codex runs after every model request (ADR 0226).
    (
        "dashpot.sessions.turn_reports",
        ("pydantic", "dashpot.hook", "dashpot.core.pydantic", "dashpot.core.git"),
    ),
    # What Claude Code waits for before it runs a command (ADR 0253).
    ("dashpot.sessions.work_refusal", ("pydantic", "dashpot.hook", "dashpot.core")),
    (
        "dashpot.composition",
        ("dashpot.cli", *DASHBOARD, "dashpot.observation.collect"),
    ),
    ("dashpot.cli", (*DASHBOARD, *OBSERVING, *COMMAND_GROUPS)),
    (
        "dashpot.cli.work",
        (
            *without("dashpot.cli.work"),
            *DASHBOARD,
            *OBSERVING,
            "dashpot.core.event_filter",
            "dashpot.core.model",
            "dashpot.issues",
            "dashpot.repository",
            "dashpot.sessions.integrate",
        ),
    ),
    (
        "dashpot.cli.events",
        (
            *without("dashpot.cli.events"),
            *DASHBOARD,
            "dashpot.composition",
            "dashpot.observation",
            "dashpot.core.model",
            "dashpot.github",
            "dashpot.issues",
            "dashpot.queries",
            "dashpot.repository",
            "dashpot.sessions",
        ),
    ),
    (
        "dashpot.cli.init",
        (
            *without("dashpot.cli.init"),
            *DASHBOARD,
            "dashpot.composition",
            "dashpot.core.model",
            "dashpot.issues",
            "dashpot.observation",
            "dashpot.queries",
            "dashpot.repository",
            "dashpot.serialization",
            "dashpot.sessions",
        ),
    ),
    (
        "dashpot.cli.integrate",
        (
            *without("dashpot.cli.integrate"),
            *DASHBOARD,
            *OBSERVING,
            "dashpot.core.model",
            "dashpot.issues",
            "dashpot.queries",
            "dashpot.repository",
        ),
    ),
    (
        "dashpot.cli.map",
        (
            *without("dashpot.cli.map"),
            *DASHBOARD,
            *OBSERVING,
            "dashpot.core.model",
            "dashpot.issues",
            "dashpot.queries",
            "dashpot.repository",
            "dashpot.sessions",
        ),
    ),
    (
        "dashpot.cli.preflight",
        (
            *without("dashpot.cli.preflight"),
            *DASHBOARD,
            "dashpot.composition",
            "dashpot.observation",
            "dashpot.queries",
            "dashpot.repository.cleanup",
            "dashpot.sessions",
        ),
    ),
    (
        "dashpot.cli.sources",
        (
            *without("dashpot.cli.sources"),
            *DASHBOARD,
            "dashpot.observation",
            "dashpot.preflight",
            "dashpot.repository.worktrees.create",
            "dashpot.sessions.integrate",
            "dashpot.sessions.work",
        ),
    ),
    (
        "dashpot.cli.worktrees",
        (
            *without("dashpot.cli.worktrees"),
            *DASHBOARD,
            "dashpot.observation",
            "dashpot.preflight",
            "dashpot.sessions.integrate",
            "dashpot.sessions.work",
        ),
    ),
    ("dashpot.repository.cleanup", ("dashpot.repository.worktrees.create",)),
    (
        "dashpot.repository.worktrees.removability",
        ("dashpot.repository.worktrees.create",),
    ),
    (
        "dashpot.hook",
        (
            *OBSERVING,
            *HOOK_FREE_MODULES,
            "cyclopts",
            "dashpot.cli",
            "dashpot.core.issue_profile",
            "dashpot.core.model",
            "dashpot.sessions.opencode_publish",
        ),
    ),
    (
        "dashpot.issues.issue_resolution",
        (
            "dashpot.issues.github_issues",
            "dashpot.issues.local_markdown_issues",
            "dashpot.observation.collect",
        ),
    ),
)


def assert_import_leaves_out(module: str, absent: tuple[str, ...]) -> None:
    """Import ``module`` in a fresh interpreter and require ``absent`` unloaded."""
    checks = " and ".join(f"{name!r} not in sys.modules" for name in absent)
    probe = f"import sys, {module}; assert {checks}"

    subprocess.run([sys.executable, "-c", probe], check=True)


def test_headless_modules_do_not_load_textual() -> None:
    assert_import_leaves_out(", ".join(HEADLESS_MODULES), ("textual", "dashpot.ui"))


@pytest.mark.parametrize(
    ("module", "absent"), LIGHT_PATHS, ids=[module for module, _ in LIGHT_PATHS]
)
def test_light_paths_leave_unrelated_modules_unloaded(
    module: str, absent: tuple[str, ...]
) -> None:
    assert_import_leaves_out(module, absent)


def module_name(path: Path) -> str:
    """The dotted name of one shipped module; a package initializer is its package."""
    parts = path.relative_to(SOURCE_DIR.parent).with_suffix("").parts
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def package_of(module: str) -> str:
    """The ADR 0042 package owning a module; root modules form their own layer.

    A bare ``dashpot.<package>`` names the package itself, so an import of the
    package rather than one of its modules still draws an edge to it.
    """
    parts = module.split(".")
    return parts[1] if len(parts) > 1 and parts[1] in PACKAGES else "dashpot"


def dashpot_imports(
    path: Path, *, runtime_only: bool
) -> Iterator[tuple[int, str, list[str]]]:
    """Every ``dashpot`` import one module states, resolved to a dotted target.

    An import under ``if TYPE_CHECKING:`` never runs, so ``runtime_only``
    leaves it out; one inside a function body stays, since it runs when the
    function does.
    """
    module = module_name(path)
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]

    def walk(nodes: Iterable[ast.AST]) -> Iterator[tuple[int, str, list[str]]]:
        for node in nodes:
            if runtime_only and _guards_type_checking(node):
                yield from walk(node.orelse)
                continue
            yield from _import_edges(node, package)
            yield from walk(ast.iter_child_nodes(node))

    yield from walk([ast.parse(path.read_text(encoding="utf-8"))])


def _guards_type_checking(node: ast.AST) -> TypeGuard[ast.If]:
    return (
        isinstance(node, ast.If)
        and isinstance(node.test, ast.Name)
        and node.test.id == "TYPE_CHECKING"
    )


def _import_edges(node: ast.AST, package: str) -> Iterator[tuple[int, str, list[str]]]:
    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name.split(".")[0] == "dashpot":
                yield node.lineno, alias.name, []
    elif isinstance(node, ast.ImportFrom):
        if node.level:
            base = package.split(".")[: len(package.split(".")) - node.level + 1]
            target = ".".join([*base, node.module] if node.module else base)
        else:
            target = node.module or ""
        if target.split(".")[0] == "dashpot":
            yield node.lineno, target, [alias.name for alias in node.names]


def package_edges() -> dict[tuple[str, str], list[str]]:
    """The runtime import edges between packages, each with the sites that draw it."""
    modules = {module_name(path) for path in SOURCE_MODULES}
    edges: dict[tuple[str, str], list[str]] = defaultdict(list)
    for path in SOURCE_MODULES:
        source = package_of(module_name(path))
        for line, target, names in dashpot_imports(path, runtime_only=True):
            # ``from dashpot.pkg import module`` names the module in the alias.
            candidates = [f"{target}.{name}" for name in names] or [target]
            for candidate in candidates:
                imported = candidate
                while imported not in modules and "." in imported:
                    imported = imported.rpartition(".")[0]
                destination = package_of(imported)
                if destination != source:
                    edges[source, destination].append(
                        f"{path.relative_to(SOURCE_DIR)}:{line} -> {candidate}"
                    )
    return edges


def package_cycles(edges: dict[tuple[str, str], list[str]]) -> list[list[str]]:
    """Every elementary cycle the package edges close, as the packages along it."""
    successors: dict[str, set[str]] = defaultdict(set)
    for source, destination in edges:
        successors[source].add(destination)
    cycles: list[list[str]] = []
    finished: set[str] = set()
    trail: list[str] = []

    def visit(package: str) -> None:
        trail.append(package)
        for successor in sorted(successors[package]):
            if successor in trail:
                cycles.append([*trail[trail.index(successor) :], successor])
            elif successor not in finished:
                visit(successor)
        trail.pop()
        finished.add(package)

    for package in sorted(successors):
        if package not in finished:
            visit(package)
    return cycles


def test_the_package_import_graph_is_acyclic() -> None:
    edges = package_edges()

    cycles = package_cycles(edges)

    sites = [
        site
        for cycle in cycles
        for source, destination in pairwise(cycle)
        for site in edges[source, destination]
    ]
    assert cycles == [], "\n".join([*(" -> ".join(cycle) for cycle in cycles), *sites])


def test_core_imports_no_other_package() -> None:
    edges = package_edges()

    assert [edge for edge in edges if edge[0] == "core"] == []


def test_codeflow_imports_only_core() -> None:
    edges = package_edges()

    assert {edge[1] for edge in edges if edge[0] == "codeflow"} == {"core"}


SHARED_CODEFLOW = sorted((SOURCE_DIR / "codeflow").glob("*.py"))


@pytest.mark.parametrize(
    "path",
    [path for path in SHARED_CODEFLOW if path.name != "languages.py"],
    ids=lambda path: path.name,
)
def test_what_every_language_shares_names_none(path: Path) -> None:
    """Only ``languages.py`` names the languages, and only their own packages read them."""
    text = path.read_text(encoding="utf-8").lower()
    # Pydantic's own name for checking a value that is already parsed.
    text = text.replace("validate_python", "")
    # Whether a Repository may be trusted is no language's own.
    text = text.replace("trust", "")

    named = ("python", "typescript", "javascript", "rust", "basedpyright", "ruff")
    assert [name for name in named if name in text] == []
    # A language's server, and a parser of its syntax.
    assert re.search(r"[\"'`]ty[\"'`]|import ast\b|from ast\b", text) is None
    assert not any(
        target.startswith("dashpot.codeflow.python")
        for _, target, _ in dashpot_imports(path, runtime_only=False)
    )


def private_imports(path: Path) -> list[str]:
    """``from <dashpot module> import _name`` statements in one module."""
    return [
        f"{path.name}:{line} {target}.{name}"
        for line, target, names in dashpot_imports(path, runtime_only=False)
        for name in names
        if name.startswith("_")
    ]


@pytest.mark.parametrize(
    "path", SOURCE_MODULES, ids=lambda path: str(path.relative_to(SOURCE_DIR))
)
def test_no_module_imports_a_private_name_from_another(path: Path) -> None:
    assert private_imports(path) == []

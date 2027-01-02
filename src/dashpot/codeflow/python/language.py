"""Python's files, tests and imports, its language server, and how that is set up."""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import override

from ..import_map import FileImport, Imports
from ..language import ImportReader, Language, ServerProgram, Source
from .environment import environment_owner
from .imports import read_import_lines, read_imports
from .source import parse_source, read_source
from .tests_setting import configured_tests, is_test_path


class Python(Language):
    """Python, as ty or basedpyright sees it, and its imports as ruff does."""

    name = "Python"
    suffixes = (".py",)
    own_programs = Path(".venv", "bin")
    library_directories = frozenset({"site-packages", "dist-packages"})
    _ty = ServerProgram(
        "ty",
        ("ty", "server"),
        "uv tool install ty",
        # A project's own settings can have ty run uv, which can run the project's
        # build code, write in the checkout and use the network. The variable
        # outranks them, in every ty tried that can run uv (ADR 0270). With the
        # option, ty says that it runs no outside program at all. A ty older than the
        # option says that it does not know it, and works as before.
        environment={"TY_UV": "off"},
        options={"untrustedWorkspace": True},
    )
    _basedpyright = ServerProgram(
        "basedpyright",
        ("basedpyright-langserver", "--stdio"),
        "uv tool install basedpyright",
        # It asks the interpreter of the project's ``.venv`` where its packages are.
        runs_the_project=True,
        # What a project's settings leave out cannot be taken back in by others.
        needs_showing=True,
        knows_filled_parameters=False,
    )
    servers = (_ty, _basedpyright)
    import_reader = ImportReader(
        ("ruff", "analyze", "graph", "--preview"), "uv tool install ruff"
    )
    document_kind = "python"
    highlighter = "python"

    @override
    def read(self, root: Path, path: Path, *, in_tests: bool = False) -> Source:
        return read_source(root, path, in_tests=in_tests)

    @override
    def parse(self, path: Path, text: str, *, in_tests: bool = False) -> Source:
        return parse_source(path, text, in_tests=in_tests)

    @override
    def tests(self, root: Path, files: Collection[Path]) -> frozenset[Path]:
        named = {path for path in files if is_test_path(path)}
        return configured_tests(root, files) | named

    @override
    def imports(
        self,
        root: Path,
        files: Collection[Path],
        *,
        command: Sequence[str],
        search_path: str,
        timeout: float,
    ) -> Imports:
        return read_imports(
            root,
            files,
            self.tests(root, files),
            command=command,
            search_path=search_path,
            timeout=timeout,
        )

    @override
    def import_lines(
        self,
        root: Path,
        files: Collection[Path],
        tests: frozenset[Path],
        file_imports: Collection[FileImport],
        is_wanted: Callable[[], bool],
    ) -> Mapping[FileImport, tuple[int, ...]]:
        return read_import_lines(root, files, tests, file_imports, is_wanted)

    @override
    def owner_of(
        self, program: Path, root: Path, checkouts: Collection[Path]
    ) -> Path | None:
        return environment_owner(program, root, checkouts)

    @override
    def settings(
        self, server: str, directories: Collection[Path]
    ) -> Mapping[str, object]:
        """Name every directory to ty.

        ty leaves out what the project's own settings exclude from type
        checking, tests above all, and would then miss their calls without
        saying so.
        """
        if server != self._ty.name:
            return {}
        held = {directory.as_posix() for directory in directories}
        named = sorted(held - {"."})
        top = sorted({Path(name).parts[0] for name in named})
        # Naming any directory leaves out the files beside them, unless named too.
        top += ["*.py"] if "." in held else []
        # ty adds these to the project's own lists rather than replacing them. The
        # project can have left out directories or files, so both are taken back.
        source = {
            "include": top,
            "exclude": [*(f"!{name}" for name in named), "!**/*.py"],
            # Git lists a tracked file that its own ignore rules match.
            "respect-ignore-files": False,
        }
        return {"ty": {"configuration": {"src": source}}}

"""Open a place of a checkout in the person's own editor, on explicit request.

The editor is the person's to name: ``editor_command`` in the machine-local
settings, else ``$VISUAL`` or ``$EDITOR`` in a new tmux window. Nothing in the
checkout can name it, and no shell reads the name of a file
([ADR 0301](../../../docs/adr/0301-open-a-place-in-the-persons-editor-and-let-it-move-an-open-map.md)).
"""

from __future__ import annotations

import os
import re
import shlex
import stat
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ..codeflow.programs import find_program
from ..core.commands import (
    CommandResult,
    CommandRunner,
    inherited_environment,
    recording_command,
    run_command,
)
from ..core.errors import DashpotError
from ..core.tmux import Tmux, enclosing_pane
from ..project.settings import SettingsError, default_settings_path, load_settings

# How long a configured command that fails is waited for, to say so. One that
# still runs then is an editor that stays with its command.
SETTLING_TIME = 10.0
# How often that is looked at.
_CHECK = 0.05
_PLACEHOLDER = re.compile(r"\{(path|line)\}")


def _always() -> bool:
    return True


# Opens a line of a file of the checkout at a directory. It may wait for the
# command for as long as the last says that somebody waits for the outcome.
PlaceOpener = Callable[[Path, Path, int, Callable[[], bool]], None]


class EditorError(DashpotError):
    """Why no editor was opened, for the map to tell the person."""


@dataclass(frozen=True, slots=True)
class EditorLauncher:
    """Open a place through ``editor_command``, else an editor in a tmux window."""

    command: tuple[str, ...] | None
    # What ``$VISUAL`` or ``$EDITOR`` says, which may have arguments.
    editor: str
    # The map's own pane, or ``None`` outside tmux.
    pane: str | None
    settings_path: Path
    # Those whose programs are not run, as they are the project's own.
    checkouts: Collection[Path]
    timeout: float = 10
    tmux_runner: CommandRunner = run_command

    def __call__(
        self, root: Path, path: Path, line: int, is_wanted: Callable[[], bool] = _always
    ) -> None:
        """Open a file, relative to ``root``, at a line."""
        file = root / path
        require_file(file)
        if self.command is not None:
            # In one pass, since a file's name can hold ``{line}`` itself.
            places = {"path": str(file), "line": str(line)}
            program, *arguments = (
                _PLACEHOLDER.sub(lambda found: places[found[1]], one)
                for one in self.command
            )
            start_editor([self._found(program, root), *arguments], root, is_wanted)
            return
        try:
            program, *arguments = shlex.split(self.editor) or [""]
        except ValueError as exc:
            raise EditorError(f"cannot read $VISUAL or $EDITOR: {exc}") from exc
        if not program:
            raise EditorError(
                f"no editor is named: set editor_command in {self.settings_path}, or "
                "$VISUAL or $EDITOR"
            )
        if self.pane is None:
            raise EditorError(
                "outside tmux there is no window to open $VISUAL or $EDITOR in: set "
                f"editor_command in {self.settings_path}"
            )
        # The file's path is absolute, so its name is never read as an option.
        editor = [self._found(program, root), *arguments, f"+{line}", str(file)]
        self._open_window(self.pane, root, editor)

    def _open_window(self, pane: str, root: Path, editor: Sequence[str]) -> None:
        program = self._found("tmux", root)

        def run(args: Sequence[str], cwd: Path, timeout: float) -> CommandResult:
            return self.tmux_runner((program, *args[1:]), cwd, timeout)

        Tmux(self.timeout, run).open_window(pane, root, editor)

    def _found(self, program: str, root: Path) -> str:
        """Where a program is, passing over any that is the project's own."""
        program = os.path.expanduser(program)
        if os.path.isabs(program):
            return program
        if "/" in program:
            raise EditorError(f"the path of {program} must be absolute")
        found, passed_over = find_program(program, root, self.checkouts)
        if found is not None:
            return str(found)
        if passed_over is None:
            raise EditorError(f"{program} is not on PATH")
        raise EditorError(
            f"the only {program} on PATH is the project's own, {passed_over}, which "
            "Dashpot does not run"
        )


def require_file(file: Path) -> None:
    """Refuse a file that is gone, which an editor would make anew."""
    try:
        if stat.S_ISREG(file.stat().st_mode):
            return
    except OSError as exc:
        raise EditorError(f"cannot open {file}: {exc.strerror}") from exc
    raise EditorError(f"cannot open {file}: it is not a file any more")


def start_editor(
    args: Sequence[str], cwd: Path, is_wanted: Callable[[], bool] = _always
) -> None:
    """Start a command apart from this terminal, and say so if it soon fails.

    One that goes on running is left alone, as it can hold a person's edits, and
    nothing of Dashpot's ends with it or ends it.
    """
    # Not a pipe, which would fill, or break under an editor that outlives this.
    with tempfile.TemporaryFile() as said, recording_command(args) as record:
        try:
            process = subprocess.Popen(
                args,
                cwd=cwd,
                env=inherited_environment(),
                stdin=subprocess.DEVNULL,
                stdout=said,
                stderr=said,
                # Without a terminal of its own it cannot take over this one.
                start_new_session=True,
            )
        except (OSError, ValueError) as exc:
            if isinstance(exc, OSError):
                record.could_not_run(exc)
            raise EditorError(f"cannot run {args[0]}: {exc}") from exc
        deadline = time.monotonic() + SETTLING_TIME
        while (status := process.poll()) is None:
            if time.monotonic() > deadline or not is_wanted():
                # Something has to wait for it, or its end would leave a zombie.
                threading.Thread(target=process.wait, daemon=True).start()
                return
            time.sleep(_CHECK)
        record.exited(status)
        if status:
            said.seek(0)
            detail = " ".join(said.read(2000).decode(errors="replace").split())[:500]
            raise EditorError(
                f"{args[0]} exited {status}" + (f": {detail}" if detail else "")
            )


def configure_editor(
    environ: Mapping[str, str],
    checkouts: Collection[Path],
    timeout: float = 10,
    *,
    path: Path | None = None,
) -> PlaceOpener:
    """The opener for a map started with ``environ``.

    Settings that cannot be read may hold an ``editor_command``, so nothing is
    then opened, and the reason is given instead.
    """
    try:
        source = path if path is not None else default_settings_path()
        command = load_settings(source).editor_command
    except SettingsError as exc:
        return refusing_opener(str(exc))
    editor = environ.get("VISUAL", "").strip() or environ.get("EDITOR", "").strip()
    return EditorLauncher(
        command, editor, enclosing_pane(environ), source, checkouts, timeout
    )


def refusing_opener(reason: str) -> PlaceOpener:
    """An opener that opens nothing and answers with ``reason``."""

    def refuse(
        _root: Path, _path: Path, _line: int, _is_wanted: Callable[[], bool]
    ) -> None:
        raise EditorError(reason)

    return refuse

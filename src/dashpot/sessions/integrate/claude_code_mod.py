"""Install, remove and report Claude Code's managed mod, beside its hooks file.

A mod is a Claude Code plugin with a JavaScript module that Claude Code runs
inside its own process. Dashpot's tells when a session waits on a permission
prompt, which no hook says the end of, and when a turn goes on past its
``Stop``, which no hook says at all (ADR 0226). Claude Code loads it from the
user's skills directory, in place, so it is installed as the bundled skills
are, by writing files alone (ADR 0223).
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import override

from ...core.record_store import replace_atomically
from .hooks_file import HooksFile, load_hooks_document, named_with_target
from .publisher import bind_helper, bound_helper, publisher_status
from .registry import HarnessIntegration
from .releases import VersionProbe
from .writes import IntegrationError, PendingWrite, Planned

MOD_NAME = "dashpot-mod"
# How Claude Code names a plugin it finds in the user's skills directory, in
# its commands and in ``enabledPlugins``.
MOD_ID = f"{MOD_NAME}@skills-dir"
# What the dashboard shows without the mod.
OFF_EFFECT = (
    "so a permission prompt reads as running, and a turn a goal continues or a "
    "queued prompt starts as waiting"
)
MOD_MARKER = "// dashpot-managed-mod: claude-code"
MOD_MODULE = Path("hooks", "register.js")
# The module first: it carries the marker, so a mod whose later files could not
# be written is still Dashpot's to repair.
MOD_FILES = (
    MOD_MODULE,
    Path("hooks", "hooks.json"),
    Path(".claude-plugin/plugin.json"),
)
_MOD_SOURCE = Path(__file__).parents[2] / "plugins" / "claude-code"


class ClaudeCodeHooks(HooksFile):
    """Dashpot's handlers in Claude Code's settings, and the managed mod beside them.

    The hooks alone decide whether Claude Code is integrated. The mod only
    tells a session that asks for permission from one at work, and one a goal
    keeps going from one that waits, so an integration without it has an
    update waiting.
    """

    @override
    def plan(
        self,
        spec: HarnessIntegration,
        home: Path,
        command: Path,
        *,
        version_probe: VersionProbe,
    ) -> list[Planned]:
        return [
            *super().plan(spec, home, command, version_probe=version_probe),
            _plan_mod(mod_directory(spec, home), command),
        ]

    @override
    def removals(
        self, spec: HarnessIntegration, home: Path
    ) -> Sequence[Callable[[], str]]:
        return (
            *super().removals(spec, home),
            partial(_remove_mod, mod_directory(spec, home)),
        )

    @override
    def remains(self, spec: HarnessIntegration, home: Path) -> list[str]:
        directory = mod_directory(spec, home)
        try:
            installed = _installed_module(directory) is not None
        except IntegrationError:
            return []
        return [f"the Dashpot mod at {directory}"] if installed else []

    @override
    def has_update(self, spec: HarnessIntegration, home: Path) -> bool:
        if super().has_update(spec, home):
            return True
        directory = mod_directory(spec, home)
        try:
            module = _installed_module(directory)
        # A directory Dashpot does not manage is no update: refreshing refuses it.
        except IntegrationError:
            return False
        helper = None if module is None else bound_helper(module)
        return helper is None or bool(_stale_files(directory, helper))

    @override
    def status_lines(self, spec: HarnessIntegration, home: Path) -> list[str]:
        messages = super().status_lines(spec, home)
        if self.missing(spec, home) is not None:
            messages.extend(_disabled_hooks_status(spec, home))
        # Both normally run one publisher, which is reported once.
        messages.extend(
            line for line in _mod_status(spec, home) if line not in messages
        )
        return messages


CLAUDE_CODE_HOOKS = ClaudeCodeHooks()


def mod_directory(spec: HarnessIntegration, home: Path) -> Path:
    """Where the managed mod is installed in a configuration directory."""
    return home / spec.skills_home / MOD_NAME


def render_mod(command: Path) -> dict[Path, str]:
    """The managed mod's files, by path in its directory, bound to the helper at ``command``."""
    shipped = {
        name: (_MOD_SOURCE / name).read_text(encoding="utf-8") for name in MOD_FILES
    }
    return {**shipped, MOD_MODULE: bind_helper(shipped[MOD_MODULE], command)}


def _installed_module(directory: Path) -> str | None:
    """The managed mod's module; ``None`` when its directory holds nothing.

    A directory that holds anything while its module is not Dashpot's is
    refused rather than overwritten or removed: it is the user's skill or
    plugin of the same name.
    """
    if not os.path.lexists(directory):
        return None
    module = directory / MOD_MODULE
    try:
        text = module.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        # An installation that could not write its first file leaves only the
        # directories it made. A link leads to files that are not its own.
        if directory.is_dir() and all(
            path.is_dir() and not path.is_symlink() for path in directory.rglob("*")
        ):
            return None
        text = ""
    except (OSError, UnicodeDecodeError) as exc:
        raise IntegrationError(
            f"cannot read the mod at {directory}: {exc}; move it and retry"
        ) from exc
    if not text.startswith(MOD_MARKER):
        raise IntegrationError(
            f"{directory} is not a mod Dashpot manages; move it and retry"
        )
    return text


def _stale_files(directory: Path, command: Path) -> dict[Path, str]:
    """The files of the mod bound to ``command`` that are missing or differ there."""

    def current(name: Path) -> str | None:
        try:
            return (directory / name).read_text(encoding="utf-8")
        # What cannot be read is written again, which reports why it cannot be.
        except (OSError, UnicodeDecodeError):
            return None

    return {
        name: text
        for name, text in render_mod(command).items()
        if current(name) != text
    }


def _plan_mod(directory: Path, command: Path) -> Planned:
    """The pending write of the mod bound to ``command``, unless it is current."""
    installed = _installed_module(directory) is not None
    stale = _stale_files(directory, command)
    if not stale:
        return f"Claude Code mod already installed in {directory}"
    action, done = ("update", "updated") if installed else ("install", "installed")

    def write() -> str:
        try:
            for name, text in stale.items():
                path = directory / name
                path.parent.mkdir(parents=True, exist_ok=True)
                replace_atomically(path, text, temporary_prefix=f".{path.name}.")
        except OSError as exc:
            raise IntegrationError(
                f"could not {action} the Claude Code mod in {directory}: {exc}"
            ) from exc
        return (
            f"{done} the Claude Code mod in {directory}; a session loads it when it "
            "starts, or on /reload-plugins"
        )

    return PendingWrite(
        subject=f"the Claude Code mod at {directory}",
        directories=tuple(dict.fromkeys((directory / name).parent for name in stale)),
        perform=write,
    )


def _remove_mod(directory: Path) -> str:
    """Remove the managed mod's files, and each directory that leaves empty.

    Raises ``IntegrationError`` when a file cannot be unlinked.
    """
    try:
        installed = _installed_module(directory)
    except IntegrationError as exc:
        return f"left {directory} unchanged: {exc}"
    if installed is None:
        return f"Claude Code mod is not installed: no {directory}"
    try:
        # The module last: while it is there, the rest is known as Dashpot's.
        for name in reversed(MOD_FILES):
            (directory / name).unlink(missing_ok=True)
    except OSError as exc:
        raise IntegrationError(
            f"could not remove the Claude Code mod {directory}: {exc}"
        ) from exc
    # Whatever else is in a directory is the user's, so it stays.
    for parent in (*dict.fromkeys(name.parent for name in MOD_FILES), Path()):
        with contextlib.suppress(OSError):
            (directory / parent).rmdir()
    return f"removed the Claude Code mod {directory}"


def _disabled_hooks_status(spec: HarnessIntegration, home: Path) -> list[str]:
    """Warn when the user's settings turn every hook off, the mod's included.

    Claude Code reads the setting from any settings file, and those Dashpot
    does not read take precedence over the user's, so they can turn the hooks
    off or back on
    (https://code.claude.com/docs/en/settings-reference#disableallhooks).
    """
    path = home / spec.hooks_file
    if load_hooks_document(spec, path).get("disableAllHooks") is not True:
        return []
    return [
        f"warning: disableAllHooks is true in {named_with_target(path)}, which "
        "turns off Dashpot's hooks and its mod; remove it to turn them on; project, "
        "--settings and managed settings take precedence and can set it either way, "
        "and Dashpot does not read them"
    ]


def _mod_status(spec: HarnessIntegration, home: Path) -> list[str]:
    """Report whether the managed mod is installed, current, turned on, and bound to a helper."""
    directory = mod_directory(spec, home)
    repair = f"run 'dashpot integrate {spec.harness}' to repair"
    try:
        module = _installed_module(directory)
    except IntegrationError as exc:
        return [f"mod conflict: {exc}"]
    if module is None:
        return [
            f"mod not installed: no {directory}, {OFF_EFFECT}; run "
            f"'dashpot integrate {spec.harness}' to install it"
        ]
    helper = bound_helper(module)
    if helper is None:
        return [f"mod at {directory} names no hook publisher; {repair}"]
    messages = [f"mod installed in {directory}"]
    if _stale_files(directory, helper):
        messages.append(f"mod update available at {directory}; {repair}")
    if _turned_off(spec, home):
        messages.append(
            f"warning: the mod is turned off in {home / spec.hooks_file}, "
            f"{OFF_EFFECT}; run 'claude plugin enable {MOD_ID}' to turn it on"
        )
    messages.extend(publisher_status(spec.harness, str(helper), helper))
    return messages


def _turned_off(spec: HarnessIntegration, home: Path) -> bool:
    """Whether the person turned the mod off, as ``claude plugin disable`` records it."""
    enabled = load_hooks_document(spec, home / spec.hooks_file).get("enabledPlugins")
    return isinstance(enabled, dict) and enabled.get(MOD_ID) is False

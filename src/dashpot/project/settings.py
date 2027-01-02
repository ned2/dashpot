"""Machine-local Dashpot settings, and the configuration directory they share.

The settings live in Dashpot's machine-local configuration directory beside
the Workspace inventory, and this module names that directory for both.
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated

from pydantic import (
    ConfigDict,
    PlainValidator,
    ValidationError,
    ValidationInfo,
    field_validator,
)

from ..core.diagnostics import Diagnostic
from ..core.errors import DashpotError
from ..core.given_paths import expand_given_path
from ..core.pydantic import (
    LaxSequence,
    NonBlankString,
    PublishedModel,
    translate_validation_error,
)
from ..core.runtime_events import EventLevel

SETTINGS_FILE_NAME = "config.toml"
WORKTREE_ROOT_VARIABLE = "DASHPOT_WORKTREE_ROOT"
WORKTREE_PATH_ARGUMENT = "{path}"
REVIEW_BASE_ARGUMENT = "{base}"
EDITOR_PATH_ARGUMENT = "{path}"
EDITOR_LINE_ARGUMENT = "{line}"
# The arguments of ``editor_command`` that may hold the path. In any other text a
# shell or an interpreter could take part of a file's name for code.
EDITOR_PATH_FORMS = ("{path}", "{path}:{line}")
# The whole arguments each launcher command replaces.
COMMAND_PLACEHOLDERS = {
    "worktree_open_command": (WORKTREE_PATH_ARGUMENT,),
    "review_command": (WORKTREE_PATH_ARGUMENT, REVIEW_BASE_ARGUMENT),
    "editor_command": (*EDITOR_PATH_FORMS, EDITOR_LINE_ARGUMENT),
}


def _refresh_seconds(value: object) -> float:
    # Zero switches a period off, as TOML has no null; a boolean is not a
    # number of seconds even though Python counts it as an integer.
    if (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    ):
        return float(value)
    raise ValueError("must be a finite number of seconds, zero or more")


RefreshSeconds = Annotated[float, PlainValidator(_refresh_seconds)]


def _key_overrides(value: object) -> Mapping[str, str]:
    """Read the ``keys`` table as one flat map of Key Action ID to written key.

    TOML reads an unquoted dotted ID as nested tables, which name the same
    actions as quoted ones. Whether an ID or a key exists is for the
    dashboard to say: every hook loads the settings, and none needs Textual.
    """
    if not isinstance(value, Mapping):
        raise ValueError("must be a table of dashboard actions and their keys")
    overrides: dict[str, str] = {}
    pending = [(str(name), entry) for name, entry in value.items()]
    while pending:
        name, entry = pending.pop(0)
        if isinstance(entry, Mapping):
            pending.extend((f"{name}.{part}", nested) for part, nested in entry.items())
            continue
        if not isinstance(entry, str) or not entry.strip():
            raise ValueError(f"{name} must be text naming one key")
        if name in overrides:
            raise ValueError(f"{name} is given twice")
        overrides[name] = entry
    return overrides


KeyOverrides = Annotated[Mapping[str, str], PlainValidator(_key_overrides)]


class SettingsError(DashpotError):
    """A settings file that cannot be read or does not validate."""


class SettingsFile(PublishedModel):
    """The settings file as written; a field this Dashpot does not know is kept.

    A field written by a newer Dashpot must not stop this one starting: a
    downgrade, or two versions sharing a home directory, keeps working, so
    unknown fields are retained here and diagnosed by the loader.
    """

    model_config = ConfigDict(extra="allow", alias_generator=None)

    worktree_root: NonBlankString | None = None
    worktree_open_command: LaxSequence[str] | None = None
    review_command: LaxSequence[str] | None = None
    editor_command: LaxSequence[str] | None = None
    refresh_seconds: RefreshSeconds | None = None
    github_refresh_seconds: RefreshSeconds | None = None
    unattended_seconds: RefreshSeconds | None = None
    event_level: EventLevel | None = None
    keys: KeyOverrides | None = None

    @field_validator("worktree_open_command", "review_command", "editor_command")
    @classmethod
    def validate_launcher_command(
        cls, value: LaxSequence[str] | None, info: ValidationInfo
    ) -> LaxSequence[str] | None:
        """Validate a literal launcher argument list with an executable first."""
        if value is None:
            return value
        if not value or not value[0].strip():
            raise ValueError(
                "must be a nonempty argument array with a nonblank executable"
            )
        if value[0] in COMMAND_PLACEHOLDERS[str(info.field_name)]:
            raise ValueError(f"cannot use {value[0]} as the executable")
        if any("\0" in arg for arg in value):
            raise ValueError("must not contain NUL characters")
        if ("/" in value[0] or "\\" in value[0]) and not Path(value[0]).is_absolute():
            raise ValueError("explicit executable paths must be absolute")
        return value

    @field_validator("editor_command")
    @classmethod
    def validate_editor_path(
        cls, value: LaxSequence[str] | None
    ) -> LaxSequence[str] | None:
        """Require the file, in an argument that holds nothing else but its line."""
        if value is None:
            return value
        holding = [arg for arg in value if EDITOR_PATH_ARGUMENT in arg]
        if not holding or any(arg not in EDITOR_PATH_FORMS for arg in holding):
            raise ValueError(
                f"must name the file as an argument {' or '.join(EDITOR_PATH_FORMS)}, "
                "with nothing else in it"
            )
        return value


@dataclass(frozen=True, slots=True)
class Settings:
    """What one machine configures for every Project it observes."""

    worktree_root: Path | None = None
    diagnostics: tuple[Diagnostic, ...] = ()
    worktree_open_command: tuple[str, ...] | None = None
    review_command: tuple[str, ...] | None = None
    editor_command: tuple[str, ...] | None = None
    refresh_seconds: float | None = None
    github_refresh_seconds: float | None = None
    unattended_seconds: float | None = None
    event_level: EventLevel | None = None
    # Each Key Override as written, by Key Action ID.
    keys: Mapping[str, str] = field(default_factory=dict)


def machine_config_directory() -> Path:
    """Dashpot's machine-local configuration: the settings and Workspace inventory.

    ``$XDG_CONFIG_HOME/dashpot``, else ``~/.config/dashpot``. A relative or
    empty ``XDG_CONFIG_HOME`` is ignored, as the XDG Base Directory
    specification requires: it would put each process's configuration under
    its own working directory, so a dashboard and a command started in
    different directories would read different settings. One naming a user with
    no home directory is refused as a ``SettingsError``, as unreadable settings
    are: what reads the settings reports it the same way.
    """
    xdg = expand_given_path(
        os.environ.get("XDG_CONFIG_HOME", ""), "XDG_CONFIG_HOME", error=SettingsError
    )
    base = xdg if xdg.is_absolute() else Path.home() / ".config"
    return base / "dashpot"


def default_settings_path() -> Path:
    """Locate this machine's settings: ``config.toml`` in Dashpot's configuration directory."""
    return machine_config_directory() / SETTINGS_FILE_NAME


def _unreadable(settings_path: Path, exc: Exception) -> SettingsError:
    return SettingsError(f"cannot read Dashpot settings {settings_path}: {exc}")


def _command(arguments: LaxSequence[str] | None) -> tuple[str, ...] | None:
    return None if arguments is None else tuple(arguments)


def load_settings(path: Path | None = None) -> Settings:
    """Read machine-local TOML settings, using defaults for an absent file."""
    settings_path = path if path is not None else default_settings_path()
    try:
        content = settings_path.read_bytes()
    except FileNotFoundError:
        return Settings()
    except OSError as exc:
        raise _unreadable(settings_path, exc) from exc
    # Every hook reads the settings, and most machines have no settings file.
    import tomllib

    try:
        raw = tomllib.loads(content.decode())
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise _unreadable(settings_path, exc) from exc
    try:
        file = SettingsFile.model_validate(raw)
    except ValidationError as exc:
        message = translate_validation_error(exc, root="")
        raise SettingsError(f"{settings_path} {message.lstrip()}") from exc
    unexpected = sorted(file.model_extra or {})
    diagnostics = (
        (
            Diagnostic(
                source=f"settings:{settings_path}",
                severity="warning",
                message=(
                    f"Ignoring unknown Dashpot settings fields: {', '.join(unexpected)}"
                ),
                code="settings-unknown-field",
            ),
        )
        if unexpected
        else ()
    )
    root = None
    if file.worktree_root is not None:
        # Path resolution is policy, not validation: ``~`` expands, and a
        # relative root is anchored at the settings file's own directory.
        root = expand_given_path(
            file.worktree_root, f"{settings_path} worktree_root", error=SettingsError
        )
        if not root.is_absolute():
            root = settings_path.parent / root
    return Settings(
        worktree_root=root,
        diagnostics=diagnostics,
        worktree_open_command=_command(file.worktree_open_command),
        review_command=_command(file.review_command),
        editor_command=_command(file.editor_command),
        refresh_seconds=file.refresh_seconds,
        github_refresh_seconds=file.github_refresh_seconds,
        unattended_seconds=file.unattended_seconds,
        event_level=file.event_level,
        keys=file.keys or {},
    )

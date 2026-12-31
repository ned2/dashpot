"""Tell whether a Codex launch profile drops the user's own permissions profile.

Codex merges ``$CODEX_HOME/<name>.config.toml``, which ``--profile <name>``
selects, over ``$CODEX_HOME/config.toml``, and runs under the permissions
profile the result's ``default_permissions`` names, with every profile it
extends (``config/src/loader/mod.rs`` and ``config/src/permissions_toml.rs``
at ``rust-v0.180.0``). A profile file that sets ``sandbox_mode`` and no
``default_permissions`` selects Codex's legacy sandbox instead, which has no
permissions profile (``config/src/permission_config.rs``). Only the profile
names those keys hold, and whether the legacy sandbox is selected, leave this
module (ADR 0257).
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from pydantic import BeforeValidator, ConfigDict, Field, ValidationError

from .core.pydantic import FrozenDict, FrozenMapping, PublishedModel

# What Codex takes as a ``--profile`` name; anything else names no file.
_PROFILE_NAME = re.compile(r"[A-Za-z0-9_-]+")
# Codex's own permissions profiles have it, and it refuses a user's that does.
_BUILT_IN_PREFIX = ":"
# The built-ins a launch can select, and those a profile can extend. Codex
# refuses a launch that names any other.
_SELECTABLE = frozenset({":read-only", ":workspace", ":danger-full-access"})
_EXTENDABLE = frozenset({":read-only", ":workspace"})
# What Codex takes as ``sandbox_mode``. It refuses a launch that sets another.
_SANDBOX_MODES = ("read-only", "workspace-write", "danger-full-access")


def _sandbox_mode_is_set(value: object) -> bool:
    """Reduce a ``sandbox_mode`` to its being set, so that its value is not kept."""
    if value not in _SANDBOX_MODES:
        raise ValueError("not a sandbox mode Codex has")
    return True


class _PermissionsProfile(PublishedModel):
    """The one key read of a ``[permissions.<name>]`` table."""

    model_config = ConfigDict(extra="ignore")
    extends: str | None = None


class _CodexConfiguration(PublishedModel):
    """The keys read of a Codex configuration file, with Codex's own spelling."""

    model_config = ConfigDict(extra="ignore")
    default_permissions: str | None = Field(default=None, alias="default_permissions")
    permissions: FrozenMapping[str, _PermissionsProfile] = FrozenDict({})


class _LaunchConfiguration(_CodexConfiguration):
    """The keys read of a launch profile's file.

    ``sandbox_mode`` is read here alone. The user's own decides nothing beside
    their ``default_permissions``, which Codex prefers, and Codex does not refuse
    an invalid one that the profile file's replaces.
    """

    # Whether the key is set. The default is not a value for the validator to check.
    sandbox_mode: Annotated[bool, BeforeValidator(_sandbox_mode_is_set)] = Field(
        default=False, alias="sandbox_mode", validate_default=False
    )


@dataclass(frozen=True, slots=True)
class DroppedPermissions:
    """The user's permissions profile, and what a launch runs under instead.

    ``selected`` is a permissions profile, or ``None`` for the legacy sandbox.
    """

    own: str
    selected: str | None


def dropped_permissions(codex_home: Path, profile: str) -> DroppedPermissions | None:
    """Find the user's own permissions profile that a launch with ``profile`` drops.

    ``None`` when the launch keeps it, when the user's ``default_permissions``
    is unset or a built-in, which holds no rule of theirs, and whenever the two
    files do not settle it: one that cannot be read, a profile file's
    ``sandbox_mode`` or a built-in that Codex does not have, a built-in it does
    not let a profile extend, an ``extends`` cycle, or a profile neither file
    defines. Codex refuses such a launch, unless a configuration not read here
    defines the missing profile.
    """
    if not _PROFILE_NAME.fullmatch(profile):
        return None
    try:
        user = _read(codex_home / "config.toml", _CodexConfiguration)
        launch = _read(codex_home / f"{profile}.config.toml", _LaunchConfiguration)
    except (
        OSError,
        UnicodeDecodeError,
        tomllib.TOMLDecodeError,
        RecursionError,
        ValidationError,
    ):
        return None
    own, selected = user.default_permissions, launch.default_permissions
    if not own or own.startswith(_BUILT_IN_PREFIX):
        return None
    if selected is None:
        # Codex takes the selector from the highest layer that sets either key,
        # and within one layer ``default_permissions`` wins.
        return DroppedPermissions(own, None) if launch.sandbox_mode else None
    name, seen = selected, set[str]()
    while name != own:
        if name in seen:
            return None
        seen.add(name)
        if name.startswith(_BUILT_IN_PREFIX):
            accepted = _SELECTABLE if name == selected else _EXTENDABLE
            return DroppedPermissions(own, selected) if name in accepted else None
        # A table in both files is one profile, whose keys the launch's override.
        tables = [
            file.permissions[name]
            for file in (launch, user)
            if name in file.permissions
        ]
        if not tables:
            return None
        parent = next(
            (table.extends for table in tables if table.extends is not None), None
        )
        if parent is None:
            return DroppedPermissions(own, selected)
        name = parent
    return None


def _read[T: _CodexConfiguration](path: Path, model: type[T]) -> T:
    """Read one configuration file, empty when absent, as Codex reads it."""
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return model()
    return model.model_validate(tomllib.loads(content.decode()))

"""Tell whether a Codex launch profile drops the user's own permissions profile.

Codex merges ``$CODEX_HOME/<name>.config.toml``, which ``--profile <name>``
selects, over ``$CODEX_HOME/config.toml``, and runs under the permissions
profile the result's ``default_permissions`` names, with every profile it
extends (``config/src/loader/mod.rs`` and ``config/src/permissions_toml.rs``
at ``rust-v0.180.0``). Only the profile names those keys hold leave this module
(ADR 0257).
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

from pydantic import ConfigDict, Field, ValidationError

from .core.pydantic import FrozenDict, FrozenMapping, PublishedModel

# What Codex takes as a ``--profile`` name; anything else names no file.
_PROFILE_NAME = re.compile(r"[A-Za-z0-9_-]+")
# Codex's own permissions profiles have it, and it refuses a user's that does.
_BUILT_IN_PREFIX = ":"
# The built-ins a launch can select, and those a profile can extend. Codex
# refuses a launch that names any other.
_SELECTABLE = frozenset({":read-only", ":workspace", ":danger-full-access"})
_EXTENDABLE = frozenset({":read-only", ":workspace"})


class _PermissionsProfile(PublishedModel):
    """The one key read of a ``[permissions.<name>]`` table."""

    model_config = ConfigDict(extra="ignore")
    extends: str | None = None


class _CodexConfiguration(PublishedModel):
    """The keys read of a Codex configuration file, with Codex's own spelling."""

    model_config = ConfigDict(extra="ignore")
    default_permissions: str | None = Field(default=None, alias="default_permissions")
    permissions: FrozenMapping[str, _PermissionsProfile] = FrozenDict({})


@dataclass(frozen=True, slots=True)
class DroppedPermissions:
    """The user's permissions profile, and the one a launch runs under instead."""

    own: str
    selected: str


def dropped_permissions(codex_home: Path, profile: str) -> DroppedPermissions | None:
    """Find the user's own permissions profile that a launch with ``profile`` drops.

    ``None`` when the launch keeps it, when the user's ``default_permissions``
    is unset or a built-in, which holds no rule of theirs, and whenever the two
    files do not settle it: one that cannot be read, an ``extends`` cycle, a
    built-in Codex does not have or let a profile extend, or a profile neither
    file defines. Codex refuses such a launch, unless a configuration not read
    here defines the missing profile.
    """
    if not _PROFILE_NAME.fullmatch(profile):
        return None
    try:
        user = _read(codex_home / "config.toml")
        launch = _read(codex_home / f"{profile}.config.toml")
    except (
        OSError,
        UnicodeDecodeError,
        tomllib.TOMLDecodeError,
        RecursionError,
        ValidationError,
    ):
        return None
    own, selected = user.default_permissions, launch.default_permissions
    if not own or own.startswith(_BUILT_IN_PREFIX) or selected is None:
        return None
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


def _read(path: Path) -> _CodexConfiguration:
    """Read one configuration file, empty when absent, as Codex reads it."""
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return _CodexConfiguration()
    return _CodexConfiguration.model_validate(tomllib.loads(content.decode()))

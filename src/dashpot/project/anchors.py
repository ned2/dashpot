"""Name a Workspace and the Repository Anchors it holds.

The command line reads a Workspace from its arguments before it knows which
command runs, so these values load without the inventory or GitHub.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RepositoryAnchor:
    path: str


@dataclass(frozen=True, slots=True)
class Workspace:
    name: str
    anchors: tuple[RepositoryAnchor, ...]

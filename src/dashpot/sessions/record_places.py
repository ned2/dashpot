"""Where a hook record is kept: its store's directory, and its name there.

The hook's stores and the reader that runs ahead of them share it, so it loads
nothing outside the standard library and ``core`` (ADR 0226).
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from ..core.given_paths import expand_given_path
from ..core.state_paths import machine_state_directory, project_state_directory

SESSION_ID = re.compile(r"^[A-Za-z0-9._:-]+$")


def session_storage_key(harness: str, session_id: str) -> str:
    """Name the record of a native identity, whatever harness it claims."""
    digest = hashlib.sha256(session_id.encode()).hexdigest()
    return f"{harness}-session-{digest}"


def state_directory() -> Path:
    """The machine-local store, for a session in no configured checkout."""
    override = os.environ.get("DASHPOT_STATE_DIR")
    if override:
        return expand_given_path(override, "DASHPOT_STATE_DIR")
    return machine_state_directory() / "runs"


def session_directory(worktree: Path) -> Path:
    """The Project-local session record store beneath one Worktree."""
    return project_state_directory(worktree) / "sessions"

"""Read which session each OpenCode terminal client says it displays.

Dashpot's terminal plugin (``plugins/opencode-tui.js``) runs in the client's
own process and keeps one Displayed-Session Record there while a session is on
its screen. Reading never writes: the plugin removes its own record, and those
of clients that were killed (ADR 0220).
"""

from __future__ import annotations

import os
import stat
import time
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from ..core.pydantic import NonEmptyString, PersistedRecord
from ..core.state_paths import machine_state_directory
from .processes import ProcessId

# A client touches its record every 250 ms while it is true. One left alone
# for longer than this may name a session the client has since left.
FRESH_NANOSECONDS = 2_000_000_000
# Far more than a record holds; a longer file is not one.
RECORD_LIMIT_BYTES = 16_384


class DisplayedSessionRecord(PersistedRecord):
    """The session one terminal client displays, as its plugin recorded it.

    ``root_session_id`` is the session's root, which is itself unless a
    Sub-agent's session is on screen. ``pid_namespace`` is ``None`` where the
    client's host names none.
    """

    version: Literal[1]
    pid: ProcessId
    started_at: NonEmptyString
    pid_namespace: str | None
    session_id: NonEmptyString
    root_session_id: NonEmptyString

    def displays(self, session_id: str) -> bool:
        """Whether the client shows this session, or a Sub-agent's under it."""
        return session_id in (self.session_id, self.root_session_id)


def displayed_sessions_directory() -> Path:
    """Where terminal clients of this machine keep their records."""
    return machine_state_directory() / "displayed-sessions"


def fresh_displayed_sessions(directory: Path) -> tuple[DisplayedSessionRecord, ...]:
    """Every record its client has touched just now, never one dated in the future.

    A file that is not a readable record counts as none. Raises ``OSError``
    when the directory is there but cannot be listed.
    """
    try:
        names = sorted(os.listdir(directory))
    except FileNotFoundError:
        return ()
    records = (
        _fresh_record(directory / name) for name in names if name.endswith(".json")
    )
    return tuple(record for record in records if record is not None)


def _fresh_record(path: Path) -> DisplayedSessionRecord | None:
    try:
        # Neither a link nor a pipe is a record, and opening a pipe would wait.
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            # The age is that of the very file read, whatever replaces it.
            status = os.fstat(stream.fileno())
            age = time.time_ns() - status.st_mtime_ns
            if not stat.S_ISREG(status.st_mode) or not 0 <= age <= FRESH_NANOSECONDS:
                return None
            raw = stream.read(RECORD_LIMIT_BYTES + 1)
    except OSError:
        return None
    if len(raw) > RECORD_LIMIT_BYTES:
        return None
    try:
        return DisplayedSessionRecord.model_validate_json(raw)
    except ValidationError:
        return None

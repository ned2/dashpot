"""Read what started a Claude Code Sub-agent from the metadata file Claude Code keeps of it.

No hook payload names a Sub-agent's parent. Claude Code writes it to
``subagents/agent-<id>.meta.json``, in the directory named for the session
beside its transcript. The file is unpublished and may change in any release,
so whatever cannot be read as measured at 2.1.358 is an unknown parent and
never a failure (ADR 0209).
"""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Mapping
from pathlib import Path

from .subagent_parents import SubagentParent

# The file holds a handful of short fields, one the Agent call's description.
# A larger one is not the file that was measured.
METADATA_LIMIT_BYTES = 64 * 1024
# An identity that can be part of a file name: no separator, and, checked
# apart, no ``..``, so a payload cannot name a file outside the directory.
_FILE_NAME_IDENTITY = re.compile(r"[A-Za-z0-9@._:-]+")


def claude_code_subagent_parent(
    event: Mapping[str, object], agent: str
) -> SubagentParent | None:
    """What started ``agent``, a Sub-agent of the session ``event`` names, if known.

    Only ``parentAgentId`` and ``spawnDepth`` are taken. The file also holds
    ``description``, which is task text and never leaves this function.
    """
    path = _metadata_path(event, agent)
    if path is None:
        return None
    try:
        document: object = json.loads(_read_small_file(path))
        if not isinstance(document, dict):
            return None
        parent = SubagentParent.model_validate(
            {field: document.get(field) for field in ("parentAgentId", "spawnDepth")}
        )
    # ``ValueError`` is undecodable text, unreadable JSON and a refused shape;
    # ``RecursionError`` is deeply nested JSON.
    except (OSError, ValueError, RecursionError):
        return None
    above = parent.parent_agent_id
    if above is not None and (above == agent or not _names_a_file(above)):
        return None
    return parent


def _metadata_path(event: Mapping[str, object], agent: str) -> Path | None:
    """The metadata file of ``agent``, inside the session's own ``subagents`` directory."""
    transcript, session = event.get("transcript_path"), event.get("session_id")
    if (
        not isinstance(transcript, str)
        or not isinstance(session, str)
        or not _names_a_file(session)
        or not _names_a_file(agent)
    ):
        return None
    path = Path(transcript)
    if not path.is_absolute() or path.name != f"{session}.jsonl":
        return None
    return path.parent / session / "subagents" / f"agent-{agent}.meta.json"


def _names_a_file(identity: str) -> bool:
    return _FILE_NAME_IDENTITY.fullmatch(identity) is not None and ".." not in identity


def _read_small_file(path: Path) -> bytes:
    """The bytes of a regular file within the limit; ``OSError`` for anything else.

    A FIFO or a device in the file's place would hold the hook, and so its
    harness, so the file is opened without blocking and checked first.
    """
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as file:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(f"not a regular file: {path}")
        content = file.read(METADATA_LIMIT_BYTES + 1)
    if len(content) > METADATA_LIMIT_BYTES:
        raise OSError(f"larger than {METADATA_LIMIT_BYTES} bytes: {path}")
    return content

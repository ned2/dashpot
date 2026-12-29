"""Read what a harness says of a turn that no prompt's hook announced.

A Codex goal turn, a Claude Code turn a goal continues past its ``Stop``, and
one a prompt queued in Claude Code's terminal starts, publish no
``UserPromptSubmit`` as they begin. What tells of them is a turn report: Codex's
``PostModelRequest`` hook, and the two events Claude Code's mod writes (ADR
0226, ADR 0231).

Codex runs its hook after every model request, and few of those change
anything, so ``needs_no_publisher`` decides from the event and the stored
record alone. It reads the record with the standard library, on the terms ADR
0190 sets for a command bound to a key, and never writes: a record it cannot
read says nothing is to be done.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from ..core.errors import DashpotError
from ..core.state_paths import configured_checkout
from .record_places import (
    SESSION_ID,
    session_directory,
    session_storage_key,
    state_directory,
)

# ``working`` says that a turn is at work, and ``over`` that it ended with no
# ``Stop`` to say so.
TurnReport = Literal["working", "over"]
MODEL_REQUEST_EVENT = "PostModelRequest"
# What the mod writes when the session works on past the end of a turn, in that
# turn or the next, with no prompt's hook to say so, and when a turn it reported
# is over with no ``Stop``.
MOD_REPORTS: dict[str, TurnReport] = {
    "TurnContinued": "working",
    "TurnCutShort": "over",
}
TURN_REPORT_EVENTS = frozenset({MODEL_REQUEST_EVENT, *MOD_REPORTS})
HOOK_RECORD_VERSION = 2


def turn_report(event: Mapping[str, Any]) -> TurnReport | None:
    """What ``event`` reports of its session's own turn, if anything.

    A Codex model request does so only where the turn's own thread made it: a
    Sub-agent's names its agent, and a review's or another helper thread's a
    thread that is not the session. A compaction's request is not the turn at
    work, since a manual one publishes no end, but its failure ends the turn it
    ran in, as a failed request does. One made in the background does neither.
    """
    name = event.get("hook_event_name")
    if event.get("agent_id") or not isinstance(event.get("turn_id"), str):
        return None
    if name != MODEL_REQUEST_EVENT:
        return MOD_REPORTS.get(name) if isinstance(name, str) else None
    if event.get("thread_id") != event.get("session_id"):
        return None
    kind, completed = event.get("kind"), event.get("status") == "completed"
    if kind == "sampling":
        return "working" if completed else "over"
    return "over" if kind == "foreground_compaction" and not completed else None


def changes_turn(
    report: TurnReport,
    turn_id: object,
    *,
    running: bool,
    reported_turn_id: object,
    ended_turn_id: object,
) -> bool:
    """Whether a report on ``turn_id`` changes what the session's record says.

    ``working`` begins a turn only where none runs, and never the turn that
    last ended: its report is late, and nothing would end the turn it began.
    ``over`` ends only a turn a report began, since a prompt's own turn goes on
    through a request Codex tries again.
    """
    if report == "working":
        return not running and turn_id != ended_turn_id
    return running and turn_id == reported_turn_id


def needs_no_publisher(text: bytes) -> bool:
    """Whether the Codex hook input ``text`` is a model request that changes nothing.

    The record asked is the one in the store the event's directory leads to,
    where the session's own events put it. Any other event, and input that
    cannot be read, needs the publisher, which reports what is wrong with it.
    """
    if MODEL_REQUEST_EVENT.encode() not in text:
        return False
    try:
        event = json.loads(text)
        if (
            not isinstance(event, dict)
            or event.get("hook_event_name") != MODEL_REQUEST_EVENT
        ):
            return False
        report = turn_report(event)
        if report is None:
            return True
        stored = _stored_record(event["session_id"], event["cwd"])
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        DashpotError,
    ):
        return False
    return stored is None or not changes_turn(
        report,
        event["turn_id"],
        running=_text(stored.get("turnStartedAt")) is not None,
        reported_turn_id=_text(stored.get("reportedTurnId")),
        ended_turn_id=_text(stored.get("endedTurnId")),
    )


def _text(value: object) -> str | None:
    """``value`` as an optional text field of a hook record reads it."""
    return value if isinstance(value, str) and value else None


def _stored_record(session_id: str, cwd: str) -> dict[str, Any] | None:
    """The live record of a Codex session in the store ``cwd`` leads to, if it reads.

    The names are tried in the order the store tries them.
    """
    if not SESSION_ID.fullmatch(session_id):
        return None
    checkout = configured_checkout(Path(cwd).expanduser().resolve())
    store = state_directory() if checkout is None else session_directory(checkout)
    for key in (session_storage_key("codex", session_id), session_id):
        try:
            stored = json.loads((store / f"{key}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (
            isinstance(stored, dict)
            and stored.get("version") == HOOK_RECORD_VERSION
            and stored.get("sessionId") == session_id
            and stored.get("harness") == "codex"
            and stored.get("state") in ("running", "waiting")
        ):
            return stored
    return None

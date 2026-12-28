"""Name the supported harnesses, for code, records and people alike.

Every hook names its harness, so this vocabulary loads without the read
model that also uses it.
"""

from __future__ import annotations

from typing import Literal, TypeIs

# The supported harnesses and how each is named to a person; every harness
# value in the code, the persisted records, and the published model is one of
# these, and observation reads the labels here without importing ``sessions``.
Harness = Literal["codex", "claude-code", "opencode"]
HARNESS_DISPLAY: dict[Harness, str] = {
    "codex": "Codex",
    "claude-code": "Claude Code",
    "opencode": "OpenCode",
}


def is_harness(value: object) -> TypeIs[Harness]:
    """Tell whether a value names a supported harness.

    Total over every value: a persisted harness that is no string at all,
    such as a list a hand edit left, is simply not one.
    """
    return isinstance(value, str) and value in HARNESS_DISPLAY


def harness_alternatives() -> str:
    """Every harness's name as one choice in prose: ``Codex, Claude Code, or OpenCode``."""
    *names, last = HARNESS_DISPLAY.values()
    return f"{', '.join(names)}, or {last}"

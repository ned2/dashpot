"""Name the supported harnesses and their last verified releases, for code and people alike.

Every hook names its harness, so this vocabulary loads without the read
model that also uses it.
"""

from __future__ import annotations

from collections.abc import Mapping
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
# Each harness's last verified release: the one its acceptance run last passed
# on, whose hooks or plugin API, events and process shape were measured. A
# newer one is expected to work (ADR 0245). Tests keep the README's
# "Supported harnesses" table and the installation guide's in step with it.
# ``dashpot preflight codex`` qualifies this same Codex release and refuses any
# other (ADR 0159), so moving Codex's needs that qualification too.
ACCEPTED_RELEASES: Mapping[Harness, str] = {
    "codex": "0.180.0",
    "claude-code": "2.1.358",
    "opencode": "2.7.0",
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

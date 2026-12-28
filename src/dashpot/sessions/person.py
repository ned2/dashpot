"""Decide whether a command can be taken as run by a person rather than an agent.

Some of what Dashpot offers only a person may take, such as removing a
Finished Worktree while sub-agents are listed as working. The evidence is
what identifies an enclosing Agent Session: the harness among a command's
ancestors, and the variables a harness gives the shells it prepares. It is
read the other way round here: any of it, or an ancestry that could not be
followed, is a doubt, and a command in doubt is no person's (ADR 0213).
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from ..core.harness_names import HARNESS_DISPLAY
from .harnesses import HARNESS_SHELL_VARIABLES
from .processes import ProcessLookup, host_process_lookup, observe_agent_ancestry


def person_doubt(
    lookup: ProcessLookup = host_process_lookup,
    environ: Mapping[str, str] | None = None,
) -> str | None:
    """Why this process may be an agent's rather than a person's; None if nothing says so.

    A sub-agent's shell and one OpenCode prepared are found by the same
    evidence as their session's. A person's shell that inherited a harness's
    variables is doubted too. An agent that starts a command outside its
    harness, with none of its variables, is not found (ADR 0213).
    """
    environment = os.environ if environ is None else environ
    for name in HARNESS_SHELL_VARIABLES:
        if environment.get(name):
            return f"{name} is set, as in a shell an agent uses"
    ancestry = observe_agent_ancestry(lookup)
    if ancestry.located is not None:
        harness, process = ancestry.located
        return f"it runs under {HARNESS_DISPLAY[harness]}, pid {process.pid}"
    if ancestry.unobservable_reason is not None:
        return (
            "the processes that started it could not be observed "
            f"({ancestry.unobservable_reason})"
        )
    if not ancestry.complete:
        return "the processes that started it could not all be followed"
    return None

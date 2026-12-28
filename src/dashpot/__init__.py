"""Useful damping for agent-assisted projects."""

from importlib import import_module
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .core.diagnostics import Diagnostic
    from .core.issue_profile import IssueProfile
    from .core.model import (
        AgentRun,
        ObservationTarget,
        ProjectSnapshot,
        WorkspaceSnapshot,
    )

__all__ = [
    "AgentRun",
    "Diagnostic",
    "IssueProfile",
    "ObservationTarget",
    "ProjectSnapshot",
    "WorkspaceSnapshot",
]


def __getattr__(name: str) -> object:
    """Load an exported model the first time it is read from the package.

    Every hook and command imports this package, and few of them observe a
    Project, so importing it builds no model (ADR 0190).
    """
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = {
        "Diagnostic": ".core.diagnostics",
        "IssueProfile": ".core.issue_profile",
    }.get(name, ".core.model")
    value = getattr(import_module(module, __name__), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    """List the exported models beside what the package already holds."""
    return sorted({*globals(), *__all__})

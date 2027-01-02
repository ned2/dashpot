"""Own the headless JSON contract: one document shape per command.

The key set of every ``--json`` document is a stable, first-release contract
([#78](https://github.com/ned2/dashpot/issues/78)): every documented field
is present, keys are camelCase, an unknown value is an explicit ``null``
rather than an omitted key, and a shape change is a compatibility change.
Pydantic's dump is the mechanism, never the authority: ``tests/test_serialization.py``
pins each command's key set independently of the models' defaults. The one
document outside the contract is that of ``dashpot map``, which is experimental
(ADR 0270).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

# Every command that prints JSON loads this module, and one command's document
# must not bring in the modules behind the others' (ADR 0190).
if TYPE_CHECKING:
    from .codeflow.model import FunctionMap
    from .core.event_log_files import EventLogRemoval
    from .core.issue_profile import IssueProfile
    from .core.model import WorkspaceSnapshot
    from .core.runtime_events import RuntimeEvent
    from .preflight import CodexPreflight
    from .queries.pages import PageObservation
    from .repository.cleanup import CleanupPreview, CleanupReport
    from .repository.worktrees.create import WorktreePlan
    from .repository.worktrees.removability import WorktreeRemovability


def _document(value: BaseModel) -> dict[str, Any]:
    return value.model_dump(mode="json", by_alias=True)


def snapshot_document(snapshot: WorkspaceSnapshot) -> dict[str, Any]:
    """The ``dashpot --json`` document: one complete Workspace Snapshot."""
    return _document(snapshot)


def issue_document(issue: IssueProfile) -> dict[str, Any]:
    """The ``dashpot issue show --json`` document: the complete Issue Profile."""
    return _document(issue)


def codex_preflight_document(report: CodexPreflight) -> dict[str, Any]:
    """The ``dashpot preflight codex --json`` capability report."""
    return _document(report)


def list_page_document(observation: PageObservation) -> dict[str, Any]:
    """The ``issue list``/``pr list --json`` document: Query Page and Project Totals."""
    return {
        "page": _document(observation.page),
        "totals": _document(observation.totals),
    }


def worktree_plan_document(plan: WorktreePlan) -> dict[str, Any]:
    """The ``dashpot worktree create --json`` document."""
    return _document(plan)


def removability_document(report: WorktreeRemovability) -> dict[str, Any]:
    """The ``dashpot worktree check --json`` document."""
    return _document(report)


def runtime_event_document(event: RuntimeEvent) -> dict[str, Any]:
    """One line of ``dashpot events --json``: one selected Runtime Event.

    The command prints JSON Lines, one of these per line, rather than one
    document (ADR 0099). Each keeps the field names its Event Log line uses —
    OpenTelemetry's where one exists, ``dashpot.*`` otherwise — rather than
    camelCase, with every field its kind of event has and ``null`` for one
    not known (ADR 0064).
    """
    from .core.event_log_files import published_event_fields

    return published_event_fields(event)


def event_log_removal_document(removal: EventLogRemoval) -> dict[str, Any]:
    """The ``dashpot events remove --json`` document: each selected file's outcome."""
    return _document(removal)


def render_json(
    document: dict[str, Any] | list[dict[str, Any]], *, compact: bool = False
) -> str:
    """Render a command document, or a list of them, as JSON text."""
    return json.dumps(document, indent=None if compact else 2)


def cleanup_preview_document(preview: CleanupPreview) -> dict[str, Any]:
    """The preview a Cleanup command confirms against, as its JSON document."""
    return _document(preview)


def cleanup_report_document(report: CleanupReport) -> dict[str, Any]:
    """The document of a performed Cleanup command: each target's outcome."""
    return _document(report)


def function_map_document(found: FunctionMap) -> dict[str, Any]:
    """The ``dashpot map --json`` document, whose shape is experimental."""
    from .codeflow.document import FunctionMapDocument

    return _document(FunctionMapDocument.of(found))

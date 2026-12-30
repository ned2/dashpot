"""Decide which Issues a lifecycle choice lists: open, Ready, closed, or all.

A Ready Issue is open with no open blocker. A GitHub page answers that with
GitHub's own search and reads each blocker's state from the Issue it
fetched; a source that holds its whole collection answers it here.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Literal

from ..core.issue_profile import IssueProfile
from ..core.model import OpenBlocker

Lifecycle = Literal["open", "ready", "closed", "all"]


def collection_open_blockers(
    collection: Iterable[IssueProfile],
) -> dict[str, tuple[OpenBlocker, ...]]:
    """Every Issue's Open Blockers, judged against the whole ``collection``.

    Either side of the relationship is enough: a blocker is one the Issue names
    under ``blocked_by`` or one that names the Issue under ``blocking``, since
    nothing keeps two hand-written files in step. A blocker the collection does
    not hold is unknown, and counts as open. The answer covers every Issue at
    once, so that a caller asking about each row reads the collection only once.
    """
    issues = {issue.id: issue for issue in collection}
    named_by: defaultdict[str, set[str]] = defaultdict(set)
    for issue in issues.values():
        named_by[issue.id].update(issue.relationships.blocked_by)
        for blocked in issue.relationships.blocking:
            named_by[blocked].add(issue.id)
    return {
        identity: tuple(
            _open_blocker(blocker, issues.get(blocker))
            # The Profile's own order of identities, whichever side named them.
            for blocker in sorted(named_by[identity])
            if blocker not in issues or issues[blocker].state == "open"
        )
        for identity in issues
    }


def _open_blocker(identity: str, blocker: IssueProfile | None) -> OpenBlocker:
    """Name an Open Blocker as fully as the collection that judged it can."""
    if blocker is None:
        return OpenBlocker(id=identity)
    return OpenBlocker(id=identity, reference=blocker.reference, number=blocker.number)


def in_lifecycle(
    issue: IssueProfile,
    lifecycle: Lifecycle,
    open_blockers: Mapping[str, Sequence[OpenBlocker]],
) -> bool:
    """Tell whether the lifecycle choice lists the Issue.

    ``open_blockers`` answers for the Issue's whole collection, as
    ``collection_open_blockers`` does.
    """
    if lifecycle == "all":
        return True
    if lifecycle == "ready":
        return issue.state == "open" and not open_blockers[issue.id]
    return issue.state == lifecycle

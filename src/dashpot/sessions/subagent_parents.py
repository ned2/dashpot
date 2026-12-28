"""Trace each Sub-agent to the Sub-agent, or the session, that started it.

Parentage attributes work and explains a listing: an assigned Worker's Issue
stays active while a Sub-agent descending from it works. It never says where
a Sub-agent works, so it lifts no Cleanup blocker (ADR 0209).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Self

from pydantic import ValidationError, model_validator

from ..core.pydantic import NonEmptyString, PersistedRecord


class SubagentParent(PersistedRecord):
    """What started one Sub-agent, as its harness recorded it.

    ``parent_agent_id`` is the Sub-agent that started it, and None says the
    session itself did, at ``spawn_depth`` 1. The two must agree: anything
    else is no evidence, and a Sub-agent without evidence has an unknown
    parent, which is never read as the session (ADR 0209).
    """

    parent_agent_id: NonEmptyString | None = None
    spawn_depth: int

    @model_validator(mode="after")
    def _depth_agrees(self) -> Self:
        nested = self.parent_agent_id is not None
        if self.spawn_depth < 1 or nested != (self.spawn_depth > 1):
            raise ValueError("spawnDepth does not agree with parentAgentId")
        return self


SubagentParents = Mapping[str, SubagentParent]


def readable_parents(value: object) -> object:
    """A record's raw parents without the entries that cannot be read.

    Each entry stands alone: one that is malformed leaves its Sub-agent's
    parent unknown, for a later hook to read again, and no sibling's. A value
    that holds no entries at all leaves the record readable too, since the
    Sub-agents it lists block a Cleanup whatever started them.
    """
    if not isinstance(value, dict):
        return {}
    read = {agent: _parent(raw) for agent, raw in value.items()}
    return {agent: parent for agent, parent in read.items() if parent is not None}


def _parent(raw: object) -> SubagentParent | None:
    try:
        return SubagentParent.model_validate(raw)
    except ValidationError:
        return None


def ancestors(agent: str, parents: SubagentParents) -> tuple[str, ...]:
    """The Sub-agents above ``agent``, its parent first, as far as they are known.

    Parents that form a cycle, which only bad data can hold, end the chain
    where it would repeat.
    """
    found: list[str] = []
    parent = parents.get(agent)
    while parent is not None and parent.parent_agent_id is not None:
        above = parent.parent_agent_id
        if above == agent or above in found:
            break
        found.append(above)
        parent = parents.get(above)
    return tuple(found)


def _reaches_session(chain: Sequence[str], parents: SubagentParents) -> bool:
    """Whether ``chain``, a Sub-agent then its ancestors, ends at the session's own.

    The last one's entry can be missing. The one below it, at depth 2, then
    still says that the session started it.
    """
    top = parents.get(chain[-1])
    if top is not None:
        return top.parent_agent_id is None
    below = parents.get(chain[-2]) if len(chain) > 1 else None
    return below is not None and below.spawn_depth == 2


def parents_of_listed(
    agents: Iterable[str], parents: SubagentParents
) -> dict[str, SubagentParent]:
    """The entries of ``parents`` that trace a listed Sub-agent, and no other.

    A parent can stop before the Sub-agent it started, so the entry of each
    one above a listed Sub-agent is kept though it is listed no more.
    """
    needed = {one for agent in agents for one in (agent, *ancestors(agent, parents))}
    return {agent: parents[agent] for agent in sorted(needed) if agent in parents}


@dataclass(frozen=True, slots=True)
class WorkerGroups:
    """A session's listed Sub-agents, by the assigned Worker each works for.

    ``under`` holds the listed Sub-agents of each Worker that has any, each
    under the nearest Worker above it. ``sessions_own`` descend from no
    assigned Worker, and ``unknown`` cannot be traced to the session, so a
    Worker may have started them. A listed Worker is in none of the three.
    """

    under: Mapping[str, tuple[str, ...]]
    sessions_own: tuple[str, ...]
    unknown: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SubagentLineage:
    """The Sub-agents one listing holds as working, and what is known to have started each."""

    agents: frozenset[str] = frozenset()
    parents: SubagentParents = field(default_factory=dict)

    def descendants(self, agent: str) -> frozenset[str]:
        """The listed Sub-agents that descend from ``agent``, at any depth."""
        return frozenset(
            listed
            for listed in self.agents
            if listed != agent and agent in ancestors(listed, self.parents)
        )

    def by_worker(self, workers: Collection[str]) -> WorkerGroups:
        """Group the listed Sub-agents that are not themselves among ``workers``."""
        under: dict[str, list[str]] = {}
        sessions_own: list[str] = []
        unknown: list[str] = []
        for agent in sorted(self.agents.difference(workers)):
            above = ancestors(agent, self.parents)
            nearest = next((one for one in above if one in workers), None)
            if nearest is not None:
                under.setdefault(nearest, []).append(agent)
                continue
            traced = _reaches_session((agent, *above), self.parents)
            (sessions_own if traced else unknown).append(agent)
        return WorkerGroups(
            {worker: tuple(agents) for worker, agents in under.items()},
            tuple(sessions_own),
            tuple(unknown),
        )


NO_SUBAGENTS = SubagentLineage()

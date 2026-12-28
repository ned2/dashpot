---
status: accepted
date: 2026-12-29
---

# Count a Worker's own Sub-agents as its Issue's activity

[ADR 0096](0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md)
counts an assigned Worker toward its Issue only while its Lead's hook records
list the Worker itself. A Claude Code Worker that waits on a Sub-agent of its
own is not listed: Claude Code reports a `SubagentStop` when the wait begins
([ADR 0188](0188-leave-a-claude-code-sub-agent-unlisted-while-it-waits-on-its-own-background-work.md)).
So an Issue read idle for as long as its Worker's reviewer worked, although
the reviewer was listed the whole time
([#477](https://github.com/ned2/dashpot/issues/477)). Dashpot recorded no
parent for a Sub-agent, so it could not tell the reviewer was the Worker's.

[#474](https://github.com/ned2/dashpot/issues/474) measured where a parent can
be read, on Claude Code 2.1.358
([reference](../agent-harness-server-client-reference.md#sub-agent-placement-and-parentage-at-21358)):

- No hook payload names a Sub-agent's parent.
- Claude Code writes `subagents/agent-<agent_id>.meta.json` in the directory
  named for the session beside its transcript. A Sub-agent another one started
  has that one's `agent_id` as `parentAgentId`, and a `spawnDepth` of 2 or
  more. One the session itself started has a `spawnDepth` of 1 and no
  `parentAgentId`.
- No first `SubagentStart` found the file. Every later hook that named the
  Sub-agent did.
- What it says of the parent did not change when the Sub-agent was resumed,
  stopped or killed.

## Decision

**An assigned Worker's Issue is active while the Worker, or any Sub-agent
descending from it, is listed as working.** The maintainer decided on
2026-12-28 that descendants count, at any depth. A descendant is judged by
ADR 0096's rule for the Worker itself: the same freshest record of the run's
own Host Process, giving `running`, `unknown` or nothing. A Worker with
neither itself nor a descendant listed still shows nothing.

`dashpot work assign` follows the same rule, so a Lead can assign a Worker
that is waiting on a Sub-agent it started.

### Where a parent comes from

**Claude Code: its metadata file, read by the hook publisher.** On each hook
event of a session, the publisher asks for the parent of each Sub-agent the
session's records list, and of each one above them, that no record holds yet.
It reads at most one file of at most 64 KiB for each, before it takes any
store's lock. The parent is kept in the hook record's `subagentParents` and
never read again.

It reads at the hooks rather than on observation because:

- a parent first matters when the Worker leaves the listing, which is itself
  a hook event, by which time the file of a Sub-agent the Worker has started
  and is waiting on exists;
- observation then needs no transcript path, which no record holds, and the
  dashboard's refresh opens no file outside Dashpot's own stores;
- a parent once learned outlasts the file and a change of the transcript's
  directory, as when the session enters another Worktree.

The cost is a delay: a Sub-agent has an unknown parent from its start until
the session's next hook event.

**Codex and OpenCode: unknown.** No hook that Dashpot receives from Codex
carries a parent; only its app server's `thread/read` reports one. The
OpenCode plugin publishes each descendant as its root's Sub-agent
([ADR 0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)),
without its immediate parent. This decision adds no hook subscription and
changes no plugin, so on both an Issue is active only while its Worker is
listed, as before.

### Why the file is within the observation scope

[ADR 0161](0161-observe-a-codex-sub-agents-follow-up-turn-from-the-call-that-starts-it.md)
and ADR 0188 rejected reading a transcript: it is the harness's private record
of the conversation, in a format that can change in any release. This file is
unpublished too, but it is not the conversation. It holds a few facts about
one launch, and two of them, `parentAgentId` and `spawnDepth`, are identity
and structure of the kind hooks already publish. Dashpot takes those two
alone. `description` is task text: it is never stored, logged or shown, and
nothing else in the file is used either. The transcript itself is never
opened.

That leaves the format, so the file is trusted only in the shape that was
measured. **If its shape changes, parents read unknown**, and an Issue's
activity falls back to its Worker alone. No hook fails and no work is hidden
from Cleanup.

### Unknown is not none

A missing, unreadable, oversized or misshapen file is an **unknown parent**. So
is a `spawnDepth` that disagrees with `parentAgentId`. A `spawnDepth` of 2 is
enough to trace that Sub-agent to the session, though its parent's own file
was never read; the parent itself, if listed, stays unknown. An unknown parent is
never read as "the session started it", and Dashpot says how many such
Sub-agents there are wherever it groups them. The publisher asks again at the
session's next event.

The path is built from a payload, so it must stay in the session's own
`subagents/` directory. The transcript path must be absolute and named for the
session, and an identity that holds a separator, `..`, or any other character
no harness uses in one reads nothing. A symbolic link, FIFO or device in the
file's place is not read.

### A parent outlives its own listing

A record keeps the parent of each Sub-agent it lists, and of every one above
it, listed or not. It drops an entry once nothing listed descends from it. So
the reviewer still leads to its Worker after the Worker stops, after a
Sub-agent between them stops, and after `forget-subagents --agent` names either
([ADR 0207](0207-let-a-person-forget-named-sub-agents-of-any-session.md)).

The parents go wherever the listing goes: through a compaction's `SessionStart`
([ADR 0097](0097-carry-a-live-sessions-sub-agents-through-its-own-session-start.md)),
into an ended record that keeps its listing
([ADR 0095](0095-keep-an-ended-sessions-sub-agents-listed-until-they-stop.md)),
to another Worktree's store on a relocation, and to the session that a
Conversation Switch starts
([ADR 0101](0101-move-a-conversation-switchs-sub-agents-to-the-session-that-runs-them.md)).
A parent not learned before the switch stays unknown, since the next session's
directory is a different one. A cycle in bad data ends the chain, and reaches
no Worker outside it.

### Parentage explains and attributes, and never decides a Cleanup

[ADR 0066](0066-block-worktree-removal-while-a-sub-agent-is-working.md)
stands. Every listed Sub-agent blocks removal of every Worktree of its
Repository, whatever started it. A parent changes neither the blocker's set
of agents, nor what a Sub-agent Override must name, nor whether a preview is
stale. A Sub-agent's parent says nothing of where it works, so a parent never
makes a Worktree easier to remove.

What a parent changes is the text. The `sub-agent` blocker puts each listed
Sub-agent under the nearest assigned Worker above it, so each is counted once:

- "a Worker assigned to example/project#436 and 2 of its sub-agents";
- "2 sub-agents of a Worker assigned to example/project#436 that is not itself
  listed";
- those the session started, or that descend from none of its Workers, as
  assigned to no Issue;
- those of unknown parentage as such, since a Worker may have started them.

An Issue's activity does not divide them. Where a Worker's descendant is
itself an assigned Worker, whatever descends from the second keeps both Issues
active. `dashpot work show` explains that activity, so its line for each
Worker counts every descendant, those of a nested Worker for both. The
Sub-agents under no Worker follow, worded as above.

### What is published

Each assigned Worker on an Agent Run gains `listed`, whether it is listed
itself, and `descendants`, how many listed Sub-agents descend from it. #444
and #473 can use both. Neither this decision nor its fields add a
Sessions-pane row. In a `sub-agent` blocker's `listing`, a Worker gains
`listed` and `subAgents`, and the listing gains `unknownParentage`.

## Alternatives considered

- **Read the file on observation.** The record would have to hold the
  transcript's path, and each dashboard refresh would open one file for each
  unresolved Sub-agent. A file removed with its transcript would take the
  parent with it.
- **Keep parentage as Issue activity's own record, in the Work Store.** An
  assignment is what a Lead declared; a parent is observed. It would also be
  lost for a Sub-agent whose Worker is assigned later.
- **Read a missing parent as the session's own Sub-agent.** Before the file is
  written, and on Codex and OpenCode, that would state something untrue of
  every reviewer.
- **Let a known parent narrow the Cleanup blocker** to the Worker's declared
  Worktree. ADR 0066 and #474 rule it out: a Sub-agent can work anywhere, and
  its declared Worktree is a statement and not evidence.
- **Count only a Worker's direct Sub-agents.** A reviewer that starts helpers
  waits as its Worker does, so the Issue would read idle again one level down.

## Consequences

- An Issue stays active through its Worker's review. A Claude Code Worker that
  waits on a background command or a monitor is still unlisted with nothing
  below it, so its Issue still reads idle: ADR 0188's gap stands there.
- A descendant that never reports its stop keeps the Issue active, as such a
  Worker does. The ways out are the same, `work unassign` and
  `forget-subagents --agent`.
- [ADR 0206](0206-warn-of-an-assigned-worker-not-listed-as-working-beside-the-worktree-it-was-sent-to.md)'s
  warning still shows for a Worker that is not listed itself, with or without
  descendants.
- `subagentParents` is an additive field, so the record's version is unchanged.
  An older Dashpot ignores it, and an older publisher that rewrites the record
  drops it until a newer one's next event reads the parents again. A record
  without it, or an entry in it that cannot be read, gives an unknown parent.
- Agent teams, forks and workflow agents were not measured. If they write no
  such file, or another shape, their parents are unknown.

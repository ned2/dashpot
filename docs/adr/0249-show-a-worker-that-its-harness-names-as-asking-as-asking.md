---
status: accepted
date: 2026-12-30
---

# Show a Worker that its harness names as asking as asking

When a Worker waits on a permission ask, its Lead reads `asking`
([ADR 0219](0219-show-an-opencode-session-waiting-on-a-permission-ask-as-asking.md)),
but the Worker and its Issue read `running`. With several Workers at work,
nothing says which Issue is stuck until someone answers
([#926](https://github.com/ned2/dashpot/issues/926)).

For OpenCode the answer is already stored. The Lead's hook record keeps each
open ask with the Sub-agent that made it. A Worker's state, though, was only
whether that record lists it
([ADR 0096](0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md)).

## Decision

**An assigned Worker reads `asking` while an open ask in its Lead's hook
record names it, or a Sub-agent known to descend from it.** It applies where
the Worker would otherwise read `running`: the ask comes from the same
freshest record of the run's own live Host Process. A Worker that would read
`unknown`, or nothing, still does.

- **Who asks must be named.** Claude Code's mod reports one ask for the whole
  session and not whose it is
  ([ADR 0223](0223-show-a-claude-code-session-at-a-permission-prompt-as-asking-by-a-mod.md)),
  and Dashpot observes no ask of Codex's. Their Workers go on reading
  `running`, whatever their Lead reads.
- **An ask of a Sub-agent whose parent is unknown shows on the Lead alone.**
  OpenCode's plugin does not say what started a Sub-agent, so an ask of a
  Worker's own reviewer is one of these today. A known descendant's ask counts
  as its work does
  ([ADR 0209](0209-count-a-workers-own-sub-agents-as-its-issues-activity.md)).
  Dashpot does not yet take both who asks and what started it from any harness.
- **An ask of the Lead's own turn counts for no Worker.**

`AssignedWorker` gains `askedAt`: when the oldest open ask that holds the
Worker `asking` was first published, and `null` in every other state. It can
be later than its Lead's `askedAt`, which counts every ask of the session.

An asking Worker counts toward its Issue as a running one does. ADR 0219's
order holds, so the Issue's `◈` cell reads `▲` even while another Worker on it
runs. `dashpot work show` adds `asking a person for permission since` and the
time to the Worker's line. `dashpot work assign` accepts a Worker that is
already asking.

Nothing new is stored, and no plugin changes.

## Alternatives considered

- **Read every Worker of an asking Claude Code Lead as `asking`, or as
  `unknown`.** The first would point a person at Issues that are not stuck.
  The second would hide that a listed Worker is known to be at work.
  How the Sessions pane says that such a Worker's asks are unknown is
  [#444](https://github.com/ned2/dashpot/issues/444)'s.
- **Count an ask of unknown parentage for every Worker, or for the only one.**
  An unknown parent is never read as a known one (ADR 0209).
- **Leave the ask in `state` alone, with no time.** A reader would have to use
  the Lead's `askedAt`, which may be another asker's.

## Consequences

- `running` for a Claude Code or Codex Worker does not say that it waits for
  nobody. The Lead's own row says so for Claude Code, and nothing does for
  Codex.
- A reader of `dashpot --json` that takes a Worker's `state` for one of
  `running` and `unknown` meets a third value.
- Amends ADR 0096, whose Worker was only `running` or `unknown`, and ADR 0219,
  whose asking Worker's Issue read `running`.

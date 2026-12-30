---
status: amended
date: 2026-12-29
amended-by: 0223-show-a-claude-code-session-at-a-permission-prompt-as-asking-by-a-mod.md, 0249-show-a-worker-that-its-harness-names-as-asking-as-asking.md
---

# Show an OpenCode session waiting on a permission ask as asking

An OpenCode tool that needs permission waits until a person answers. Dashpot
read such a session as `running`, so one that would do nothing more without
its person looked like one hard at work
([#527](https://github.com/ned2/dashpot/issues/527)).

A
[run on OpenCode 2.6.7](../agent-harness-server-client-reference.md#permission-asks-at-267)
measured what a plugin is told:

- `permission.asked` when an ask opens, and `permission.replied` when it is
  answered, naming the same ask. Neither carries the durable sequence that
  OpenCode gives a session's own events.
- An ask can end with no `permission.replied`. An interruption and a deletion
  publish none, nor does a killed service. A rejection answers one ask and
  interrupts the execution, which silently ends the session's others.
- In each of those cases the execution that asked ended too, or its service
  exited.
- A Sub-agent's ask stays open while its root's own turn ends or is
  interrupted. Only the Sub-agent's own answer or end is the end of it.

## Decision

**A session with a permission ask open reads `asking`, a lifecycle state
beside `running` and `waiting`.** It covers OpenCode only. A Claude Code or
Codex session at a permission prompt goes on reading `running`: no reliable
signal of the answer is in use for either yet. For Claude Code,
[#531](https://github.com/ned2/dashpot/issues/531) tracks finding one.

### How it is shown

- Its Glyph is `▲`, in the colour that asks for attention. Its shape alone
  tells it from `●` running and `◐` waiting.
- It ranks first: the liveliest state wins an activity column, and `asking`
  comes before `running`, `waiting`, orphaned and `unknown`. An asking session
  is as much at work as a running one, and it is the one a person can unblock.
  The Sessions pane sorts by the same order.
- `ACTIVITY` reads `asking 5m`, counted from when the oldest ask still open
  was first published. `dashpot --json` gives that time as `askedAt`, which is
  `null` in every other state. `turnStartedAt` keeps its meaning.
- Several asks read as one `asking`, until none is open.

### What ends an ask

An ask ends at the first of these:

1. **Its answer**, whatever it is.
2. **The next boundary of the execution that asked**: that session's execution
   starting, succeeding, failing or being interrupted, or the session being
   deleted. A root's boundary ends the root's own asks and no Sub-agent's.
3. **A Sub-agent no longer being listed as working**, for that Sub-agent's
   asks, whichever way it left the list.
4. **Another Host Process taking the session over**, for the session's own
   asks. A Sub-agent that another live server runs keeps its own. The service
   that restarts holds none of the asks its predecessor had, so neither
   [ADR 0218](0218-catch-up-on-the-turns-opencode-is-running-when-the-plugin-loads.md)'s
   catch-up nor its absence leaves one showing.

So an ask whose answer never arrives ends at the next boundary, and the
session falls back to `running` or `waiting`. A move is no boundary: an open
ask goes with the session, to another Project too. The run did not move a
session with an ask open; a move is one of the events inside an execution
([ADR 0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)).

An answer also ends the ask of a session that reads `unknown` because no
plugin instance observed it. The session goes on reading `unknown`, and its
next event does not bring the ask back.

A Sub-agent's ask counts on its root, as its other activity does
([ADR 0016](0016-hold-a-session-running-while-its-sub-agents-work.md)). The
root therefore reads `asking` past the end of its own turn, for as long as the
Sub-agent waits. The ask also lists a Sub-agent whose start was missed.

### What is stored

**The hook record goes on storing the state it would have without the ask, and
keeps the open asks beside it**, in `permissionAsks`: for each, its id, when it
was first published, and the Sub-agent that asks, if one does. The field is
absent while none is open. The state a person reads is derived from the two.

- When the last ask ends, the state below it is already right. Nothing has to
  remember what to go back to.
- The record of an asking session says `running` underneath, since a turn or a
  Sub-agent is always waiting on the ask. That holds after a move to another
  Project too, where a session otherwise arrives `waiting`. So a catch-up
  leaves that record alone, as it does any running one.
- A Dashpot from before this one reads the record as `running`, as it did. It
  keeps the field it does not know. It would have refused a record whose state
  was `asking`, and shown no session at all.

### What the plugin publishes

The plugin publishes both events, in its queue for the root, so they keep their
place among the session's others. They change nothing in the Publisher Record,
since they have no sequence to compare.

- **An ask no tool made is not published.** A client can open one over HTTP in
  an idle session. It names no `source`, no turn waits on it, and no boundary
  would end it.
- **An answer is not dropped for want of room.** The queue for a root refuses
  an event beyond its 16th, since the session's next publication corrects its
  state. Nothing but the answer ends one ask of several, and an `always` can
  answer many at once. So the queue takes every answer, and publishes one
  again when the helper does not acknowledge it.
- **An answer that reaches no instance is made up for.** `opencode reload`
  cancels every ask as it takes the plugins down, so a cancellation can miss
  an instance, as one did in the run's service stop, and in an earlier trial a
  reload's missed them all. So when an instance is set up, it asks OpenCode, in
  process, which of the asks known at its location are still open. It
  publishes the others as answered, and all of them when OpenCode does not
  say, since a reload leaves none open. Observation itself still asks the
  service nothing.

### Questions are left out

OpenCode's `question` tool also waits for a person. It publishes forms
(`form.created`, `form.replied`, `form.cancelled`), not permission events, so
it would be a second set of events to follow, and #527 asked for permission
asks alone. A session with a question open still reads `running`.

## Alternatives considered

- **Store `asking` as the record's state.** Every write that ends an ask would
  need to know what was underneath, and an older Dashpot would refuse the
  record.
- **Count the asks.** A repeated or lost event would leave the count wrong for
  good. Asks have ids.
- **End every ask at the root's boundary.** It is simpler, and hides a
  Sub-agent's ask just when its root has nothing else to show.
- **Ask the service what is open when observing.** Its permission API answers
  exactly, but observation reads what sessions publish and never queries a
  harness's service.
- **Rank `asking` below `running`.** A Worktree with one session at work and
  one stuck would then hide the stuck one.

## Consequences

- Each ask and each answer costs one run of the helper, and an answer the
  helper does not acknowledge costs two. OpenCode does not wait for them, but a
  shell the session starts just after an answer does. While a helper hangs, the
  answers ahead of a turn's end delay its publication.
- A Worker's Issue still reads `running` while the Worker asks: a Worker's
  state is only whether it is listed. The Lead's own row reads `asking`.
  Counting the Workers that wait on a person is
  [#444](https://github.com/ned2/dashpot/issues/444)'s.
- After a reload that leaves no plugin instance running for a moment, a root
  whose own turn is over and whose Sub-agent works on reads `unknown` until
  its next event, as before. Its cancelled ask does not show.
- Amends [ADR 0006](0006-observe-agent-activity-at-turn-boundaries.md): for
  OpenCode, a permission ask and its answer are observed inside a turn. An
  ask waits for a person, so the cost per tool call that ADR measured does not
  arise.
- Amends [ADR 0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md):
  the plugin publishes two events that carry no durable sequence.
- [ADR 0223](0223-show-a-claude-code-session-at-a-permission-prompt-as-asking-by-a-mod.md)
  gives Claude Code the state too, by a mod that does not say who asks, so a
  session's own boundary leaves its ask open there while a Sub-agent is listed.
- [ADR 0249](0249-show-a-worker-that-its-harness-names-as-asking-as-asking.md)
  shows an asking Worker, and so its Issue, as `asking` too, which replaces the
  consequence above that they read `running`.

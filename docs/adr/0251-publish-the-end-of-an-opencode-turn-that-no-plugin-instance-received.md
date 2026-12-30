---
status: accepted
date: 2026-12-30
---

# Publish the end of an OpenCode turn that no plugin instance received

`opencode reload` can clean up every instance of Dashpot's plugin before it
sets the next one up. The last cleanup waits up to a second for publications
under way, and marks the running sessions unobserved only if no instance was
set up in that time
([ADR 0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)).
A turn that ended in between, with nothing marked, was never published as
ended ([#936](https://github.com/ned2/dashpot/issues/936), reproduced with the
suite's fake server, not on OpenCode):

- **A root's turn** read running until the session's next turn ended or the
  server exited.
- **A Sub-agent's turn** stayed listed as working, past its root's next turn
  too, and so blocked Cleanup of the Repository's other Worktrees.

The next instance looked only for turns still running
([ADR 0218](0218-catch-up-on-the-turns-opencode-is-running-when-the-plugin-loads.md)).

## What OpenCode records

By the source of OpenCode 2.7.0, not measured:

- `time.busy` is set by `session.execution.started`, and `time.idle` by
  `succeeded`, `failed` and `interrupted`, each in the transaction that stores
  the event. An execution's end is never recorded as earlier than its start,
  unless the clock was set back. An interruption by the server's own shutdown
  sets neither, since the next server resumes that turn.
- While a later turn runs, `time.idle` still holds the end of the one before.
  So an end alone says nothing: `time.busy` must name the known turn or a later
  one, and `time.idle` must not be before it.
- **A running turn can still read as over.** A turn that starts within the
  millisecond recorded as the last one's end has `busy` equal to `idle`, or one
  before it, and a clock set back does the same for longer. The times are also
  those of every server on the same data, so a later turn of another server can
  be over while this one's goes on.
- `ctx.session.wait` answers from the server's own memory, once it runs nothing
  for the session, and only after the end is stored.
- Reverting a session to an earlier message can take its last end, and so both
  times, back to before a turn that is known.

## Decision

**When an instance of the plugin loads, it publishes the end of each turn
known to have started whose end was not received, if OpenCode says that the
turn is over.** A turn wrongly published as ended would let Cleanup remove a
Worktree in use, so wherever the evidence is unclear the turn is left running.

### Which turns

The plugin's instances share each session's latest execution. They now also
keep whether the last thing known of it is its start. For each such session, a
root or a child, at any location, all of these must hold:

- its recorded times name an execution as late as the known one, and an end not
  before it;
- `wait` then answers within three seconds, without an error;
- read again after that, its times still say so;
- no instance received an event of its executions meanwhile, and one is still
  loaded.

A location need not be set up again for its sessions' turns to be ended. A
turn still running costs one read of its session at each load, and no `wait`.
No shell waits for these checks.

A last cleanup that does mark the running sessions forgets the turns it knew,
as before, so nothing is published as ended after it: those sessions read
unknown until their next event, or until ADR 0218's catch-up.

### What is published

A new kind of request to the helper, `ended`, names the session and its root.
Like ADR 0218's `busy`, it carries no event and no sequence, since none was
received, and the Publisher Record does not change. The helper writes what it
writes for a received end, `Stop` for a root and `SubagentStop` for a child,
however the turn ended, and only where the record still has that turn running
on this Host Process:

- a root's record says it is running there;
- a child is listed there as this Host Process's Sub-agent. That may be under a
  root another Host Process runs, which it leaves that one's
  ([ADR 0107](0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md));
- the record is not marked unobserved. The first publication after a mark
  forgets every Sub-agent this Host Process runs, and one may be working. The
  session's next event settles it, as before. A mark made while the end is being
  written makes it forget none either.

It goes to the location where the root was last known, even if that is in doubt
([ADR 0244](0244-publish-the-move-of-an-opencode-session-that-no-plugin-instance-received.md)).
The record is there, and nothing was learned of a move. So a session that also
moved in that time reads waiting where it was, until its next event publishes
the move, as ADR 0244 has it for any session that is not running.

### An end that is also received

- One received before the last check settles its turn itself, and nothing is
  published in its place.
- One received later is dropped, as a start is that catch-up has published. If
  the helper did not write the missed end, it is published.

A missed end is always admitted to its root's queue, and is published once more
if the helper does not acknowledge it, since no later event of a Sub-agent need
come. If that fails too, or the helper rejects it, as when it cannot tell which
server called it, the turn is still known as running, and the next load tries
again.

## Alternatives considered

- **Mark the sessions unobserved** when an instance is set up during the last
  cleanup. It is smaller, but every running session would read unknown for a
  moment on each such reload, and the publication after the mark would forget
  the Sub-agents that still work.
- **Trust the recorded times alone.** They can say that a running turn is over.
- **Trust `wait` alone.** It says that this server does not run the session, and
  not that the turn's end is recorded: a turn that a shutdown cut off has none.
- **Look only when no other instance is live.** That is when an end can be
  missed, but a load that failed to ask would leave the turn running for good.
- **Publish an end event of the plugin's own making.** ADR 0218 rejects a
  made-up sequence.

## Consequences

- A turn that ends in a reload's gap reads as over once the next instance has
  loaded, and its session no longer holds a Worktree.
- What stays running, as before, until the session's next turn ends, a later
  load finds it over, or the server exits: a turn OpenCode no longer has times
  for, one whose session cannot be read, and one on a release from before
  2.2.2, which first gave `time.busy`.
- Either side may be the older one after `dashpot integrate opencode`. A helper
  from before this decision refuses the request, changes no record and
  acknowledges nothing, so the turn stays running and an end that is received is
  published. A plugin from before it never sends the request. The registry it
  leaves in a reloaded server does not say which turns were running, so the
  first reload after the upgrade ends none of them.
- Amends ADR 0090: the end of a turn that reached no live instance is no longer
  always lost until the session's next event.
- Amends ADR 0218: a load publishes the ends it finds were missed, beside the
  turns still running, and does so for Sub-agents too. Which running turns it
  catches up on is unchanged.

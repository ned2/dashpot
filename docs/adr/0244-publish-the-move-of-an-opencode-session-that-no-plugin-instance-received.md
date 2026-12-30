---
status: accepted
date: 2026-12-30
---

# Publish the move of an OpenCode session that no plugin instance received

Dashpot's OpenCode plugin remembers where each session is, and learns of a
move from the `session.moved` event. While no instance of the plugin is
loaded, as between one instance's cleanup and the next one's setup, no
instance receives that event. The plugin went on trusting what it remembered:

- a running session moved in that time was not caught up at its new location;
- its later events were published at the **old** location, until another move
  was heard or the server exited
  ([#840](https://github.com/ned2/dashpot/issues/840), reproduced with the
  suite's fake server, not on OpenCode).

Forgetting what the plugin remembers would send those events to the new
location, and says nothing to the record at the old one. Within one Git
Repository that is enough to observe the session once, since its freshest
record places it, though its Agent Run would stay behind. A Project reads only
its own Repository's records, though. After a move to another Project, the
session would be shown in both, and would go on blocking Cleanup of the
Worktree it left.

## Decision

**When a plugin instance is set up and no other is live, every location the
plugin remembers is in doubt. The plugin reads a root session's location again
before it next publishes for it, and if the root has moved, publishes that move
first.**

### When a location is in doubt

The doubt begins at setup, not at the last instance's cleanup. So it also covers
an instance set up while the last cleanup is still under way, which marks
nothing unobserved
([ADR 0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)),
and a registry left by a plugin from before this decision. An event admitted
before the last instance went is published where the session was then.

A root's doubt is settled once, for the first of these to be published:

- **its next event, or a Sub-agent's or a permission ask's**, which first reads
  the root from OpenCode;
- **the catch-up of its running turn**
  ([ADR 0218](0218-catch-up-on-the-turns-opencode-is-running-when-the-plugin-loads.md)).
  For a session that moved here in that time, the turn is caught up even when
  its start is known, since the start was published elsewhere;
- **a move that is heard**, which says where it left from. If that is not where
  the session was last known, the move before it is published first.

Everything admitted while the root was in doubt waits for that one settlement,
and the doubt ends only once the missed move has been published, or given up
after a second try. Waiting in the root's queue is not enough: a Sub-agent the
plugin did not know yet has a queue of its own, and its first event may be the
one that uncovers the move. That event also waits, for at most ten seconds, for
what its root's queue held when the plugin learned whose Sub-agent it is, so it
overtakes neither the root's earlier events nor a move heard meanwhile.

A move may also be heard after other events of a root in doubt, and before they
are published. OpenCode then already names where that move took the session, so
the earlier events go where the move says it left from.

A session that was moved away and back has not moved. Where OpenCode does not
say where the root is, no move is published: the session's events go where it
was last known, and it stays in doubt.

### What is published

A new kind of request to the helper, `moved`, names the root, where it was and
where it is. Like ADR 0218's `busy`, it carries no event and no sequence, since
none was received. The helper writes what it writes for a received move:
`SessionMoved`, then `SessionStart` in another Project's store
([ADR 0109](0109-move-an-opencode-roots-working-sub-agents-with-it-to-another-project.md)).
So a bound run follows a move within its Repository, and stays behind on a move
out of it, as for any other. It differs in three ways:

- **The Publisher Record does not change.** The session's next event is judged
  against the last one published.
- **The records order it.** It is written only if this Host Process holds the
  session's record where the session was, and never over a fresher record where
  it went. The plugin's queues and that settlement already keep that order; this
  holds should a publication ever overtake it.
- **The new record keeps the turn of the one left.** Only the session's location
  was learned. A move that is heard falls inside a turn, so it reads as running;
  a missed one may have been followed by the turn's end, or have been found long
  after it. So an idle session stays idle. One whose turn was running, or that
  held Sub-agents, is marked unobserved, since either may have ended unheard.
  The publication behind the move clears the mark and forgets the Sub-agents, as
  ADR 0090 has it, and a live Sub-agent's next event lists it again.

A move the helper does not acknowledge is published once more, as an answer to a
permission ask is, because no later event would say it.

### What else the plugin remembers

Only locations are doubted. The plugin's instances share the rest, and it is
kept:

| Shared state | Why it is kept |
| --- | --- |
| The ids of events received | An id is unique, so it never hides another event. |
| Each session's parent | It never changes, and it keeps a Sub-agent's publications behind its root's. |
| The queues, helpers and pending publications | They are work under way, which the next instance's publications wait for. |
| Each session's latest execution | The last cleanup clears it when it marks the running sessions (ADR 0218). When it marks nothing, a known start still needs no catch-up unless the session moved. |
| The permission asks | The next instance settles those that closed unheard ([ADR 0219](0219-show-an-opencode-session-waiting-on-a-permission-ask-as-asking.md)). |
| The locations published to | The next last cleanup marks what still runs there. |

## Accepted limits

- **A session that is not running** when the plugin loads stays shown where it
  was, and there alone, until its next event. An instance set up there does read
  the session back, to recover a deletion, so it could publish the move then.
  It does not: this decision is about running sessions, an idle one is still
  shown only once, and that reading covers only the first 64 roots recorded
  where an instance happens to be set up. Finding every idle session that moved
  would need the plugin to ask OpenCode about each one it remembers.
- **A root or a Sub-agent deleted in that time** is recovered as before: an
  instance set up at a location reads back the roots and Sub-agents recorded
  there (ADR 0090). That finds a root that was moved and then deleted too, since
  its record is still where it was. If no instance is set up there, the record
  stays until the server exits.
- **A permission ask of a session that moved** may be over without a sign of
  it, if no instance is set up where it was asked. It ends at the next boundary
  of the execution that asked (ADR 0219).

## Alternatives considered

- **Only clear the remembered sessions,** at the last cleanup. It is one line,
  and shows a session moved to another Project in both. It also misses an
  instance set up during that cleanup.
- **Publish a `session.moved` event of the plugin's own making.** It would need
  a sequence, and ADR 0218 rejects a made-up one.
- **Tell the old record that the session was deleted.** Its store would then
  refuse the session if it ever came back.

## Consequences

- A session moved while no instance was loaded is shown at one location only:
  the old one until the plugin learns of the move, then the new one. A session
  that was running reads unknown there for the moment between the move and the
  publication behind it.
- The first publication for each remembered root after such a time costs one
  more read of the session, of at most 500 ms.
- Either side may be the older one. A helper from before this decision refuses
  the request and changes no record, and the events that follow still go to
  the new location, so a move to another Project then shows the session in both.
  A plugin from before it never sends the request.
- Amends ADR 0090: a move is also published when no instance received it.
- Amends ADR 0218: a start already known is caught up in a session that moved
  while no instance was loaded.

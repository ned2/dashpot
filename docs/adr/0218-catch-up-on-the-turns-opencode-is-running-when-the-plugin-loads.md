---
status: amended
date: 2026-12-29
amended-by: 0244-publish-the-move-of-an-opencode-session-that-no-plugin-instance-received.md, 0251-publish-the-end-of-an-opencode-turn-that-no-plugin-instance-received.md
---

# Catch up on the turns OpenCode is running when the plugin loads

When OpenCode's shared service stops, or is killed, while a session works,
the next service resumes the cut-off turn by itself. It begins that turn
before it loads any plugin, so Dashpot's plugin never receives its
`session.execution.started`. The session's hook record goes on naming the
service that exited: the session reads unknown while it works, its Agent Run
stays an Orphaned Agent Run, and a `dashpot work start` from the resumed turn
is refused, because the record "is stale (whose process is gone)". Only the
next turn's start, after a fresh prompt, put it right
([#526](https://github.com/ned2/dashpot/issues/526)).

A
[run on OpenCode 2.6.7](../agent-harness-server-client-reference.md#a-service-restart-with-turns-running-at-267)
measured it again, after `opencode service stop` and after a SIGKILL, and
measured what a plugin can ask:

- The service lists the sessions it is running over HTTP, at
  `GET /api/session/active`. No `ctx.session` method lists them.
- `ctx.session.list` gives a location's sessions with `time.busy` and
  `time.idle`, the start and the end of each one's latest execution. A start
  with no later end is a running turn.
- `ctx.session.wait` had answered within 250 ms for every session that was not
  running, and was still pending for every one that was.

Two more facts were not measured by that run. The times are stored in the
session database, which
[every server on the same data shares](../spikes/opencode-v2-spike.md#--standalone),
so one of them may be another server's turn, or that of a server that died.
By OpenCode's source, `wait` looks only at what its own process runs, and
never starts a turn.

## Decision

**When an instance of the plugin loads, it publishes the turn its server is
already running in each root session at its location, as that turn's start
would have been published, unless the start is already known.** The maintainer
chose this over wording the refusal better.

### Which sessions

The plugin lists the sessions at its location, up to the 200 most recently
updated. A root session is caught up when all of these hold:

- its recorded times say its latest execution has not ended;
- 200 ms after the plugin asked, `wait` is still pending for it, so this server
  is running it;
- read again then, its times name the same execution, still not ended, and it
  is still at the location;
- no instance of this server has received an event of that execution, or of a
  later one, or of the session's move elsewhere.

The first and third come from OpenCode's records, the second from the
server's own memory. Neither is enough alone: the records can describe
another server's turn, and a slow answer to `wait` would look like a running
one.

A session that fails any of these is left alone, and so is a child session,
which is a Sub-agent rather than an Agent Session. So is everything on a
release from before 2.2.2, which first gave `time.busy`.

The last instance's cleanup marks the running sessions unobserved (ADR 0080),
and no event may come to clear the mark until the turn ends. So the starts
received before it no longer count as known: an instance that loads later
catches up on those turns too.

### What is published

A new kind of request to the helper, `busy`, names the session and carries no
event and no sequence, since none was received. The helper writes what it
writes for a start: `SessionStart` where the hook store names another Host
Process or none, then `UserPromptSubmit`. The Publisher Record's sequence does
not change, so the session's next event is judged against the last one
published. The helper refuses the request for a session OpenCode deleted, and
writes nothing for one that already reads running on this Host Process.

**No Agent Run is continued by it.** The run stays orphaned until the
session's own `dashpot work start`, which the resumed turn can now run: it
restarts the run on the new Host Process, as it does after a fresh prompt.
[ADR 0053](0053-continue-an-orphaned-agent-run-when-its-session-resumes.md)'s
rule, and the harnesses it applies to, are unchanged.

### Races

- The plugin subscribes to events before it asks, so a turn that ends while
  it asks reaches it as an event, and is not caught up.
- The last check and the place in the session's publication queue are taken
  in one step. An end that arrives later is published after the catch-up,
  never before it.
- The server's instances share what has been caught up. A second instance, or
  a reload that marks nothing, does not repeat it, and a start event that
  names the same execution is dropped.
- A shell waits for the catch-up as it does for other publications, within
  the same 3 seconds, so a resumed turn's first command finds its record.
- A failure in it publishes nothing and reaches neither OpenCode nor the
  events the instance receives. The session's next event corrects its state,
  as before.

## Alternatives considered

- **Leave it, and reword the refusal** to say the session must receive a fresh
  prompt to rebind. The session would still read unknown while it works, and
  a Worker resumed with nobody watching would stay unbound. It was the
  fallback had OpenCode offered no way to ask.
- **Ask `GET /api/session/active`.** It answers exactly, but the plugin would
  need the service's address and password, which it has no other use for, and a
  `--standalone` server registers neither.
- **Trust the recorded times alone.** A turn of another server on the same
  data, or of one that died, would read running here.
- **Publish a start event of the plugin's own making,** with a made-up
  sequence. The Publisher Record orders a session's events by OpenCode's
  sequence, and a wrong one could refuse the turn's real end.
- **Continue the run from the catch-up.** That is ADR 0053's rule for a
  harness whose process serves one session, which an OpenCode server does not.

## Consequences

- A turn that a restarted service resumed reads running, and can bind its
  Issue, without a person.
- A session whose permission ask the restart cancelled is caught up like any
  other. OpenCode resumes its turn with that tool aborted and no ask
  waiting, so running is what it is.
- A resumed Sub-agent is not caught up. It is not listed again until it starts
  another turn, so a root that has finished its own turn reads waiting while
  its Sub-agent finishes the resumed one.
- An idle session is published nothing, so its run stays orphaned until it is
  prompted.
- Amended by [ADR 0244](0244-publish-the-move-of-an-opencode-session-that-no-plugin-instance-received.md):
  a running session moved while no instance was loaded is caught up at its new
  location, behind its move, even where its start is known. That ADR lists the
  cases it accepts.
- Amended by [ADR 0251](0251-publish-the-end-of-an-opencode-turn-that-no-plugin-instance-received.md):
  a load also publishes the end of a known turn, a Sub-agent's too, that ended
  while no instance was loaded.
- Loading the plugin costs one listing, and one `wait` and one read for each
  session whose times say it is running a turn no instance knows of.
- Amends [ADR 0124](0124-keep-sub-agent-workers-and-qualify-root-session-workers-per-harness.md):
  the first half of OpenCode's trigger, that the plugin observes the turns a
  restarted service resumes, is met. The second is not: a pending ask still
  does not survive a restart.
- Amends [ADR 0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md),
  which recovered no running state when an instance registers, because
  OpenCode's session record did not hold it. It does since `time.busy`.

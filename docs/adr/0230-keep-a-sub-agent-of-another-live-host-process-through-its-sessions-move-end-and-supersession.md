---
status: amended
date: 2026-12-30
amended-by: 0234-read-a-sub-agent-as-unknown-where-its-records-own-host-process-is-unreadable.md
---

# Keep a Sub-agent of another live Host Process through its session's move, end and supersession

A Sub-agent stays listed while the Host Process that runs it lives, whichever
process its session's events come from
([ADR 0107](0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md)).
Three orders of events of one session in two Host Processes still forgot one
that was working ([#866](https://github.com/ned2/dashpot/issues/866)), so
Cleanup could offer a Worktree it might be working in:

1. **A move onto an older record.** A second process begins the session at one
   Worktree, then moves it to another, whose older record lists the first
   process's Sub-agent. The second process's fresher record seeded the new one,
   and what only the replaced record listed was dropped.
2. **An end that names no process.** A `SessionEnd` whose hook could name no
   process, beside a record that names none, kept only the Sub-agents whose
   process is recorded unreadably
   ([ADR 0225](0225-keep-a-sub-agent-whose-host-process-is-recorded-unreadably-listed-as-unknown.md)).
3. **A record that names no process.** A fresher ended or gone record of the
   session supersedes it
   ([ADR 0134](0134-place-a-session-by-its-freshest-current-hook-record.md)).
   Its Sub-agents were no longer listed, and observation pruned it.

In each, what is known of the session was taken to speak for a Sub-agent that
another process runs.

## Decision

**What happens to a session says nothing of a Sub-agent that another Host
Process runs.** Such a Sub-agent stays listed, tagged with its process, until
its own stop, until that process is gone, or until a person forgets it.

- **A move carries it from the record it replaces**, unless its process was
  found gone. The seed is the moving process's own fresher record, so it alone
  says which of that process's Sub-agents still work. A Sub-agent that no record
  names a process for is left to the seed too: nothing says another process
  runs it. Open permission asks are not carried, since the seed may be the
  record that took the answer.
- **An end that names no process keeps it**, readably tagged or not. The ended
  record still keeps no Sub-agent that nothing names a process for, because
  nothing but a stop could ever clear it.
- **A superseded record lists it, and nothing else.** The record still does not
  place its session or give its state, and the Sub-agents it lists as its own
  still go. This holds for any superseded record, whether or not it names a
  process.
- **Observation keeps that record and each record that supersedes it** while
  such a Sub-agent is listed. Without the second, the first would be current
  again, and the dashboard would show a session that is over. Neither adds a
  row, an Agent Run or a Cleanup blocker of its own. The next observation after
  the Sub-agent goes prunes them both.
- **Its own stop reaches it there.** A stop reaches every ended record of its
  harness that tags the Sub-agent with the stop's process, whichever process the
  record itself names. So one published under another session id after a `/clear`
  ([ADR 0101](0101-move-a-conversation-switchs-sub-agents-to-the-session-that-runs-them.md))
  clears it too. A stop whose hook could name no process clears it from each of
  the session's records that names none either.
- **A location is described by the record that speaks for the session.** Where
  the freshest record that lists a Sub-agent is a superseded one, Cleanup and
  `work show` take the session's liveness from its freshest current record, or
  from the one that says why it is over.

**An ended record that names no process is left for observation to prune** once
it lists no Sub-agent. A stop, or a person's `forget-subagents`, removed it
before. It may supersede an older record that names no process, which an end
given to no process leaves in place
([ADR 0205](0205-let-a-refused-session-end-change-nothing-and-an-accepted-one-speak-for-its-process-in-every-store.md)),
and removing it there would make that one current again. Nor does a Sub-agent's
event make such an older record the fresher one: it goes to the ended record,
where nothing but a start changes anything, or to a record that names a process.
An event that lists a Sub-agent no record lists is handled as if the ended
record had been removed: its start, its permission ask, or the follow-up call
that gives it a new turn.

## Compatibility

No field or value is new. An older Dashpot reads these records as it always
did, and prunes a superseded one at its next observation, which forgets the
Sub-agent as before. An older hook publisher beside this Dashpot's dashboard
removes an ended record that names no process at its last stop, so an older
record it superseded can be current again. A record an older Dashpot wrote is
read by the rules here.

## Considered options

- **Let nothing supersede a record that lists such a Sub-agent.** Rejected: the
  record names no process, so it would read as a session of unknown liveness
  for as long as the Sub-agent worked, and after it, though the session is over.
- **Copy the Sub-agent into the superseding record, and prune the superseded
  one.** Rejected: observation writes nothing beyond pruning, and no hook event
  need follow the exit that supersedes the record.
- **Have an end that names no process remove the session's older records that
  name none.** Rejected here: ADR 0205 leaves them, since nothing says whose
  end it is.

## Consequences

- An ended or gone record can stay on disk listing no Sub-agent, while an older
  record it supersedes lists one. `dashpot integrate <harness> --status` reports
  it as stale, as it does every ended or gone record.
- **One limit remains.** A person can remove a Worktree although Sub-agents are
  listed
  ([ADR 0112](0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md),
  [ADR 0213](0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md)).
  If that Worktree held the superseding record, the superseded one is current
  again: a session of unknown liveness that blocks Cleanup. One that names no
  process stays so after its Sub-agents go, as any such record does whose
  session's end is never published, until an event of the session replaces it.
- A Conversation Switch does not take over a Sub-agent from an ended record that
  names no process: that record does not show which process switched. It holds
  the block until the Sub-agent's stop.
- A stop whose hook could name no process still misses a record that names one,
  and, published under a new session id after a `/clear`, the ended record. The
  Sub-agent then stays listed until its process is gone or a person forgets it.
- A Sub-agent that two named processes have each started stays listed under the
  one whose stop has not come, until that process is gone.
- **Not covered:** a record whose own `sessionProcess` is malformed is read as
  naming none (ADR 0134), so a Sub-agent it lists untagged is still taken by the
  next process that is named, or dropped by a `SessionStart`. Amended by
  [ADR 0234](0234-read-a-sub-agent-as-unknown-where-its-records-own-host-process-is-unreadable.md)
  ([#891](https://github.com/ned2/dashpot/issues/891)): that Sub-agent is of an
  unknown Host Process, and neither happens.
- Amends ADR 0095, ADR 0101, ADR 0107, ADR 0134, ADR 0207 and ADR 0225 as
  above.
- Extended for [#876](https://github.com/ned2/dashpot/issues/876): a gone record
  speaks for its own Host Process alone. Where it is the freshest that lists a
  Sub-agent, Cleanup and `work show` describe the session by its freshest
  current record, if it has one, whether or not that record lists the Sub-agent.
  A fresher ended record that keeps a Sub-agent still describes the session as
  ended.
- Extended on 2026-12-30 for [#894](https://github.com/ned2/dashpot/issues/894),
  which replaces the last sentence above: an ended record speaks for its own
  Host Process alone too. So Cleanup and `work show` describe a session by its
  freshest current record wherever it has one, one of unknown liveness included.
  The way out is still worked out from every record that lists a Sub-agent, so
  the steps named for the running session clear what the ended record keeps. The
  command that forgets the Sub-agent, which the ended text offered at once, is
  now named only where the session's end would leave the Sub-agent listed.
  - Amends [ADR 0229](0229-name-a-listed-sub-agents-way-out-by-the-host-process-that-runs-it.md):
    the command carries `--agent` in one more case. Where the running session's
    record is in the global store and another process's record is in its
    Worktree's own store, that store refuses the session's end
    ([ADR 0205](0205-let-a-refused-session-end-change-nothing-and-an-accepted-one-speak-for-its-process-in-every-store.md)),
    and the plain command misses each record that lists a Sub-agent and is not
    an ended one.
  - A store keeps one record of a session, so a second process that starts and
    ends the session in the first one's Worktree leaves no current record. Its
    ended record still tags the first one's Sub-agent with its process. While
    that process is not known to be gone, or cannot be read, the text says that
    one process ended the session and that Dashpot cannot tell whether another
    still runs it. The blocker's `listing` in the JSON gains `mayRunElsewhere`.
    This holds even where the first process ended the session as well, since it
    may have begun it again before its record was replaced.
  - **Two limits remain.** A first process that ran no Sub-agent leaves nothing
    in that record, and the session reads as ended. A second process that is
    gone without a `SessionEnd` leaves the session reading as gone.
- Stated on 2026-12-31 for [#943](https://github.com/ned2/dashpot/issues/943):
  **in two rare states the steps Dashpot names take more than one round to
  clear a listing.** The Worktrees stay blocked throughout, so nothing is
  unprotected. Neither state has been seen in a real session: they were found
  among generated ones and rebuilt by hand, and the maintainer chose to
  document them rather than fix them
  ([#907](https://github.com/ned2/dashpot/issues/907)).
  - **A superseded record counts again.** An older record of an ended session,
    itself not ended, is left beside the ended one, which takes a race or a
    failed removal. The text names `dashpot work forget-subagents`. That
    removes the ended record, the older one is current again, and the blocker
    still lists its Sub-agent, now of a session that reads live or of unknown
    liveness. Where the older record names the session's own client, ending
    that client then clears the listing. Where it names the managed Codex
    daemon or no process, ending the session is not sure to, and the command
    with `--agent` for each Sub-agent does. That form also clears it at once if
    used first. After it, the older record still holds an `agent-session`
    blocker at its Worktree until the process it names is gone or an event of
    the session replaces it.
  - **The session's own record names no Host Process**, as where Dashpot could
    not observe it. The text says to end the session, and may name no command,
    but the end can leave the Sub-agent listed: in the ended record, where the
    managed Codex daemon publishes the end, or in an older record that the end
    does not take with it. Where the text then names the command, that clears
    the listing. Where it still says to end the session, the command with
    `--agent` does.

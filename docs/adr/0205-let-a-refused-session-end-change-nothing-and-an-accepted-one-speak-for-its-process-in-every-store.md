---
status: accepted
date: 2026-12-28
---

# Let a refused session end change nothing, and an accepted one speak for its process in every store

[ADR 0132](0132-refuse-a-session-end-only-on-another-named-host-process.md)
says when a hook store refuses a session's `SessionEnd`: when its record of the
session names another Host Process, or is newer than the end. Two things around
that rule did not follow it.

- **A refused end still ended Issue work**
  ([#507](https://github.com/ned2/dashpot/issues/507)). The publisher
  reconciled the Work Store before the store decided. A stale end stopped the
  Agent Run of a session that was still working, dropped its Issue Binding,
  removed its records in other stores, and could start a settler. The Event Log
  then showed a run ended by an end that had left no state.
- **An accepted end did not reach every record it spoke for**
  ([#594](https://github.com/ned2/dashpot/issues/594)). A store accepts an end
  when only one of the end and its record names a Host Process.
  [ADR 0069](0069-remove-an-ended-sessions-records-from-every-store-of-its-repository.md)'s
  removal in the Repository's other stores still needed both named. After one
  failed ancestry probe, a record that a Codex daemon's session had left at
  another Worktree read live until the daemon exited, and a record naming no
  process read `unknown` and was never pruned.

## Decision

**A refused end changes nothing.** It stops and continues no Agent Run, removes
no record in any store, and starts no settler. Its hook reports `unchanged`
with no Issue and no state, under the `hook.outcome` keys that
[ADR 0064](0064-publish-runtime-events-under-their-event-log-field-names.md)
publishes.

- **The publisher asks first.** Before it reconciles anything, it asks the
  store the end is written to whether it would refuse the end. That question
  and the write use one rule in one function. Asking takes no lock and writes
  nothing.
- **The write still decides**, under its lock. When it refuses an end the check
  let through, no settler starts, no other store changes, and the outcome is a
  refused end's. Only a replaced worker's end, below, goes on as decided before
  the write.
- **A record that cannot be read refuses nothing**, as in
  [ADR 0134](0134-place-a-session-by-its-freshest-current-hook-record.md). The
  run ends, and the write then fails the hook, as before.
- **A replacement's end is not a refused one.** Under
  [ADR 0075](0075-end-an-orphaned-run-at-its-replacements-session-end.md), a
  replaced Claude Code worker's end can be its first hook at the Worktree
  holding its orphaned run. The store refuses it for the record the killed
  worker left there. When that record's process is proved gone and the end
  continues such a run, it takes effect as before, although the store kept
  nothing of it. That holds even when the gone process's record is the newer.
  An end refused for the record of a process still running, or not proved gone,
  continues nothing. Neither does one refused as stale by a newer record of its
  own process, or by one that names none.

**An accepted end speaks for the process its store gave it to**, in every other
store of the Repository. That is the process the end names, or else the one the
store's record named. Of the session's records there that are not newer than the
end:

- one naming that process is removed;
- one naming no Host Process is removed;
- one naming another Host Process is kept. So is any that names one, when
  neither the end nor its store's record did.

ADR 0069's other guards are unchanged.

**No working sub-agent goes with a record the end removes.** An end given to a
Host Process first keeps the sub-agents those records list, in the ended record
[ADR 0095](0095-keep-an-ended-sessions-sub-agents-listed-until-they-stop.md)
describes, except those whose own process is gone. A record is removed only
once every sub-agent it lists is accounted for so. An end given to no process
keeps none, and neither does a replaced worker's, so each leaves a record that
lists some where it is.

## Considered options

- **Correct only the outcome's wording.** Rejected: a session still working
  would go on losing its Issue Binding to a stale end.
- **Reconcile the Work Store while the write holds its lock.** This leaves no
  window between the check and the write. Rejected: the reconciliation probes
  processes and takes Work Store locks, all of which would then hold up every
  other hook of the session.
- **Reconcile after the write.** Rejected: a relocation's target hook must see
  either the old client or the run its end preserved
  ([ADR 0029](0029-preserve-agent-runs-through-declared-codex-relocation.md)).
- **Remove a record whatever sub-agents it lists.** Rejected: a failed probe
  can leave it the only one listing a sub-agent still working, whose Cleanup
  blocker would lift.
- **Let any end that continues a run take effect.** Rejected: the store may
  refuse it for the record of a third process that runs the session now, whose
  work it would end.

## Consequences

- **A run can still end just before its end is refused.** That takes another
  hook's event stored between the check and the write, with only the
  reconciliation and the publisher's process probes between them. The outcome
  then says `unchanged`, although the run has ended. Only a run that the ending
  process owns, or that names no process, and that started before the end is
  exposed. One that the other hook continued or moved in time is kept, since
  the Work Store ends a run only if it is unchanged. A Codex session is left its
  Ended-Run Notice
  ([ADR 0176](0176-tell-a-resumed-codex-session-that-its-agent-run-ended.md)).
  A run that a settler would have ended is kept, but one the end continued
  first now names the ending process.
  In the opposite order, where only the write accepts the end, the run is kept.
- **A refused end can leave a run orphaned** that it used to stop: one the
  ending process owned, where the store it ended in still held a record of
  another process, or a newer one of its own. `dashpot work stop --session`
  ends it. Keeping a finished run is the safer mistake.
- ADR 0132's trade now reaches the other stores. A foreign end whose own probe
  failed, accepted as the session's process's, also removes that process's
  older records elsewhere, until the session's next event writes one.
- **A foreign end can also remove a live session's record that names no
  process**, which nothing ties to either. That needs a store holding no record
  of the session, or one that accepts the end, and lifts the `agent-session`
  Cleanup blocker until the session's next event. Leaving such a record would
  list an ended session that nothing prunes.
- A sub-agent whose start or stop a failed probe hid may stay listed by an
  older record, and so be kept by the end, until its Host Process exits. That
  errs toward blocking a Cleanup.
- An accepted end that names no process still leaves a run recording one, as
  ADR 0132 does. Only hook records take the process its store gave it.
- Amends [ADR 0015](0015-reconcile-the-agent-run-at-session-end.md), whose run
  ends only at an end its store accepts; ADR 0069, whose removal no longer needs
  both processes observed; ADR 0095, whose ended record also keeps the
  sub-agents of the records its end removes elsewhere; and ADR 0132, whose
  Consequences left the Work Store and ADR 0069 as they were.

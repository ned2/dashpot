---
status: amended
date: 2026-12-29
amended-by: 0230-keep-a-sub-agent-of-another-live-host-process-through-its-sessions-move-end-and-supersession.md, 0234-read-a-sub-agent-as-unknown-where-its-records-own-host-process-is-unreadable.md, 0262-read-every-sub-agent-as-unknown-where-its-records-host-process-tags-are-unreadable.md
---

# Keep a Sub-agent whose Host Process is recorded unreadably listed as unknown

A hook record tags a Sub-agent that another Host Process runs with that
process, in `subagentProcesses`
([ADR 0107](0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md)).
An entry there can be malformed, such as one with a PID no process can have.
A scan read it as an unknown Host Process, which is not proved gone, and kept
the Sub-agent listed. The hook publisher took it as the session's own and wrote
it back untagged, which
[ADR 0134](0134-place-a-session-by-its-freshest-current-hook-record.md)
recorded as a deliberate divergence. So the next event of any process claimed
the Sub-agent, which was then unlisted when that process exited, and a
`SessionStart` from another process, or naming none, dropped it at once
([#595](https://github.com/ned2/dashpot/issues/595)). Either way Dashpot forgot
a Sub-agent that might still be working, and Cleanup could offer its Worktree.

One value, "no process", stood for two facts: a record that names no Host
Process, and one that names a process nobody can read.

## Decision

**A Sub-agent whose recorded Host Process is unreadable stays listed as
unknown, in the publisher as in the scan.** `subagent_hosts` in
[`hook_records.py`](../../src/dashpot/sessions/hook_records.py) answers for each
listed Sub-agent with one of three values: the process a record names,
`"unreadable"` for its own malformed entry, or none where no record names one.

- **It is persisted as `null`.** The store writes `"<agent>": null` in
  `subagentProcesses`. It does not copy back the value it could not read.
- **No event claims or drops it.** It is carried, still unknown, through every
  event: a `SessionStart` or a `SessionEnd`, one from any process, and one that
  names none. So too when the session moves to another store, including to one
  whose record lists it while the fresher record the move is seeded from does
  not.
- **A `SessionEnd` that names no process, beside a record that names none,
  keeps it** in an ended record, though it keeps no other Sub-agent. The
  store wrote no ended record that named no process before. Such a record supersedes only older records
  that name none either: it says nothing of a process another record names,
  which may still run the session and its Sub-agents. For the same reason it
  takes no Sub-agent's event, or ask, while another record that is not ended
  names a process.
- **Its own `SubagentStop` removes it**, or the `StopFailure` that ends it,
  whichever process that comes from and even if the hook could name none. An
  agent id names one Sub-agent, and nothing says the stop's process is not the
  one that runs it. The stop reaches the records a readable one's stop reaches,
  the ended ones and those the session left behind included.
- **Its own `SubagentStart`, or its permission ask, names its process** where
  the hook knew it, as for any Sub-agent, and the entry is readable again. One
  whose hook could name no process leaves it unknown. In an ended record this
  changes the entry and begins no session. Only the record the event is written
  to changes: one the session left behind lists the Sub-agent as unknown until
  its stop.
- **A follow-up call leaves it unknown**, as it leaves any listed Sub-agent's
  entry
  ([ADR 0161](0161-observe-a-codex-sub-agents-follow-up-turn-from-the-call-that-starts-it.md)).
- **A person can forget it** with `dashpot work forget-subagents`
  ([ADR 0207](0207-let-a-person-forget-named-sub-agents-of-any-session.md)).
- **No other event removes it.** No process's exit does either, since none is known
  to run it, save in the limit below. A Conversation Switch does not adopt it,
  and neither a move to another Project nor OpenCode's reset takes it, since
  each acts only on the Sub-agents its own process is known to run.

This covers a malformed `subagentProcesses` entry only. A Sub-agent with no
entry of its own, in a record whose `sessionProcess` is malformed, is treated
as before: ADR 0134 has the publisher read that as naming no process, so the
next named process takes the Sub-agent, and a `SessionStart` drops it. Amended by
[ADR 0234](0234-read-a-sub-agent-as-unknown-where-its-records-own-host-process-is-unreadable.md):
such a Sub-agent is now of an unknown Host Process too. Amended by
[ADR 0262](0262-read-every-sub-agent-as-unknown-where-its-records-host-process-tags-are-unreadable.md)
([#901](https://github.com/ned2/dashpot/issues/901)): so is every Sub-agent of a
record whose whole `subagentProcesses` is not an object.

## Compatibility

- **An older Dashpot reads `null` as it reads any malformed entry.** From #573
  on, its scan
  lists the Sub-agent as unknown and leaves its siblings' entries alone. Its
  publisher still writes the Sub-agent back untagged, as it always did, and
  the mark is then lost for good. The installed Dashpot and this one were both
  run on such a record.
- **This Dashpot reads what an older one wrote.** A malformed entry it has not
  rewritten yet reads as unknown. An untagged Sub-agent reads as its record's
  own, since nothing shows that a mark was dropped.

## Considered options

- **Copy the malformed value through.** Rejected: the store would write, for as
  long as the Sub-agent is listed, a value it cannot check. It tells a reader no
  more than `null` does, and ADR 0134 already has a rewrite drop such values.
- **A named marker, such as `"unknown"`.** Rejected: every reader, older ones
  included, already reads `null` as unknown, and a new word would be another
  shape to validate for the same meaning.
- **Drop it once every process the record names is gone.** Rejected: the
  unreadable process is another than those, so their exits say nothing of it.
- **Have the scan read it as the session's own too.** Rejected: publisher and
  scan would agree on forgetting a Sub-agent that may still be working.

## Consequences

- A Sub-agent whose stop never comes stays listed, holds its session running
  and blocks Cleanup until a person forgets it. Only a malformed entry leads
  there, and a lost blocker costs more than a stale one.
- After a move to another Project, such a Sub-agent stays on the record left
  behind, out of reach of a stop published in the new one
  ([ADR 0109](0109-move-an-opencode-roots-working-sub-agents-with-it-to-another-project.md)).
- `agent-session-record-degraded` is reported at every observation of a live
  record while the entry stands. It no longer goes away at the next event.
- **One limit still holds.** A record that names no Host Process is superseded
  once a fresher record of the session, of any process, is ended or gone
  (ADR 0134). A Sub-agent listed only in the superseded record is then no longer
  shown, and observation prunes that record, even when the Sub-agent's own
  process is recorded unreadably. This is the scan's rule, not the publisher's
  rewrite, and it forgets a readably tagged Sub-agent the same way.
  [#866](https://github.com/ned2/dashpot/issues/866) holds it, with two ways the
  publisher forgets a readably tagged one, which this decision leaves as they
  were.
- Amends ADR 0134: the publisher and the scan no longer differ over such a
  Sub-agent, a rewrite keeps its mark, and an ended record that names no Host
  Process supersedes no record that names one.
- Amends [ADR 0095](0095-keep-an-ended-sessions-sub-agents-listed-until-they-stop.md):
  an end that names no Host Process, beside a record that names none, keeps the
  Sub-agents whose process is recorded unreadably.
- Amended by [ADR 0230](0230-keep-a-sub-agent-of-another-live-host-process-through-its-sessions-move-end-and-supersession.md)
  ([#866](https://github.com/ned2/dashpot/issues/866)): the limit above no
  longer holds. An end that names no process keeps the readably tagged
  Sub-agents too, and a move carries them from the record it replaces.
- Amended by [ADR 0262](0262-read-every-sub-agent-as-unknown-where-its-records-host-process-tags-are-unreadable.md)
  ([#901](https://github.com/ned2/dashpot/issues/901)): a malformed entry is no
  longer the only way there. Where the whole `subagentProcesses` is not an
  object, every Sub-agent the record lists is of an unknown Host Process.

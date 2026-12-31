---
status: accepted
date: 2027-01-01
---

# Read every Sub-agent as unknown where its record's Host Process tags are unreadable

A hook record tags each Sub-agent that another process than the session's own
runs, in `subagentProcesses`, an object with one entry per tagged Sub-agent. One
it lists untagged is the session's own
([ADR 0107](0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md)).
A Sub-agent whose own entry is malformed is of an unknown Host Process
([ADR 0225](0225-keep-a-sub-agent-whose-host-process-is-recorded-unreadably-listed-as-unknown.md)),
and so is an untagged one where the record's `sessionProcess` is malformed
([ADR 0234](0234-read-a-sub-agent-as-unknown-where-its-records-own-host-process-is-unreadable.md)).

A field that held no object at all, such as a list, a string or `null`, still
read as empty ([#901](https://github.com/ned2/dashpot/issues/901)). Every
Sub-agent the record lists then read as the session's own. Once the session's
process exited, the listing went, observation pruned the record, and Cleanup
offered the Worktree, though the process that really ran a Sub-agent might be
alive. The session's next event wrote the record back with each of them as the
session's own process's, so nothing showed any longer that a tag had been lost.

## Decision

**Where `subagentProcesses` is present and is not an object, every Sub-agent the
record lists is of an unknown Host Process.** ADR 0225's terms then hold for
each: no process's exit unlists it, no event of the session claims or drops it,
and its own stop, or a person, ends its listing.

- **`null` counts as unreadable.** No Dashpot writes it for the whole field: a
  store leaves the field out where it tags nobody. So a `null` there is damage,
  unlike in `sessionProcess`, where it is how a record names no process. If the
  reading is wrong, it is wrong towards blocking.
- **An absent field, or an empty object, tags nobody**, and that record is read
  as before.
- **It is decided where a stored record is read**, beside ADR 0234's case, in
  `read_degraded_record` in
  [`hook_records.py`](../../src/dashpot/sessions/hook_records.py). The
  publisher, the scan and Cleanup all read through it. What OpenCode's plugin
  has Dashpot change in place, or read back when it registers, validates the
  record strictly instead, and goes on passing over such a record.
- **It is persisted as ADR 0225's `null` entries.** The next event that rewrites
  the record stores `"<agent>": null` for each Sub-agent it still lists, so no
  later event turns one back into the session's own. An event that writes
  nothing, such as a refused `SessionEnd`, leaves the damaged field, which reads
  the same.

## Compatibility

No field or value is new. An older Dashpot that has ADR 0225 keeps the entries
this one writes. Where an older publisher handles the first event after the
damage, it writes the record back with each Sub-agent as the session's own
process's, and this Dashpot cannot tell.

## Considered options

- **Read `null` as an absent field.** Rejected: no Dashpot writes it, so it is
  no more evidence that nobody was tagged than a list is.
- **Read as unknown only a Sub-agent that some other evidence says another
  process runs.** Rejected: the lost field was that evidence.

## Consequences

- **The session's own Sub-agents become unknown too.** The record no longer says
  which it tagged, so one that the session's own process ran is no longer
  unlisted when that process exits. If its stop never comes, it holds the
  session running and blocks Cleanup until a person runs
  `dashpot work forget-subagents`. As in ADR 0225, a lost blocker costs more
  than a stale one.
- **A stop can miss it in one more order than ADR 0225 names.** The damaged
  record is an ended one, the stop comes under another session id, as after a
  `/clear`, and from a process the record no longer names. The lost tag was what
  named it, so the stop does not find the record. This is ADR 0234's limit in
  another form, and a person can still forget the Sub-agent.
- An observation of the damaged record reports `subagentProcesses` as malformed.
  Once an event has rewritten the record, it reports each Sub-agent's entry.
- Amends ADR 0225, which covered a malformed entry only.

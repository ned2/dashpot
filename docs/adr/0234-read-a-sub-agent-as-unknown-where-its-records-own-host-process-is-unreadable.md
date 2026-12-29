---
status: accepted
date: 2026-12-30
---

# Read a Sub-agent as unknown where its record's own Host Process is unreadable

A hook record names the Host Process of its session in `sessionProcess`, and
tags in `subagentProcesses` only the Sub-agents that another process runs
([ADR 0107](0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md)).
A malformed `sessionProcess` was read as naming no process
([ADR 0134](0134-place-a-session-by-its-freshest-current-hook-record.md)).
That also lost what the record said of each Sub-agent it lists untagged: a
process runs it, though not which. The next process to publish an event of the
session then spoke for it
([#891](https://github.com/ned2/dashpot/issues/891)). Its `SessionStart`
dropped the Sub-agent at once. Its `UserPromptSubmit` took the Sub-agent as its
own, so it was unlisted when that process exited. Either way Cleanup could
offer the Worktree of a Sub-agent that might still be working.

[ADR 0225](0225-keep-a-sub-agent-whose-host-process-is-recorded-unreadably-listed-as-unknown.md)
settled this for a malformed `subagentProcesses` entry, and left this case out.

## Decision

**A Sub-agent that a record lists untagged is of an unknown Host Process when
the record's `sessionProcess` is recorded unreadably.** ADR 0225's terms then
hold for it: no other process takes it or drops it, and its own stop, or a
person, ends its listing.

- **What counts as unreadable.** A `sessionProcess` that is absent or `null`
  names no process, and that record is read as before. Any other value that is
  not a valid process is unreadable.
- **It is decided where a stored record is read.** `read_degraded_record` in
  [`hook_records.py`](../../src/dashpot/sessions/hook_records.py) reads each
  such Sub-agent as if its own entry were unreadable. The publisher, the scan
  and Cleanup all read through it. What OpenCode's plugin has Dashpot change in
  place validates the record strictly instead, and leaves one whose
  `sessionProcess` is malformed alone.
- **It is persisted as ADR 0225's `null` entry.** The next event that rewrites
  the record stores `"<agent>": null` in `subagentProcesses`. The
  `sessionProcess` it could not read is not copied back, as ADR 0134 has it.
- **The session itself is read as before.** Its liveness is unknown, an end from
  any process is accepted, and a fresher ended or gone record supersedes it.

## Compatibility

No field or value is new. An older Dashpot that has ADR 0225 keeps a Sub-agent
this one has marked. The installed one was run on such a record. One without
ADR 0225 lists it as unknown until its own publisher next writes the record,
and then loses the mark. Where an older publisher handles the first event after
the damage, it still takes or drops the Sub-agent, and this Dashpot cannot tell.

## Considered options

- **Persist a mark that the session's own process was unreadable.** Rejected: a
  rewrite either names the event's process, or none as before. Only the
  Sub-agents outlast that, and ADR 0225 already has a form for each of them.
- **Take the Sub-agent as the event's own when the damaged value still shows
  part of that process, such as its start time.** Rejected: part of an identity
  identifies nothing, and a wrong match forgets a working Sub-agent.
- **Let the session's own process, publishing again, take it back.** Rejected:
  nothing readable says that it is the same process.

## Consequences

- A Sub-agent whose stop never comes blocks Cleanup until a person runs
  `dashpot work forget-subagents`, even after the process that ran it exits. As
  in ADR 0225, a lost blocker costs more than a stale one.
- Its own stop misses it in one more order than ADR 0225 names: where the
  damaged record is an ended one and the stop comes under another session id, as
  after a `/clear`. That record names no readable process by which to find it, as
  in ADR 0230's limit for an ended record that names none. A person can still
  forget the Sub-agent.
- An observation of the damaged record reports `sessionProcess` as malformed.
  Once an event has rewritten the record, it reports the Sub-agent's entry.
- Amends ADR 0134, ADR 0225 and ADR 0230, which each describe the case as it was.

---
status: accepted
date: 2026-12-30
---

# Keep only whether a Host Process is the managed daemon of its command line

A hook record names its session's Host Process in `sessionProcess`, and in
`subagentProcesses` each other one that runs a listed Sub-agent. Each entry had
the process's whole command line in `arguments`. A harness can be started with a
secret there, as in `claude --settings '{"env":{"GH_TOKEN":"…"}}'`, and the
secret was then in a file under `.dashpot/state/sessions/` too
([#854](https://github.com/ned2/dashpot/issues/854)).
[Measured on Claude Code 2.1.358](../agent-harness-server-client-reference.md#credentials-at-21358),
the record held it whenever the Host Process's command line did.

Dashpot asks a command line many questions, but nearly all of them of a process
it has just observed:

| Question | Asked of a process read back from a record |
| --- | --- |
| Is it a harness's Host Process, a sandbox wrapper, or OpenCode's shell daemon? | No |
| Is it a worker or a PTY host of Claude Code's supervisor? | No |
| Is it a server whose sessions are seen through clients elsewhere? | No |
| How does an OpenCode server serve its sessions? | No |
| Is it the managed Codex daemon, whose exit may be a restart? | No |
| Is it the managed Codex daemon, so that a listed Sub-agent outlives its session there? | Yes |

## Decision

**A hook record keeps of a command line only whether the process is the managed
Codex daemon.** For the daemon, `arguments` is the fixed text
`codex app-server --managed-daemon`. For every other process there is no
`arguments`. Nothing is copied from the command line, so no value in it, whatever
its form, can reach a file. The record still has `command`, the name `ps` gives
the program, which identifies the harness.

- **It is decided where a hook store writes.** `HookRecordStore.replace` in
  [`hook_records.py`](../../src/dashpot/sessions/hook_records.py) reduces every
  Host Process in what it is given. That covers the rewrites that change a stored
  JSON object in place, for `dashpot work forget-subagents` and for an OpenCode
  server that no longer observes a session, as well as a hook's own event.
- **An observed process keeps its whole command line in memory**, where the
  other questions are asked.
- **A process that cannot be read loses its command line too**, and stays
  unreadable. An `arguments` that is not a string, which no Dashpot writes, is
  left as it is, since without it the process would read as a known one
  ([ADR 0225](0225-keep-a-sub-agent-whose-host-process-is-recorded-unreadably-listed-as-unknown.md)).

No other file Dashpot writes has held a command line. The Work Store and a
deferred end name a process by its PID and start time, and the Event Log never
names a harness's process.

## Compatibility

The record's version and fields are unchanged, and a process is still matched by
its PID and start time. An older Dashpot already reads a record without
`arguments`, and knows the daemon by the same two words. An older record is read
as before, and loses its command lines the next time this Dashpot writes it.

## Considered options

- **Keep every word Dashpot knows and drop the rest.** Rejected: no reader of a
  record asks for the others, and a known word can stand in a prompt or beside a
  value. Text that is written by rule, not copied, needs no such rule to be
  right.
- **Remove what looks like a secret.** Rejected: it fails open on every form
  nobody thought of.
- **Add a field for the kind of process, and drop `arguments`.** Rejected: an
  older Dashpot would no longer know the daemon, and would tell a person to end a
  session's client to clear a Sub-agent that the daemon still runs.
- **Reduce it when a process is made into a record.** Rejected: the rewrites in
  place carry the stored JSON and would keep an older record's command lines.

## Consequences

- A new question about the command line of a recorded process needs its answer
  kept here first. Until then it can be asked only of an observed one.
- A record no longer shows how its harness was started, which helped when
  reading one by hand. `ps` shows it while the process runs.
- The runners of [#659](https://github.com/ned2/dashpot/issues/659) and
  [#678](https://github.com/ned2/dashpot/issues/678) read `arguments` from a hook
  record. Their traces stand for the Dashpot they ran, but a new run must read
  the command line from `ps`.
- [ADR 0072](0072-keep-every-codex-host-process-non-exclusive.md) noted that only
  the hook record's command line would show how a gone Codex process was started.
  The record no longer shows that. That decision never read it.

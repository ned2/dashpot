---
status: amended
date: 2026-12-29
amended-by: 0230-keep-a-sub-agent-of-another-live-host-process-through-its-sessions-move-end-and-supersession.md
---

# Name a listed Sub-agent's way out by the Host Process that runs it

A Sub-agent that was stopped or interrupted may never report its stop, so the
`sub-agent` Cleanup blocker, the Cleanup dialog and `dashpot work show` tell a
person what clears it once none is still working. They chose their text by the
session: whether it is live, ended or gone, and, since
[#716](https://github.com/ned2/dashpot/issues/716), whether Codex's managed
daemon hosts it.

What clears a listing is the process that runs the Sub-agent
([ADR 0107](0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md)),
which need not be the session's. A Codex thread that the daemon unloaded and a
client of its own then resumed was told to end that client. The daemon ran the
Sub-agent and went on running, so the block stayed
([#829](https://github.com/ned2/dashpot/issues/829)). For a session whose own
process was gone, `work show` still said to end its client.

## Decision

**One function gives the way out to every surface.** `subagent_way_out` in
[`session_exits.py`](../../src/dashpot/sessions/session_exits.py) words it from
the session's liveness and from which process runs each listed Sub-agent. It
asks that of every record that lists one, not only the freshest: the record a
session left at another Worktree may be the only one to list it.

| Runs the Sub-agent | What a live session's text says |
| --- | --- |
| The session's own process | End the session, as before |
| The managed daemon, hosting the session or not | The end does not clear it, since the daemon goes on running: end the session, then run `dashpot work forget-subagents` |
| Another process | The same two steps, since that process may outlive the session |
| A process recorded unreadably ([ADR 0225](0225-keep-a-sub-agent-whose-host-process-is-recorded-unreadably-listed-as-unknown.md)) | The same two steps, since no process's exit clears it |

- **A session that lists several kinds** gets the two steps, with each reason
  that holds. One that lists only Sub-agents its own process runs keeps the
  text it had, unless that process is the daemon.
- **An OpenCode session gets the command alone, with `--agent`.** The plain
  command needs an ended record. A stopped OpenCode server leaves the session
  gone, and a deletion the shared service publishes is refused for a session
  that a standalone client's server runs
  ([ADR 0132](0132-refuse-a-session-end-only-on-another-named-host-process.md)).
- **A gone session** has nothing left to end. The text names the exit of the
  other process that may run the Sub-agent, and the command too where that is
  the daemon. For an unreadable one it promises no exit, and names the command.
- **An ended session's** text names the command, as before, and the exit of the
  session's process only where that process runs every one it lists.
- **The command carries `--agent` where the plain form would miss a record.**
  Without it the command reads only ended records
  ([ADR 0207](0207-let-a-person-forget-named-sub-agents-of-any-session.md)). A
  gone record never becomes one. Nor does an older live record that the
  session's end does not take with it: one that names another process than the
  session's freshest record, or any where that record names none. There the text
  names every Sub-agent the session lists.
- **The person's check stays in front of the command**: it is what a person who
  has checked that none is still working can do.

The blocker's `listing` in JSON carries what the text rests on, as `hosts` and
`forgetByName`. `dashpot integrate <harness> --status` no longer says that a
Host Process's exit ends the listing of a Sub-agent whose process is unreadable.

## Considered options

- **Always name the `--agent` form.** It works at once, whatever the session's
  state. Rejected: a live session usually has others at work, and naming all its
  Sub-agents in one ready command invites a person to forget one still working.
  Where the session's end comes first, that end is itself a check.
- **Name the plain form for a gone session too.** Rejected: it reads no gone
  record, so the person would run it and nothing would change.

## Consequences

- Amends ADR 0207: the text names `forget-subagents` for any live session whose
  end leaves a Sub-agent listed, and in some cases with `--agent`. Its
  consequences said that it did so only for a daemon-hosted session, and never
  with `--agent`.
- A session killed after its text was read leaves a gone record, which the
  plain command misses. The blocker then gives the gone session's text.
- Amended by [ADR 0230](0230-keep-a-sub-agent-of-another-live-host-process-through-its-sessions-move-end-and-supersession.md)
  on 2026-12-30 ([#894](https://github.com/ned2/dashpot/issues/894)): the
  command also carries `--agent` where the session's own end would be refused
  and a record that is not ended lists a Sub-agent, and an ended session's text calls it ended only where no other process that
  runs a listed Sub-agent may still run it.

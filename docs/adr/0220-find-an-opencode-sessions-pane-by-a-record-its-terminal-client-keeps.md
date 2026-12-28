---
status: accepted
date: 2026-12-29
---

# Find an OpenCode session's pane by a record its terminal client keeps

`Enter` on a session finds its tmux pane through the terminal of its Host
Process ([ADR 0198](0198-show-a-sessions-tmux-pane-on-explicit-key-press.md)).
An OpenCode session's Host Process is a server with no terminal, so every
OpenCode session was refused. The
[spike](../spikes/shared-server-session-terminal-spike.md#opencode) for
[#770](https://github.com/ned2/dashpot/issues/770) looked for evidence of which
terminal shows such a session now. Nothing the server, tmux or the process
table says is enough: each names a wrong pane in some ordinary situation. A
plugin that runs inside the terminal client can read the client's own route
([#775](https://github.com/ned2/dashpot/issues/775)).

## Decision

**A terminal plugin keeps one Displayed-Session Record per client.** It looks
at the client's route every 250 ms. The record holds the client's pid, start
time and PID namespace, the session on its screen, and that session's root, so
that a person looking at a Sub-agent is found from its root session. With no
session on the screen there is no record. The records are machine-local state,
`displayed-sessions/` in Dashpot's state directory, one file per client, named
by PID namespace and pid.

**A record is evidence only while it is fresh.** The plugin writes a changed
route first and only then refreshes the record. When the write fails it
removes the record, and when that fails too it leaves it to go stale. Dashpot
takes a record touched in the last two seconds and refuses one dated in the
future. Without the age check, a client whose directory became unwritable
would keep naming the session it had left.

**Dashpot then observes the client.** On each `Enter`, the recorded pid must be
a live process of Dashpot's own PID namespace with the recorded start time, in
the foreground of its terminal, and that terminal must be one pane's. A killed,
suspended or replaced client is refused. The terminal must also be the very
device Dashpot knows by that name: `ps` names a terminal by number, and a
container that shares the host's PID namespace numbers its own from 0. On Linux
the client's standard descriptors say which device it is, or, when none is open
on a terminal, what the name means from the client's own root. The start time
is compared exactly, as a Host Process's is; the plugin reads its own again
every minute, because `ps` derives it from a clock that can be set.

**The record is the only evidence for an OpenCode session, however it is
served.** A `--standalone` client's private server is that client's child, and
still is after the client has switched to another session. The Host Process is
therefore not consulted at all, and the rule that took a private server's own
terminal is gone. Codex and Claude Code sessions are found as before, by their
Host Process, whose terminal now passes the same check of its device.

**Several terminals can show one session.** All are right. Dashpot shows the
one already in the dashboard's tmux session when exactly one is, and otherwise
stays put and names each as `session:window.pane`, or by its device when no
pane of this tmux server has it. A terminal outside tmux counts, since it may
be the one the person means.

**Without a record, Dashpot says how to get one.** It cannot tell a session no
terminal shows from a client without the plugin, so the message says both: "No
OpenCode terminal reports showing this session. If one does, run `dashpot
integrate opencode`".

**The plugin clears dead clients' records; Dashpot's observation never does.**
A client removes its own record on exit. As each client starts, its plugin
removes the records whose pid is gone from its own PID namespace, and any
untouched for a day. Observation does not mutate and `Enter` mutates only what
it names ([ADR 0008](0008-let-management-commands-mutate-on-explicit-invocation.md)),
so neither removes a file, and a dead client's record is harmless in the
meantime. The plugin is the records' one writer, which leaves one owner to
create, refresh and remove them.

**`integrate opencode` owns a second file.** OpenCode finds a terminal plugin
only as a directory, so it is `plugins/dashpot-tui/tui.js` beside
`plugins/dashpot.js`, with a marker of its own. It is checked before anything
is written, and a file there that Dashpot did not write refuses the whole
install, as [ADR 0110](0110-check-every-integrate-destination-before-writing-and-carry-on-past-a-failed-write.md)
has it. It binds no path, so it never names a linked Worktree. An installation
without it is still integrated, since the server's plugin alone observes
sessions, and has an update available, so `integrate --installed` adds it. A
terminal plugin left without the server's is a partial integration.

**No failure reaches the client.** An exception in a plugin's timer is thrown
inside OpenCode, and output would be drawn over its screen. The plugin catches
everything, writes nothing to the terminal, and leaves no timer when OpenCode
unloads it.

## Considered options

- The client's title, arguments, connections, OpenCode's tab list and its API
  were each measured by the spike, and each names a wrong pane or none.
- Accepting a `--standalone` server's parent when the client has one session
  would need the same record to know that it has.
- A record in the hook store, published through the hook helper, would start a
  process for every change of route, and could not stay fresh between them.
- Clearing on `Enter` would make a key that shows a pane delete files, and
  clearing on `integrate --remove` would race running clients, which remove
  their own records as they unload the plugin.
- Asking OpenCode for the client's session at the key press would need a port
  or a socket in every client.

## Consequences

A client too busy to refresh its record within two seconds is refused, as is
one in another PID namespace than Dashpot's. Each running client looks at its
route four times a second and touches one small file.

A client and a dashboard started with different `XDG_STATE_HOME` values do not
find each other, as with every other machine-local record.

This covers OpenCode only. Codex offers no such plugin, and
[#776](https://github.com/ned2/dashpot/issues/776) found its status line no
better evidence.

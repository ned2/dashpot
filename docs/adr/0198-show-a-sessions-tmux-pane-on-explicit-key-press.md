---
status: amended
date: 2026-12-28
amended-by: 0220-find-an-opencode-sessions-pane-by-a-record-its-terminal-client-keeps.md
---

# Show a session's tmux pane on explicit key press

The Sessions pane says that an agent is waiting but not where it is, so a
person running agents in several tmux windows looks through them for the right
one ([#769](https://github.com/ned2/dashpot/issues/769)). Dashpot already
records each session's Host Process, whose controlling terminal `ps` reports,
and tmux reports the terminal of each of its panes.

## Decision

**`Enter` in the Sessions pane shows the pane running the selected session.**
Like Open Worktree and Copy path
([ADR 0035](0035-open-worktrees-on-explicit-key-press.md)), it is an explicit
external action: a mouse click alone never does it, it runs off the UI loop
with a timeout, and it is not retried. It sends the agent no input and changes
no Agent Session, Agent Run or Issue Binding.

**The pane is found when the key is pressed.** An Agent Run carries its
recorded Host Process inside Dashpot, outside the published snapshot. The key
press observes that process again, requires the recorded pid and start time,
and reads its terminal from the same `ps` row as its start time. Hooks and
hook records are unchanged, and no pane is stored.

**Dashpot moves only on one match, and otherwise says why.** It stays put
outside tmux, when the Host Process is gone, unobservable or without a
terminal, and when no pane, or more than one, on its own tmux server has that
terminal. A dead pane never matches, since its terminal may be reused.

**A shared server's terminal is never taken for its sessions'.** The Harness
Adapter says whether a Host Process serves clients elsewhere: every Codex
app-server, and every OpenCode server but a `--standalone` client's private
one. Such a session is refused even when someone started its server in a pane.
A `--standalone` client's server has no terminal of its own, so its
session is refused for that reason. How to find the terminal of both is
[#770](https://github.com/ned2/dashpot/issues/770).

**The switch names its client, tmux session, window and pane.** The client is
the one showing the dashboard's pane, and the last used if there are several.
On tmux 3.8a, `switch-client -t <pane>` run from a dashboard whose tmux session
was grouped with another moved the other tmux session's client and left the
dashboard's own where it was, so tmux is left no choice to make.

**No client of another tmux session changes window or pane.** All clients of a
tmux session share its current window, and every tmux session showing a window
shares its active pane and zoom. So Dashpot shows the pane in its own tmux
session when that holds the window, else in one already showing the window,
else in one with no client attached. It stays put, and names the window, when
only a tmux session with a client on another window is left, or when a client
of another tmux session is on the pane's window with a different pane active.

## Considered options

- Recording `TMUX_PANE` in the hook record costs every hook, goes stale when a
  pane moves server, and is wrong for a Codex daemon, whose hooks have the
  environment of whichever terminal started it.
- Always switching, as `tmux switch-client` does, would change what another
  attached client shows.
- Creating a grouped tmux session to avoid that would leave tmux sessions
  behind that nobody asked for.

## Consequences

Clients attached to the dashboard's own tmux session follow the switch, as
they follow any window change there.

The pane is the Host Process's, not the conversation's. A Codex terminal that
hosts itself and switches conversation keeps its process, so while the earlier
session is still listed, `Enter` on it shows that same terminal.

A session inside another terminal, such as an editor's, a nested tmux server's
or a Claude Code `--bg` worker's PTY host, has a terminal no pane of this
server reports, and is refused.

Amended by [ADR 0220](0220-find-an-opencode-sessions-pane-by-a-record-its-terminal-client-keeps.md)
([#775](https://github.com/ned2/dashpot/issues/775)): an OpenCode session is
found by the record its terminal client keeps, and its Host Process is not
consulted. The rule that told a `--standalone` client's private server from a
shared one is gone. When several terminals show one session, Dashpot goes to
the one in its own tmux session if exactly one is there. For every harness, a
terminal in a container is no longer taken for the host's of the same number.

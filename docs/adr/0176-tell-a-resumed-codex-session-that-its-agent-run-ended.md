---
status: amended
date: 2026-12-27
amended-by: 0255-tell-a-restarted-codex-session-that-its-agent-run-is-orphaned.md
---

# Tell a resumed Codex session that its Agent Run ended

[ADR 0164](0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md)
keeps the Agent Run of a Codex session that starts again within 10 s of the
managed daemon unloading its thread. Codex publishes that start with the
session's first turn, so a person who quits and gives the resumed session its
first prompt more than about 70 s later still finds the run ended. A session
resumed in its own client loses its run sooner: that client's exit ends it at
once ([ADR 0015](0015-reconcile-the-agent-run-at-session-end.md)). Either way
the session went on working on the Issue with no Issue Binding, and nothing
said so unless its prompt happened to ask for `work show`
([#753](https://github.com/ned2/dashpot/issues/753)).

## Decision

The run stays ended, and Dashpot tells the session. When a Codex session's end
ends its Agent Run, Dashpot leaves an **Ended-Run Notice** at the Worktree the
run was at. The session's next turn takes the notice, and its hook gives the
agent the message as additional context: which Issue the work was on, when and
where it started, when it ended, and that `dashpot work start` starts it again
if the conversation is still on that Issue. When Worker Assignments ended with
the run, the message says to assign the Workers still running again.

- **Who leaves one.** The settler, for each run it ends (ADR 0086, ADR 0164),
  and the `SessionEnd` hook of a Codex client that ends its own run. A run
  ended by `work stop`, a run handed over or left as it is, and an Orphaned
  Agent Run leave none.
- **Who takes it.** The first event of the same Agent Session Identity, at any
  Worktree of the Repository, whose hook output reaches the agent. In a turn
  that begins after the run ended, that is its `SessionStart` or
  `UserPromptSubmit`. It can also be a `PostToolUse`, which Codex publishes only
  for a Sub-agent follow-up; whether a notice reaches the model from that one
  was not measured. A Sub-agent's own event takes nothing.
- **It is told once.** Taking a notice removes it. A session that already holds
  an Agent Run again is told nothing, and its notice is dropped.
- **It never expires.** It waits as long as the session takes to come back, and
  leaves with its Worktree.

A notice is a message, not a record of work. It is kept in
`.dashpot/state/ended-runs/`, apart from the Work Store, which goes on holding
active runs only. No observation, dashboard or Cleanup reads it, and it binds
nothing. Only `work start` declares the work again, as a new Agent Run.

A notice that cannot be written never fails the end it follows, and one that
cannot be read is dropped. The session is then where it was before this
decision.

This was measured on `codex-cli` 0.180.0 on Linux with Dashpot's real hook
publisher
([harness reference](../agent-harness-server-client-reference.md#resume-inside-the-settlers-window-at-01800),
[trace](../spikes/measurements/issue-717-codex-trace.jsonl)): the first model
request of the resumed session's turn carried the notice as a developer
message, in a session resumed in its own client and in one the daemon hosts.

## Considered options

- **Bring the run back.** Rejected. ADR 0015 and
  [ADR 0029](0029-preserve-agent-runs-through-declared-codex-relocation.md)
  refuse to revive the work of a session that really ended because its
  identity reappears. A session resumed days later for one question would show
  as working on the Issue again. The agent knows whether the conversation is
  still on the Issue, and Dashpot does not.
- **Leave it to the bundled skills.** Rejected. Their resume commands ask for
  `work show`, but a plain `codex resume` carries no such prompt.
- **Watch for longer than 10 s.** Rejected, as in ADR 0164: it would list the
  runs of sessions that really ended for that much longer, and any length is
  passed by someone who comes back later still.
- **Tell every resumed session that holds no run.** Rejected. It needs no
  notice, but it would interrupt sessions that never worked on an Issue.
- **Find the ended run in the Event Log.** Rejected. The log can be turned off
  or removed, and it names an Issue by its opaque identity alone.
- **Tell Claude Code sessions too.** Not taken here. A graceful exit of a
  Claude Code session in a terminal ends the run the same way, and a `--bg`
  session's end is settled by whether it starts again
  ([ADR 0187](0187-settle-a-background-claude-code-sessions-end-by-whether-it-starts-again.md)).
  Either could leave a notice. #753 is about Codex.

## Consequences

- Amends ADR 0164: "after the deadline there is no run to keep, and nothing is
  brought back" still holds, and the session is now told so.
- Amends ADR 0015: the ended record is still removed rather than kept as a
  tombstone. A Codex run leaves a notice beside the Work Store, which no reader
  of active runs has to skip.
- Amends
  [ADR 0053](0053-continue-an-orphaned-agent-run-when-its-session-resumes.md):
  a hook's additional context is no longer only for a continued Claude Code
  run.
- Work started again is a new Agent Run with a new `startedAt`, and a Lead
  assigns its Workers again.
- A turn that began before the run ended is not told, though one that follows up
  a Sub-agent may be. A session resumed at another Worktree inside the settler's window
  works that whole turn unbound, and so does one whose start the settler just
  missed; each is told at its next prompt.
- Recovery depends on the agent acting on the message. Until it does, the
  session is unbound, as before.
- A notice taken by a turn that is interrupted before its first model request
  may never reach the agent, and is not repeated.
- A session never resumed leaves one small file in the Worktree's ignored
  state.
- Note, 2027-01-01: an Orphaned Agent Run still leaves no notice, but
  [ADR 0255](0255-tell-a-restarted-codex-session-that-its-agent-run-is-orphaned.md)
  has the hook tell its session of it at `SessionStart`.

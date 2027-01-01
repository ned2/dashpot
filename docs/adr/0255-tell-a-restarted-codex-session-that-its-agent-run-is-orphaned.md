---
status: amended
date: 2027-01-01
amended-by: 0265-tell-opencode-and-claude-code-sessions-that-their-agent-run-is-orphaned.md
---

# Tell a restarted Codex session that its Agent Run is orphaned

When a managed Codex daemon restarts, Dashpot leaves each Agent Run it hosted
as an Orphaned Agent Run
([ADR 0086](0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md)).
The replacement daemon reloads the threads and their conversations go on, but
no live session holds the runs, and one `dashpot work start` in each would
recover them. Nothing told the agent.
[ADR 0176](0176-tell-a-resumed-codex-session-that-its-agent-run-ended.md) tells
a session whose run ended, and leaves nothing for an orphaned one. With the
daemon's updater on, which is the default, a restart can come with each Codex
release.

[#380](https://github.com/ned2/dashpot/issues/380) considered carrying the run
into the replacement daemon instead. The maintainer decided on 2026-12-30 not to
carry it, and to tell the session
([#942](https://github.com/ned2/dashpot/issues/942)).

## Decision

At a Codex session's `SessionStart`, the hook looks for the session's Orphaned
Agent Run in every Worktree of the Repository. If it finds one, it tells the
agent, as additional context: the Issue, when and where the run started, that
the process that ran it is gone, and that `dashpot work start` with that Issue,
in the Worktree the session is in now, takes the work up again if the
conversation is still on it. When the run holds Worker Assignments, the message
says to assign the Workers still running again.

- **It binds nothing and records nothing.** The orphan stays as it was, for
  `work start`, `work stop` or a person. A Work Store record that cannot be
  read may be a run the session still holds, and `work start` refuses beside
  it, so it gives no message; nor does a legacy run that names no session. No
  such failure fails the hook.
- **Gone means known to be gone.** The rule is the one observation, `work` and
  Cleanup use
  ([ADR 0129](0129-disclose-what-a-cleanup-gates-on-and-share-one-removability-verdict.md)).
  A Host Process that cannot be observed, a run that records none and a run
  with a pending Relocation Intent give no message. One such run of the
  session's, or one a live process holds, silences the message for any other.
- **A Worktree taken over gives no message.** If another session's run is at
  the orphan's Worktree, and its Host Process is not known to be gone, the hook
  stays silent rather than send this session back to work beside it. Threads
  orphaned at one Worktree by the same restart are each told until one of them
  works there again. Only the orphan's own Worktree counts: a session that has
  since moved to a Worktree another session works at is still told, as `work
  start` there would be accepted.
- **A Sub-agent's own event tells nothing**, as in ADR 0176.
- **It is said at every such `SessionStart`** until the session runs `work
  start` or the orphan is ended. The message is read from the Work Store, not
  taken from a store of its own, and it is as true the second time. Codex
  publishes a `SessionStart` once for a thread it builds from saved history and,
  by its source, after a compaction, when the first message may have been
  summarised away. An ordinary turn publishes none, so the message does not
  recur with each prompt.
- **One message at most.** The hook looks for an orphan only when it took no
  Ended-Run Notice, and a session that holds an orphaned run has its notice
  dropped, as ADR 0176 decides for any run it holds.

This was measured on `codex-cli` 0.180.0 on Linux with Dashpot's real hook
publisher
([harness reference](../agent-harness-server-client-reference.md#the-first-turn-after-a-daemon-restart-at-01800),
[trace](../spikes/measurements/issue-942-codex-trace.jsonl)). A reloaded
thread's first turn published `SessionStart` with no client resume, and so did a
turn Codex cut off and then continued by itself. In both, the turn's first model
request carried the message.

## Considered options

- **Carry the run into the replacement daemon.** Rejected by the maintainer.
  Its evidence was to be that a reloaded thread publishes no `SessionStart`
  while a resumed one does, and the measurement shows that both publish the
  same one. Codex knows which turn it continues itself but tells no hook. A run
  wrongly carried shows work that is not happening. Reconsider this if Codex
  gives hooks a continuation signal.
- **Say it once.** Rejected. It would need a record that it was said, and a
  message lost with an interrupted turn or summarised away by a compaction
  would leave the session unbound again with nothing to say so.
- **Say it at every prompt too.** Rejected. It would press an agent that has
  rightly moved on from the Issue at every turn. The `SessionStart` comes first
  in the turns that need the message.
- **Leave an Ended-Run Notice for an orphaned run.** Rejected. The run has not
  ended, and a notice would still wait after `work stop` had ended it. A daemon
  that is killed, or that cuts a turn off, publishes no `SessionEnd` for the
  thread, so nothing would leave one.
- **Tell Claude Code and OpenCode sessions.** Not taken here. A Claude Code
  session that resumes at its run's Worktree continues the run
  ([ADR 0053](0053-continue-an-orphaned-agent-run-when-its-session-resumes.md)).
  One that resumes at another Worktree, and an OpenCode session, are still told
  nothing. #942 is about Codex.
  [ADR 0265](0265-tell-opencode-and-claude-code-sessions-that-their-agent-run-is-orphaned.md)
  now tells both.

## Consequences

- Amended by [ADR 0265](0265-tell-opencode-and-claude-code-sessions-that-their-agent-run-is-orphaned.md)
  ([#1014](https://github.com/ned2/dashpot/issues/1014)): an OpenCode session
  that another server takes up, and a Claude Code session resumed away from its
  run's Worktree, are told the same.
- Amends ADR 0176: an Orphaned Agent Run still leaves no notice, and its session
  is now told of it another way.
- A Codex client that was killed, and whose session is resumed later, gets the
  same message: its run is orphaned too.
- Recovery depends on the agent acting on the message. Until it does, the
  session is listed unbound beside its orphaned run, as before.
- A thread that takes no turn after a restart is told nothing, and is unloaded
  about 60 s later. It is told when it is next resumed.

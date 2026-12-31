---
status: accepted
date: 2026-12-28
---

# Settle a background Claude Code session's end by whether it starts again

A `claude --bg` session runs in a worker that Claude Code's background
supervisor starts. When that worker is terminated, the supervisor starts the
session again in a new process. The terminated worker publishes `SessionEnd`
first, and [ADR 0015](0015-reconcile-the-agent-run-at-session-end.md) ended
the session's Agent Run there. The session then went on with no Issue Binding
([#530](https://github.com/ned2/dashpot/issues/530)).

This was measured on Claude Code 2.1.358 on Linux, with Dashpot's real hook
publisher
([harness reference](../agent-harness-server-client-reference.md#how-a-background-session-ends-at-21358),
[trace](../spikes/measurements/issue-530-claude-2.1.358-trace.jsonl.gz)):

- A worker sent SIGTERM publishes `SessionEnd` with `reason` `other`, as one
  stopped with `claude stop` does. Nothing in the hook tells them apart.
- After SIGTERM the same session's `SessionStart`, with `source` `resume`,
  came 10.6 to 11.5 s after the `SessionEnd`, and up to 14.5 s after it in earlier
  runs that were not retained. After `claude stop` none came.
- SIGKILL and a crash publish no `SessionEnd`, and nor does idle eviction
  ([idle trace](../spikes/measurements/issue-162-claude-2.1.358-idle-trace.jsonl)),
  so the run is orphaned and
  [ADR 0053](0053-continue-an-orphaned-agent-run-when-its-session-resumes.md)
  continues it when the session returns.

## Decision

A `SessionEnd` from a `--bg` session ends no run at once. Its hook reports
`deferred` and starts a settler, the detached process
[ADR 0086](0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md)
introduced for the managed Codex daemon. This settler watches the session and
not its Host Process, which exits either way. It waits up to 30 s:

- **The session starts again.** One of its hook records has not ended and
  carries a `SessionStart` later than the deferred `SessionEnd`, at any
  Worktree. Any other new hook is not enough, since one of the ended process's
  own can arrive late. The settler leaves the run as it is. ADR 0053 continues
  it at the first hook the new Host Process publishes from the run's Worktree.
- **It does not.** The settler ends the run at the deadline through the Work
  Store's compare-and-delete, under ADR 0015's match: the same session and
  Host Process, and a run no newer than the `SessionEnd`.
- **It cannot tell.** At the deadline a record that may be the session's
  cannot be read, or the `SessionEnd` carried no time to compare with. Nothing
  ends.

The window is about twice the longest delay seen. The settler records its own
Event Log process, with the outcome `ended` or `unchanged`.

This covers every `SessionEnd` of a `--bg` session, whatever its `reason`.
`/clear` typed in an attached client ends the conversation without ending the
process, and its run now ends one window later too. The conversation that
follows has another Agent Session Identity. It neither inherits the run nor
loses one it starts itself inside the window.

### Which sessions are background sessions

The Claude Code adapter answers from processes, never from a label or a path:

- A Host Process whose arguments begin `claude bg-spare --bg-spare` is a
  worker. Only the supervisor starts one.
- One whose arguments are the versioned executable's with `--resume` or
  `--session-id` is a worker when its parent is a PTY host,
  `claude bg-pty-host --bg-pty-host`. A person can run the same command
  themselves, and then the parent is something else.
- When that parent cannot be observed, the end is deferred. A person's session
  then keeps its run one window too long, while a worker whose run ended at
  once would lose its Issue Binding.

Every other session, interactive or `-p`, ends its run at its `SessionEnd` as
before.

## Considered options

- **Continue a run that ADR 0015 has ended.** Rejected: the run is gone from
  the Work Store, and recreating it would invent Issue work no one declared.
- **Tell a stop from a termination in the hook.** Rejected: the measured
  payloads and environments are the same.
- **Read the supervisor's own records or `claude agents`.** Rejected: its
  files are not a published interface, and the listing does not say whether a
  terminated worker will be started again.
- **Recognise a worker by its hooks' environment.** Rejected: a `claude -p`
  started from a worker's shell inherits `CLAUDE_JOB_DIR`, and
  `CLAUDE_CODE_SESSION_ATTENDED` says whether a person attends the session,
  not who runs it.
- **ADR 0086's 10 s window.** Rejected: respawns took about that long or longer.

## Consequences

- **A genuine end takes 30 s longer.** After `claude stop`, `/stop`, `/clear`
  or `claude daemon stop`, the run stays listed for one window, orphaned if its
  worker has exited, and it blocks Cleanup of its Worktree for that long.
- `claude stop` followed by `claude respawn` inside the window keeps the run.
  Later than that the session starts unbound, as before.
- A worker that had entered another Worktree starts again in the directory it
  was dispatched from. Its run stays orphaned until the session's next turn at
  the run's Worktree, as after a crash.
- The supervisor gives up on a worker that keeps exiting within seconds of its
  start. The run then ends at the deadline, and `claude respawn` finds none.
- A respawn slower than 30 s loses the Issue Binding as before.
- A replacement whose PTY host was killed first has another parent by the time
  it publishes `SessionEnd`, and still loses its run. A spare does not.
- A settler that never runs, or dies before deciding, leaves the run orphaned
  until `work stop` ends it or its session returns.
- [ADR 0124](0124-keep-sub-agent-workers-and-qualify-root-session-workers-per-harness.md)
  names this lost Issue Binding among the hazards of a Claude Code
  root-session Worker. It no longer stands in the way of that pilot
  ([#533](https://github.com/ned2/dashpot/issues/533)). The maintainer has since
  decided not to run it, for another reason
  ([ADR 0256](0256-do-not-run-the-claude-code-pilot-of-root-session-workers.md), 2027-01-01).
- Another Claude Code release needs the measurement again before it is
  supported, through the acceptance runner's session-ends run.
- Amends ADR 0015, ADR 0053, ADR 0075, ADR 0086 and ADR 0124, and
  [ADR 0067](0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md),
  which says that `claude stop` ends a worker's run. Under
  [ADR 0075](0075-end-an-orphaned-run-at-its-replacements-session-end.md) a
  replacement's `SessionEnd` still continues the run first, and the settler
  then ends it.

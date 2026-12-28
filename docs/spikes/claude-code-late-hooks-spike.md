---
status: research
date: 2026-12-28
---

# Claude Code late hooks experiment

Claude Code does not wait for the `Interrupt` or `StopFailure` hook of a turn
cut short. [Issue #787](https://github.com/ned2/dashpot/issues/787) lists four
orders in which such a hook, storing its event late, would change state that
belongs to something later, and asks which of them can happen. This experiment
delays that one hook by 7 s, within its 10 s limit, on **Claude Code 2.1.358**
on Linux.

What follows is **measured**, in the retained trace and checked by its
verifier, unless it says otherwise. That trace was recorded with
[ADR 0192](../adr/0192-ignore-a-cut-short-turns-end-once-its-session-has-moved-on.md)'s
rules in place. What Dashpot showed before them comes from exploratory runs of
the same scenarios on the code before the change, whose traces were not kept.

## Answers

All four orders happen:

| Order | Produced with | Before ADR 0192 | With it |
| --- | --- | --- | --- |
| **a.** A turn is cut short, a second one stops, a third works | An SDK client's interrupt and HTTP 400, Esc in a terminal | The third turn read `waiting` until its `Stop` | It reads `running`, with its turn clock |
| **a**, with the second turn a queued prompt's | Esc in a terminal | Not run before the change | It reads `running`, with its turn clock |
| **b.** A turn is cut short, then `/clear` begins another conversation | Esc and HTTP 400 in a terminal, an SDK client's interrupt | The ended conversation was listed beside the new one until the process exited | Only the new one is listed |
| **c.** A background sub-agent fails, and the turn its failure wakes resumes it with `SendMessage` | HTTP 400 for the sub-agent's request | The resumed sub-agent was not listed, and its Cleanup blocker lifted | It stays listed, and blocks, until its `SubagentStop` |
| **c**, in one turn. A foreground sub-agent fails, and the same turn resumes it | As above | As above | **The same wrong result**: no payload tells the two apart |
| **d.** A turn is cut short, and the next enters a linked Worktree | An SDK client's interrupt and HTTP 400, Esc in a terminal, Esc with a prompt queued | The session was placed at the main Worktree, and the linked one lost its `agent-session` blocker, until the session's next event | It stays at the linked one, whose blocker holds |

## What a late event says

- **No time, and no run of a sub-agent.** Neither payload carries either.
- **Its own turn's prompt and Worktree.** `prompt_id` and `cwd` are those the
  turn had, whatever the session has done since.
- **`/clear`'s own prompt.** Its `SessionEnd` names a `prompt_id` of its own,
  not that of the turn before.

What a sub-agent's events name in `prompt_id`:

| Event | Prompt named |
| --- | --- |
| `SubagentStart`, first or resumed | The turn's that started or resumed it |
| Its `SubagentStop` or `StopFailure` | The same as that start's |
| Its `StopFailure`, after its session sent it a message in a later turn while it worked | The later turn's. The message publishes no `SubagentStart` |

So an end naming an earlier start's prompt is late, while one naming a prompt
that no start did need not be.

## Which prompt a turn runs under

- **A prompt queued in a terminal** behind a turn that Esc then ends names the
  working turn's prompt when it is queued, and runs under a new one. The
  first event to name that is the `PostToolUse` of its `EnterWorktree`, or its
  `Stop` if it enters none.
- **A turn told of a finished sub-agent while it works** publishes a
  `UserPromptSubmit` under its own prompt, which its `Interrupt` then names.

## What else blocks the Worktree

The [`process` blocker](../agent-sessions.md#processes-inside-a-worktree) covers
some of the time a lifted blocker leaves open:

- **d.** The Host Process's own directory moves with `EnterWorktree`, so the
  linked Worktree stayed blocked throughout, whether or not a command ran.
- **c.** A sub-agent's work holds a Worktree only while a command of its runs
  there. While the resumed sub-agent waited for its model, nothing but the
  `sub-agent` blocker held it.

## Reproduce

The experiment needs Node, util-linux `script`, the Claude Code release, and
this checkout's `.venv`. Run it outside every Claude Code session, which it
refuses to start below, with `TMPDIR` naming a private directory, whose path
it scrubs from the trace. It takes about ten minutes:

```bash
TMPDIR=<private dir> setsid -f node scripts/experiments/claude-787/run.mjs \
  <2.1.358 binary> 2.1.358
node scripts/experiments/claude-787/verify.mjs <trace> --strict
```

- **The [runner](../../scripts/experiments/claude-787/run.mjs)** drives a
  stream-json `claude -p` or an interactive terminal through each order in a
  disposable Dashpot Project with one linked Worktree. The hooks are subscribed
  exactly as `dashpot integrate claude-code` subscribes them, through a
  [wrapper](../../scripts/experiments/claude-787/hook.mjs) that hands each
  payload to Dashpot's real publisher, after a wait for the one hook a scenario
  delays. A loopback Messages API stands in for the model. The states are what
  `dashpot --json` reports, and the blockers what `dashpot worktree check`
  reports of the linked Worktree.
- **The [verifier](../../scripts/experiments/claude-787/verify.mjs)** checks
  the claims above against the
  [trace](measurements/issue-787-claude-trace.jsonl) without importing the
  runner or Dashpot.

## Limits

- One Linux machine, and one delay. The delay shows that Claude Code goes on
  without the hook, not how often a real hook is that slow.
- Only HTTP 400 was measured as an API error.
- A background worker (`claude --bg`) was not measured.
- The orders ADR 0192 leaves open were not produced, save a sub-agent resumed
  in the turn it failed in. Its Consequences list them.
- Three it settles were not either, and are held by tests alone: a sub-agent
  whose resumed turn also ends, and which is resumed again, before its first
  failure is stored; one resumed after `/clear`; and an `Interrupt` stamped
  after the `SessionEnd` it is stored before.

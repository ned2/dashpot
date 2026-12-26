---
status: research
date: 2026-12-27
---

# Claude Code turns cut short experiment

[Issue #736](https://github.com/ned2/dashpot/issues/736) asks what Claude
Code publishes when a turn ends in an interrupt or an API error instead of a
`Stop`, and what Dashpot shows of the session afterwards. This experiment
measures both on **Claude Code 2.1.358** on Linux, and what **2.1.317**,
which predates `Interrupt`, makes of the same subscriptions.

The tables and lists below are **measured**: the retained trace shows them
and the verifier checks them. What was seen only in runs that were not kept,
or comes from Claude Code's changelog, says so. The states are those Dashpot
reports with
[ADR 0162](../adr/0162-end-a-claude-code-turn-cut-short-only-when-it-is-the-one-running.md)'s
rules.

## Answers

| How the turn ended | Hook published in place of `Stop` | Session afterwards |
| --- | --- | --- |
| An SDK client's `interrupt` request | `Interrupt`, `source` `user`, `reason` `stop`, `via` `client` | `waiting` |
| Esc in an interactive terminal | `Interrupt`, the same but `via` `terminal` | `waiting` |
| Esc in a terminal attached to a `--bg` worker | As in an interactive terminal | `waiting` |
| HTTP 400 from the API, in each of the three | `StopFailure` with an `error` | `waiting` |
| Interrupted while Dashpot's hook for the prompt ran | None, and that hook did not complete | `waiting` |
| Interrupted after Dashpot's hook had finished, while another of the prompt's hooks ran | None, and no request was made | `running` until its next turn ends |

With a background sub-agent:

| What ended | The sub-agent | Session afterwards |
| --- | --- | --- |
| The session's turn, by an API error, SDK client or terminal | Works on to its `SubagentStop`, which wakes the session for another turn | `running`, then `waiting` once that turn stops |
| The session's turn, by Esc in a terminal | Works on to its `SubagentStop` | `running`, then `waiting` |
| The session's turn, by an SDK client's `interrupt` | Killed, with no `SubagentStop`, as [#419](claude-code-worker-mechanics-spike.md) measured on 2.1.287 | `running` until the session ends |
| The sub-agent, by an API error of its own | Publishes a `StopFailure` with its `agent_id`, and no `SubagentStop` | `waiting` once the turn it wakes has stopped |

## The next prompt can overtake the hook

Each hook payload of a turn carries its `prompt_id`. Claude Code does not
wait for a cut-short turn's hook before it goes on:

- **An SDK client's next prompt** ran its `UserPromptSubmit` hook at the same
  time as the `Interrupt` or `StopFailure` hook of the turn before, in all
  six cases, each hook naming its own prompt. The cut-short turn's hook
  finished last in at least one, and the next turn read `running` until its
  `Stop` in all six. In exploratory runs before Dashpot compared prompts (not
  retained), a working session was left reading `waiting`.
- **A prompt typed after Esc** starts a turn that reads `running`.
- **`/clear` typed straight after Esc** ran its `SessionEnd` hook at the same
  time as the `Interrupt` hook. The `Interrupt` finished first in all three
  cases.
- **A normal `Stop`** is waited for: the hook had finished before the prompt
  queued behind it ran, or published its `UserPromptSubmit`.

## Prompts sent while a turn works

| Sent | From an SDK client | From a terminal |
| --- | --- | --- |
| While a tool runs | Taken in by the same turn, whose `prompt_id` does not change, with a `UserPromptSubmit` once the tool ends. An interrupt then ends that turn, and the session reads `waiting` | The same, but the `UserPromptSubmit` comes when the prompt is queued |
| During the last answer, which ends in a `Stop` | Starts its own turn, with a `UserPromptSubmit`, and reads `running` | Publishes `UserPromptSubmit` when queued, under the working turn's `prompt_id`, then runs under a new one with no hook until its `Stop`. It reads `waiting` while it works |
| Behind a turn that Esc or an API error then ends | Behind an API error, starts its own turn as above. Not measured behind an interrupt | As for the last answer |

## A release that does not know `Interrupt`

2.1.317 knows `StopFailure` but not `Interrupt`. Given the same settings
file, it skipped the `Interrupt` subscription and kept the rest:

- **Interactive:** both of two starts opened a Settings Warning, `Unknown
  hook event "Interrupt" was ignored`, with Continue preselected. No hook ran
  until it was answered.
- **Headless:** it printed the same warning on stderr and ran normally.

Claude Code's changelog says `Interrupt` was added in 2.1.335. No release
between the two was measured.

## Reproduce

The experiment needs Node, util-linux `script`, the two Claude Code releases,
and this checkout's `.venv`. Run it outside every Claude Code session, which
it refuses to start below, with `TMPDIR` naming a private directory, whose
path it scrubs from the trace. It takes about ten minutes:

```bash
TMPDIR=<private dir> setsid -f node scripts/experiments/claude-736/run.mjs \
  <2.1.358 binary> 2.1.358 <2.1.317 binary> 2.1.317
node scripts/experiments/claude-736/verify.mjs <trace> --strict
```

- **The [runner](../../scripts/experiments/claude-736/run.mjs)** drives a
  stream-json `claude -p`, an interactive terminal, and a `--bg` worker
  through `claude attach`, in one disposable Dashpot Project. The hooks are
  subscribed exactly as `dashpot integrate claude-code` subscribes them,
  through a [wrapper](../../scripts/experiments/claude-736/hook.mjs) that
  hands each payload to Dashpot's real publisher. One more `UserPromptSubmit`
  hook stands for a person's own. A loopback Messages API stands in for the
  model. The session's state is what `dashpot --json` reports.
- **The [verifier](../../scripts/experiments/claude-736/verify.mjs)** checks
  16 claims against the
  [trace](measurements/issue-736-claude-trace.jsonl) without importing the
  runner or Dashpot.

## Limits

- One Linux machine. Only HTTP 400 was measured as an API error: other
  failures, and errors Claude Code retries for longer, were not.
- `Interrupt`'s other values, `source` `session` and `system` and the other
  `reason`s, are documented by Claude Code but were not produced here.
- The trace records when each hook's publisher finished, not the order in
  which the records were stored.

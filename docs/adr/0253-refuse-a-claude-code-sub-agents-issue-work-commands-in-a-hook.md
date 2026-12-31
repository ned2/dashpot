---
status: accepted
date: 2026-12-31
---

# Refuse a Claude Code sub-agent's Issue work commands in a hook

A Sub-agent's `dashpot work stop` ends the Agent Run it shares with its
session, and with it every Worker Assignment of a Lead. Codex and OpenCode tell
a Sub-agent's shell from its session's, so `dashpot work` refuses its commands
there, all but `forget-subagents`
([ADR 0067](0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)).
A Claude Code Sub-agent's shell has its session's own identity. `work start`
from another Worktree is refused as running where the session is not, but
nothing refused `stop`. Only the Worker's brief forbade it, in prose
([#944](https://github.com/ned2/dashpot/issues/944)).

Claude Code does say who runs a command, to a `PreToolUse` hook: its input has
an `agent_id` for a Sub-agent's call and none for the main session's. Such a
hook can also refuse the call. Until now Dashpot's hooks have only observed.

## Decision

**A Dashpot hook may refuse a command, and this one does.** `dashpot integrate
claude-code` also registers `PreToolUse` for the `Bash` tool. The hook denies a
Sub-agent's `dashpot work start`, `stop`, `relocate`, `assign`, `unassign` and
`forget-subagents`, and gives the model the reason: they belong to the main
session. `work show` runs as before.

- **`agent_id` alone decides whose command it is.** A session started with
  `--agent` has an `agent_type` too, and its commands are its own.
- **It fails open.** A call the hook cannot read, or a hook that fails, prints
  no JSON or outlives its timeout, lets the command go ahead. It never exits
  with status 2, which would block the command.
- **It writes nothing.** The event is no evidence of a session's state, so it
  reaches no hook record and is not in the Event Log.

**It is a safety net, not a boundary.** It guards against a Sub-agent's
mistake. The rule that a Worker runs no `work` command stays in the brief and
in this Repository's instructions, for these reasons:

- Claude Code documents a handler's `if`, which chooses the calls the hook
  runs for, as [best-effort](https://code.claude.com/docs/en/hooks), and
  another release may match differently.
- The hook judges shell text by a small reading of it, not a shell's. It finds
  the command alone or in a list, a pipeline, a subshell, a substitution or a
  condition, behind `uv run`, `python -m`, `env`, `timeout` and their like, and
  by any path. It lets run what it cannot tell from the text: a command inside
  a quoted string, as `bash -c` takes, one named through a variable, one behind
  a program it does not know, and anything after a here-document. Text whose
  quotes it cannot pair, as around a substitution that holds a here-document,
  runs whole. A mention, as in a commit message or a search, is not a command
  and runs.
- Only the Bash tool is watched.

**The `if` is `Bash(*dashpot work *)`.** Measured on Claude Code 2.1.358
([harness reference](../agent-harness-server-client-reference.md#refusing-a-sub-agents-command-at-21358)),
it ran the hook for all 18 ways tried of writing a changing command, where
`dashpot work *` and `* dashpot work *` each missed some. It also runs the hook
for a mention, and for some calls that name no such command: Claude Code
documents that such a pattern runs the hook anyway on `$()`, backticks or
`$VAR`, and on text it cannot split. So the hook reads the command itself and
never takes a run as the answer. For any other call no process starts. That
held for `echo $HOME` too, which the documentation would have run it for.

**The answer comes before the publisher loads.** The command waits for it, so
the hook decides with the standard library alone, as
[ADR 0226](0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md)
does for Codex's `PostModelRequest`. It took about 29 ms, over half of that
Python's own start, against [ADR 0190](0190-load-only-what-a-command-runs-and-read-records-without-models-for-a-key.md)'s
200 ms for a hook event.

**It is one more subscription of the same publisher command.** So `--status`,
`--remove` and the record of
[ADR 0197](0197-record-the-hook-events-integrate-registers.md) treat it like the
others: an installation from before it reads as having an update that adds
`PreToolUse(Bash)`, or as missing it where there is no record. `--status` also
reports an update where the handler's `if` is not the one this release writes.

**No Worker definition for Claude Code or Codex.** This amends
[ADR 0093](0093-install-an-opencode-worker-agent-that-cannot-move-sessions.md),
which installs none because "there is nothing to deny". That is so of moving a
session, and not of the rest of what a brief leaves to the Lead. The maintainer
decided on [#646](https://github.com/ned2/dashpot/issues/646) (2026-12-30) for
this hook instead. A definition binds only a Worker launched as that agent, and
nothing makes a Lead choose it. The hook holds for every Sub-agent, however it
was launched and at any depth. Codex needs neither, since `dashpot work` itself
refuses a Codex Sub-agent's commands there, all but `forget-subagents`.

## Considered options

- **An `if` for each way of writing the command.** Rejected: one rule goes in
  one `if`, and each measured pattern without a leading `*` missed some.
- **No `if`, with the hook reading every Bash call.** Rejected: it would add a
  process to every command of every session on the machine.
- **Refuse in `dashpot work` itself.** Not possible: nothing the command can
  read tells a Sub-agent's shell from its session's.
- **Trust the `if` and deny whatever it runs the hook for.** Rejected: it would
  refuse `work show`, a commit message, and `echo $(date)`.
- **Deny `gh pr merge` and `dashpot worktree` too.** Out of scope: neither is
  the shared session's Issue work.

## Consequences

- The whole Bash call is refused, so nothing else in a compound command runs.
  The reason says so.
- An in-process teammate of an agent team is documented to carry an `agent_id`
  too, so it would be refused alike. That was not measured.
- A Sub-agent that develops Dashpot is refused such a command against a fixture
  as well, when it runs it directly in its shell. A test or a script that runs
  it is not.
- Issue work a Sub-agent did change, by a way the hook does not read, is put
  right as before: the main session runs `work start` and assigns its Workers
  again.

---
status: amended
date: 2026-12-29
amended-by: 0231-report-only-a-claude-code-turn-its-hooks-did-not-announce.md
---

# Show a turn no prompt announced as running, from the harness's own report

A record's turn begins at `UserPromptSubmit` and ends at `Stop`. Work that a
goal starts has the end and not the beginning, so a session at work read
`waiting` ([#720](https://github.com/ned2/dashpot/issues/720)):

- **Codex** starts a goal turn itself, with a turn ID of its own, and publishes
  no `UserPromptSubmit` for it.
- **Claude Code** checks a `/goal` when the turn stops. If the goal is not met,
  the same turn goes on after its `Stop`, with no new prompt.

A signal to replace the missing beginning has to say whose turn it is, and must
not arrive late: a session that wrongly reads `running` with nothing to end it
is worse than one that wrongly reads `waiting`.

## Decision

**A turn also begins at a turn report: an event in which the harness says that
the session's own turn is at work, or is over with no `Stop`.** The two
harnesses give one in different ways.

| Harness | The turn is at work | The turn is over |
| --- | --- | --- |
| Codex | `PostModelRequest`, `completed`, on the session's own thread | `PostModelRequest` with another status |
| Claude Code | `TurnContinued`, from Dashpot's mod | `TurnCutShort`, from Dashpot's mod |

Codex runs `PostModelRequest` after each request to the model and waits for it,
so it always comes before the turn's `Stop`. Claude Code has no such hook. Its
mod sees each step of a turn, and a step that follows one with no tool call, in
the same turn, comes after that turn's `Stop`.

### When a report changes the record

- **Work begins a turn only where none runs**, and never the turn that ended
  last. The record keeps the ID of the turn a report began, `reportedTurnId`,
  and of the turn that ended last, `endedTurnId`.
- **An end is taken only for the turn a report began.** Codex publishes no
  `Stop` for a goal turn whose model request fails, so the report ends it. A
  prompt's own turn is left as it was. A Codex follow-up call's `PostToolUse`
  that starts the clock counts as a report, since Codex can run it at the same
  time as the first `PostModelRequest`, and either may then be stored first.
- **Every end ADR 0162 knows still ends the turn**: `Stop`, `Interrupt`,
  `StopFailure`, and the next prompt replaces it.
- **Only the session's own work counts.** Codex names the Sub-agent, or the
  helper thread, whose request it was. The mod ignores a Sub-agent's steps.

As a report of an ask does
([ADR 0223](0223-show-a-claude-code-session-at-a-permission-prompt-as-asking-by-a-mod.md)),
a turn report goes to the session's freshest live record and changes only the
turn. It moves no session, continues no Agent Run, makes no record, and leaves
the last event and its time alone.

### A Codex report that changes nothing starts no publisher

Codex runs the hook after every model request, and nearly all of them change
nothing. `dashpot-codex-hook` therefore reads the stored record first, with the
standard library alone, and exits when the report would leave it as it is. That
takes about 30 ms, where a run of the publisher takes about 190 ms
([measured](../agent-harness-server-client-reference.md#goal-turns-at-01800)).

[ADR 0190](0190-load-only-what-a-command-runs-and-read-records-without-models-for-a-key.md)
allowed reading a record without its model only to commands bound to a key. This
is a second use, on the same terms: it never writes, a test holds it to what the
model reads, and a record it cannot read changes nothing. An event that exits
here is not in the Event Log.

The Claude Code mod decides inside the session, so it runs the publisher once
for each continuation, twice where one is cut short, and never otherwise. It
does so beside the model's request, which does not wait.

## Alternatives considered

- **A tool hook after `Stop`.** It costs a run for every tool call, misses a
  turn that answers with text, and is a Sub-agent's as often as the session's.
- **`stop_hook_active`.** Claude Code sets it on the `Stop` that ends a
  continuation, when the work is over.
- **Codex's `Stop` with a new turn ID.** It too says only that a turn has
  ended.
- **Codex's `PreModelRequest`**, which would show the turn a few seconds
  sooner. It runs before the work, so a turn that fails in between would read
  `running`.
- **Hold the session running while its goal is active.** A goal can wait on a
  person, and Dashpot would have to read each harness's own store of it.
- **Have the mod report `busy` and `idle`**, which ADR 0223 left out. The
  hooks say both already but for a continuation, and every turn would cost two
  runs.

## Consequences

- A Codex goal turn reads `waiting` until its first model response has arrived.
  One that only answers with text reads `running` for a moment at its end.
- Every Codex model request now costs one short hook run, in every turn.
- **Codex runs the new hook only once it is registered and approved.** An older
  integration reads as before until then, and `--status` names what is missing.
  A Claude Code session needs the newer mod, on the terms ADR 0223 gives.
- Two kinds of unannounced turn still read `waiting`: a prompt queued in Claude
  Code's terminal, which runs as a turn of its own, and a Codex turn that a
  person's own `Stop` hook sends on, which keeps the ID of the turn that ended.
- A Codex goal turn that fails without a failed model request has nothing to
  end it, and reads `running` until the next prompt or end. So does one whose
  last request fails after it called a follow-up tool, if that call's hook is
  stored last. Neither was seen.
- A prompt's own Codex turn that fails still reads `running`, as before. So does
  a goal turn that a prompt joined before its first model response, which looks
  the same.
- Amends [ADR 0006](0006-observe-agent-activity-at-turn-boundaries.md): Codex's
  model requests are observed inside a turn, for the turn's sake alone.
- Amends ADR 0190 and ADR 0223, as said above: a hook may read a record without
  its model, and the mod reports a continued turn beside a permission prompt.

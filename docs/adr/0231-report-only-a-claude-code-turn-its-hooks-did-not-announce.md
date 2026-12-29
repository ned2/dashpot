---
status: accepted
date: 2026-12-30
---

# Report only a Claude Code turn its hooks did not announce

[ADR 0226](0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md)
has Dashpot's Claude Code mod report a turn that goes on past its own `Stop`.
A prompt queued in the terminal still read `waiting` while Claude worked on it
([#879](https://github.com/ned2/dashpot/issues/879)). Its `UserPromptSubmit`
runs when it is queued, in the turn then at work. If that turn does not take
the prompt in, the prompt runs once the turn is over, as a turn of its own that
no hook announces.

A mod also hears the settings' hook events, before and after the hooks themselves
run ([measured](../agent-harness-server-client-reference.md#queued-prompts-at-21358)
for a prompt's and for each that ends a turn). So it can know what Dashpot was
told.

## Decision

**The mod reports a step of the session's own turn when the hooks last said that
a turn was over.** It keeps one fact: whether a turn has been announced.

- `UserPromptSubmit` announces one. So does the mod's own report.
- `Stop`, `Interrupt` and `StopFailure` end it.
- Until it hears the first of those ends, the mod takes the turn as announced and
  reports nothing.

This one rule covers a goal's continuation and a queued prompt's turn. It costs
nothing where a prompt starts a turn, where the working turn takes a queued
prompt in, or where a background command's end wakes the session, which runs
`UserPromptSubmit` too. A Sub-agent's steps and events are ignored.

**The report is still `TurnContinued`**, now with the ID of the turn at work,
which need not be the one that stopped. The hook store's rules do not change. A
mod and a publisher of different ages therefore understand each other: an older
publisher shows a queued prompt's turn as running too.

### Order

A report stored after the end of its turn would leave the session `running` with
nothing to end it. The store cannot tell: Claude Code's `Stop` names a prompt,
the report names a turn, and nothing relates the two. The mod keeps the order.

- **A step does not end before its report is stored**, so the turn's `Stop`
  comes after it, as in ADR 0226.
- **A report follows the hooks of a turn cut short.** Claude Code starts a prompt
  queued behind an interrupted or failed turn while that turn's `Interrupt` or
  `StopFailure` hooks still run. Stored after the report, that end would be taken
  for the new turn's. Where the turn cut short was itself reported, the report
  follows that of its end too.
- **It never holds a step up for them.** Where they outlast the step, no
  report is made, and the next step tries again.
- **`TurnCutShort` follows a reported turn that has no `Stop`**: one interrupted
  or failed, as before, and also one that is over with no hook to say so.

A report made twice, or while a turn already runs, changes nothing, by ADR 0226's
rules.

### The mod listens to every settings event

Claude Code refuses a whole module that names an event the release does not know.
`Interrupt` is new in 2.1.335, and the mod is meant to work from 2.1.287. Naming
it would take permission prompts away from the releases between. So the mod
hooks `classic.*` and looks at each event's name, which is what Claude Code's own
documentation of the interface advises. It passes on every event it hears.

## Alternatives considered

- **Report every turn**, which ADR 0226 left out: two runs of the publisher in
  every turn, for the few that need one.
- **Tell a queued prompt by `prompt.submit`**, which names the turn it was queued
  over, and match it to a later `turn.start`. It says what was typed, not what
  the hooks were told, and needs a second rule beside the goal's.
- **A new event name for a turn that begins.** The store would treat it as it
  does `TurnContinued`, and an older publisher would refuse it.
- **Have the store set aside the turn a report finds running**, as it does for a
  prompt, in place of waiting for that turn's hooks. A late report could then
  set aside the turn of a prompt announced after it, whose interrupt would be
  ignored.

## Consequences

- A queued prompt's turn reads `running` from its first request to its end, for
  one run of the publisher, or two if it is cut short. Behind a turn cut short,
  it reads `waiting` until that turn's hooks are done. If its only step ends
  first, it reads `waiting` throughout.
- Where a reported turn is cut short with another prompt queued behind it, that
  prompt's turn starts later than it would, by 0.3 s where measured. Claude Code
  waits for the mod's handling of `turn.complete`, which includes the report.
- [ADR 0162](0162-end-a-claude-code-turn-cut-short-only-when-it-is-the-one-running.md)
  and [ADR 0192](0192-ignore-a-cut-short-turns-end-once-its-session-has-moved-on.md)
  name a queued prompt that reads `waiting` while it runs. That now holds only in
  the case above, or without the mod.
- A permission prompt in a queued prompt's turn is no longer dropped when the
  last listed Sub-agent stops, which ADR 0223 names as a consequence: the turn
  now counts as running.
- A session needs the newer mod, on the terms
  [ADR 0223](0223-show-a-claude-code-session-at-a-permission-prompt-as-asking-by-a-mod.md)
  gives.
- A Codex turn that a person's own `Stop` hook sends on still reads `waiting`.
- Not measured: a release older than 2.1.353 loading the mod, and a queued prompt
  in a `--bg` session, the Desktop app or an IDE extension.
- Amends [ADR 0226](0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md):
  the mod reports by what the hooks announced, no longer by a step that asked for
  no tool.

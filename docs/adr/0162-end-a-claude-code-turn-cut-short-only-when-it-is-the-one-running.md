---
status: accepted
date: 2026-12-27
---

# End a Claude Code turn cut short only when it is the one running

Claude Code publishes no `Stop` for a turn a person interrupts or an API
error ends, so its session read `running` until its next turn stopped
([#736](https://github.com/ned2/dashpot/issues/736)). It publishes another
event for each: `Interrupt`, added in 2.1.335, and `StopFailure`.

Subscribing both and recording them as `Stop` is recorded is not enough, for
two reasons measured on 2.1.358
([spike](../spikes/claude-code-cut-short-turns-spike.md),
[trace](../spikes/measurements/issue-736-claude-trace.jsonl)):

- **Neither hook is waited for.** When an SDK client sends its next prompt at
  once, that prompt's `UserPromptSubmit` hook runs beside the hook of the turn
  before it, and either may finish last. In exploratory runs, whose traces
  were not kept, the old turn's end stored last left the new turn reading
  `waiting` until its `Stop`. Each event names its turn's prompt in
  `prompt_id`.
- **A sub-agent that an API error ends** publishes a `StopFailure` with its
  `agent_id` and no `SubagentStop`. In an exploratory run before this decision
  counted that as its end, it stayed listed and held its session `running`.

## Decision

- **Subscribe both.** The Claude Code integration adds `Interrupt` and
  `StopFailure`. Each fires when a turn ends, not at every tool call, so the
  cost [ADR 0006](0006-observe-agent-activity-at-turn-boundaries.md) declined
  does not arise.
- **Both end a turn as `Stop` does.** The session reads `waiting`, unless a
  sub-agent it lists is still working
  ([ADR 0016](0016-hold-a-session-running-while-its-sub-agents-work.md)).
- **An overtaken turn's end is ignored.** The hook record keeps `promptId`,
  the prompt of the latest `UserPromptSubmit`. When one arrives under another
  prompt while a turn runs, the record keeps the prompt it overtook too, as
  `overtakenPromptId`, until the new turn ends. An `Interrupt` or
  `StopFailure` naming that prompt leaves the new turn running, with its
  clock.
- **Any other end ends the turn it finds**, whether it names an unknown
  prompt or, as every Codex `Interrupt` does, none.
- **A sub-agent's `StopFailure` is its end**, handled as its `SubagentStop`,
  so it also lifts the sub-agent's Cleanup blocker. Only HTTP 400 was
  measured, after which the sub-agent made no further request.

## Considered options

- **Map the events and accept the race.** Rejected: a session at work would
  read `waiting` for a whole turn, and in the exploratory runs it did.
- **Ignore an end naming any prompt but the running turn's.** Rejected: a
  prompt queued in a terminal can run under a `prompt_id` no
  `UserPromptSubmit` named. Its interrupt would be ignored and the session
  left `running`, which is the defect this decision removes. A mistake should
  read `waiting`.
- **Order the events by time.** Rejected: neither payload carries a time, and
  when a hook starts is not when its event happened. In the measured
  prompt races the two hooks started at most 15 ms apart, too close to rely
  on.
- **Apply the rule to `Stop` too.** Rejected: Claude Code finished a turn's
  `Stop` hook before it started the queued prompt's.
- **Subscribe `Interrupt` only where the installed release knows it.**
  Rejected: the hooks are installed once per user, while the release changes
  under them. Dashpot does not read the Claude Code release.

## Consequences

These sessions still read wrong, because Claude Code publishes nothing that
says otherwise, or because Dashpot remembers only one overtaken prompt. Each
is right again once the next turn ends:

- **A prompt queued in a terminal reads `waiting` while it runs**, unless the
  turn it was queued behind takes it in. Its `UserPromptSubmit` fires when it
  is queued, and nothing fires when it starts. That holds however the turn
  before it ended, a `Stop` included, so it is not new here. Dashpot does not
  guess at the start: the same events are published for a prompt the turn did
  take in.
- **An interrupt before the turn's first request can read `running`.** It
  publishes nothing. If Dashpot's `UserPromptSubmit` hook was still going, it
  is killed, and the session read `waiting` when measured moments after that
  hook started; if it had finished while another hook of the person's own
  still ran, the session reads `running`.
- **Two prompts that each overtake a turn, before the first turn's end is
  stored,** can leave the third turn reading `waiting`.

Others:

- **`/clear` straight after Esc** starts its `SessionEnd` hook before the
  `Interrupt` hook has finished. The `Interrupt` finished first in all three
  measured cases, by 54 to 115 ms. Stored second, or stored
  first but stamped later, since the store refuses an end older than its
  record, it would list the ended conversation as waiting until its Host
  Process exits.
- **A late `Interrupt` or `StopFailure` can leave a wrong state.** Its hook may
  store the event up to 10 s after the turn ended, on an overloaded machine; the
  limit was 3 s until [#784](https://github.com/ned2/dashpot/issues/784). The
  rule above only keeps the turn that overtook it running. A late event can
  still show a third turn as `waiting`, list a conversation `/clear` ended,
  place the session at the Worktree it has since left, or drop a sub-agent
  resumed after an API error. The last two can also lift a Cleanup blocker until
  a later event restores it. The longer limit widens that window, and in return
  keeps the event of a hook that needs more than 3 s, whose loss left an
  interrupted session reading `running`.
- **A release before 2.1.335 does not know `Interrupt`.** 2.1.317, the
  supported release when this was decided, skips that
  subscription and keeps the rest, but opens a Settings Warning at every
  interactive start, and runs no hook until it is answered. Headless, it warns
  on stderr. Updating Claude Code removes it;
  [#737](https://github.com/ned2/dashpot/issues/737) has since moved the
  supported release to 2.1.358.
- **Re-running `integrate`.** An existing installation reports `Interrupt`
  and `StopFailure` missing, and `--installed` leaves it unchanged as
  partial, until `dashpot integrate claude-code` runs again
  ([installation](../installation.md#observe-agent-sessions)).
- **Unchanged:** a headless SDK interrupt still kills a background sub-agent
  with neither event, so it goes on holding the session running
  ([#419](https://github.com/ned2/dashpot/issues/419)).
- Amends ADR 0006, whose list of Claude Code's subscribed turn boundaries
  gains both events.

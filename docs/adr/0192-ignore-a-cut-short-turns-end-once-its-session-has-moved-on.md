---
status: accepted
date: 2026-12-28
---

# Ignore a cut-short turn's end once its session has moved on

Claude Code does not wait for an `Interrupt` or `StopFailure` hook, which may
run for 10 s. [ADR 0162](0162-end-a-claude-code-turn-cut-short-only-when-it-is-the-one-running.md)
kept such a late event from ending the one turn that overtook it, and listed
four more ways it could leave a wrong state. With that one hook delayed by 7 s,
Claude Code 2.1.358 produced all four
([#787](https://github.com/ned2/dashpot/issues/787),
[spike](../spikes/claude-code-late-hooks-spike.md),
[trace](../spikes/measurements/issue-787-claude-trace.jsonl)):

- **a.** A third turn read `waiting` while it worked.
- **b.** A conversation `/clear` had ended was listed again, until its Host
  Process exited.
- **c.** A background sub-agent that failed and was then resumed was no longer
  listed, so its Cleanup blocker lifted while it worked.
- **d.** A session that had entered another Worktree was placed back at the
  one it had left, so its `agent-session` blocker lifted.

No payload carries a time, or says which run of a sub-agent it is of. Each
names its turn's prompt in `prompt_id`, and the Worktree that turn was in.

## Decision

A late event **changes nothing**: no state, turn clock, location, sub-agent
list or timestamp, and it reconciles no Agent Run. Dashpot calls an event late
only on what its records hold:

- **A turn's end is late when it names an overtaken prompt (a, d).** The hook
  record keeps `overtakenPromptIds`, a list, in place of ADR 0162's single
  `overtakenPromptId`, and keeps it after the overtaking turn ends. A prompt
  is overtaken when another turn is seen while its own still runs. The
  session's `UserPromptSubmit` shows one. So does an event naming another
  prompt that no `UserPromptSubmit` announced, as a prompt queued in a terminal
  runs: its `EnterWorktree`'s `PostToolUse`, or its end. A `PostToolUse` of a
  turn already overtaken does not make that turn the running one again. A turn
  of another Host Process on the same session overtakes nothing: only the
  process that goes on past a turn can leave its end late.
- **A turn's end lists no session (b).** An end that names a prompt, and finds
  no live record of its session in any of the Repository's stores, records
  nothing.
- **A turn's end does not hold off its session's (b).** The hooks of `/clear`
  and of the turn before it run side by side, so the turn's event can be
  stamped after the `SessionEnd` and stored before it. The store refuses an end
  older than its record; it no longer does when a cut-short turn of the same
  Host Process left that record, unless the session has started again since the
  end. The record must name a prompt, as Claude Code's do: no other harness is
  known to run the two hooks side by side.
- **A sub-agent's `StopFailure` is late when it names the prompt of an
  earlier start (c).** The record keeps `subagentPrompts`, the prompts named
  at the starts of each sub-agent whose ends it has not taken, and a
  Conversation Switch hands them on with the sub-agent. For a listed sub-agent,
  an end naming any but the latest is an earlier start's. An end that unlists
  it is taken as the latest start's, and the earlier ones stay outstanding.
- **Any other end is taken**, as in ADR 0162: one naming an unknown prompt, or
  none, as every Codex `Interrupt` does. A session or sub-agent is never left
  listed as working because Dashpot missed a prompt.

A record keeps the latest eight overtaken prompts, eight of each sub-agent's
starts, and those of eight sub-agents it no longer lists. A turn interrupted
before its first request, or a sub-agent stopped with `TaskStop`, publishes no
end, so its prompt would otherwise stay for good.

## Considered options

- **Decide by time.** Rejected: a hook's start is not when its event happened,
  and the payload does not say when that was.
- **Take a sub-agent's end only when it names its latest start's prompt.**
  Rejected: a sub-agent sent a message while it works publishes no new start,
  and its `StopFailure` then names the prompt of the turn that sent the
  message. It would stay listed with no event left to clear it.
- **Count a sub-agent's starts against its ends.** Rejected for the same
  reason: one whose session stopped it with `TaskStop` publishes no end, so
  once resumed it would stay listed after its real one.
- **Keep the late event's state but not its location.** Rejected: the state is
  as stale as the location.

## Consequences

- **One late event is still taken at its word.** A sub-agent that fails and is
  resumed within the same turn starts and ends under one `prompt_id`, so its
  late `StopFailure` looks like a current one. It is no longer listed while it
  works, and its `sub-agent` blocker lifts. A command it runs inside a
  Worktree still blocks that Worktree as a `process`; between commands
  nothing does. Its next `SubagentStart` lists it again.
- **A sub-agent's end can still be misread** if the sub-agent was sent a
  message, failed, and was resumed before the event was stored. The event
  names a prompt none of its starts did. This was not produced.
- **A queued prompt's own late end is taken at its word** when nothing
  before it named that prompt. Where a prompt queued behind a turn runs, is cut
  short, and is overtaken in its turn, its late event can still show a later
  turn as `waiting`, or place the session at the Worktree it has left. It
  could as well be the running turn's end, so Dashpot takes it. This was not
  produced.
- **A sub-agent's failure that is late across `/clear` can leave it listed.**
  The event names the ended session, while the sub-agent is listed on the one
  that followed, and nothing clears it there until it is resumed and stops, or
  its Host Process exits. This was so before this decision, blocks a Cleanup
  rather than lifting one, and was not produced.
- **Stated on 2026-12-31 for
  [#943](https://github.com/ned2/dashpot/issues/943): a `SubagentStop` stored
  that late leaves the sub-agent listed too, and a person can clear it,**
  neither of which the consequence above says. The end, of either kind, names
  the session `/clear` ended and is stored just after the `SessionStart` of the
  one that followed. A person sees the new session running and its `sub-agent`
  blocker holding off Cleanup across the Repository. It clears when the Host
  Process exits, or at once with `dashpot work forget-subagents <session>
  --agent <id>`, given the new session. Hook events published in that order
  reproduce it; it has not been seen in a real session, and the maintainer
  chose to document it rather than fix it
  ([#792](https://github.com/ned2/dashpot/issues/792)).
- **Two Host Processes on one session** share its record, so a late end of one
  that arrives after the other's prompt still reads `waiting`. The record names
  the process of its latest event, so where the other process compacts during
  this one's turn, its next prompt counts as overtaking. If both then compact,
  this one's end is ignored, and the session reads `running` until a later
  turn ends.
- **A session the Repository has no record of is not listed by its cut-short
  turn's end**, but by its next event. Either its earlier events were lost, or
  the hooks were installed while it ran, or a shell `cd` took it here from
  another Repository during that turn. Until then only a process with its
  working directory in the Worktree blocks a Cleanup there.
- **A conversation cleared and resumed back** before the late event was stored
  has a live record again, which keeps no prompt of its earlier turn. The
  event then reads as the end of the turn it finds, and places the session
  where the earlier turn was. This was not produced.
- **A queued prompt that enters no Worktree** still reads `waiting` while it
  runs, as ADR 0162 records.
- **Records written before this decision** hold `overtakenPromptId`, which is
  no longer read, and no prompts of sub-agents' starts. An event already late
  at the upgrade is judged without them.
- Amends ADR 0162: its rule for an overtaken turn's end, and its consequences
  on late events. Amends
  [ADR 0132](0132-refuse-a-session-end-only-on-another-named-host-process.md):
  a newer record that a cut-short turn left no longer refuses its session's end.

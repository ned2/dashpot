---
status: amended
date: 2026-12-28
amended-by: 0229-name-a-listed-sub-agents-way-out-by-the-host-process-that-runs-it.md, 0230-keep-a-sub-agent-of-another-live-host-process-through-its-sessions-move-end-and-supersession.md
---

# Let a person forget named sub-agents of any session

A sub-agent stays listed as working until its `SubagentStop`, or until the
Host Process that runs it is gone
([ADR 0016](0016-hold-a-session-running-while-its-sub-agents-work.md),
[ADR 0107](0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md)).
Some sub-agents stop without one: a Codex child interrupted through its own
thread ([#374](https://github.com/ned2/dashpot/issues/374)), and a Claude Code
sub-agent its session stops with `TaskStop`, or one a headless SDK interrupt
kills ([#419](https://github.com/ned2/dashpot/issues/419)). While listed, it
holds its session running and blocks removal of every Worktree of the
Repository.

[ADR 0095](0095-keep-an-ended-sessions-sub-agents-listed-until-they-stop.md)
gave a person `dashpot work forget-subagents <session-id>`, for a session that
has ended. A live session had no way out but its own end, which costs a Lead
its Agent Run and its other Workers
([#475](https://github.com/ned2/dashpot/issues/475)).

## Decision

**`dashpot work forget-subagents <session-id> --agent <id> [--agent <id> ...]`
forgets the named sub-agents of a session, live or not.** It works the same
whether the session's Host Process is live, unknown or gone, and on an ended
record, so it probes no process. Without `--agent` the command is as ADR 0095
decided: it forgets all the sub-agents of an ended session, and touches no
live one.

**Only a person runs it.** It asserts that the sub-agent no longer works, and
Dashpot has no evidence of that: the listing is the evidence, and says the
opposite. A Lead that believes its Worker stopped is what the `sub-agent`
blocker guards against. The bundled skills say that an agent never runs it on
its own sub-agents or on its siblings. No code enforces it, as none enforces
who passes `--despite-subagents`
([ADR 0112](0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md)).

**It takes the named IDs out of every record of the session and changes
little else.**

- It reaches every hook store the Repository's sessions publish to, the global
  one included. That covers the records a moved session left behind
  ([ADR 0102](0102-clear-a-stopped-sub-agent-from-the-records-a-moved-session-left-behind.md)),
  each of which would hold the blocker alone, and a sub-agent tagged with
  another Host Process, whose tag goes with it.
- Each record is read again under its locks and changed there, so a hook's
  concurrent update is kept. It is changed as stored JSON: a field a newer
  Dashpot wrote, or one this Dashpot cannot read, stays as it is.
- A record that read `running` only because of these sub-agents is written
  `waiting`, as their `SubagentStop` would leave the session's current record.
  A session in its own turn stays `running`. The same rule applies to a record
  left at another Worktree, whose state nothing reads.
- An ended record left with no sub-agent is removed, as its last
  `SubagentStop` would remove it.
- The start prompts kept for a forgotten sub-agent stay
  ([ADR 0192](0192-ignore-a-cut-short-turns-end-once-its-session-has-moved-on.md)).
  The end of that start has not come, and if it comes late it must not end a
  later start.
- The session's Agent Run, Issue Binding and Worker Assignments are untouched.

**Naming a sub-agent the session does not list does nothing.** The command says
so and succeeds, so it can be run again safely. A later `SubagentStart` of a
forgotten sub-agent lists it again, and so does the follow-up call that starts
a Codex sub-agent's next turn
([ADR 0161](0161-observe-a-codex-sub-agents-follow-up-turn-from-the-call-that-starts-it.md)).

**Two refusals.** When sessions of two harnesses share the ID and both list a
named sub-agent, the command asks for `--harness`. When a record cannot be
changed, it refuses on one line that names the record and says what it had
already forgotten; running it again finishes the work.

**The Event Log records the IDs.** The command's outcome has the action
`forgotten` and the forgotten IDs in `dashpot.sub_agent.ids`. A refusal
records those forgotten before it. The form without `--agent` records its IDs
too, which it did not before.

## Considered options

- **Forget all of a live session's sub-agents when no `--agent` is given.**
  Rejected: a live session usually has others at work, and a sub-agent started
  since the person looked would go with them. Naming each one makes the
  assertion exact.
- **Let a Lead run it for a Worker it stopped.** Rejected by the maintainer:
  that is the agent whose mistake the blocker is there to catch.
- **Refuse an ID the session does not list.** Rejected: its `SubagentStop` may
  arrive first, and the person's aim is met either way.
- **Compare each record with what was read, as the ended form does.** Not
  needed: that form deletes a whole record. This one names what it removes, so
  it is right whatever else a hook wrote meanwhile.
- **Drop the Worker Assignment too.** Rejected: an assignment is the Lead's own
  declaration
  ([ADR 0096](0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md)),
  and `work unassign` is how it ends one.

## Consequences

- Amends ADR 0095: `forget-subagents` reaches a live session's records when a
  person names the sub-agents, and its outcome names those it forgot.
- Amends
  [ADR 0008](0008-let-management-commands-mutate-on-explicit-invocation.md):
  the command also changes, in the hook records of the session a person names,
  the listing of the sub-agents they name.
- Amends ADR 0107: with `--agent` the command reaches a gone record kept for a
  sub-agent another Host Process runs.
- Amends
  [ADR 0097](0097-carry-a-live-sessions-sub-agents-through-its-own-session-start.md)
  and ADR 0161, which bound an unreported stop by the command only once the
  session has ended: with `--agent` it need not have.
- Forgetting a Claude Code Worker its Lead assigned swaps the blocker for a
  warning. The Worker is then unlisted and still assigned, so an offer to
  remove its declared Worktree says it may be waiting
  ([ADR 0206](0206-warn-of-an-assigned-worker-not-listed-as-working-beside-the-worktree-it-was-sent-to.md)),
  until its Lead runs `work unassign`. The command says so of every named
  Worker still assigned, one it finds no longer listed included, so a run that
  finishes a refused one says it too.
- A sub-agent forgotten by mistake is unprotected while it works on, until its
  next start or follow-up. Its tool calls do not list it again.
- A hook event that read the session's records just before the command changed
  them can list the sub-agent again, as when the session is moving to another
  Worktree. That errs toward blocking, and running the command again clears it.
- The `sub-agent` blocker's text still names a live session's end as its way
  out, and does not name this command.
- Corrected for [#716](https://github.com/ned2/dashpot/issues/716): for a live
  session that Codex's managed daemon hosts, the blocker's text now does name
  `forget-subagents`, without `--agent`, as the step after ending the session.
  For any other live session the consequence above still holds, and in no case
  does the text offer the `--agent` form.
- Amended by [ADR 0229](0229-name-a-listed-sub-agents-way-out-by-the-host-process-that-runs-it.md)
  ([#829](https://github.com/ned2/dashpot/issues/829)): the text names the
  command for any live session whose end leaves a sub-agent listed, and gives
  the `--agent` form where the plain one would miss a record.
- Amended by [ADR 0230](0230-keep-a-sub-agent-of-another-live-host-process-through-its-sessions-move-end-and-supersession.md)
  ([#866](https://github.com/ned2/dashpot/issues/866)): an ended record that
  names no Host Process is left listing none, for observation to prune, where
  this decision removes one left with no sub-agent.

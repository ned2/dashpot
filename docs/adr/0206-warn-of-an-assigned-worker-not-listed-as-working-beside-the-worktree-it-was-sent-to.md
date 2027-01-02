---
status: amended
date: 2026-12-28
amended-by: 0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md
---

# Warn of an assigned Worker not listed as working beside the Worktree it was sent to

**Note, 2027-01-03.** The consequences below say that a Worker whose assignment
is in a Work Store record that cannot be read is covered by the general note
alone. That no longer holds for another Worktree's Work Store: the same
surfaces name the store or the record and say that a warning may be missing,
and the JSON carries it as `unreadAssignments`. Like the warning, it blocks
nothing and is outside the fingerprint
([#1049](https://github.com/ned2/dashpot/issues/1049)).

A Claude Code sub-agent that ends its turn to wait on its own background work
is not listed as working until it resumes
([ADR 0188](0188-leave-a-claude-code-sub-agent-unlisted-while-it-waits-on-its-own-background-work.md)).
Meanwhile no `sub-agent` blocker covers it, so Cleanup can offer to remove the
Worktree it was sent to, and a Worker partway through its Issue loses its
checkout ([#773](https://github.com/ned2/dashpot/issues/773)). Every offered
removal says that such sub-agents are not checked, in the same words for every
Worktree, so a person cannot tell where the risk is real.

Dashpot often knows more. A Lead that ran `work assign` declared which
Worktree each Worker's commands run in
([ADR 0096](0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md)).

## Decision

**A removal that is offered names each Worker declared to work in that
Worktree and not listed as working.** The Cleanup preview, the dashboard's
Cleanup dialog and `dashpot worktree check` say, beside the Worktree:

> A Worker assigned to example/project#472 was declared to work in this
> Worktree, and is not listed as working. It may have finished, or may be
> waiting on background work of its own. Check with its Lead, Claude Code
> session 6f0c… at /repo, before removing the Worktree.

**It warns and never blocks.** What blocks a Cleanup, what a person's Sub-agent
Override acknowledges
([ADR 0112](0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md))
and what a confirmation compares are unchanged. The warning is outside the
preview's fingerprint, so an assignment that appears between the preview and
its confirmation does not make the preview stale, as with the assignments a
`sub-agent` blocker lists.

**The declaration is quoted, not believed.** ADR 0112 rejected treating an
assignment's Worktree as the Worker's location. Here it only adds a warning to
the declared Worktree. It clears no other Worktree and lifts no block. Where a
surface gives the general note, the note stays beside the warning, for the
sub-agents no Lead assigned.

**Which Workers count:**

- Claude Code's only, the harness whose unlisted wait was measured.
- Those of an Agent Run that is not orphaned. A Lead of unknown liveness
  counts, as it does for the `sub-agent` blocker. Observation reports nothing
  of an Orphaned Agent Run's Workers, and there is no Lead to ask.
- Those the `sub-agent` blocker does not count. It counts every record that
  may list a working sub-agent, more than `work show` reads for an assigned
  Worker, so a Worker it covers is not warned of as well.

**It is said where the removal is offered.** Like the general note, the text
leaves it out while another blocker holds the Worktree, and gives it where the
Sub-agent Override is offered. A dry run and a refused `worktree remove` say it
too, since the next command may be the removal. The JSON of the preview and the
check carries the Workers as `unlistedWorkers`, whether or not the Worktree is
offered. Two Workers of one Lead on the same Issue read the same, so the text
says it once and the JSON holds both.

## Considered options

- **Block on it.** Rejected: a finished Worker looks the same as a waiting
  one, and its assignment lasts until its Lead's run ends or `work unassign`
  removes it. Every finished Worker's Worktree would be held for as long as its
  Lead runs.
- **Warn only of a Worker known to wait.** No hook says which one waits, as
  ADR 0188 measured.
- **Warn for every harness.** Rejected: an assigned Codex or OpenCode Worker
  that is not listed was not measured to be waiting, so the warning would
  mostly name finished Workers.
- **Make a new assignment change the fingerprint.** Rejected: it would refuse a
  confirmation for a fact that holds nothing.

## Consequences

- The warning also shows for a finished Worker of a Lead that still runs. That
  is accepted. The bundled `dashpot-execute-issues` skill has a Lead run
  `work unassign` once a Worker has handed back and none of its background
  work is running, which ends the warning.
- A Worker no Lead assigned, and one whose assignment is in a Work Store record
  that cannot be read, are covered by the general note alone.
- The text report of a `worktree remove` that goes straight through says
  nothing of the Worker, since there is no offer left to weigh; its JSON holds
  the preview's `unlistedWorkers`. A person who wants the warning runs
  `worktree check` or `--dry-run` first.
- An exact signal of the wait from Claude Code would make this unnecessary, as
  it would ADR 0188's decision.

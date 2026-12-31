---
status: accepted
date: 2026-12-31
---

# Bind one Issue when one Pull Request closes several

An Agent Run is bound to exactly one Issue. Two kinds of work involve several,
and [#215](https://github.com/ned2/dashpot/issues/215) asks what Dashpot should
show for each:

1. **Several Issues, one Pull Request.** One session rolls small neighbouring
   Issues together, to save review and CI round-trips. PR #216 closed #204,
   #207 and #211 from a session bound to #211 alone, and Dashpot showed no
   Agent Run on the other two.
2. **Several Workers, each with its own Issue, Worktree and Pull Request**,
   under one Lead, as
   [ADR 0092](0092-ship-a-user-invoked-execute-issues-skill-for-every-harness.md)
   supports.

The second is decided.
[ADR 0096](0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md)
attributes each Worker to its Issue by a Worker Assignment on the Lead's one
Agent Run, so the Arc's own binding is not the only attribution. Its Workers
stay Sub-agents of the Lead on every harness
([ADR 0124](0124-keep-sub-agent-workers-and-qualify-root-session-workers-per-harness.md),
which decided [#479](https://github.com/ned2/dashpot/issues/479)). ADR 0096
left the first case open. This decides it.

## Decision

**The session holds one Issue Binding, on the primary Issue.** The maintainer
decided this on #215 (2026-11-03). The primary Issue is the one the session
names to `dashpot work start`. The others are **rolled in**: they have no
binding, secondary or equal.

- **The Pull Request discloses the rest.** It names every Issue it closes,
  gives each GitHub Issue its own closing line, and says in its body which were
  rolled in.
- **A rolled-in Issue shows no Agent Run of its own in Dashpot, and that is
  expected.** Its row and its Issue view show no activity from this work. In a
  GitHub Project, once the Pull Request is open, the Issue view of every Issue
  it closes lists it as a Linked Pull Request. That is a weaker and later signal
  than a binding, and it says nothing about a session. A Local Issue keeps no
  Linked Pull Requests, so it never shows even that.
- **The binding stays on the primary Issue until the work is finished.** `work
  start` on a rolled-in Issue would not add it. It would end the run and begin
  one on that Issue, and end a Lead's Worker Assignments with it.

**A Worker given several Issues for one Pull Request follows the same rule.**
Its Lead assigns it to the primary Issue alone, so a rolled-in Issue never reads
`running` for that Worker, and the Pull Request closes them all. The Lead does
not assign it to the others as well: a Worker has one Worker Assignment at a
time, and a second `work assign` that names another Issue replaces the first and
says `reassigned`.

Neither a binding nor an assignment is evidence of more than attribution. It
does not show that a session or a Worker is in a Worktree or has finished, and
it gives no authority to move either.

## Considered options

- **One primary binding and ordered secondary ones.** Each rolled-in Issue
  would show the run. But every reader of the Work Store and of a published
  Agent Run would have to handle several Issues, and `work` would need commands
  to add and drop one. That is a lot of contract for the visibility of small
  roll-ins.
- **Several equal bindings.** The same cost, and no Issue would then be the one
  the run, its Issue Worktree or its row is about. Each Issue would also read
  `running` whichever of them the session was working on.
- **An Agent Run for each Issue.** This reopens
  [ADR 0009](0009-hold-one-agent-run-per-session-across-worktrees.md), which
  holds one active run per session, for work that is one session's in one
  Worktree.
- **Switch the binding from Issue to Issue as the work moves.** `work start`
  allows it, but review and CI are for all of them at once, so the run would
  end bound to whichever Issue came last.
- **Infer the roll-ins** from the Pull Request's closing lines or from commit
  messages. An Issue Binding is only ever declared, and the Linked Pull
  Request already shows what the closing lines say.

## Consequences

- No Work Store, query, command or lifecycle contract changes, and no
  implementation follows from this.
- The domain language, [Agent sessions](../agent-sessions.md#one-pull-request-several-issues)
  and both bundled skills state the rule.
- Someone who reads the Issues pane before the Pull Request is open cannot see
  that a rolled-in Issue is being worked on, and may start it a second time.

---
status: accepted
date: 2026-12-29
---

# Let a person remove a Finished Worktree while sub-agents are listed

While any Agent Session of a Repository lists a working sub-agent, every
Worktree of that Repository is blocked, because no hook says which Worktree a
sub-agent works in
([ADR 0066](0066-block-worktree-removal-while-a-sub-agent-is-working.md)). A
person running several Leads almost always has a sub-agent listed, so
Worktrees whose Pull Requests merged long ago pile up, and each needs a
Sub-agent Override
([ADR 0112](0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md))
that names sub-agents with nothing to do with it
([#817](https://github.com/ned2/dashpot/issues/817)). An assertion a person
must make every time stops being checked.

What the block protects is work: a change not committed, a commit that has
not landed, and the checkout an agent is using. For a Worktree whose Branch
has landed, Git and GitHub can show that the first two are not there.

## Decision

**A Finished Worktree is offered to a person with a warning in place of the
`sub-agent` block.** A Worktree is finished only while all of this is known
to hold:

- A Branch is checked out, at the commit the Branch names.
- The Branch has a merged Pull Request of its own: from this repository and
  not a fork, from a Branch of exactly that name, merged into the Integration
  Branch, with a head commit equal to the Branch's tip.
- Git finds the Branch's work on the Integration Branch, by commits or by
  content
  ([ADR 0017](0017-observe-branch-integration-by-content-when-commits-are-unreachable.md)).
- Nothing else blocks the Worktree: it is clean, unlocked, unoccupied, not
  protected, and holds no other Worktree and no process.
- The processes inside it were all checked
  ([ADR 0104](0104-block-worktree-removal-while-a-process-runs-inside-it.md)).
- No Worker is assigned to it, listed or not, and every Agent Run record that
  could assign one could be read.
- Every hook record that could place an Agent Session in it could be read in
  full. Elsewhere Dashpot skips a hook record it cannot read; here that record
  could be the session using the Worktree.

Whatever is not known fails its condition, and the block stays. That covers a
Pull Request that is missing or cannot be read, and a GitHub that is
unreachable, signed out or rate limited.

**Git's integration state alone is never enough.** A Branch with no commits
of its own reads as integrated, as one that landed by a fast-forward does, and
so does a Branch whose later commit undoes its work
([#820](https://github.com/ned2/dashpot/issues/820)). Both are what an agent's
Worktree looks like when its work starts. The Pull Request's head commit tells
them apart. When the Pull Request merged at this tip and Git does not find the
work, the two disagree: the block stays, and the message says so and suggests
a fetch.

**Any Worker Assignment to the Worktree keeps the block.** A Claude Code
Worker that waits on background work of its own is not listed
([ADR 0188](0188-leave-a-claude-code-sub-agent-unlisted-while-it-waits-on-its-own-background-work.md)),
so an assignment counts whether or not its Worker is listed, whatever its
harness, and even on an Orphaned Agent Run. An assignment to another Worktree
clears nothing, because it is a declaration and not a location
([ADR 0096](0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md)).
One to a path that is no longer a Worktree of this Repository keeps the block
too, since `git worktree move` may have brought it here, whatever is at the old
path now. A Work Store
that cannot be listed counts as unread, and so does the one of a locked
Worktree whose directory is away.

This qualifies
[ADR 0206](0206-warn-of-an-assigned-worker-not-listed-as-working-beside-the-worktree-it-was-sent-to.md):
an assigned Worker that is not listed still blocks nothing by itself, but while
some sub-agent is listed it keeps the Worktree it was sent to from being a
Finished Worktree.

**Only a person gets this.** An agent's `worktree remove` and `worktree check`
answer as they did, with one line added that says why. A command is taken as a
person's only when nothing suggests an agent, on the evidence that finds an
enclosing Agent Session: no variable a harness gives the shells it prepares is
set, and every ancestor process was followed to the first and none is a
harness. A sub-agent's shell and one OpenCode prepared are found that way too.
An ancestry that cannot be followed is a doubt, and a doubt keeps the block.
The dashboard holds to the same test.

**It is one verdict, and it is checked again.** The Cleanup preview,
`dashpot worktree check` and the check before each step share one function,
which names every condition that fails. GitHub is asked when a preview or
check is made, again when the Cleanup is confirmed, and again before each step
up to the Worktree's removal; the local conditions are read after its last
answer. A sub-agent that starts or stops between the preview and its
confirmation makes the preview stale. Before a step, one the preview did not
name refuses that step.

**GitHub is asked only when the answer can matter:** sub-agents are listed, a
person asks, and every condition but integration holds. The request goes
through the GitHub gateway and holds to its Rate Limit Pause. Passive
observation asks nothing new.

**The Sub-agent Override is unchanged** for a Worktree that is not finished,
and stays a person's. One given exactly for a Finished Worktree is not needed,
and is accepted and recorded all the same.

## Considered options

- **Trust the integration state Dashpot already observes.** Rejected: it needs
  no request, but a new Branch and a landed one read the same.
- **Trust the merged Pull Request alone.** Rejected: GitHub's answer says
  nothing of whether this Repository's Integration Branch holds the work, and
  ADR 0019 deletes nothing Git does not find there.
- **Lift the block for agents too.** Rejected: a Lead would remove Worktrees
  while its own Workers run. It can wait for them, and a person is the one who
  can judge the risk that is left.
- **Narrow the block by where assignments say the Workers are.** Rejected as
  ADR 0112 did: a declaration is not evidence of location.
- **Cache GitHub's answer between the preview and the steps.** Rejected: a
  Branch can move, and the request is one small query.
- **Ask for a separate acknowledgement of the warning.** Rejected: it would be
  the Override's toggle again, ticked every time. On the command line that
  leaves the warning to be read beforehand in `dashpot worktree check` or a
  `--dry-run`: a plain `dashpot worktree remove` is its own confirmation, as it
  is for every other Cleanup
  ([ADR 0019](0019-remove-branches-and-worktrees-on-explicit-confirmation.md)),
  and names the sub-agents in its report, after the removal.

## Consequences

- A sub-agent can still be working in a Finished Worktree, unlisted by any
  assignment and between commands. It would lose its checkout and the ignored
  files in it, but no uncommitted change and no commit. The warning says so.
- The person test can be fooled. An agent that starts a command detached from
  its harness and without its variables looks like a person. The test stops
  an agent following its ordinary path, not one set on evading it; the bundled
  skills still tell a Lead to wait. It also errs the other way: a person's
  shell started from an agent's, or a tmux server that inherited a harness's
  variables, keeps the block, and the message names the evidence.
- A Branch deleted and made again under the same name at the very commit that
  merged is not told apart from the one that landed. It has no commit that is
  not on the Integration Branch.
- An assigned Worktree that is removed leaves its assignment behind, which then
  keeps every Worktree of the Repository from being finished until the Lead runs
  `dashpot work unassign` or its Agent Run ends. The message says so.
- A Local Markdown Project has no Pull Requests, so nothing changes there
  ([#833](https://github.com/ned2/dashpot/issues/833)).
- A Cleanup of a Finished Worktree waits on GitHub at its preview, its
  confirmation and up to two steps. In the dashboard that runs off the event
  loop.
- The JSON of the preview and of `worktree check` gains `subAgentWarnings`,
  `finished` and `personDoubt`.

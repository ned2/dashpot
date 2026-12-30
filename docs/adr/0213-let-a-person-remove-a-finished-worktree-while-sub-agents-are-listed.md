---
status: amended
date: 2026-12-29
amended-by: 0222-read-a-landed-branch-that-later-undid-work-as-unintegrated.md, 0246-let-a-local-markdown-project-name-the-github-repository-of-its-pull-requests.md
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
them apart. The verdict is a fact of its own beside the Branch's integration,
which stays Git's alone
([ADR 0018](0018-assess-remote-tracking-branch-integration.md)).

When the Pull Request merged at this tip and Git does not find the work, the
two disagree and the block stays. The commit the merge put on the Integration
Branch says why. If the local Integration Branch lacks it, the message says to
fetch. If it is there, the work landed and its content is not there now, as
after a revert: the message says so, and the dialog drops its hint to fetch,
which would change nothing.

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
The dashboard holds to the same test. This is a safeguard and not a security
boundary: it stops an agent following its ordinary path, not one set on
evading it.

**It is one verdict, and it is checked again.** The Cleanup preview,
`dashpot worktree check` and the check before each step share one function,
which names every condition that fails. Before each step up to the Worktree's
removal every local condition is read again, the Branch's tip included, and
one that no longer holds refuses the step. GitHub is asked at the preview and
once more on confirmation, before the first step, and not between steps: the
remote Branch goes before the Worktree and the Worktree before the local
Branch, so a request that failed between them would leave the Cleanup half
done. Each step is held to that answer, which stands for one Branch name at
one commit.

**The listed sub-agents are a warning only, and hold a confirmation to
nothing.** One that starts or stops after the preview does not make it stale.
A new sub-agent says nothing about this Worktree, as ADR 0206 reasons for its
own warning. If it is assigned to the Worktree, runs a process in it or
changes a file in it that Git does not ignore, a condition fails when it is
read again, and the step is refused. So is one that would delete an ignored
path the preview did not list. In a list of several Worktrees
([#818](https://github.com/ned2/dashpot/issues/818)), one new sub-agent would
otherwise hold up every Worktree left. `dashpot worktree remove` names the
sub-agents before its first step, and the report names those listed when the
Worktree was removed, not those of the preview.

**GitHub is asked only when the answer can matter:** sub-agents are listed, a
person asks, and every condition but integration holds. The request goes
through the GitHub gateway and holds to its Rate Limit Pause. Passive
observation asks nothing new.

**`worktree check` gives a person Dashpot's own remove command** wherever
sub-agents are listed, in place of `git worktree remove` and `git branch`,
which would skip every check above. What it asks of a Branch beyond a Cleanup,
that no commit is unpushed or unmerged, stays its own and is no part of what
finished means. The text prints a remove command only for a Worktree that is
removable; the JSON gives it in either case.

**The Sub-agent Override is unchanged** for a Worktree that is not finished: it
still needs the exact set the person vouched for, and stays a person's. One
given exactly for a Finished Worktree is not needed, and is accepted and
recorded all the same.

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
- **Keep the preview's answer from GitHub for the removal.** Rejected: a
  dialog can stay open for hours, and the request is one small query.
- **Ask GitHub before every step.** Rejected: it would leave a Cleanup half
  done when GitHub fails, and guard against little. A merged Pull Request
  stays merged, and the Branch's tip is compared before each step anyway.
- **Make the preview stale when a sub-agent starts.** Rejected: it would send
  a person round again for a fact that says nothing about the Worktree, and
  with several Leads running it might never settle.
- **Ask for a separate acknowledgement of the warning.** Rejected: it would be
  the Override's toggle again, ticked every time. On the command line that
  makes `--dry-run`, or `dashpot worktree check`, the way to read the warning
  and still decide: a plain `dashpot worktree remove` is its own confirmation,
  as it is for every other Cleanup
  ([ADR 0019](0019-remove-branches-and-worktrees-on-explicit-confirmation.md)),
  and prints the warning before its first step without stopping.

## Consequences

- A sub-agent sent to a Finished Worktree that no assignment names can still
  lose its checkout and the ignored files in it, when it has done nothing there
  yet, or is between commands and has changed only files Git ignores. It loses
  no uncommitted work and no commit. The warning says so.
- The person test can be fooled. An agent that starts a command detached from
  its harness and without its variables looks like a person. The bundled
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
- A Cleanup of a Finished Worktree waits on GitHub at its preview and its
  confirmation. In the dashboard that runs off the event loop.
- One request can ask about several Branches, which a list of Finished
  Worktrees needs.
- The JSON of the preview and of `worktree check` gains `subAgentWarnings`,
  `finished` and `personDoubt`, and the report of a removal its own
  `subAgentWarnings`.
- Amended by [ADR 0222](0222-read-a-landed-branch-that-later-undid-work-as-unintegrated.md):
  a landed Branch whose later commit undoes its work now reads as unintegrated,
  save for the cases listed there. Git's state alone is still not enough, since
  a Branch with no commits of its own reads as integrated.
- Amended by [ADR 0246](0246-let-a-local-markdown-project-name-the-github-repository-of-its-pull-requests.md):
  a Local Markdown Project that names the GitHub repository of its Pull Requests
  has them, and this decision then holds for it as for a GitHub Project.

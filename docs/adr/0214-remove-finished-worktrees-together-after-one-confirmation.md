---
status: amended
date: 2026-12-29
amended-by: 0246-let-a-local-markdown-project-name-the-github-repository-of-its-pull-requests.md
---

# Remove Finished Worktrees together after one confirmation

A person who runs several Leads is left with many Worktrees whose Pull
Requests have merged. Since
[ADR 0213](0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md)
each can be removed while sub-agents are listed, but one at a time: find the
row, press `x`, read the preview, confirm. Nothing in the Worktrees pane says
which rows are worth trying
([#818](https://github.com/ned2/dashpot/issues/818)).

[ADR 0019](0019-remove-branches-and-worktrees-on-explicit-confirmation.md) and
[ADR 0036](0036-keep-cleanup-subjects-fixed-and-fetch-in-previews.md) give a
Cleanup one subject, the row a person highlighted. This decision amends both:
one Cleanup may have several Worktrees as its subject.

## Decision

**`X` in the Worktrees pane lists the Finished Worktrees of the row's Project,
and one confirmation removes the ones left selected.** Every listed Worktree
starts selected, a recent landing included, and a person can untick any. The
binding's ID is `worktrees.remove-finished`. There is no command-line version,
and a dashboard an agent may have started lists nothing.

**There is one definition of finished, ADR 0213's.** The list runs its
assessment on every linked Worktree and shows only those that pass, whether or
not sub-agents are listed. A Worktree with a merged Pull Request is therefore
held to more here than on `x`, which asks for no Pull Request while no
sub-agent is listed.

**A confirmation covers what was shown and nothing else.** Each entry is an
ordinary Worktree Cleanup preview, with the Branches that preview selects by
default
([ADR 0054](0054-finish-a-worktree-with-its-branch-by-default.md)) and its
ignored paths. A Worktree that becomes finished later is not added. To choose
other Branches for one Worktree, a person unticks it and uses `x`.

**Each removal is a Cleanup of its own, in turn.** It is inspected again, held
to the preview's fingerprint, and required to be finished then and before each
step up to its removal. One that changed is skipped with its reason, and the
others go on. The report says what became of each, and names the sub-agents
listed when it was removed. A sub-agent that starts in between makes nothing
stale, as ADR 0213 decides.

**GitHub is asked once for the list and once before each Worktree's first
step.** The list sends one request about every Worktree that passes the
conditions on this host. If GitHub cannot be asked, the Worktrees it was
needed for are not listed and the list says why. If it cannot be asked during
the removals, the rest are left in place, since each would fail the same way.

**What keeps every Worktree from being finished is said once.** An assignment
to a path that is no longer a Worktree, a record that cannot be read or
processes that were not all checked hold for the whole Repository. The list
says so above its entries and not on every one.

**The removals can be stopped, and always report.** `Escape` during the
removals ends them after the Worktree in progress, and the dialog stays until
every outcome is shown. Quitting the dashboard does the same: the command waits
for the Worktree in progress, `Ctrl+C` or not, then prints every outcome to the
terminal. The removals run on a thread of their own, because the dashboard's own
threads drop their work when it quits. Killing the process gets no such report,
as with a single Cleanup.

**The pane's mark is a hint from what is already observed.** `⚑` marks a clean
linked Worktree with no session, no assigned Worker, no other Worktree inside
it and no Repository Anchor, whose Branch the Integration Branch is seen to
hold. An integrated Branch counts only with a sign that it was pushed, since a
new Branch reads as integrated too. The pane's title counts the marks. The mark
costs no request and no process scan, so it can be wrong in both directions,
and it says "looks finished". The list decides.

## Considered options

- **Remove from the mark, without a preview.** Rejected: the mark checks no
  Pull Request, no lock, no process and no unread record.
- **Ask GitHub on every observation, so that the mark is exact.** Rejected: it
  would spend the allowance on a fact that matters only when a person cleans
  up.
- **Take every selected row, finished or not.** Rejected: an unfinished
  Worktree needs a person's judgement, and one confirmation over several is
  where that judgement is skipped.
- **Leave recent landings unticked.** Rejected by the maintainer: a person who
  wants to keep one unticks it.
- **Offer every Branch as its own choice.** Rejected: thirty Worktrees would
  give ninety choices. `x` still offers them for one.
- **Stop at the first Worktree that changed.** Rejected: a change to one says
  nothing about the next.
- **Inspect every Worktree again before the first removal.** Rejected: the
  inspection of the last would be old by its turn. Each is inspected just
  before its own removal.
- **Give it to the command line.** Rejected by the maintainer: one command
  that removes several Worktrees is what an agent should not have.

## Consequences

- A Worktree nested in another is listed only itself. The outer one is listed
  once the inner is gone.
- Two Worktrees that have one Branch checked out: neither removal can delete
  the Branch, and removing the first changes what the second's preview said, so
  the second is skipped. Listing again offers it with the Branch.
- Two Repositories of a Project that share a Branch at the push remote: the
  second removal reports that Branch as already absent.
- A Worktree another process removes meanwhile is skipped, and the others go
  on.
- A merge that is not fetched yet keeps its Worktree off the list. The dialog
  counts those and points to `f`.
- The Project is held for the whole run, so no Remote Fetch or other Cleanup of
  it starts meanwhile.
- A Local Markdown Project has no Pull Requests, so its rows are never marked
  and its list is empty
  ([#833](https://github.com/ned2/dashpot/issues/833)).
- Amended by [ADR 0246](0246-let-a-local-markdown-project-name-the-github-repository-of-its-pull-requests.md):
  a Local Markdown Project that names the GitHub repository of its Pull Requests
  has them, so its rows are marked and its list is filled as a GitHub Project's
  are.

---
status: accepted
date: 2027-01-02
---

# Refuse a Worktree removal while a store it reads cannot be listed

**Note, 2027-01-03.** While another Worktree's Work Store, or a record in it,
cannot be read, a removal that is offered now says that a warning of an
assigned Worker may be missing, and names what could not be read. The decision
below says only that the warning is not given. It still blocks nothing
([#1049](https://github.com/ned2/dashpot/issues/1049)).

Before it removes a Worktree, Cleanup reads that Worktree's Work Store and the
hook stores its Repository's sessions publish to, to find who may occupy it
([ADR 0019](0019-remove-branches-and-worktrees-on-explicit-confirmation.md),
[ADR 0066](0066-block-worktree-removal-while-a-sub-agent-is-working.md)). A
Work Store record that could not be read already blocked. A directory that
could not be listed, as after a change of its permissions, read as an empty
one, so an occupied Worktree was called removable, with nothing said
([#1028](https://github.com/ned2/dashpot/issues/1028)).

## Decision

**The reader of a store tells an absent one from one it cannot list.** An
absent or empty store holds no record. One that exists, or may exist below a
directory that cannot be searched, and whose records cannot be listed or
reached is reported with its reason. Each caller decides what that means to
it, as it does for one record it cannot read.

**Cleanup refuses.** A Work Store that cannot be listed gives its Worktree a
`work-store` blocker. A hook store gives a `hook-store` blocker to every
Worktree the store could place a session or a sub-agent in: one of a
Repository's Worktrees blocks that Repository, and the global one, which serves
every Repository, blocks every removal on the machine until it is repaired. A
session recorded there may be at any of them, a removal cannot be undone, and
the repair is usually one `chmod`. The blocker names the store, the reason and
the repair. No acknowledgement lifts it, since the list a person would
acknowledge is itself incomplete.

**Observation reports it and goes on.** It gives a Diagnostic and shows what it
could read. It keeps a gone session's hook record while the Work Store that
may hold that session's Agent Run cannot be listed.

**A `work` command that changes a run refuses while a Work Store it reads for
that run cannot be listed.** A hook store it cannot list does not refuse a
session that a record read elsewhere shows running. It does stop a session being taken
for one that is over or has no record. Nor does a hook move an Agent Run to
another Worktree while one cannot be listed, since a fresher record of the
session may be in it; the hook does not fail, and the run moves at a later
event once the store is repaired.

**A Worker Assignment in another Worktree's Work Store blocks no ordinary
removal, and only warns**
([ADR 0206](0206-warn-of-an-assigned-worker-not-listed-as-working-beside-the-worktree-it-was-sent-to.md)),
so that store blocks its own Worktree alone. While it cannot be listed, the
warning is not given elsewhere.

**A malformed hook record in a store that can be listed blocks nothing, as
before.** It keeps a Worktree from being known as finished
([ADR 0213](0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md)),
and that is unchanged.

## Considered options

- **Warn, and leave the Worktree removable.** Rejected: a caller that reads
  only `removable` would delete an occupied Worktree.
- **Leave the global store out of the block.** Rejected: it holds the sessions
  of every checkout without a Project configuration, and a store that cannot
  be listed cannot say whether one of them is here.

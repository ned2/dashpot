---
status: amended
date: 2027-01-02
amended-by: 0309-block-removing-a-worktree-that-holds-a-protected-checkouts-repository.md
---

# Block removing a Worktree that holds a protected checkout

**Note, 2027-01-03.** A Worktree that holds the Repository of a protected
checkout outside it is `protected` too
([ADR 0309](0309-block-removing-a-worktree-that-holds-a-protected-checkouts-repository.md),
[#1052](https://github.com/ned2/dashpot/issues/1052)).

A Cleanup never removes the checkout Dashpot runs from or a configured
Repository Anchor
([ADR 0019](0019-remove-branches-and-worktrees-on-explicit-confirmation.md)).
It asked only whether the Worktree *is* one of them. An anchor that is an
independent clone in an ignored directory of the Worktree was deleted with it,
along with any uncommitted work, and the preview named only the ignored
directory ([#1029](https://github.com/ned2/dashpot/issues/1029)).
[ADR 0125](0125-block-removing-a-worktree-that-holds-another-worktree.md) does
not catch it: its evidence is the Repository's own `git worktree list`, which
never lists an independent clone.

## Decision

- **A Worktree is `protected` when a protected checkout is the Worktree or lies
  anywhere inside it.** The blocker of one inside names its path and says to
  move it out first. The rule belongs to the assessment every caller shares, so
  the preview, `dashpot worktree check`, the re-inspection on confirmation and
  the list of Finished Worktrees all apply it. Which checkouts are protected is
  unchanged: a Cleanup command takes every anchor of the Workspace inventory,
  and the dashboard its Project's.
- **Paths are compared where they really are, by whole components.** An anchor
  given through a symbolic link counts at its target, and `feat-2` is not
  inside `feat`.
- **Only the outermost protected checkout is named.** Dashpot protects its
  working directory as well as the Worktree root above it, and naming both would
  ask for one move twice. A checkout inside another moves with it.
- **One inside whose directory is gone does not block.** Nothing is there to
  lose. One that exists and that Git cannot resolve blocks at its configured
  path, and so does one whose existence cannot be told. An anchor inside that
  has no Git directory of its own is, to Git, part of the Worktree around it, so
  that Worktree is blocked as the anchor itself.
- **The main Worktree answers only for itself.** It is never removable, and may
  hold other checkouts by design, as in ADR 0125.

## Considered options

- **Block for a stale anchor too, as ADR 0125 does for a stale record:**
  rejected. Git's stale record is cleared by one command, while an anchor is a
  person's configuration, perhaps of another Project, and has nothing to do with
  the Worktree being removed.
- **Look for clones that are not configured as anchors:** left out. It means
  searching ignored content, which has its own cost and needs its own decision.
  Such a clone is still deleted with the ignored directory that holds it.

## Consequences

- This amends ADR 0019 and ADR 0125. The `protected` blocker kind now covers a
  checkout inside the Worktree, so the dashboard shows that blocker by its
  detail rather than by one fixed sentence.
- An anchor configured inside a Worktree after its preview refuses the
  confirmation wherever the protected checkouts are read again, as the dashboard
  does.

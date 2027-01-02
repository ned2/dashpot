---
status: accepted
date: 2027-01-03
---

# Block removing a Worktree that holds a protected checkout's Repository

[ADR 0283](0283-block-removing-a-worktree-that-holds-a-protected-checkout.md)
blocks removing a Worktree when a protected checkout is the Worktree or lies
inside it. It looks at where the checkout is, not at where its Git directory
is. A Repository Anchor outside the Worktree can be a linked Worktree of a clone
in one of the Worktree's ignored directories. Removing the Worktree then kept
the anchor's files and deleted its Repository, with every commit that only that
clone had ([#1052](https://github.com/ned2/dashpot/issues/1052)). A checkout made
with `git init --separate-git-dir` can lose its Git directory the same way.

## Decision

- **A Worktree is also `protected` when the Repository of a protected checkout
  lies inside it.** The blocker names the checkout, says where its Repository is,
  and says to move that out first. As with ADR 0283, the preview, `dashpot
  worktree check`, the re-inspection on confirmation and the list of Finished
  Worktrees share the rule, and the main Worktree answers only for itself.
- **The Git directory compared is the one all Worktrees of a Repository share**,
  what `git rev-parse --git-common-dir` gives. A linked Worktree's own Git
  directory is inside it, and everywhere else the two are the same. A protected
  checkout of the same Repository as the Worktree therefore adds no block: what
  they share is not inside the Worktree.
- **The files say where it is: `.git`, and `commondir` in the directory that
  names.** They are read at each assessment, so a confirmation reads them again.
  They answer without a Git command for each protected checkout of each
  Worktree, and also where Git refuses, as in a checkout another user owns.
- **What cannot be told blocks.** Where the checkout, its `.git` or `commondir`
  cannot be read, or `.git` names no Git directory, the blocker gives the
  reason. It then blocks every linked Worktree, since any might hold the
  Repository.
- **A checkout that leads to no Repository does not block.** Its directory is
  gone, its Git directory is gone, or it is in none. As in ADR 0283, a
  stale anchor must not hold up an unrelated Worktree. When only a linked
  Worktree's own record was pruned, the Repository around the record is still
  there, and still counts.

## Considered options

- **Ask Git for each protected checkout:** rejected. A checkout that Git refuses
  would block every Worktree, or need the files read after all, and the list of
  Finished Worktrees would pay one command per checkout for each Worktree.
- **Carry each checkout's Git directory with its path from where the protected
  checkouts are listed:** rejected. Every caller would pass a new value along,
  for an answer that the assessment can read itself.

## Consequences

- This amends ADR 0283.
- **Borrowed objects are not covered.** A checkout whose Repository is elsewhere
  can borrow objects, through `objects/info/alternates`, from a clone inside the
  Worktree, as `git clone --shared` sets up. Removing the Worktree then leaves it
  with missing objects (`bad object HEAD`). Finding this means following each
  Repository's list of alternates, which can itself name others. A Git directory
  whose `objects` is a symbolic link into the Worktree, as `git-new-workdir`
  sets up, is not covered either.
- A checkout that is gone names no Repository, so a clone inside the Worktree
  that held its commits does not block. Nor does a clone moved within the
  Worktree, whose checkout still points at its old place.
- A protected checkout whose `.git` cannot be read holds up every removal in
  reach of that protection until it is repaired, or is no longer configured.

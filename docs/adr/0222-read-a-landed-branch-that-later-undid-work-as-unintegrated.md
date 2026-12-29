---
status: accepted
date: 2026-12-29
---

# Read a landed Branch that later undid work as unintegrated

[ADR 0017](0017-observe-branch-integration-by-content-when-commits-are-unreachable.md)
reads a Branch as integrated by content when merging its tip into the
Integration Branch would change nothing. That also holds for a squash-merged
Branch whose later commit puts back something it had changed
([#820](https://github.com/ned2/dashpot/issues/820)). There the Branch matches
its merge base again, so the merge keeps the Integration Branch's version. The
undo never landed, yet the row read `≡`, `worktree check` found nothing
unmerged, and Cleanup offered to delete the Branch.

A tip merge that changes nothing is now where the question starts, not its
answer. Dashpot then asks, in this order:

1. **Is the squash commit there?** This is ADR 0017's scan, which until now
   ran only when the tip merge conflicted. If it finds the commit, the Branch
   is integrated by content.
2. **Does replaying the Branch from its own commits change anything?** For
   each commit the Integration Branch does not reach,
   `git merge-tree --merge-base=<commit>` merges
   the tip into the Integration Branch as if the two had parted at that
   commit. That replays only what came after it, an undo included. When every
   replay leaves the tree unchanged, the Branch is integrated by content.
   A replay that changes the tree or conflicts reads as not integrated.

The scan comes first because it is usually enough and its cost does not grow
with the Branch's own commits. The replay answers for a Branch with no squash
commit of its own: one that landed by a rebase merge of several commits, in
parts, or inside another Branch.

Commits from before a merge of the Integration Branch into the Branch are
replayed too. A person who undoes something and then merges an Integration
Branch they fetched before the landing moves the merge base past the undo, and
only a replay from before that merge shows it.

A tip merge that would change something, or that conflicts, is read as before.

## Considered options

- **Require the squash commit alone.** Rejected: a Branch rebase-merged as
  several commits, or landed inside another Branch, would read as unmerged.
- **Fall back to patch equivalence (`git cherry`) instead of the replay.**
  Rejected: it recognises a rebase merge, but not a Branch that landed inside
  another Branch's squash commit, as with stacked Branches.
- **Use a merged Pull Request whose head commit is the Branch's tip**, as
  [ADR 0213](0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md)
  does for a Finished Worktree. Rejected for the reasons ADR 0017 gives: it
  brings forge state into a Git observation, and a Local Markdown Project has
  none.
- **Raise the Git floor to 2.40.** Rejected: Debian 12 ships 2.39, and this
  case is rare.

## Consequences

- **Some undos still read as integrated.** What remains of the Branch can equal
  one commit on the Integration Branch that landed only part of its work, and
  the scan takes that commit for the squash commit. It happens when the undo
  follows a rebase merge or a landing in parts. The scan reads only commits no
  more than a day older than the Branch's last commit, so there an undo made
  later than that is seen. It also happens when a squash merge made after the
  undo leaves the undone file out, however late the undo was. The Cleanup
  outcome still prints the command that restores a deleted Branch.
- **Some landed Branches now read as unintegrated.** This takes a Branch with
  no squash commit of its own, and an Integration Branch that has since changed
  lines the Branch changed and put back itself, or lines it had already
  changed that some commit of the Branch does not have yet. A replay then
  conflicts or changes the tree. It is the false negative ADR 0017 prefers over a false positive.
- **Git 2.39 cannot replay**, since `--merge-base` came with Git 2.40. There a
  tip merge that changes nothing decides as before, so the undo is not seen.
- **An empty commit after the landing changes nothing**, so such a Branch
  still reads as integrated.
- The squash scan now reads paths from Git unquoted, so it recognises a Branch
  that changed a file whose name Git would quote, such as `café.txt`.
- Measured over this Repository's 338 Pull Request heads with commits `main`
  does not reach (Git 2.55), the answers did not change: 333 integrated, 5
  not. The mean stayed between 150 and 190 ms a head with either version. Each
  of the 333 had its squash commit on `main`, so none needed a replay. A
  replay costs one merge for each commit, up to the first that settles it.
  The Branches observation caches the result until either head moves; a Cleanup
  preview and `worktree check` ask again each time.

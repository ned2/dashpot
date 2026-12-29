---
status: accepted
date: 2026-12-30
---

# Name the checkout of a separate Git directory only from a path Dashpot is given

`git init --separate-git-dir` keeps a Repository's Git directory apart from its
checkout. Git then lists the Git directory as the main Worktree and does not
record where the checkout is. The checkout's `.git` file names the directory,
but nothing leads the other way.

Dashpot repeated Git's answer
([#873](https://github.com/ned2/dashpot/issues/873)). `dashpot worktree check`
refused the checkout, even when run in it. The dashboard showed the Git
directory as an unavailable main Worktree and left out the checkout a person
works in. A Branch's `checkedOutAt` named the Git directory as well.

A submodule is listed the same way, but its Git directory records the checkout,
so Git can be asked.

## Decision

**A checkout is named only where a path Dashpot is given is confirmed.** The
given paths are the Repository Anchors, the directory a command runs in, and
the Worktree path a command takes. One is the checkout when its own `.git`
names the Git directory that Git listed, and Git, asked there, calls it a
Worktree. Where Git records a checkout itself, as for a submodule, only that one
is named: Git refuses to run in a submodule moved by hand.

**One rule serves every caller.** `Git.main_checkout` in
[`core/git.py`](../../src/dashpot/core/git.py) holds it, and
`Git.worktree_records` applies it to the first record. A caller passes the
paths it was given:

| Caller | Paths it passes |
| --- | --- |
| Observation Targets, and a Branch's `checkedOutAt` | Every Repository Anchor of the Project |
| `worktree check` and a Worktree Cleanup | The Worktree asked about, the checkout the command runs in, and the protected checkouts, which include the Repository Anchors |
| A Branch Cleanup and the Finished Worktrees list | The checkout or anchor each works from, and the protected checkouts |
| `repository_worktrees`: the `work` commands, the hooks and the Event Log | The checkout each works from |
| `worktree create`, `preflight`, and what reads only linked Worktrees | None |

**With no such path, the Git directory stays listed as the main Worktree.** It
is `unavailable`, with the Diagnostic `target-checkout-unknown`, which says to
run Dashpot in the checkout or to list it as a Repository Anchor. A submodule
whose checkout is gone keeps Git's own reason, since its place is recorded,
unless `git submodule deinit` removed that record.

**`worktree create` keeps one default Worktree Root.** The root belongs to the
Repository, not to the checkout a command runs in
([ADR 0039](0039-anchor-the-default-worktree-root-on-the-main-working-tree.md)).
A linked Worktree cannot find the checkout, so the root stays beside the Git
directory from everywhere.

## Considered options

- **Leave the main Worktree out when its checkout is unknown.** Rejected: the
  Repository has one, with a Branch checked out in it, and a missing row says
  nothing of why.
- **Search for the checkout, or remember where it was last seen.** Rejected: a
  checkout can be moved or copied. A remembered path is state that observation
  would have to write, and a search is slow and can find the wrong one.
- **Ask Git to record it, by setting `core.worktree`.** A person can do that,
  and Dashpot then asks Git as for a submodule. Rejected for Dashpot itself,
  since observation never mutates.

## Consequences

- Wherever the checkout is named, it is the main Worktree, so no Cleanup offers
  to remove it.
- What is shown depends on the anchors: a Workspace whose only anchor is a
  linked Worktree does not show the checkout.
- So does what a Cleanup knows. A sub-agent listed at the checkout, or a Worker
  Assignment recorded there, can hold back the removal of a linked Worktree, but
  only where the checkout is known. A removal run from a linked Worktree, with no
  anchor that is the checkout, sees neither and may be offered
  ([#886](https://github.com/ned2/dashpot/issues/886)).
- Two copies of a checkout can share one Git directory. Each that is an anchor
  is listed as a main Worktree, but a Cleanup consults only the first it knows.
- An ordinary Repository costs no further Git command. One whose Git directory
  is listed costs one more for each listing, and another where a given path is
  its checkout, or to explain that none is known. A bare one costs one more when
  its Branches are observed.

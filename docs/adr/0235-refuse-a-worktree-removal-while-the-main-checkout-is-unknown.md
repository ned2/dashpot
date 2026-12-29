---
status: accepted
date: 2026-12-30
---

# Refuse a Worktree removal while the main checkout is unknown

A sub-agent listed at the main Worktree may work in any Worktree of its
Repository, so it blocks each removal
([ADR 0066](0066-block-worktree-removal-while-a-sub-agent-is-working.md)).
Cleanup finds it by reading the hook records and Work Store of every Worktree
Git lists.

In a Repository made with `git init --separate-git-dir`, Git lists the Git
directory in place of the main checkout and does not record where the checkout
is. Dashpot names it only from a path it is given
([ADR 0233](0233-name-the-checkout-of-a-separate-git-directory-only-from-a-path-dashpot-is-given.md)).
A Cleanup run from a linked Worktree, with no Repository Anchor that is the
checkout, was given none. It read no record there and offered the removal, with
nothing to say what it had missed. ADR 0233 left that gap to
[#886](https://github.com/ned2/dashpot/issues/886), and this decision closes it.
What ADR 0233 decided stands.

## Decision

**Cleanup refuses.** The maintainer chose this over a warning. While Git lists
a Git directory that records no checkout, and no given path is that checkout,
every linked Worktree of the Repository has a `checkout-unknown` blocker.
Dashpot does not know of a sub-agent there. It knows that it cannot look, and a
removal cannot be undone for a sub-agent that loses its checkout. The refusal
costs little, since the way out is to run the same command elsewhere.

**It is a blocker of its own, and nothing lifts it.** A Sub-agent Override
acknowledges the exact sub-agents a preview lists
([ADR 0112](0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md)),
and here the list itself is incomplete. A Worktree is not known to be finished
either: the conditions `assignments-read` and `sessions-read` of
[ADR 0213](0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md)
both fail. The list of Finished Worktrees says so once for the Repository.

**Its text says what was not read and how to have it read.** The records are
those of Agent Sessions, sub-agents and Worker Assignments at the main
checkout. The way out is to run the Cleanup from the main checkout, or to list
that checkout as a Repository Anchor. Dashpot then knows the checkout and
assesses the removal as in any Repository. While the checkout is unknown,
`worktree check --json` gives Dashpot's own remove command, not Git's, which
would check nothing.

**Each check locates the main checkout again.** The preview, `worktree check`,
the inspection on confirmation, and the checks before each step of a Cleanup
that a person's acknowledgement or a finished verdict lets through all apply
the one rule. A checkout that moves after the preview therefore refuses the
removal.

**Only this layout is refused.** `Git.records_no_checkout` in
[`core/git.py`](../../src/dashpot/core/git.py) tells it apart:

| Layout | What Git says | Answer |
| --- | --- | --- |
| Ordinary | The first Worktree is a checkout, not a Git directory | Assessed as before |
| Submodule | Its Git directory records the checkout in `core.worktree` | Assessed as before, also when that checkout is gone |
| Bare | The Git directory is bare, so there is no main checkout to miss | Assessed as before |
| Kept apart, checkout known | A given path is confirmed as the checkout | Assessed as before |
| Kept apart, checkout unknown | Not bare, and no checkout is recorded | Refused |

## Considered options

- **Warn, and offer the removal.** Rejected by the maintainer. A warning is
  easy to pass over, and an agent that reads only `removable` never sees it.
- **Report it as a `sub-agent` blocker.** Rejected: that names a session and
  its sub-agents, and none is known here. The override could then be offered
  for an empty set.
- **Refuse wherever the main checkout cannot be read, a submodule's too.**
  Rejected: Git says where a submodule's checkout is. When nothing is there,
  its records went with it.

## Consequences

- A person who works only in linked Worktrees of such a Repository must name
  the main checkout before Dashpot removes one.
- `git submodule deinit` removes the record of a submodule's checkout, and
  nothing then tells its Git directory from one kept apart by hand. Its linked
  Worktrees are refused until `git submodule update --init` gives it a checkout
  again.
- Where the main checkout was deleted, there is nowhere to run the Cleanup from
  until `git init --separate-git-dir=<that Git directory> <new directory>`
  makes one. Git's own `git worktree remove` still works, without Dashpot's
  checks.
- A checkout that was moved while `core.worktree` still records its old place,
  as a submodule moved by hand, is not refused, and what is recorded there is
  still missed.
- Where two copies of a checkout share one Git directory, knowing either is
  enough, as in ADR 0233.
- Assessing a Worktree costs an ordinary or bare Repository, or one whose main
  checkout is found, no further Git command. An unknown checkout costs two, and
  a submodule's that is gone costs one.
- A Cleanup with a Sub-agent Override lists the Worktrees again before each step
  up to the Worktree's removal, in any Repository.

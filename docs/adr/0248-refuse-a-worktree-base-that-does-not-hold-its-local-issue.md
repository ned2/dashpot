---
status: superseded
date: 2026-12-30
superseded-by: 0259-read-local-issues-from-the-main-working-tree.md
---

# Refuse a Worktree base that does not hold its Local Issue

`dashpot worktree create` resolves a Local Issue in the checkout it runs in
and bases the new Worktree on another commit, by default `origin/HEAD`. Where
that commit lacks the Issue, because its document is not committed or not
pushed, `issue show` and `work start` could not find the Issue in the Worktree
that was made for it ([#929](https://github.com/ned2/dashpot/issues/929)).
[ADR 0011](0011-prepare-issue-worktrees-by-convention.md) already refuses a
base without the Project's configuration, for the same reason.

## Decision

**In a Local Markdown Project, the base must hold the Issue**, checked with
the base's configuration before Git changes anything. The documents are those
the base's own configuration names, parsed by the Issue Source's parser. The
Issue is found by Issue Identity, so its document may have another path,
number or Reference there. A base that takes its Issues from GitHub is
refused.

**A document there that cannot be read or parsed refuses the base by name,
even when another holds the Issue.** Such a document fails every complete read
of the Issue Source, so the new Worktree would list no Issues and resolve none
by number. The cost is that a broken document on the default Branch stops new
Issue Worktrees until it is mended there.

**Documents are read as they were committed**, with one listing of the base's
tree and one patch against an empty tree. In a partial clone Git fetches all
that a patch lacks together, where `git show` asks for each blob in turn.

## Limits

- Git's filters are not run. A Project that keeps its Local Issues under one
  that changes their text, such as git-crypt or Git LFS, is refused.
- A Number or an Identity that two documents share is not looked for, though
  it too fails a complete read.
- Each symbolic link met on the way to a document costs one more Git command.

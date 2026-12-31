---
status: accepted
date: 2027-01-01
---

# Read Local Issues from the main working tree

In a Local Markdown Project, Dashpot read the Issue files of whichever checkout
it ran in. So each Worktree had its own copy of every Issue, as old as its
Branch, and a Worktree whose Branch lacked the files had none. The dashboard
and a command run in another Worktree could show one Issue in two states.
[ADR 0248](0248-refuse-a-worktree-base-that-does-not-hold-its-local-issue.md)
kept one case of this from arising, by refusing a new Worktree whose base
lacked the Issue. That made committing and pushing an Issue a condition of
working on it, which shut out a maintainer who keeps Issue files out of Git
([#1000](https://github.com/ned2/dashpot/issues/1000)).

## Decision

**A Local Markdown Project has one copy of its Issues: the files in the
Repository's main working tree. Every Worktree reads that copy**, uncommitted
edits included. Dashpot does not ask whether Git tracks the files, so tracked,
untracked and ignored ones behave the same.

`local_issue_checkout` in
[`project_config.py`](../../src/dashpot/project/project_config.py)
is the one place that decides which checkout is read. The commands, the
dashboard and the collector all ask it.

**The main working tree's configuration names the Issue path.** The path and
the files it names then come from one checkout and cannot disagree. If that
configuration is missing, or declares another Project or a GitHub Issue Source,
the Issues are refused and the message names the checkout. The dashboard still
opens, says the same, and recovers when that configuration returns. If it then
differs from the one the dashboard started with, the dashboard asks to be
reopened, as it does for any change of configuration.

**A Workspace's Repository Anchor that is a linked Worktree follows the same
rule.** An anchor locates the Project. It does not choose a copy of the Issues.

**Where Git can name no main working tree, a Worktree reads its own files.**
That is so in:

- a bare Repository, which has no main working tree
- a linked Worktree of a Repository made with `git init --separate-git-dir`,
  whose Git directory does not record its checkout
  ([ADR 0233](0233-name-the-checkout-of-a-separate-git-directory-only-from-a-path-dashpot-is-given.md)).
  The checkout itself reads its own files, as the main working tree. Setting
  `core.worktree` in the Git directory gives the linked Worktrees that copy too.
- a linked Worktree of a submodule after `git submodule deinit`, which removes
  the checkout and the record of it.

**`dashpot worktree create` checks the base for the Project's configuration
only.** This supersedes ADR 0248.

## Consequences

- An Issue added or edited on a Branch does not show until it reaches the main
  working tree: after a merge, and after a pull there.
- While the main working tree is on a Branch without the Issue files, or holds a
  malformed one, no Worktree can read the Issues. Messages give the full path,
  since the reader may be elsewhere, and a hint that matches nothing says where
  Dashpot looked.
- Once a main checkout that Git records is moved or deleted, a linked Worktree
  does not fall back to its own copy. An ordinary checkout takes its Git
  directory with it, so nothing of Dashpot works in the linked Worktree until
  `git worktree repair` is run in the moved checkout. The error names the Git
  directory that is gone. For a submodule, or a separate Git directory that
  records its checkout, a command that needs an Issue and a dashboard being
  started stop with an error that names the checkout, and `dashpot --json`
  reports that error for the Project.
- Git takes a separate Git directory named `.git` to lie in its checkout. In a
  linked Worktree of such a Repository, Local Issues are refused and the message
  names the directory Git takes for the checkout.
- `.dashpot/config.json` must still be committed, since every Worktree reads its
  own to know which Project it is in.
- Issue files kept out of Git have no history and no backup, and
  `git clean -fdx` deletes ignored ones.
- A main checkout is recognised from its files, with no Git command. A linked
  Worktree runs `git worktree list` once for each source it builds, and one or
  two more commands where Git lists a Git directory. A refresh does not ask
  again, so a dashboard follows a moved main checkout only once restarted. A
  GitHub Project runs nothing more.
- An Issue Location stays relative to the Repository
  ([ADR 0001](0001-own-project-and-issue-model.md)).

## Considered options

- **Ask Git whether the files are tracked, and share only those that are not:**
  rejected. It gives one Project two rules, and which applies to an Issue would
  change when someone commits it.
- **A setting that names another location:** rejected. Nobody has asked for one,
  and every reader would have to resolve it.
- **Refuse where Git names no main working tree:** rejected. It would take
  Issues away from Repositories where they work today.

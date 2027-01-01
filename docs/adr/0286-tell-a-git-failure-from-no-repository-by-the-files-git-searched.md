---
status: accepted
date: 2027-01-02
---

# Tell a Git failure from no Repository by the files Git searched

Starting `dashpot` and `dashpot --json` ask Git for the Worktree around the
working directory, and take a failure to mean that there is none
([#1036](https://github.com/ned2/dashpot/issues/1036)). A slow disk, a missing
`git` and a checkout another user owns all fail too. From a subdirectory of a
configured Project, Dashpot then observed the Workspaces in `workspaces.json`
instead, without saying why. `dashpot init` said it must run inside a Git
repository, to a person who was in one.

Git exits with 128 both where it finds no Repository and where it refuses one.
Only its message differs, and Git translates its messages.

## Decision

- **No exit status means no answer.** Where Git could not be run, or did not
  finish in time, its failure is always reported. Nothing is known about the
  directory then, so this holds outside a Repository too.
- **Where Git exits with a failure, the files it searched decide.** Dashpot
  looks up from the directory as Git does, stopping where
  `GIT_CEILING_DIRECTORIES` stops it. If there is no `.git` that Git would
  consider, there is no Repository. If there is one, Git's own reason is
  reported. Git considers any `.git` file, and a `.git` directory that has a
  `HEAD` and either `commondir` or both `objects` and `refs`. A `.git` that
  cannot be looked at counts as one.
- **A directory in a Repository that has no Worktree there counts as outside.**
  That is a bare Repository, the inside of a `.git` directory, and a directory
  whose `.git` file leads to a bare Repository. Each still falls back to
  `workspaces.json`, and `dashpot init` still refuses with its usual message.
- **A configured checkout is observed at its root whether or not Git works.**
  Its configuration needs no Git to be found, and the Repository's Diagnostics
  say what failed.
- **Each caller chooses the limit.** The functions that ask Git about Worktrees
  require an adapter and no longer build one of their own, so the limit is
  chosen where the command builds it, and a test runs every command that takes
  `--timeout` and checks the limit of each Git command. The commands
  without the option share `LOCAL_GIT_TIMEOUT`, and the hooks keep their own
  shorter limit.

## Considered options

- **Match Git's message under a fixed locale:** rejected. The words are not a
  contract, and have changed between versions.
- **Report every failure of Git and never fall back:** rejected. Running
  `dashpot` outside a Repository to see every configured Workspace is the
  ordinary use of the inventory.
- **Fall back with a Diagnostic:** rejected. The screen would still show other
  Projects than the one the person is in.
- **Find the Worktree from the files alone:** rejected. Git decides what a
  Worktree is, and would refuse the commands that follow.

## Consequences

- A `.git` that Git does not reach, such as one above a mount point, is taken
  for one it refused. Git's message then says where it stopped.
- Outside every Repository, a machine with no `git` no longer gets the
  inventory from a bare `dashpot`. `--workspace` and `--config` need no Git to
  choose what to observe, and still work.

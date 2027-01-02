---
status: accepted
date: 2027-01-02
---

# Write a comparison merge's objects to a temporary directory

**Note, 2027-01-03.** `worktree check` now gives the reason when a comparison
fails, which the last consequence below says it does not. Its `unmerged` blocker
says that Dashpot cannot tell whether the Branch is integrated, and why, and the
Cleanup preview adds the same reason to its own. Where a failed comparison
keeps a Worktree from being a Finished Worktree, the reason is given there too.
All of them still block ([#1056](https://github.com/ned2/dashpot/issues/1056)).

To tell whether a Branch's content has landed, Dashpot has Git merge it and
compares the resulting tree
([ADR 0017](0017-observe-branch-integration-by-content-when-commits-are-unreachable.md)).
`git merge-tree --write-tree` touches no ref, index or file, but it writes the
merged tree, and the text of a conflicted file, to the Repository's object
database. [ADR 0008](0008-let-management-commands-mutate-on-explicit-invocation.md)
says observation never changes the Repository's objects. Unreachable objects
built up as Branches moved, and where the object database could not be written
the answer was unknown, though everything needed for it could be read
([#1034](https://github.com/ned2/dashpot/issues/1034)).

## Decision

**Each comparison merge writes to a temporary directory of its own**, which Dashpot
deletes when the command ends. `GIT_OBJECT_DIRECTORY` names it, and
`GIT_ALTERNATE_OBJECT_DIRECTORIES` names the Repository's own object directory,
so Git reads the same objects as before, including those the Repository borrows
through `objects/info/alternates`. An observation, a Cleanup preview and
`worktree check` all compare this way.

- **The object directory is `objects` in the common Git directory**, which
  observing Branches already asks Git for. An observation starts no further
  command; a Cleanup preview or `worktree check` starts one per Branch it
  compares.
- **The path is quoted as Git reads it**: in double quotes, with `"` and `\`
  escaped. The variable is a list separated by `:`, so an unquoted path holding
  one names two places that do not exist.
- **The directory is never in the Repository.** It goes in the first usable of
  `TMPDIR`, `TEMP`, `TMP`, `/tmp`, `/var/tmp` and `/usr/tmp`. A location inside
  the Git directory, or inside a checkout whose `.git` leads to it, is passed
  over, and so is a relative one. A submodule's superproject is another
  Repository, so a location there is used. Python's own choice is not used, since it ends with the
  current directory, which is most often a checkout.
- **Without a temporary directory the answer is unknown**, and an observation's
  Diagnostic says why each location was refused. Dashpot never falls back to
  writing in the Repository.

**Only an exit of 1 that prints a tree is a conflict.** Git also exits 1 when it
cannot read a commit it was given, and then prints no tree. Dashpot took that
for a conflict, which reads as work that never landed. It is now a failure, and
the answer is unknown. A commit without a parent, such as a root commit or the
last one a shallow clone holds, is no longer tried as a squash commit, since
there is nothing to merge onto.

## Consequences

- **What an ended Dashpot leaves behind.** The directory is gone after an
  answer, a failure, a timeout, `Ctrl-C`, and the dashboard's own exit. A
  Dashpot ended by `SIGKILL`, `SIGTERM` or `SIGHUP`, as by closing its terminal,
  can leave the one of the merge it was running: `dashpot-merge-*` in the
  temporary location, readable only by its owner, with that merge's trees and
  conflicted text. The system clears it as it does other temporary files.
- **One timestamp can still change.** Where the Repository already holds an
  object the merge produces, Git writes nothing but renews the modification time
  of that object's file, or of the pack holding it, as it did before. Git goes
  by that time when it expires unreachable objects. No setting turns this off.
- **Objects written by an earlier Dashpot stay** until Git's own garbage
  collection removes them.
- A Repository that borrows its objects through a chain of six others, the most
  Git follows, is one level too deep once the temporary directory is in front.
  The answer is then unknown, with a Diagnostic.
- So is the answer from a linked Worktree of a Repository whose path is not
  UTF-8. Git prints that path, and Dashpot reads Git's output as UTF-8, as it
  already did for the paths of Worktrees. The main checkout still answers.
- `worktree check` gives no reason when a comparison fails. It lists the commits
  as unmerged, as it did before for any comparison Git could not make.

Measured with Git 2.55 on Linux, on a clone of this Repository: a comparison merge
takes about 40 ms either way.

## Considered options

- **Accept the writes and correct ADR 0008:** rejected. They are avoidable, and
  a Repository that can only be read would still get no answer.
- **`git merge-tree --quiet`:** rejected. It answers only whether the merge is
  clean, while Dashpot compares the tree, and Git promises only to avoid most
  of the objects.
- **One directory for a whole observation:** rejected. It saves little, would
  have to be passed through every comparison, and a killed Dashpot would leave
  more behind.
- **Fall back to the Repository's own object database:** rejected. The promise
  would then hold only on some machines.

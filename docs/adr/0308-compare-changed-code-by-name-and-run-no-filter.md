---
status: accepted
date: 2027-01-02
---

# Compare changed code by name, and run no filter to find it

`m` on a row of the Sessions or Worktrees pane shows what changed in that Worktree, as
functions, classes and values grouped by file
([#1019](https://github.com/ned2/dashpot/issues/1019)). A person reads it to understand
an agent's change, many times a day, and often of a Repository they have not said that
they trust. So it has to be right about what changed, and to run nothing of the
checkout's.

## Decision

**It starts from the same commit as `d`.** That is the merge base with the Integration
Branch, as `review_base` of
[ADR 0210](0210-review-a-worktrees-changes-on-explicit-key-press.md) finds it, and what
is not committed or not tracked counts. Two keys on one row never disagree on what the
change is.

**Each function, class and value is compared by its name within its file.** Both versions
of a file are parsed, and every line belongs to the innermost Symbol around it. One whose
own lines differ is changed, one whose name the commit has not is new, and one that only
the commit has is deleted. So a method's change is the method's and not its class's, and
what only moved within its file is not listed. What was renamed is both new and deleted,
which the list says. Lines in no Symbol, such as imports, are told of at their file.

**Only a list of files is asked of Git, and no program runs for it.** `git diff` can run
an external diff, a text conversion and a file's filter, each of which a checkout's own
settings may name. The list is from `git diff-index` and the untracked files, and the
texts from the object store and the disk. Even `diff-index` runs a clean filter, to see
whether a file whose time alone differs has changed, so every filter that the settings
name is turned off for these commands. Where the name of one cannot be read, to turn it
off, nothing is listed. This keeps the rule of
[ADR 0297](0297-trust-a-repository-before-running-its-own-programs.md) without asking for
trust.

**It is the first step of the Code Map's widget, or one more on top.** The steps of
[ADR 0306](0306-go-from-the-imports-to-a-function-and-back-in-one-widget.md) then give
the way back to it for nothing. Where there is nothing to list, the imports are shown in
its place with the reason, so that the screen never opens empty.

## Considered and rejected

- **Taking the changed lines of a diff and finding the function around each.** A diff
  may pair the lines of two functions that look alike, and it then names one that nobody
  touched. It also cannot tell a function that moved from one that changed, and it needs
  a diff with no program of the checkout's in it, which Git gives only with more settings
  to turn off.
- **Asking for trust first.** The list needs no program of the project's, and a question
  between a person and a glance at a change would be paid many times a day.
- **Following a function that was renamed,** by how alike two texts are. It is a guess,
  and a wrong one hides that a name is gone.

## Consequences

- A file that is stored through a filter, such as one of Git LFS, can be listed as
  changed where it was only written again. So can one that the Code Map does not read,
  where only the ends of its lines differ. Code is seldom stored so.
- Renames are followed only where Git was told of the new file, as by `git mv` or
  `git add`. One that was moved without is a new and a deleted file, as it is for `d`.
- Reading takes about 25 ms for each changed file, on a thread, so 200 files take some
  seconds. The screen says how far it has come, and leaving gives it up.

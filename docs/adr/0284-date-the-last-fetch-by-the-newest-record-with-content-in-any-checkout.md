---
status: accepted
date: 2027-01-02
---

# Date the last fetch by the newest record with content in any checkout

Dashpot never fetches while observing, so the Branches pane and the Cleanup
preview say how old the remote facts are
([ADR 0005](0005-observe-branches-without-fetching.md)). Both read that age from
the time of `FETCH_HEAD` in the common Git directory, and
[ADR 0036](0036-keep-cleanup-subjects-fixed-and-fetch-in-previews.md) called it
repository-wide. It is not, and it is not always the time of a fetch that
brought anything ([#1031](https://github.com/ned2/dashpot/issues/1031)):

- Each checkout has its own `FETCH_HEAD`. A fetch in a linked Worktree updates
  the Remote-Tracking Branches every checkout shares, but writes only that
  Worktree's record. The age stayed old, or read `remote never fetched`.
- Git empties the record when a fetch starts and writes it when something
  arrives. A fetch that could not reach the remote leaves it empty and dated
  now. The age read `just now` although nothing was updated.
- `git fetch . origin/main:main`, an ordinary way to move a local Branch, writes
  the record too, though it contacts nothing.

## Decision

The last fetch is the newest `FETCH_HEAD` with content, across the main checkout
and every linked Worktree. A record has content when at least one of its lines
names a source other than `.`, the Repository itself. The answer does not depend
on which checkout is the Repository Anchor. The records are found by listing the
common Git directory, which starts no further process.

A record without content, empty or naming only `.`, never gives a time and never
hides another checkout's. Three answers follow:

| Records | The pane says | `fetchedAt` | `fetchedAtUnknown` |
| --- | --- | --- | --- |
| At least one has content | `remote last fetched 3h ago` | its time | `false` |
| Some exist, none has content | `remote fetch time unknown` | `null` | `true` |
| None exists | `remote never fetched` | `null` | `false` |

`fetchedAt` keeps its meaning and its `null`, so a reader that knows only that
key still works. `fetchedAtUnknown` is `true` only while it is `null`. A record
that exists but cannot be read, a common Git directory that cannot be found, and
a Repository of which no anchor answered are unknown as well, not never fetched.
A Cleanup target carries the same pair, as `observedAt` and `observedAtUnknown`,
and neither is part of what a confirmation compares.

After a failed fetch the age can therefore fall back to an older fetch in
another checkout, or become unknown. Git has discarded the time the failed fetch
replaced, and Dashpot does not keep the one it saw last: two dashboards, or one
restarted, would then disagree.

## Checked against Git

Measured with Git 2.55 on Linux. "Record" is the one in the checkout where the
command ran.

| Command | Record afterwards | So the age is |
| --- | --- | --- |
| A fetch that reached the remote | has content, dated now | that fetch's |
| A fetch of a missing remote, or of a ref the remote lacks | empty, dated now | not changed by it |
| A fetch that reached the remote but could not update a ref, which was locked | has content, dated now | that fetch's, though it failed |
| `git fetch .`, of a Branch, a tag or a commit | every line ends ` of .`, or is `.` alone after its tabs | not changed by it |
| `git fetch .`, then `git fetch --append origin` | has content, dated now | the second fetch's |
| `git fetch --multiple`, one remote missing, either order | has content, dated now | that of the remote reached |
| A Remote Fetch (`f`), the last remote reached | has content, dated now | that fetch's |
| A Remote Fetch (`f`), the last remote missing | empty, dated now | older, or unknown |

`f` runs `git fetch` once for each remote, and each run starts the record again,
so only the last remote's outcome is left in it.

## Considered options

- **Only the anchor's own record** (`git rev-parse --git-path FETCH_HEAD`).
  Rejected: a dashboard in the main checkout would still miss fetches in linked
  Worktrees, and one in a linked Worktree would stop seeing the main checkout's.
- **The reflogs of the Remote-Tracking Branches.** Rejected: a fetch that finds
  nothing new writes no entry, though it confirmed that the facts are current,
  and a push writes one.
- **The last age this process observed, kept after a failure.** Rejected as
  above.
- **A record of Dashpot's own, written by `f`.** Rejected: it would miss every
  fetch an agent or a person runs, which are most of them.

## Consequences

The rule can report an age that is too old, or unknown, where a fetch did
succeed:

- a fetch from a remote that has no Branches leaves an empty record;
- a Remote Fetch whose last remote failed hides the remotes before it;
- while a fetch runs, its record is still empty;
- `git fetch .` replaces the record of the fetch before it, as a failed fetch
  does;
- a fetch with `--no-write-fetch-head` leaves the record as it was, or absent, so
  the pane can read `remote never fetched`;
- removing a Worktree removes its record, so after a Cleanup the age can go back,
  or read `remote never fetched` when that was the only record.

It can also report an age that is too new, as the earlier reading did. Git writes
a record with content for these too:

- a fetch from another path or a bundle that is not a configured remote, such as
  `git fetch ../other.git main`, or from this Repository named by a path other
  than `.`, such as a sibling Worktree's;
- a fetch of only some Branches, such as `git fetch origin main`;
- a fetch that reached the remote but failed to update its Remote-Tracking
  Branches, as when another process holds a ref's lock.

The record names a URL or path, not a configured remote, so what it says cannot
in general be matched to one. As ADR 0036 says, the time is never a verification
of each remote.

A fresh clone still reads `remote never fetched` until its first `git fetch`,
since `git clone` writes no record.

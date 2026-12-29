---
status: accepted
date: 2026-12-30
---

# Let only commands for a remote reach one

A `gh` stopped while it renews a login can lose it, so Dashpot never kills
`git fetch`, `git push` or `git ls-remote`
([ADR 0224](0224-leave-a-command-that-may-be-renewing-a-gh-login-to-finish.md)).
Other Git commands can start `gh` too. A partial clone, made with
`git clone --filter`, leaves objects at the remote, and any command that needs
one fetches it. `git worktree add` also runs the person's hooks and filters
([#863](https://github.com/ned2/dashpot/issues/863)).

Dashpot's own code was run against real `gh` binaries, a made-up login that was
due for renewal, no network but loopback, and a stand-in for GitHub that took
seven seconds to answer:

| What stopped Git, before this decision | `gh` 2.103.0 and 2.107.0 | `gh` 2.108.0 |
| --- | --- | --- |
| Timeout of a Cleanup's preview, or of `git worktree remove` | login lost | login lost |
| Quitting during a Cleanup's preview | login lost | login kept |
| `Ctrl-C` during a one-shot observation | login lost | login kept |
| Timeout of an observation, or quitting during one | login kept | login kept |
| Timeout of `git worktree add`: partial clone, hook or filter | login kept | login kept |
| `Ctrl-C` during `git worktree add` | login lost | login kept |

A Cleanup's timeout signals Git's whole process group, and so `gh`. An
observation's, and that of `git worktree add`, signals Git alone, and `gh`
finishes. `Ctrl-C` reaches everything in the terminal's foreground.

## Decision

**Dashpot runs every Git command with `GIT_ALLOW_PROTOCOL` empty, except
`fetch`, `push` and `ls-remote`, and those of `worktree create`.** Git then
allows no transport: a command that needs an absent object fails at once, before
it reaches the remote or asks `gh`. The three remote commands and
`worktree create` keep whatever value the person set.

This also makes good on a promise: an observation never fetches
([ADR 0005](0005-observe-branches-without-fetching.md)), but in
a partial clone it did.

**What cannot be read is unknown.** On Git 2.39.3, 2.39.5, 2.45.2 and 2.55.0,
in clones without blobs and without trees, every answer was the full clone's or
none:

- Commits are counted as before, since a partial clone holds every commit.
- Whether a Branch's content has landed is often unknown, with a Diagnostic
  that ends `could not fetch … from promisor remote`. Its `INTEGRATED` cell
  reads `⊘`, a comparison unavailable. It read `↑`, work not landed, whenever
  commits were counted and Git failed to compare their content. A conflict is
  an answer, and stays `↑`.
- `git status` normally needs nothing absent. Where it does, such as for a
  staged rename, or a `.gitignore` outside a sparse checkout, it fails.
- Cleanup offers no removal of a Worktree whose status or ignored files it
  cannot read, nor of a Branch it cannot compare. That Branch's blocker is now
  `unknown-integration`, not `unintegrated`, and still counts its commits.

**`worktree create` may fetch**, because it checks files out, and reads the
Project configuration of a base the clone may not hold, under `--dry-run` too.
Its timeout, five minutes or more for `git worktree add` and `--timeout` for
its reads, signals Git alone, and so keeps the login. A configuration it cannot
read is reported as that, no longer as missing.

## Limits

- **`Ctrl-C`, or closing the terminal, during `worktree create` can lose the
  login** on `gh` 2.103.0 to 2.107.0, where Git asks `gh`: in a partial clone,
  or through a hook or filter that reaches the remote. Closing the terminal was
  not measured. A session of its own would prevent it, but the person's hooks,
  filters and SSH could then not prompt.
- **A review opened with `d` runs its own Git.** Dashpot works out the base with
  no transport allowed, and starts the review tool as before. In a partial
  clone, that tool's Git may fetch and ask `gh`. Dashpot sets no limit on a
  review in a tmux window, but closing the window during a renewal can lose the
  login. A `review_command` that outlives its timeout is killed alone, so a
  `gh` its Git started runs on; a command that is itself `gh` would be killed.
  None of this was measured.
- **A bundle URI** (`fetch.bundleURI`) is, by Git's source, downloaded before
  the protocol check. It was not measured.
- **A hook or filter that another command runs** also gets the empty value, so
  one that reaches a remote through Git fails. One that asks for a login
  itself, by running `gh` or `git credential fill`, still starts `gh`, and a
  Cleanup's timeout can still kill it. That was not measured.

## Alternatives

- **`GIT_NO_LAZY_FETCH=1`** is made for this, but Git ignores it before the
  releases of May 2024: 2.39.3 fetched. And under it 2.45.2 and 2.55.0 answer
  wrongly: `git status` takes a `.gitignore` it cannot read for one that is not
  there, so an untracked file reads as ignored.
- **Never killing any Git command** would undo
  [ADR 0049](0049-interrupt-observation-commands-at-dashboard-exit.md), for
  commands that have no reason to reach a remote.
- **Signalling Git alone in a Cleanup** would keep the login on a timeout, but
  leave other children of Git running, and a preview would still fetch.

The runner and verifier are in
[`scripts/experiments/git-863/`](../../scripts/experiments/git-863/), and the
[trace](../spikes/measurements/issue-863-trace.jsonl) holds the runs.

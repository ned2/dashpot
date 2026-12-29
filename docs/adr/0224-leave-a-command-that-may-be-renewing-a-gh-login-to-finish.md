---
status: accepted
date: 2026-12-29
---

# Leave a command that may be renewing a gh login to finish

From 2.103.0, any `gh` command may first renew a login that expires, and
GitHub accepts the old login only once
([ADR 0221](0221-never-renew-a-gh-login-in-a-check-that-can-be-stopped.md)).
A `gh` stopped between GitHub's answer and storing it loses the login. Dashpot
stopped its GitHub requests and Git commands after a timeout, and its requests
at the dashboard's exit ([#836](https://github.com/ned2/dashpot/issues/836)).

This was measured with real `gh` binaries, a made-up login in an isolated
configuration, no keyring, no network but loopback, and a stand-in for GitHub
that took seconds to answer the renewal:

| What Dashpot did | `gh` 2.103.0 and 2.107.0 | `gh` 2.108.0 |
| --- | --- | --- |
| Timeout: SIGTERM, then SIGKILL after 2 s | login lost | login lost, unless GitHub answered within the 2 s |
| Dashboard exit: SIGTERM | login lost | login kept, but the exit waited for the renewal |
| `git fetch` timeout, with `gh` as credential helper | login lost | login lost: Git stopped at once, and the rest of its group was then killed |

By its source, 2.108.0 ignores SIGTERM, SIGINT and SIGHUP during a renewal and
gives GitHub's answer two minutes. The earlier releases do neither.

## Decision

**Dashpot never sends SIGKILL to a command that may be renewing a login.**
Those are every `gh` request, and `git fetch`, `git push` and `git ls-remote`,
which over HTTPS may ask `gh` for a login. Checking first that no renewal is
due was rejected: it costs another `gh` command before each request, and the
answer can be out of date by the time the request runs.

**The caller is released at once; the command is not.** At its timeout, or at
the dashboard's exit, the command fails for whoever ran it, as before. Then:

- **A `gh` is left alone** until two minutes after it started, and only then
  sent SIGTERM, repeated every 30 seconds while it runs. The two minutes never
  shorten a command's own timeout: they matter only once that has passed. A
  renewal normally takes a second or so.
- **A Git command is sent SIGTERM.** Before the two minutes, as when a person
  interrupts `dashpot branch delete`, the signal goes to Git alone, and a `gh`
  it started finishes the renewal. What Git started is still counted, and asked
  to stop at two minutes. A mutation's own timeout is at least five
  minutes ([ADR 0014](0014-fetch-remotes-on-explicit-key-press.md)), so by then
  the whole process group is asked, as before.

**SIGTERM can still lose a login on 2.103.0 to 2.107.0.** Those releases die of
it, so a renewal that GitHub has left unanswered for two minutes, or one under
way when a Git command reaches its timeout, can be lost. From 2.108.0 it
cannot. The alternative is a hung command that nothing ever ends.

**Such a command gets a session of its own**, so neither `Ctrl-C` nor closing
the terminal reaches it. It therefore cannot prompt in the terminal, which
`gh api` does not do.

### What a hung command does

- **To the dashboard:** the query fails at its timeout with the same
  `github-timeout` Diagnostic, which now says that `gh` is still running. The
  last good page stays.
- **To the next refresh:** it runs as usual, beside the one left running. Once
  eight are left, no other is started: each query fails
  at once with a Diagnostic that says so. The timers go on, so the first
  refresh after one ends asks GitHub again; two minutes is the longest wait
  for commands that honour SIGTERM. A Remote Fetch or a remote deletion is
  refused in the same way.
- **To the exit:** it does not hold it up, but for up to 2 s when it is asked
  to stop. Nothing outlives Dashpot to send the later SIGTERM, so a `gh` left at
  the exit, or by a one-shot command, ends by itself: when it has its answer,
  since its output is closed, or when its connection fails. One whose server
  stays connected and never answers would stay; that was not measured. That the
  renewal survives was: after the exit, after the terminal closed, and after
  both.

A Remote Fetch or confirmed Cleanup still runs to completion through an exit
([ADR 0049](0049-interrupt-observation-commands-at-dashboard-exit.md)).
Dashpot now prints what it is waiting for, and for how long at most.

### A mutation Dashpot gave up on

**Its outcome is unknown, not failed.** Git may have moved refs before it
stopped, or the remote may have acted on a push. A Remote Fetch says so and
re-observes the refs. A remote deletion already reported `unknown`, and Cleanup
attempts none of its later steps after one
([ADR 0019](0019-remove-branches-and-worktrees-on-explicit-confirmation.md)).

A retry beside a Git command still running is safe. The push carries a lease
on the previewed commit, so it deletes nothing else; Git's own ref locks make
one of two fetches fail rather than mix.

## Limits and alternatives

- **An interrupted `dashpot branch delete` can leave Git's helpers behind.** A
  `pre-push` hook then runs to its end, and a transport ends when the remote
  answers or disconnects; both used to be stopped. This holds for SSH and local
  remotes too, which renew no login: a remote's URL alone does not say what Git
  will run for it, after `insteadOf`, a remote helper or a hook. The deletion
  may still take effect.
- **Other Git commands are stopped as before.** In a partial clone, reading a
  missing object can make any of them fetch, and so ask `gh`; so can a hook or
  filter that `git worktree add` runs. Neither was measured.
  *Note, 2026-12-30: both are now measured, and of these other commands,
  under [ADR 0237](0237-let-only-commands-for-a-remote-reach-one.md), only
  those of `worktree create` still fetch a missing object.*
- **Another credential helper** that renews a login of its own gains the same
  protection through Git, but was not measured.
- **Sending SIGTERM at once and never SIGKILL** would suffice for 2.108.0, and
  leave fewer commands behind. It was rejected because every quit during a
  renewal would still lose the login on the releases before it.
- **Asking which `gh` is installed, to signal only the safe ones,** was rejected:
  Git may start another `gh` than the one on `PATH`.
- **Never signalling at all** was rejected: hung commands would hold the eight
  places until the dashboard was restarted.

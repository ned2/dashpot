---
status: accepted
date: 2026-12-29
---

# Never renew a gh login in a check that can be stopped

Since 2.103.0, `gh` can store a login that expires, and it renews one on use.
A renewal spends the stored login and replaces it, so a `gh` stopped in the
middle can lose the login, and the person has to log in again. `gh` 2.108.0
makes such logins the default and warns against stopping `gh auth status`
after a short timeout.

`dashpot preflight codex` did that
([#831](https://github.com/ned2/dashpot/issues/831)).
[ADR 0159](0159-check-a-codex-arc-launch-profile-on-explicit-invocation.md)
gave its commands bounded waits and had it read `gh auth status` by exit
status only. It stopped a slow one with SIGTERM, then SIGKILL half a second
later. No lost login was observed.

What `gh` does, from its source and release notes:

| `gh` | Renews logins | `--no-refresh` | `--json hosts` |
| --- | --- | --- | --- |
| before 2.81.0 | no | no | no |
| 2.81.0 to 2.102.1 | no | no | yes |
| from 2.103.0 | yes | yes | yes |

- A renewal is due from ten minutes before the login expires (2.108.0).
- `gh auth status --no-refresh` exits 1 for an expired login that the next
  `gh` command would renew, as it does for one GitHub rejects, and offline.
  Its JSON tells them apart. This was measured with made-up logins in an
  isolated configuration, on 2.103.0 and 2.108.0.
- `gh auth git-credential`, which Git runs for an HTTPS remote where `gh` is
  its credential helper, renews a due login and has no option not to.

## Decision

**A `gh` command that Dashpot may stop in the preflight never renews a
login.** The preflight reads `gh auth status --help` first. It passes
`--no-refresh` where the help names it; a `gh` that lacks the option has no
renewal to interrupt.

**The answer comes from the JSON, not the exit status.** Only each active
account's state, refusal and expiry times are read. The account's name, scopes
and token source are ignored, no token is asked for, and only the verdict
leaves the sandbox. An inactive account is not asked about: `gh` does not use
it, and unrenewed it would soon read as expired.

**A check that cannot tell says `unknown`.** A login fails only when there is
no `gh`, no login `gh` can read there, or one that GitHub refused and `gh`
could not renew. It is unknown when it is due for renewal and was refused, when
GitHub was out of reach, and when `gh` was too slow, too old or unreadable. A
hung `gh` is stopped, its check is unknown, and the other checks go on.

**`git ls-remote` is held while a renewal is due**, or where the `gh` on PATH
cannot rule one out, if Git would reach the remote over HTTP or HTTPS once its
`insteadOf` settings apply. Its check is then unknown too. A missing `gh` rules
nothing out, since `gh auth setup-git` names the helper by its own path.

**Unknown does not pass.** The preflight exits 2, as for a failure, and its
report reads "not confirmed" when nothing failed. The remedy is to run
`gh auth status` in one's own terminal and let it finish, which renews the
login. In the JSON output `unknown` is a new value of a check's `status`; no
key changes, and `passed` stays `false` for it.

**Agents follow the same rule from the other side.** The checks the
`dashpot-execute-issues` skill and `AGENTS.md` ask for keep plain
`gh auth status`, so that an expired login is renewed rather than reported as
unusable. They therefore give it no short timeout and never interrupt it.

## Limits and alternatives

This covers the logins of the `gh` on PATH. Another credential helper may renew
a login of its own when Git asks it, and so may a `gh` of 2.103.0 or later that
Git's configuration names by path while PATH holds an older one. The preflight
sees neither.

A renewal can also lose the login without being interrupted, where a sandbox
lets `gh` spend it but not store the new one. By its source, `gh` renews in
that state on 2.103; from 2.104.0 it does not where its state directory is not
writable, nor from 2.107.0 where its credential store is not. None of this was
measured. The skill has a Lead on 2.103 recommend an update.

Dashpot's GitHub queries and Remote Fetch can stop a `gh` command too;
[#836](https://github.com/ned2/dashpot/issues/836) covers those.
(2026-12-29: [ADR 0224](0224-leave-a-command-that-may-be-renewing-a-gh-login-to-finish.md) settles them.)

Letting `gh` renew and never stopping it was rejected: a hung command would
hang the preflight, and one left behind may end with the sandbox, which was not
measured. Reading `--no-refresh` by exit status alone was
rejected because it calls a login that works on its next use unusable.

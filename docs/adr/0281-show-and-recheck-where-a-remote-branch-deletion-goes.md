---
status: accepted
date: 2027-01-02
---

# Show and recheck where a remote Branch deletion goes

A Cleanup deletes a Branch at a remote with a leased push
([ADR 0019](0019-remove-branches-and-worktrees-on-explicit-confirmation.md)).
The evidence it shows, the Remote-Tracking Branch, comes from the URL the
remote is fetched from. The push goes to the remote's push URL, which
`remote.<name>.pushurl`, `url.<base>.insteadOf` and `url.<base>.pushInsteadOf`
can make another repository. The preview named only the remote, and a push URL
changed between preview and confirmation went unnoticed
([#1026](https://github.com/ned2/dashpot/issues/1026)). The recovery command
was a plain `git push`, which a person's `push.followTags` or
`push.recurseSubmodules` turned into something else
([#1039](https://github.com/ned2/dashpot/issues/1039)).

## Decision

**A preview names the Push Destination of every Branch at a remote.** It is the
URL `git remote get-url --push` answers, after Git's rewrites. The command
line, the JSON (`pushDestination`, `fetchedFrom`) and the dashboard's dialogs
all show it.

**A destination that differs from the fetch URL is shown with both URLs, and
the Branch can still be deleted.** Fetching over HTTPS and pushing over SSH is
ordinary, and two spellings do not say whether the repositories differ. The
warning asks the person to check. What starts selected is unchanged, and the
lease still protects a Branch whose tip is not the one shown.

**Both URLs are part of what a confirmation covers.** They are read again when
the preview is inspected again, and a change refuses the confirmation with
nothing performed and the revised preview offered, like any other changed
fact. The configuration can still change in the moment between that inspection
and the push. That is accepted: Git reads the URL for itself when it pushes,
and pushing to a URL instead of the remote would put any credential in it on a
command line and lose Git's update of the Remote-Tracking Branch.

**After `stale info`, the push destination is asked, not the fetch URL.**
`git ls-remote REMOTE` asks the URL fetched from. Dashpot runs
`git push --dry-run --no-verify` of the same deletion instead, with a lease
that expects no Branch: Git accepts it when the Branch is absent there and
says `stale info` when it is present. It changes nothing at the remote or
locally. `--no-verify` is for this question alone, since the person's pre-push
hook has already run for the push itself. The message names the destination
where it differs from the fetch URL.

Where the destination differs, the command Dashpot prints for a person to look
for themselves is `git ls-remote --heads "$(git remote get-url --push REMOTE)"
REF`. It prints no credential, though running it puts one on that person's own
command line, and an `insteadOf` rule that matches the push URL applies to it a
second time.

**No credential in a URL is shown.** One module, `core/urls.py`, takes it out
before a URL is stored, compared, printed or recorded, and `GitError` passes
Git's own error text through it.

- The whole user part of a URL goes, since a token can stand there alone. An
  SSH user stays, because it says which account is reached; an SSH password
  goes.
- A password can hold an unescaped `/` or `@`, and then its end is a guess.
  Everything up to the last `@` is hidden and `***@` stands for it. That can
  hide the host too, and a change of host there is then not noticed.
- What reads as a host, with at most a port, before the first `/` is taken as
  one, as Git takes it, and an `@` after it as part of the path. So a token
  that itself holds a `/`, or a password with only digits, or nothing, before its first `/`, is
  shown if nobody escaped it. Git cannot sign in with such a URL either.
- In free text, such as what a hook prints, where a URL with a space in it
  ends is a guess too. Dashpot hides what reads as a password there, and can
  still show part of an unusual one. Git signs in with no such URL.
- A changed credential alone is not a changed destination. Comparing it would
  mean keeping it, or something derived from it, in the preview.

**The recovery command carries the delete push's own options.** It is
`git push --no-follow-tags --recurse-submodules=no REMOTE
<oid>:refs/heads/NAME`, so it restores the Branch and publishes nothing else
whatever the person's configuration says.

## Considered options

- **Refusing a Branch whose two URLs differ:** rejected; it would refuse the
  ordinary HTTPS and SSH pair, and cannot tell a mirror from a fork.
- **Recognising two URLs as one repository:** rejected; host aliases, rewrites
  and forges make any such rule a guess, and a wrong guess hides the warning.
- **`git ls-remote <push URL>` after `stale info`:** rejected; it puts the
  URL, with any credential in it, on a command line other users can read.
- **Comparing a hash of the whole URL:** rejected; a hash of a weak password
  in the preview's JSON can be guessed from.

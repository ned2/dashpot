---
status: accepted
date: 2026-12-27
---

# Name a resumed Codex Lead's directories as writable roots

[ADR 0148](0148-let-workers-write-their-own-arc-ledger-files-and-commit-under-codexs-sandbox.md)
gives a Codex Lead whose sandbox checks fail one resume command, with
`--sandbox workspace-write` and the Worktree Root and the Git directory as
two `--add-dir` options.
[ADR 0149](0149-offer-a-profile-file-launch-for-a-codex-lead.md) kept that
command beside a profile-file launch.

Codex 0.180.0 refuses it. The client exits with `Cannot confirm --add-dir in
the current workspace before resuming.` By its source, a resume takes
`--add-dir` only for directories the thread already has, and never beside
`--sandbox`.

[#738](https://github.com/ned2/dashpot/issues/738) measured the alternatives
on codex-cli 0.180.0 on Linux
([Codex Lead launches at 0.180.0](../agent-harness-server-client-reference.md#codex-lead-launches-at-01800)).
The same command with both directories in
`-c sandbox_workspace_write.writable_roots=[…]` gives the sandbox the old one
gave, and a Worker completes its whole cycle under it. The profile-file
launches still pass.

The run also found that a resume's permissions no longer survive a retry.
When the managed daemon still holds the thread, the client shows it open in
another app. On 0.166.0, pressing `r` once the daemon let go kept the launch's
grants. On 0.180.0 it resumes the thread with its saved permissions, for this
command and for the pinned profile alike. The same command run again after
that client exits passes.

## Decision

**The Lead's resume command names the directories as `writable_roots`:**

```bash
codex resume <session-id> -C <checkout> --sandbox workspace-write \
  -c 'sandbox_workspace_write.writable_roots=["<Worktree Root>","<Git directory>"]' \
  -c sandbox_workspace_write.network_access=true
```

The cache options ADR 0148 adds are unchanged. An issue-work handoff that
resumes a session elsewhere carries its directories the same way, whichever
option first granted them. The profile-file launch stays the second offer.

**A resume that carries permissions is run again, never retried.** The skills
have the user wait about a minute after the old client exits. If the new
client still says the conversation is open in another app, they exit it and
run the command again rather than press `r`.

## Considered options

- **Offer only the profile-file launch.** Rejected for the reason ADR 0149
  gives: the command needs no file, and one form of it still works.
- **Start a new session with `--add-dir`.** It passes, but the Lead would
  lose its conversation, so the skill names it only for a new session.
- **Give each release its own command.** Rejected. Only the accepted release
  is supported, and the older form fails outright on it.

## Consequences

- The `writable_roots` list replaces one the user's Codex configuration sets,
  where `--add-dir` added to it (source, not measured). The Lead asks the user
  to include any directory of theirs the session still needs.
- The resumed session still runs in the legacy sandbox, without the user's
  own `default_permissions` profile or its deny rules, as ADR 0149 records.
- A user who presses `r` anyway gets a session without the grants. The Lead's
  four checks in the resumed session catch it before it binds.
- Not measured: this form on a release before 0.180.0, and macOS.

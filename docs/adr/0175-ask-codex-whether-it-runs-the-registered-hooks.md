---
status: amended
date: 2026-12-27
amended-by: 0243-ask-each-harness-on-path-for-its-release.md
---

# Ask Codex whether it runs the registered hooks

Codex runs a user hook only once the person has approved its exact
definition, and skips it until then; `codex exec` says nothing when it does.
`dashpot integrate codex` never mentioned approval, and `--status` reported
"installed" for hooks that never ran, so sessions went unobserved while
Dashpot's own check looked healthy
([#739](https://github.com/ned2/dashpot/issues/739)). On the machine where
this was found, all eight subscriptions were registered: six had an approval
for an earlier definition and two had none.

[ADR 0159](0159-check-a-codex-arc-launch-profile-on-explicit-invocation.md)
decided that integration status runs no Codex and contacts no Git remote,
because inspecting an installation should not execute a harness. That holds
while the files alone say whether an installation works. For Codex they do
not: only Codex knows which hooks it loaded and which it will run.

## Decision

**Ask Codex.** `--status`, and `integrate codex` or `--installed` once its
writes are done, ask the `codex` on PATH with `hooks/list` on a short-lived
`codex app-server --disable plugins`. The whole exchange has ten seconds; the
app-server, and anything it started, is stopped afterwards. Codex is asked
only while a Dashpot hook is registered. It is asked whether or not
`integrate` changed the hooks, and after an installation left incomplete too.

**Report each hook Codex skips.** A registered hook is matched to Codex's list
by source file, event, matcher and command, and named when Codex reports it as
untrusted, modified since approval, or disabled, with `/hooks` as the place to
review it. One Codex does not list is reported as not loaded, with whatever
warning or error Codex gave. Codex 0.180.0 answers with an empty list and no
reason under `[features] hooks = false`, so the report then names that setting.

**Unknown is not approved.** When Codex is missing, fails, times out, refuses
the call or answers what Dashpot cannot read, the report says that approval
could not be checked, and why. After a write that changed the hooks it also
says to review them. Hooks are called approved only when Codex said so of
every one.

**It is a report only.** Dashpot never writes an approval, which is the
person's consent to run a command. An unapproved hook changes neither the exit
status nor whether the harness is integrated
([ADR 0111](0111-integrate-several-harnesses-and-every-integrated-one-in-one-command.md)):
`--installed` must still refresh it.

**`CODEX_HOME` names the configuration directory, except for Codex's own
default.** Codex keeps an approval under the hooks file's path. It resolves
links in a directory `CODEX_HOME` names, but not in the default `~/.codex`.
With `~/.codex` a link, as a dotfiles manager leaves it, setting `CODEX_HOME`
to that same directory made 0.180.0 report approved hooks as untrusted. So
when the person has not set the variable and the directory is the default, it
is left unset, as in their own sessions.

**Codex runs in its configuration directory**, not where Dashpot was started:
a trusted project's `.codex/config.toml` can turn hooks off for its own
checkouts, and the report is of the person's own installation.

## What running Codex does

Measured on 0.180.0 on Linux with `strace`, in a throwaway home without a
login:

- **Writes.** Codex opens, and creates where absent, its `installation_id` and
  its SQLite databases (`state`, `logs`, `queue`, `goals`, `memories`) in its
  configuration directory, installs its own system skills in `skills/.system`,
  and keeps helper links under `tmp/arg0-linux/` while it runs. It wrote
  neither `hooks.json` nor `config.toml`.
- **Read-only directory.** It exits before answering when it cannot open those
  databases, as in some sandboxes, and the check then reports that it could
  not run.
- **Network.** It opened no connection and ran no Git. Without
  `--disable plugins` it runs `git ls-remote` and `git fetch` against GitHub
  as it starts, so the flag is what keeps ADR 0159's rule that integration
  status contacts no Git remote. A home with a login was not measured; Codex
  may contact its own service there.
- **The person's configuration.** It started no configured MCP server, ran no
  `notify` command and no hook.
- **Time.** It answered in under half a second.

## Considered options

- **Read the approvals in `config.toml` and recompute Codex's hash.**
  Rejected. The hash covers the whole definition, and its key the handler's
  position in the file. Neither is a published contract, so a
  Codex release could change either and Dashpot would call an unapproved hook
  approved. It would also miss a hook that Codex did not load.
- **Only tell the person to look in `/hooks`.** Rejected as the whole answer:
  it is what a clean `--status` already failed to prompt. It remains the
  answer when Codex cannot be asked after a change.
- **Always set `CODEX_HOME`.** Rejected for the linked default above.
- **Count unapproved hooks as partial, or exit non-zero.** Rejected.
  Registration is what `integrate` does and can finish; approval is the
  person's, and `--installed` skips a partial harness.
- **Check from the dashboard too.** Rejected. Observation stays passive and
  frequent; this check runs only on an explicit command.

## Consequences

- `dashpot integrate codex`, `--installed` and `--status` run Codex when a
  Dashpot hook is registered for it, and can take up to about ten seconds when
  Codex hangs.
- The answer is that of the `codex` on PATH. A managed daemon of another
  release reads the same approvals but may load hooks differently.
- `hooks/list` belongs to an app-server Codex marks experimental. If a release
  drops or changes it, the check reports that it could not run.
- Tests put a fake probe on `IntegrationEnvironment`, and the suite puts a stub
  `codex` first on `PATH`, so no test starts the real one.
- Amends [ADR 0008](0008-let-management-commands-mutate-on-explicit-invocation.md):
  `--status` changes nothing of the integration, but running Codex writes the
  state listed above. The option's help and
  [Approve Codex's hooks](../installation.md#approve-codexs-hooks) say so.
- Amends ADR 0159: integration status now runs Codex, for this one question.
  It still contacts no Git remote, and `preflight codex` is unchanged.

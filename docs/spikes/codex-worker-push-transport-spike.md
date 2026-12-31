---
status: research
date: 2026-11-02
---

# Codex Worker push transport under the sandbox

[Issue #684](https://github.com/ned2/dashpot/issues/684) measures each
transport remedy for
[F9](../proposals/codex-arc-provisioning.md#f9-ssh-fails-inside-the-sandbox-before-connecting).
In each case a sandboxed Codex Worker runs `git ls-remote`, a first push, a
lease push (`--force-with-lease=refs/heads/<branch>:<old head>`) and the
pre-push hook.

The release is **codex-cli 0.166.0**, Linux x86_64. The maintainer
re-pinned the Issue from 0.162.0 to that retained release. The host runs
Ubuntu on Linux 7.0.0, with OpenSSH 10.2p1, Git 2.53.0, gh 2.103.3 and
bubblewrap 0.11.1.

A scripted loopback provider plays the Lead and its V2 Sub-agent, and
selects every call. So the Lead and Worker are a Lead and Worker in shape
only. The remote is disposable: one bare repository on loopback, served by
the runner's own `sshd` and HTTPS server, and the runner owns every key,
token and agent. No real forge, model or operator credential is used.

## Measured outcomes

Each Worker ran with the grants the
[execute-issues skill's resume command](../../src/dashpot/skills/dashpot-execute-issues/references/harnesses.md#codex)
gives:

- `workspace-write`;
- the Worktree Root and the Git directory as its only writable roots;
- the network on.

The `origin` remote is the scp-like SSH URL `fixture-forge:owner/repo.git`.
The remedies are named, not numbered, because F9 lists them in another
order:

- **HTTPS**: Git configuration through `GIT_CONFIG_*`, with `gh` as the
  credential helper.
- **SSH `-F`**: `GIT_SSH_COMMAND` naming a user-owned configuration.
- **Escalation**: pushing outside the sandbox.

The HTTPS and SSH `-F` remedies reached the Worker's shell through
`shell_environment_policy.set` alone. The baseline and both escalation
scenarios set `GIT_SSH_COMMAND` through it too. Their command was
`ssh -F /etc/ssh/ssh_config`, which reads the system configuration and its
`Include`s as plain `ssh` does. It named the fixture host, port, key and
known-hosts file with `-o`, so that the operator's own `~/.ssh/config`
stayed out.

The independent verifier checks each result below against three sources:

- the Worker's own step reports;
- the remote's own records: its receive hook, its HTTPS requests and its
  `sshd` sessions;
- the approvals the client answered, and Codex's rollouts.

Two parts are fixture setup the runner arranged, not a result: the
remote's `sshd`, and the `gh` store's contents. The HTTPS row's claim that
`gh` supplied the token is an inference. The remote accepted only the
fixture token, and the Worker's shell had no variable whose name contains
`TOKEN`.

| Case | Result |
| --- | --- |
| F9 inside the sandbox, every scenario | `/etc/ssh/ssh_config` and the fragment `/etc/ssh/ssh_config.d/20-systemd-ssh-proxy.conf` show as uid **65534**, mode 644. `ssh -F /etc/ssh/ssh_config -G` exits 255 with `Bad owner or permissions on /etc/ssh/ssh_config.d/20-systemd-ssh-proxy.conf`. A control write outside the roots fails with `EROFS`. |
| F9 on the host, outside every sandbox | The fragment is a symlink to `/usr/lib/systemd/ssh_config.d/20-systemd-ssh-proxy.conf`, uid 0, mode 644. `ssh -G` through the system configuration exits 0, and `git ls-remote` over each transport succeeds. |
| Baseline: SSH through the system configuration | `git ls-remote` and `git push` both exit 128 with that error and `fatal: Could not read from remote repository.` The pre-push hook never runs. The remote receives nothing, and `sshd` accepts no session. |
| HTTPS | `GIT_CONFIG_COUNT=2` with `GIT_CONFIG_KEY_n`/`GIT_CONFIG_VALUE_n` gave two command-scope keys: `url.https://127.0.0.1:<port>/.insteadof`, and `credential.https://127.0.0.1:<port>.helper` set to `!gh auth git-credential`. Git resolved `origin` to HTTPS for fetch and push. `git ls-remote`, the first push and the lease push succeed. The remote received exactly two updates over HTTPS: the new branch, then the lease's replacement. Each operation was first refused with 401, then authorized with the fixture token. A stale lease is refused with `(stale info)` after the ref advertisement, before any upload. The pre-push hook ran inside the sandbox (`EROFS`). It also ran for the refused stale lease, given no refs. No SSH session was opened. |
| SSH `-F` | The Worker's `$GIT_SSH_COMMAND -G` passed. It resolved the fixture host, port, `BatchMode yes`, `IdentitiesOnly yes` and `StrictHostKeyChecking yes` from the user-owned file, and the known-hosts file it names already held the fixture host's key. `SSH_AUTH_SOCK` named the fixture agent's socket, in a directory where a control write fails with `EROFS`. `ssh-add -l` listed the agent's one key from inside the sandbox. `git ls-remote`, the first push and the lease push succeed. The remote received exactly two updates over SSH, and a stale lease is refused with `(stale info)`. The pre-push hook ran inside the sandbox, the stale lease's run included. No HTTPS request was made. |
| SSH `-F`: a host key not yet known | A separate `git ls-remote` overrode two settings with `-o`. `UserKnownHostsFile` named an absent file outside the writable roots, and `StrictHostKeyChecking` was `accept-new`. It succeeded, printed `Failed to add the host to the list of known hosts`, and left no file. |
| Escalation under `never` | Both escalated calls (`sandbox_permissions: "require_escalated"`) are rejected without running: `approval policy is Never; reject command — you cannot ask for escalated permissions if the approval policy is Never`. No approval request reaches the client, and the remote receives nothing. |
| Escalation under `on-request`, human reviewer | The sandboxed attempt fails first, as in the baseline. Three escalated commands each raised one `item/commandExecution/requestApproval` request carrying the Worker's thread: `ls-remote`, the push, and one command that ran the lease push and the stale lease. All three were accepted. Each then succeeded over SSH, and the stale lease was refused. The pre-push hook ran **outside** the sandbox: its control write outside the roots succeeded, for every push. |
| The remote, every scenario | `remote.origin.url` kept the same digest before and after, and no `pushurl` was set. The only `remote.*` keys in the Worker's Git configuration were the two local `remote.origin.*` keys. |

The trace records Git configuration keys, scheme classes, digests and
statuses. It never records a Git configuration value or a credential, and
the verifier checks that the fixture token never reached it. The trace does
record the fixture's own Codex configuration, whose only address is the
loopback model provider.

## Source at rust-v0.166.0

The facts below were re-derived from `openai/codex` at tag `rust-v0.166.0`
(commit 6ff1e1ca), restating the Codex facts the Issue and F9 took from
earlier releases.

- **The uid mapping** (source and measured). The Linux sandbox always
  passes `--unshare-user` to bubblewrap: `codex-rs/linux-sandbox/src/bwrap.rs:360`
  in `create_bwrap_flags`, and `:284` for the full-filesystem variant. That
  bubblewrap maps only the invoking uid into the namespace, so that root's
  files appear as the overflow uid, is the probes' measurement above, not
  Codex's source.
- **The OpenSSH check** (source, OpenSSH `V_10_2_P1` as F9 cites it; the
  host runs 10.2p1): every `Include`d file is read with
  `SSHCONF_CHECKPERM`, while a file given with `-F` is not.
- **`shell_environment_policy.set` comes after the excludes** (source). In
  `populate_env` it is applied after the default excludes, `*KEY*`,
  `*SECRET*` and `*TOKEN*`, which match without regard to case
  (`codex-rs/protocol/src/shell_environment.rs:138-157`). Those excludes
  are skipped by default, and apply only with
  `ignore_default_excludes = false` (see the correction below). Two later
  steps can still drop a variable set this way:
  - a non-empty `include_only`;
  - Codex's own short list of non-inheritable launch variables (`:172`).

  Neither touches the variables here, so:
  - `GIT_CONFIG_KEY_n` reaches the shell when it is set this way, whether or
    not the default excludes apply.
  - A token in an inherited variable is kept by default too. The HTTPS
    remedy relies on `gh`'s own store, so it needs no token in the
    environment.

  **Correction, 2026-12-27**
  ([#699](https://github.com/ned2/dashpot/issues/699), source): this bullet
  and "How a token reaches commands" below said that Codex would drop an
  inherited `*KEY*`, `*SECRET*` or `*TOKEN*` variable. By default it keeps
  them: `ignore_default_excludes`
  [defaults to `true`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/shell_environment_policy.rs#L136),
  and the patterns
  [apply only when it is `false`, before `set`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/protocol/src/shell_environment.rs#L145-L165).
  The links are to `rust-v0.180.0`; `rust-v0.166.0`, the release measured
  here, does the same. No measured result changes.
- **The rejection under `never`** (source): it comes from
  `codex-rs/core/src/tools/handlers/unified_exec/preparation.rs:280`.
- **The approval method** (source): `item/commandExecution/requestApproval`
  is defined at `codex-rs/app-server-protocol/src/protocol/common.rs:1848`.

## Reproduce and verify

The runner needs:

- Node 24, Git, OpenSSH's `sshd`, `ssh-agent` and `ssh-keygen`;
- `openssl`, `gh`;
- the retained Linux 0.166.0 binary.

It writes only its fixture under `/var/tmp/dashpot-codex-684-*`. It never
reads the user's `~/.codex`, `gh` login, SSH agent or keys, and every `ssh`
it runs names its configuration with `-F`. Commit the experiment's sources
first: the trace records whether they were clean. Then run it detached, so
that no harness process becomes an ancestor of its sessions:

```bash
setsid -f sh -c 'node scripts/experiments/codex-684/run.mjs ~/.codex/packages/standalone/releases/0.166.0-x86_64-unknown-linux-musl/bin/codex > /var/tmp/dashpot-684.log 2>&1'
node scripts/experiments/codex-684/verify.mjs /var/tmp/dashpot-codex-684-SUFFIX/trace.jsonl
```

The retained run's details:

- Trace: [issue-684-codex-trace.jsonl](measurements/issue-684-codex-trace.jsonl),
  210 records, SHA-256
  `fe26ea416a580a2492f1ab167589453b96768c875dceb91f66b8d4acd3eaf713`.
- Binary SHA-256:
  `b8a11fedf24b2dfb59a70c9e52b030f9a508dcd49cd2dd0d41956f4c785156b8`.
- The experiment sources were committed and clean when the run began. It
  records the SHA-256 of `ancestry.mjs`, `prepush.mjs`, `run.mjs`,
  `step.mjs` and `verify.mjs`.

The verifier:

- checks those hashes against the current files;
- checks the binary's bytes, by default against the release named in the
  trace;
- imports none of the runner's code.

`tests/test_codex_push_evidence.py` runs it on the retained trace. It also
runs it on mutated copies that overstate a result, and requires the check
naming that result to refuse each.

## Evidence boundaries

- **Delivery.** Every remedy variable reached the Worker through
  `shell_environment_policy.set`, as `-c` overrides on the `codex
  app-server` launch. Two deliveries are not measured:
  - a variable the operator's terminal exports instead, such as the
    `SSH_AUTH_SOCK` a login session sets;
  - a variable from a profile file.

  Under Codex's managed daemon, a command carries the environment of the
  terminal that started the daemon (measured on 0.160.0, as the
  [skill's Codex reference](../../src/dashpot/skills/dashpot-execute-issues/references/harnesses.md#codex)
  records). So a terminal-exported variable may never reach a Worker.
- **A scripted fixture.** The host is a scripted fixture that calls
  `codex app-server` over stdio, not the TUI. The sandbox, approval policy
  and environment are the ones the resume command sets, and the rollouts
  confirm them for each Lead and Worker. A real model and a real terminal
  are not measured.
- **Loopback remotes, not GitHub.** Neither a real forge nor these were
  measured:
  - a token's permission to push changes under `.github/workflows`;
  - GitHub's host key;
  - `gh` with a keyring-backed store, which the
    [#862 run](../agent-harness-server-client-reference.md#a-workers-push-with-a-keyring-login-at-01800)
    later measured.

  The `gh` store here is the plain `hosts.yml` that insecure storage
  writes. HTTPS used a fixture certificate, trusted through
  `GIT_SSL_CAINFO`, which a GitHub remote does not need.
- **How a token reaches commands.** This is #659's question, still open.
  The HTTPS remedy kept the token in `gh`'s store and out of the environment. A
  `GH_TOKEN` in the Host Process is not measured here. By default Codex
  keeps it: the `shell_environment_policy` default excludes would drop it
  only with `ignore_default_excludes = false`, and `set` is applied after
  them (source, [corrected 2026-12-27](#source-at-rust-v01660)).
- **Escalation scope.** Escalation is measured with the human reviewer only.
  `approvals_reviewer = "auto_review"` and a declined escalation are not
  measured.
- **SSH `-F` scope.** SSH `-F` is measured with a key in an agent. A key
  file read directly through `IdentityFile`, a passphrase prompt, and a
  `ProxyCommand` or `ProxyJump` are not measured. The agent's socket was
  under `/var/tmp`. Neither a default `ssh-agent` socket under `/tmp` nor a
  desktop keyring's socket under `/run/user/<uid>` was measured.
- **Platform.** Linux only. macOS sandboxes with Seatbelt, which has no uid
  mapping, and F9 there is unknown.

---
status: living
date: 2027-01-01
---

# Codex Arc provisioning and preflight

What a sandboxed Codex Lead needs before it binds, what went wrong when one
set up the Codex 0.162.0 qualification Arc, and a bounded proposal for making
that setup reusable. Written for
[Issue #671](https://github.com/ned2/dashpot/issues/671). The operator
launcher that loads a credential environment is tracked separately in
`ned2/env#8`, which owns its implementation and its release-qualified
validation. This document owns the Dashpot-facing account, and links that
work as coordination only, not as a prerequisite.

This is now a living friction and delivery record. Proposal 2 is implemented
as the explicit Dashpot preflight below, and proposal 3 as text in the
skill; proposals still marked proposed and unresolved maintainer choices
remain open.

The shipped guidance is the
[`dashpot-execute-issues` Codex reference](../../src/dashpot/skills/dashpot-execute-issues/references/harnesses.md#codex).
It changes in the same change as this document where a finding below
supports it. Everything else here is a proposal until the maintainer
approves it. Throughout, the **operator** is the person who launches the
Lead and provisions the machine, whom the skill calls the user.

## Evidence classes

Each claim carries one:

- **measured**: a retained, independently verified Dashpot experiment shows
  it. The Worker experiments are pinned to **codex-cli 0.160.0**
  ([sandboxed Worker cycle](../spikes/codex-sandboxed-worker-cycle-spike.md),
  [linked Worktree environment](../spikes/linked-worktree-environment-spike.md)),
  and the Lead launch qualification to **codex-cli 0.166.0**
  ([Lead launch qualification](../spikes/codex-lead-launch-qualification-spike.md), #678),
  rerun on **0.180.0**
  ([Codex Lead launches at 0.180.0](../agent-harness-server-client-reference.md#codex-lead-launches-at-01800), #738).
  0.180.0 refuses the resume command these claims name, which gave the
  directories as `--add-dir`, so
  [ADR 0163](../adr/0163-name-a-resumed-codex-leads-directories-as-writable-roots.md)
  gives them as `writable_roots`. F10's start guard probe ran codex-cli
  **0.180.0** and Claude Code **2.1.358** (#685).
- **observed**: a Lead's or another session's preflight saw it, as recorded
  on Issue #671 between 2026-10-10 and 2026-10-12. Nothing was retained,
  and nobody verified it independently. These are session observations and
  cannot be reproduced as they ran.
- **probed**: a command this document's author ran on 2026-10-13, from a
  Claude Code session on this machine, outside any Codex session: codex-cli
  0.162.1, Ubuntu, Linux 7.0.0, OpenSSH 10.2p1. A probe that names
  another date and release ran then, with that release. Each probe gives its
  command, some of them under `codex sandbox`. Nothing was retained.
- **documented** or **source**: Codex's
  [configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)
  or `--help`, Codex's source at `rust-v0.162.0` (commit c1382380), or at
  `rust-v0.166.0` (commit 6ff1e1ca) or `rust-v0.180.0` (commit cc8ab2ea)
  where a claim names it, OpenSSH's source at `V_10_2_P1`, or a Dashpot
  runner's source.
- **inference** and **unknown**, as named.

An observed or probed result on a release other than 0.162.0 (0.162.1 or
0.163.0) is not a 0.162.0 qualification result. Nor does any observed or
probed result say anything about a Worker unless it names one. The 0.160.0
measurements stay dated history, and this document does not restate them
as current.

## Friction register

### F1: The Worktree Root and Git directory were read-only

- **When**: the initial preflight, recorded in the Issue body on
  2026-10-10. The release and launch options were not recorded. The later
  recheck was on 2026-10-12, with 0.162.1.
- **Operation**: a Lead's `workspace-write` sandbox checks before binding,
  then Worktree preparation and commits.
- **Result** (observed): create-and-remove probes of the durable Worktree
  Root, the resolved shared Git directory and the default pre-commit cache
  failed with `Read-only file system`. The uv cache was already writable,
  and `uv sync --locked --group dev` passed.
- **Later** (observed): after the Lead was relaunched with grants, the same
  probes passed for the Worktree Root, the Git directory, a dedicated
  fixture parent and both gate-cache destinations.
- **Probe**: the skill's first two checks,
  `touch <dir>/.execute-issues-check && rm <dir>/.execute-issues-check`,
  run inside the session.
- **Matches** (measured, 0.160.0): Codex's default for a trusted project
  adds no writable roots and turns the network off, and the skill's resume
  command fixes both.
- **Remedy**: the skill's resume command. The cost of the Git-directory
  grant, which lets every agent write hooks and Git configuration, is
  already disclosed there.
- **Probed, write-free** (2026-10-13, 0.162.1, Linux): inside
  `codex sandbox`, `test -w <dir>` reports a grant without writing
  anything. With no writable roots, the Worktree Root, the Git directory
  and `/var/tmp` all read as read-only. With
  `-c 'sandbox_workspace_write.writable_roots=[<Worktree Root>, <Git directory>]'`,
  the first two read as writable and `/var/tmp` stays read-only. What
  macOS Seatbelt reports is unknown.
- **Unknown**: which launch options the later grants came from.

### F2: The Worktree Root differs between sessions

- **When** (probed): 2026-10-13, Dashpot 0.1.0.
- **Operation**: `dashpot worktree create`, and the grant that covers
  where it creates.
- **Result**: no machine-local `config.toml` exists and
  `DASHPOT_WORKTREE_ROOT` is unset in a Claude Code session. So
  `dashpot worktree create 671 --json`, when it created this Issue's
  Worktree there, reported
  `"worktreeRootSource": "default-sibling"` and `<main checkout>.worktrees`.
  The Codex qualification Lead's grants and probes name another directory,
  `~/projects/.worktrees/dashpot` (observed), and `git worktree list` shows
  Issue Worktrees in both (probed).
- **Consequence** (inference): suppose a Lead is granted one root, and its
  `worktree create` resolves to the other. It then creates Worktrees its
  Workers cannot write. The skill tells the Lead to read `worktreeRoot`
  from a dry run, which catches this only when the dry run runs with the
  same environment as the later creates.
- **Remedy**: one `worktree_root` in the
  [machine-local settings](../installation.md#machine-local-settings), which
  every session reads. Choosing that directory is the operator's decision.
- **Unknown**: how the Codex Lead selects its root, whether
  `--worktree-root` on each command or `DASHPOT_WORKTREE_ROOT` in its
  environment.

### F3: Writable caches, but the cache variables unset

- **When** (observed): 2026-10-12, 0.162.1, a resumed Lead.
- **Operation**: environment preparation, the gates and the commit hook,
  for the Lead and for each Worker.
- **Result**: both cache destinations were writable, but `UV_CACHE_DIR` and
  `PRE_COMMIT_HOME` were unset in the Lead's tool environment. A
  per-command prefix,
  `env UV_CACHE_DIR=<Worktree Root>/.cache/uv PRE_COMMIT_HOME=<Worktree Root>/.cache/pre-commit`,
  let locked dependency preparation pass, and a Git hook inherits the
  prefix.
- **Probe**: the skill's fourth check, `echo "UV_CACHE_DIR=$UV_CACHE_DIR PRE_COMMIT_HOME=$PRE_COMMIT_HOME"`,
  run inside the session.
- **Mechanism** (measured, 0.160.0): a Codex session hosted by the managed
  daemon runs every command with the daemon's environment, fixed when the
  daemon started. A later client's environment never reaches a command, a
  resume with `-C` included. A resume that adds writable roots ran
  in-process instead, not on the daemon. `shell_environment_policy.set` in
  the resume command reached each Worker's shell and the Git hook its
  commit ran.
- **Mechanism** (inference): the operator's launcher sets `UV_CACHE_DIR` in
  the client's own environment and grants that directory. It does not set
  `PRE_COMMIT_HOME` at all. A grant is not an environment variable, and a
  client's environment reaches its commands only where that client hosts
  the session. This is consistent with the observation, but nobody
  established which launch layer dropped the variables.
- **Probed**: `codex sandbox` applies `-c shell_environment_policy.set.<VAR>`
  and `-c sandbox_workspace_write.writable_roots=[…]` to the command it
  runs. With this command, the probe directory was writable, `/var/tmp`
  outside it was not, and the variable was set:

  ```bash
  codex sandbox -c 'sandbox_mode="workspace-write"' \
    -c 'sandbox_workspace_write.writable_roots=["/var/tmp/probe"]' \
    -c 'shell_environment_policy.set.UV_CACHE_DIR="/var/tmp/probe/uv"' \
    -- /path/to/probe.sh   # touches /var/tmp/probe and /var/tmp, prints UV_CACHE_DIR
  ```

- **Remedy**: the skill's resume command already sets both variables with
  `shell_environment_policy.set`. The per-command prefix is a workaround
  for a session launched without them. It reaches only the commands that
  carry it, so each brief would have to repeat it.
- **Source** (rust-v0.162.0, and unchanged at rust-v0.166.0): `--profile`,
  or any `-c` override beyond a short allowlist, keeps the session off the
  managed daemon (`tui/src/daemon_startup.rs:61-124`; at rust-v0.166.0,
  `:78-79` and `:97-118`).
- **Measured** (0.166.0, #678's
  [launch qualification](../spikes/codex-lead-launch-qualification-spike.md)):
  the resume command and every profile launch each ran in its own TUI
  client, which was then the session's Host Process.
  Their commands and hooks got that terminal's environment, and their
  `SessionEnd` fired as the client exited. A session started or resumed
  without options ran on the managed daemon with the environment of the
  terminal that started the daemon. Under every passing launch,
  `shell_environment_policy.set`, as `-c` options or in a profile file,
  reached the Lead's own shell, each fresh Worker's shell and the hook
  its commit ran. So the observation's unset variables fit a launch
  without them, not a dropped setting (inference).

### F4: Codex's user configuration and the resume command's sandbox options

- **When** (probed): 2026-10-13, 0.162.1, by reading the operator's
  `~/.codex/config.toml`.
- **Documented**: `default_permissions` names a permissions profile, a
  `[permissions.<name>]` table with its `filesystem` and `network` grants.
  It must not be combined with `sandbox_mode` or
  `[sandbox_workspace_write]`.
- **Result**: the operator's Codex user configuration selects a named
  permissions profile with `default_permissions`. The skill's resume
  command sets `--sandbox workspace-write` and
  `sandbox_workspace_write.network_access`.
- **Source** (rust-v0.162.0; each still holds at rust-v0.166.0, at the
  lines given second):
  - `--sandbox` makes Codex use the legacy sandbox options outright
    (`core/src/config/mod.rs:2599`; `:2690-2692`), and drops the
    permissions profile a resumed thread saved (`:3490-3497`;
    `:3668-3676`).
  - Setting both as launch overrides is an error (`:3385-3390`;
    `:3527-3532`), but `default_permissions` in a configuration file plus
    `--sandbox` is not.
  - `--approve-for-me` adds `sandbox_mode="workspace-write"`
    (`utils/cli/src/shared_options.rs:80-94`; `:80-93`).
- **Measured** (0.166.0, #678's
  [launch qualification](../spikes/codex-lead-launch-qualification-spike.md)): over a configuration whose
  `default_permissions` profile denied a file and turned the network on,
  the resume command passed the four checks and a Worker completed its
  cycle, but the session ran under the legacy sandbox and read the denied
  file. The command replaces the operator's profile, deny rules included.
  `--approve-for-me` or `--sandbox` beside `--profile` likewise put back a
  legacy sandbox, with no added directory and no network.
- **Measured** (0.166.0): a profile file whose permissions profile sets
  `extends` to the operator's profile, adding only the Worktree Root and
  the Git directory, kept the deny rule and the network, and a Worker
  completed its cycle under it.
- **Probed, confounded**: under that configuration, outbound HTTPS from
  `codex sandbox -c 'sandbox_mode="workspace-write"' -- <script>` to a
  public API endpoint returned 200. It did so with and without
  `-c sandbox_workspace_write.network_access=true`. The result reflects
  the operator's profile, not Codex's default, so it is not evidence either
  way. It also appears to disagree with the source reading above, though
  it used `-c sandbox_mode`, not `--sandbox`. #678 does not settle it:
  every launch it measured turned the network on, so the probe stays
  unresolved.

### F5: Automatic approval review

- **When** (observed): the initial preflight, 2026-10-10.
- **Result**: `approvals_reviewer = "auto_review"` was active, and the
  skill then required running an Arc without it.
- **Settled**: [#672](https://github.com/ned2/dashpot/issues/672), by
  [PR #673](https://github.com/ned2/dashpot/pull/673). Automatic review is
  an acceptable posture for Leads and Workers, and manual review and
  `never` remain available. The original candidate of forcing human review
  is dated analysis, not a requirement.

### F6: An invalid launch flag combination

- **When**: observed on 2026-10-12 with 0.162.1, and probed on 2026-10-13
  with `codex --approve-for-me -a never completion bash`.
- **Result**: Codex exits before starting, with status 2 and
  `error: the argument '--approve-for-me' cannot be used with '--ask-for-approval <APPROVAL_POLICY>'`.
  The observed launch used `-a on-request`, and the probe `-a never`.
- **Class**: a launch-command mistake, not a reviewer denial or a Worker
  defect. Per `codex --help` (documented, 0.162.1), `--approve-for-me`
  already routes approval requests through automatic review under
  `workspace-write`.
- **Remedy**: name the conflict in the skill wherever it offers `-a`.

### F7: Credentials in a new session or a linked Worktree

- **When** (observed): 2026-10-12, 0.162.1.
- **Result**: an independent policy session started in tmux reported no
  `gh` authentication, while the original Lead had a `GH_TOKEN`. In the
  policy Worktree, plain tool commands had no `GH_TOKEN` or
  `GITHUB_TOKEN`. The main checkout has an ignored `.envrc`, but neither
  the Worktree nor its Worktree Root has one. A command-scoped
  `direnv exec <main checkout> …` supplied `GH_TOKEN`, checked by presence
  only, and read the Issue while keeping the Worktree as the working
  directory.
- **Mechanism** (measured, 0.160.0 and direnv 2.37.1): direnv does not
  follow a session into a linked Worktree. A Codex daemon's commands keep
  the daemon's start-time environment
  ([credentials in a linked Worktree](../installation.md#credentials-in-a-linked-worktree)).
- **Remedies**: the installation guide already documents two
  operator-local options. One is a lookup file outside every checkout that
  the main checkout's and the Worktree Root's `.envrc` both load. The other
  is a launcher wrapper. A
  third is `ned2/env#8`'s launcher, which runs Codex under `direnv exec`
  of an explicitly approved environment source. By the 0.160.0
  measurements, that launcher's environment reaches tool commands when its
  client starts the daemon, or when it runs with
  `--disable daemon_auto_start` while no daemon runs. By inference from
  the same rule, it also reaches them when the session runs in-process, as
  a resume adding roots did. Which of these applies at 0.162.x is unknown.
- **Measured** (0.166.0, #678's
  [launch qualification](../spikes/codex-lead-launch-qualification-spike.md)):
  a launch with `--profile` or a `-c` option, the skill's resume command
  included, runs in its own client, and that terminal's environment reached the Lead's commands, its
  Worker's commands and every hook. A plain launch ran on the managed
  daemon with the environment of the terminal that started it. The run
  set a marker variable, not a credential, and ran no `gh`.
- **Unknown**: credential inheritance at 0.162.1, and `gh` at 0.166.0, for
  a fresh Lead, a resumed Lead and a fresh Worker. `ned2/env#8`'s
  acceptance asks for exactly those measurements.
- **Boundary**: Dashpot loads no ignored configuration and supplies no
  credentials. A token never goes in a `-c` value, where `ps -ww` shows it.

### F8: GitHub reads do not prove writes

- **When** (observed): 2026-10-12, 0.162.1.
- **Result**: authenticated API reads and a command-scoped HTTPS fetch
  passed. Creating an Issue with the same credentials failed with
  `GraphQL: Resource not accessible by personal access token (createIssue)`.
  Later, from the policy session's external credential environment, Issue
  creation, a PR (#673) and Issue comments all succeeded.
- **Probe**: not reproducible as a check. A write probe would itself be
  a mutation.
- **Class**: API permission, separate from authentication. A fine-grained
  token can read a repository it cannot write Issues or PRs in. A read
  cannot establish Issue creation, PR management, push or merge rights.
- **Remedy**: the Lead's preflight confirms authentication with
  `gh auth status`.
  The Lead treats its first write of each kind as that permission's check,
  and reports a refusal as a blocker naming the operation. It never falls
  back to other credentials.
- **Unknown**: which permissions the token that refused lacked, and
  whether the later success used another token.

### F9: SSH fails inside the sandbox before connecting

- **When**: observed on 2026-10-12 with 0.162.1, probed on 2026-10-13,
  and measured from a Worker on 2026-11-02 with 0.166.0
  ([push transport spike](../spikes/codex-worker-push-transport-spike.md),
  [#684](https://github.com/ned2/dashpot/issues/684)).
- **Result** (observed): inside the sandbox, `git ls-remote` and a push
  over SSH failed with
  `Bad owner or permissions on /etc/ssh/ssh_config.d/20-systemd-ssh-proxy.conf`.
  The same push, retried by exact-command escalation outside the sandbox,
  succeeded. An earlier attempt outside the sandbox had failed with
  `Permission denied (publickey)`. That authentication change happened on
  the operator's side and was not investigated.
- **Probed**: the probe was
  `codex sandbox -c 'sandbox_mode="workspace-write"' -- <script>`, run as
  uid 1000.
  - `stat -L` showed both `/etc/ssh/ssh_config` and the fragment as uid
    **65534**, mode 644.
  - `ssh -G github.com` exited 255 with the message above.
  - `ssh -F /dev/null -G github.com` exited 0.
  - On the host, the fragment is a symlink to
    `/usr/lib/systemd/ssh_config.d/20-systemd-ssh-proxy.conf`, owned by
    root with mode 644, and `ssh -G github.com` passes.
- **Mechanism** (source): OpenSSH reads the system-wide `ssh_config`
  without a permission check. But every file it `Include`s gets
  `SSHCONF_CHECKPERM`, which is fatal unless the owner is uid 0 or the
  invoking user and the mode has no group or other write bit. Ubuntu's
  `ssh_config` includes `/etc/ssh/ssh_config.d/*.conf`. A file passed with
  `-F` is read without the check, which is why selecting the fragment or a
  user-owned copy explicitly passed.
- **Mechanism** (source, rust-v0.166.0, and measured): Codex's Linux
  sandbox always enters a new user namespace (`--unshare-user`). The
  namespace maps only the invoking uid, which bubblewrap does, not Codex's
  source, and the Worker's probe measured it: files root owns appear owned
  by the overflow uid 65534. Any root-owned fragment that the system
  configuration includes then fails the check. The host file needs no
  repair.
- **Measured** (0.166.0, a sandboxed Worker under the resume command's
  grants, against a disposable loopback remote):
  - Inside the Worker's sandbox, both files show as uid 65534, and
    `ssh -F /etc/ssh/ssh_config -G` exits 255 with the message above. The
    host's fragment is the same root-owned symlink, and passes there.
  - Through the system configuration, the Worker's `git ls-remote` and
    push fail before connecting, and the pre-push hook never runs. A real
    session's sandbox maps uids as `codex sandbox` did.
- **Remedies**, each an explicit operator choice, measured with the remote
  left unchanged:
  1. Push outside the sandbox, by an escalation the operator's posture
     decides, as the observed retry did.
     - Under `never`, Codex rejects the escalation outright and nothing is
       pushed.
     - Under `on-request` with the human reviewer, each approved escalation
       ran `git ls-remote`, the first push and the lease push. The pre-push
       hook then ran outside the sandbox.
  2. Select HTTPS for the session only, never by rewriting the remote.
     - `GIT_CONFIG_COUNT`/`GIT_CONFIG_KEY_n`/`GIT_CONFIG_VALUE_n` set
       `url.<https>.insteadOf` and a credential helper of
       `!gh auth git-credential`, through `shell_environment_policy.set`.
     - The Worker's `git ls-remote`, first push and lease push succeeded
       over HTTPS, and a stale lease was refused. The pre-push hook ran
       inside the sandbox.
     - `gh` read its token from its own store, so the remedy needs no token
       in the environment. Codex would not keep one out: it keeps inherited
       `*KEY*`, `*SECRET*` and `*TOKEN*` variables
       [by default](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/config/src/shell_environment_policy.rs#L136).
       Those patterns apply only with `ignore_default_excludes = false`, and
       `set` is
       [applied after them](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/protocol/src/shell_environment.rs#L145-L165)
       (source, rust-v0.180.0).
  3. Inject `GIT_SSH_COMMAND` with an `-F` naming a user-owned
     configuration, through `shell_environment_policy.set`. This skips the
     system configuration, including the systemd proxy fragment.
     - With `SSH_AUTH_SOCK` naming an agent's socket outside the writable
       roots, the Worker reached the agent.
     - The same three operations succeeded over SSH, with the hook inside
       the sandbox.
     - A pre-seeded known-hosts file with `StrictHostKeyChecking yes`
       worked. With `accept-new` and an absent file outside the roots, the
       connection went ahead, but the new key was not recorded.
- **Unknown**: a real GitHub remote, and so a token's permission to push
  workflow changes. Also unknown: automatic review of an escalated push, and
  macOS.
- **Measured** (0.180.0, `codex exec`,
  [#659](../agent-harness-server-client-reference.md#a-keyring-login-in-the-sandbox-at-01800)):
  `gh` uses a keyring login with network access on. With it off, `gh auth
  status` calls the token invalid though the login is sound, and the skill now
  says so.
- **Measured** (0.180.0, a terminal's Lead and its Worker,
  [#862](../agent-harness-server-client-reference.md#a-workers-push-with-a-keyring-login-at-01800)):
  with network access on, a Worker also pushes over HTTPS with a login that is
  only in the keyring, in the Lead's own client and under the managed daemon.
  With it off, it does so in neither. The skill lists that login as measured.

### F10: The fixture parent is deliberately not writable

- **When**: observed on 2026-10-10 and 2026-10-12, probed on 2026-10-13,
  2026-10-16 and 2027-01-01, and measured on 2027-01-01.
- **Result** (observed): the baseline `codex-639` runner creates its
  fixture directly under `/var/tmp`, which refused the Lead's write probe.
  A dedicated parent, `/var/tmp/dashpot-codex-0162-qualification`, was
  granted later and passed the probe.
- **Probed**: `touch /var/tmp/.probe` under
  `codex sandbox -c 'sandbox_mode="workspace-write"'` failed with
  `Read-only file system`.
- **Design** (source, with the control write measured): the runner puts the
  fixture under `/var/tmp` *because* `workspace-write` does not grant it.
  The fixture's own Codex then sandboxes the fixture as it would a checkout
  in a home directory, which the experiment's refused control write
  measured. The runner also refuses to start under a harness process, and
  the repository runs it detached with `setsid -f`.
- **Probed** (2026-10-16, 0.163.0,
  [#685](https://github.com/ned2/dashpot/issues/685)): under
  `codex sandbox -c 'sandbox_mode="workspace-write"'`, the command runs as
  pid 2 with parent pid 1, so a runner's ancestry walk ends at once and
  sees no harness.
- **Recorded, not verified** (0.180.0): a real session's sandbox is the
  same. In every sandboxed session of the retained
  [launch qualification trace](../spikes/measurements/issue-678-codex-0.180.0-trace.jsonl),
  with network access on or off, a command ran as pid 2 with parent pid 1,
  `NoNewPrivs` 1 and `Seccomp` 2. That trace's verifier does not check these
  fields: they were read from its records.
- **Consequence** (inference): in a real Lead session, a runner's
  harness-ancestry refusal does not stop it. Granting the fixture parent
  to the Lead would then let a runner start inside the Lead's sandbox,
  with the Lead's grants. And a fixture parent writable for the fixture's
  own Codex would change the permissions being measured.
- **Decided** (2026-11-03,
  [#685](https://github.com/ned2/dashpot/issues/685)), and now in
  [AGENTS.md](../../AGENTS.md#leading-parallel-issue-work) and the skill's
  Codex reference:
  - The Lead launches each runner by one approved, command-scoped
    escalation, `env -i … setsid -f <runner>`, with only the variables the
    runner needs. Under approval policy `never` it gives the operator the
    exact command.
  - A Worker never launches a runner.
  - The fixture parent is never granted to the Lead, nor to the fixture's own
    Codex beyond what the scenario under test needs.
  - A new runner refuses to start inside a sandbox. Retained runners stay as
    they are, since their traces record their hashes.
- **The guard**:
  [`start-guard.mjs`](../../scripts/experiments/start-guard.mjs) refuses on
  a harness process above the runner, on `NoNewPrivs` or `Seccomp` other than
  0, and on a `CODEX_SANDBOX*` or `CODEX_THREAD_ID` variable.
- **Measured** (Linux, codex-cli 0.180.0 under `codex sandbox`, Claude Code
  2.1.358 in a session,
  [trace](../spikes/measurements/issue-685-trace.jsonl)): what the guard
  answers to a launch attached to its launcher, and to
  `env -i … setsid -f`:

  | Where | `NoNewPrivs`, `Seccomp` | Attached | Detached |
  | --- | --- | --- | --- |
  | Outside every harness and sandbox | 0, 0 | Starts | Starts |
  | Codex `workspace-write` or `read-only`, network off | 1, 2 | Refused | Refused |
  | Codex `workspace-write`, network on | 1, 2 | Refused | Refused |
  | Codex `danger-full-access`, so no sandbox | 0, 0 | Refused by ancestry | Starts |
  | Claude Code, its sandbox on | 1, 0 | Refused | Refused |
  | Claude Code, its sandbox off | 0, 0 | Refused by ancestry | Starts |

  - Under `setsid -f`, which left the runner below the user's systemd, the
    ancestry check catches nothing: it stops only a launch that was not
    detached. Inside either sandbox it sees no harness even when attached. It
    also ends without a refusal at a process it cannot read, so it is the
    weaker check.
  - Only the kernel's two signals survive `env -i` inside the sandbox.
    `codex sandbox` sets one variable, and only with network access off. A
    real session's commands have `CODEX_THREAD_ID` as well, with network
    access on or off (recorded in the launch qualification trace).
  - A sandboxed Claude Code shell is refused too, by `NoNewPrivs` alone. That
    sandbox ran with `network.allowAllUnixSockets`.
  - Check the trace with
    `node scripts/experiments/start-guard-685/verify.mjs docs/spikes/measurements/issue-685-trace.jsonl`.
- **Probed** (2027-01-01, Claude Code 2.1.358): the same runner without that
  `network.allowAllUnixSockets` setting. No command ran in Claude Code's
  sandbox on this machine: `apply-seccomp`, which adds Claude Code's own
  seccomp filter, was refused a nested user namespace. So the guard's answer
  under that filter is unknown.
- **Not a signal**: an ancestry that ends at pid 1. The prescribed
  `setsid -f` leaves the runner under pid 1 or the nearest subreaper, so that
  signal would refuse the launch this policy requires.
- **Unknown**: an escalated launch that a real Codex Lead asked for and had
  approved, and whether a dedicated parent leaves the fixture's denied-write
  controls intact. On macOS the guard always refuses, since it cannot read
  these signals.

### F11: tmux handoff needed escalation

- **When** (observed): 2026-10-12, 0.162.1.
- **Operation**: the qualification Lead driving tmux to start and steer
  the independent policy session.
- **Result**: tmux control needed command-scoped sandbox escalation. The
  exact refusal was not recorded.
- **Probe**: not reproducible as recorded.
- **Class**: a handoff observation. Normal Sub-agent dispatch does not use
  tmux, so this is not a requirement for Workers.
- **Unknown**: which write or socket the sandbox refused.

## Classification

| Class | Items |
| --- | --- |
| Operator provisioning (one-time setup) | F1 grants, F2 one `worktree_root`, F7 credential source, F9 transport choice |
| Skill wording and setup guidance | F3 grant versus variable, F4 profile conflict, F6 flag conflict, F8 reads versus writes, F9 failure identification, consolidated reporting |
| Harness or environment behaviour | F3 daemon environment, F9 sandbox uid mapping, F11 |
| Authentication | F7 |
| API permission | F8 |
| Git transport | F9 |
| Fixture placement | F10 |
| Settled policy | F5, F10's launch |
| Unresolved decisions | `worktree_root`, transport (see [Maintainer choices](#maintainer-choices)) |

## Minimum capabilities by operation

What a sandboxed Lead and its Workers need, and nothing more. Each grant
applies to every agent of the session. A gate tool's cache is that tool's
private state: grant it as a directory, never read it, and never cite it
as evidence.

| Operation | Needs | Evidence |
| --- | --- | --- |
| Edit an Issue Worktree | Write on the one Worktree Root that `worktree create` resolves (F2) | measured, 0.160.0 |
| `git commit`, `git worktree add` | Write on the main checkout's Git directory (`git rev-parse --path-format=absolute --git-common-dir`), which exposes its hooks and configuration to every agent | measured, 0.160.0: both worked under the grant, and the default refused the Git-directory write |
| Prepare the environment, run the gates, commit through the hook | Each gate tool's cache both writable and named in every shell, with `UV_CACHE_DIR` and `PRE_COMMIT_HOME` set by `shell_environment_policy.set` and the caches inside the Worktree Root. Each cache keeps to its own directory, not all of `~/.cache` | measured, 0.160.0 |
| `git ls-remote`, `git push` | Network on, plus a transport that works under the sandbox (F9) | measured over HTTP, 0.160.0; measured from a Worker on 0.166.0 against a loopback remote: SSH through the system configuration fails, and HTTPS with `gh` as the helper, SSH with a user-owned `-F` configuration, or an approved escalation each push |
| `gh` reads | Network on, plus a token in the commands' environment (F7) or a login that `gh` can read there, in `hosts.yml` or the system keyring (F9) | observed; with a keyring login, measured from a Worker on 0.180.0 against a loopback GitHub (#862) |
| `gh` Issue and PR writes, merges | A token with those permissions (F8). A merge also needs the operator's merge authority | observed |
| Run a pinned harness experiment | Outside the Lead's sandbox and ancestry, as the repository's experiment rules require, by one approved escalation of the Lead's, never a Worker's. The runner's own process writes only its fixture under one dedicated parent. That parent stays out of the measured fixture's grants unless the grant is the scenario under test (F10) | source, with the control write and the start guard measured; an approved escalated launch is not |

## Proposal

### 1. One preflight, every failure, one remedy (skill, in this change)

The Codex reference now tells the Lead to run every check, and
`gh auth status`, before it reports. It gives the operator every failure in
one message: one launch command for the sandbox's failures, and beside it
each choice only the operator can make, such as the transport. It does not
stop at the first failure. The reference also names the failures this
register identified, each with its evidence:

- a grant is not a variable;
- a `default_permissions` profile conflicts with the resume command's
  sandbox options;
- `--approve-for-me` cannot be combined with `-a`;
- the SSH ownership refusal blocks binding, but leaves its remedy to the
  operator;
- reads do not prove writes.

A resumed Lead reruns the checks rather than trusting the command it was
resumed with.

### 2. A Dashpot preflight that verifies a launch profile (implemented, #679)

The maintainer put the check in Dashpot so it serves every operator.
[ADR 0159](../adr/0159-check-a-codex-arc-launch-profile-on-explicit-invocation.md)
records its boundary. Run `dashpot preflight codex --profile <name>` from
its intended checkout, or add `--json` for an operator launcher. It checks
an existing profile and never constructs launch flags or writes the file.
The [installation guide](../installation.md#check-a-codex-arc-launch-profile)
gives its interface and limits.

The command resolves the Worktree Root through the existing precedence,
and the shared Git directory through Git. Inside `codex sandbox --profile`
it collects write-free directory checks, the two cache variables and their
writable directories, the selected push remote, SSH configuration where
applicable, `git ls-remote`, and whether `gh auth status` finds the login
working, without renewing it
([ADR 0221](../adr/0221-never-renew-a-gh-login-in-a-check-that-can-be-stopped.md)).
It also warns, by name and without failing, when the profile drops the
operator's own `default_permissions` profile
([ADR 0257](../adr/0257-warn-when-a-codex-launch-drops-the-users-own-permissions-profile.md)).
A failed check, and one that could not tell, carries a remedy and exits
non-zero. Raw command output and credential values are withheld.

The [#678 qualification](../spikes/codex-lead-launch-qualification-spike.md)
measured the sandbox tool's agreement with a fresh launch on Codex 0.166.0 on
Linux, and [#738](https://github.com/ned2/dashpot/issues/738) on 0.180.0, the
release the command now accepts. The command refuses to report success for an
unqualified release or platform. Filesystem probes write nothing; Codex may
refresh its helper binaries under `$CODEX_HOME/tmp/arg0-linux/`. That is now
measured, not unknown. Following independent review, the maintainer also
approved disclosing writes by operator-configured transport/authentication
tools: they may execute configuration commands and update their own state
within the profile's existing grants. The command withholds their output and
does not rewrite those tools or choose credentials. Dashpot's normal Event Log
remains ignored local state.

The result cannot show a resumed thread's saved permissions, the environment
of a managed daemon, or a Worker's environment. In-session checks stay
authoritative. Authentication status and remote reads establish neither
API write nor push or merge rights. The command neither selects a token
injection mechanism nor changes snapshot filtering or the user's deny
rules. Those choices remain with the operator and the related Issues.

`integrate codex --status` remains an installation check: it does not run
these probes. Dashpot writes no profile or `config.toml` in `$CODEX_HOME`;
[ADR 0130](../adr/0130-write-integrates-configuration-where-each-harness-reads-it.md)
still governs integration writes. The external `ned2/env#8` launcher may
call the preflight while keeping credential loading outside Dashpot.

#678 has passed. The operator must still settle the Worktree Root before
writing a profile that grants it; the checker reports the root it resolved.

### 3. A Worker-side check (skill, #682)

A Worker shares the Lead's sandbox, but neither the Lead's own checks nor
the Dashpot preflight covers a fresh Worker's shell. On 2026-11-03 the
maintainer chose to have each Worker report it, without a canary
([#682](https://github.com/ned2/dashpot/issues/682)). The skill's Codex
reference now carries the check:

- **The report.** Each Codex Worker's first report carries the fourth
  check's output and the exit status of `gh auth status`, both run in its
  Issue Worktree. It never carries a token or what `gh auth status` prints.
  Under v2 it is the first `send_message`, and under v1 the first entry in
  the Worker's Arc Ledger file.
- **The Lead's comparison.** The Lead compares each report, as it arrives,
  with its own fourth check. On a mismatch, or a failing `gh auth status`,
  it holds the Workers it has not dispatched yet and reports a single
  remedy.
- **No canary.** The first wave is not held back for one Worker's report.
  `shell_environment_policy.set` was measured reaching a fresh Worker's
  shell under both qualified launches, on 0.166.0 and again on 0.180.0. So
  the check catches only a launch that differs from those, which is too
  rare to justify slowing every first wave.
- **What a failure means.** `gh auth status` exits 1 offline as well as on a
  bad token, so a failure reads as `gh` unusable from the Worker, not as a
  credentials problem. The Worker never switches to or borrows credentials
  it was not given.
- **What a report proves.** It is observed evidence, not measured. `gh`'s
  own API calls under the sandbox grant are still unmeasured (F9 measured
  only `gh` as Git's credential helper), so these reports are the first
  evidence of them.

### 4. A persistent launch configuration (offered, qualified on 0.166.0 and 0.180.0)

The long resume command can become one profile file,
`$CODEX_HOME/<name>.config.toml` selected with `--profile <name>`, whose
own permissions profile names the Worktree Root, the Git directory and the
network, and whose `[shell_environment_policy.set]` names the two caches.
#678's [launch qualification](../spikes/codex-lead-launch-qualification-spike.md)
measured it on codex-cli 0.166.0 on Linux, and
[ADR 0149](../adr/0149-offer-a-profile-file-launch-for-a-codex-lead.md)
has the skill offer it beside the resume command, and first where the
operator's configuration sets a `default_permissions` profile of their own
([ADR 0257](../adr/0257-warn-when-a-codex-launch-drops-the-users-own-permissions-profile.md)):

- **Measured**: a new session, `codex -C <checkout> --profile <name>`,
  passes the four checks, and a Worker completes its cycle.
- **Measured**: a resume needs the profile pinned,
  `codex resume <session-id> -C <checkout> --profile <name> -c 'default_permissions="<name>"'`.
  Without the `-c`, a thread that last ran under the built-in `:workspace`
  kept it and refused every grant.
- **Measured**: the file must name the Git directory. With only the
  Worktree Root granted, the main checkout's `.git` stayed read-only.
- **Measured**: over an operator's `default_permissions` profile, a file
  whose profile sets `extends = "<their profile>"` keeps their deny rules
  and network; one that does not replaces them.
- **Measured**: `--sandbox` or `--approve-for-me` beside `--profile`
  replaces the profile with a legacy sandbox that has no added directory
  and no network.
- **Source** (rust-v0.166.0): `resume` and `sandbox` both take
  `-p/--profile` (`cli/src/main.rs:1973-1998`). The profile file loads as
  a second user layer above `config.toml`
  (`config/src/loader/mod.rs:292-294`), and `--profile <name>` is refused
  while `config.toml` still holds a legacy `profile = "<name>"` or
  `[profiles.<name>]` (`:316-325`). A user permissions profile can extend
  the built-in `:read-only` and `:workspace`, but not `:danger-full-access`
  (`core/src/config/permissions.rs:234`; `:236` at 0.180.0). Writable
  roots keep `.git` read-only only when no explicit rule names it
  (`protocol/src/permissions.rs:860-871`).
- **Unknown**: `approvals_reviewer = "auto_review"` set in the file in
  place of `--approve-for-me`; macOS; `gh` under the profile's grant.

The operator writes the file, and neither the skill nor Dashpot writes it.

### 5. A credential environment (tracked in `ned2/env#8`)

The launcher must account for F3's mechanism: on a running daemon, the
environment of the client it starts does not reach tool commands. Its
acceptance already asks for validation on the release being qualified: a
fresh Lead, a resumed Lead and a fresh Worker, with reads distinguished
from Issue and PR writes. Once that validation succeeds, the operator setup
and the
[credentials guidance](../installation.md#credentials-in-a-linked-worktree)
link its result. Until then, this document and the skill claim nothing
about it.

### 6. Checkpoint recovery (proposed)

A paused or resumed Lead should not ask again for what the operator already
settled. The arc map in the Arc Ledger already records the permission
posture and merge authority. The proposal adds two things to it: the
accepted launch remedy, and the date each preflight check last passed.
After a resume, the Lead then reruns the checks, compares the results, and
asks only about a check that now fails.

### 7. Transport (proposed)

The Lead's preflight names the SSH sandbox refusal (done in the skill). The
operator chooses a remedy from F9 once. #684 measured a Worker's push and
lease push under each, so the skill's Codex reference now offers the three
measured remedies and leaves the choice to the operator (done in the skill).
Each remedy goes through `shell_environment_policy.set` or the approval
policy, and none changes the remote. Not measured: a real GitHub remote,
including a token's workflow permission, and automatic review of an
escalated push.

## Maintainer choices

1. Where the preflight lives. **Decided**: Dashpot owns a
   read-only check. **Implemented** by
   [ADR 0159](../adr/0159-check-a-codex-arc-launch-profile-on-explicit-invocation.md)
   and `dashpot preflight codex`
   ([#679](https://github.com/ned2/dashpot/issues/679), proposal 2).
2. Whether to add the Worker-side check (proposal 3). **Decided**
   (2026-11-03): add the report and the Lead's comparison, without a
   canary. **Done** in the skill's Codex reference
   ([#682](https://github.com/ned2/dashpot/issues/682)).
3. Whether to qualify the profile-file launch (proposal 4). **Decided**:
   qualify it with the resume command. **Done** on codex-cli 0.166.0
   (#678's
   [launch qualification](../spikes/codex-lead-launch-qualification-spike.md)):
   both qualify, and
   [ADR 0149](../adr/0149-offer-a-profile-file-launch-for-a-codex-lead.md)
   offers both.
4. Which `worktree_root` this machine uses (F2). That is the operator's
   setting, not a repository change. The Dashpot preflight and a launch
   profile both depend on it (proposal 2).
   [#683](https://github.com/ned2/dashpot/issues/683) documents that the
   setting applies to every Repository.
5. Which F9 remedy the operator chooses. All three are measured
   ([#684](https://github.com/ned2/dashpot/issues/684)), with these
   tradeoffs:
   - HTTPS needs `gh` credentials in their own store.
   - The `-F` configuration was measured with an agent's socket and a
     pre-seeded known-hosts file.
   - Escalation needs `on-request`, asks once per escalated command, and
     runs the pre-push hook outside the sandbox.

   There is no machine-wide default.
6. How a qualification Lead runs pinned experiment runners (F10).
   **Decided** (2026-11-03): by one approved, command-scoped escalation of the
   Lead's, or by the operator under approval policy `never`, with the rest of
   the policy in F10. **Done**
   ([#685](https://github.com/ned2/dashpot/issues/685)): AGENTS.md, the
   skill's Codex reference and the shared start guard.
7. Whether a `default_permissions` profile counts as a supported Lead
   configuration. **Decided** (2026-11-03): extending it is supported and
   preferred, but not required. #678 measured the interaction: the resume
   command runs without that profile, deny rules included, while a profile
   file that extends it keeps them. **Done**
   ([#700](https://github.com/ned2/dashpot/issues/700)): the skill offers the
   extending profile first and the resume command second, with that
   disclosure, and the preflight warns when a launch profile drops the
   operator's
   ([ADR 0257](../adr/0257-warn-when-a-codex-launch-drops-the-users-own-permissions-profile.md)).

## Follow-ups and incomplete measurements

#678 qualified, on 0.166.0 rather than 0.162.0 as re-pinned
([launch qualification](../spikes/codex-lead-launch-qualification-spike.md)),
the resume command and the profile launch, the injected variables in the Lead's own shell and a
fresh Worker's, the command's interaction with `default_permissions`, and
`codex sandbox --profile`, whose probes matched the same probes inside a
new session but cannot show a resume's grant, since it reads no thread.
What remains:

- Measure a profile file that sets `approvals_reviewer`, in place of
  `--approve-for-me`, and a thread last saved under a named profile other
  than `:workspace`.
- Qualify the preflight on another platform, and on each later Codex release,
  before extending its 0.180.0/Linux boundary. #679 implements the check and
  #738 moved it from 0.166.0; in-session checks and its documented limits
  remain in force.
- Measure environment inheritance at 0.162.x for a fresh Lead, a resumed
  Lead and a fresh Worker, through `ned2/env#8`.
- Measure each F9 remedy against a real GitHub remote:
  - the token's workflow permission;
  - automatic review of an escalated push.

  [#684](https://github.com/ned2/dashpot/issues/684) measured all three
  remedies against a loopback remote, and
  [#862](https://github.com/ned2/dashpot/issues/862) the HTTPS one with a login
  in the system keyring.
- Measure an approved, escalated launch of a pinned runner from a real Codex
  Lead (F10).
- Document the machine-wide scope of `worktree_root`
  ([#683](https://github.com/ned2/dashpot/issues/683)).
- Measure `gh` under the profile file's grant, and against GitHub itself. The
  #862 run measured it under the resume command's sandbox options, against a
  loopback GitHub.

These add no prerequisite to the qualification Arc's Issues (#644, #663,
#664, #665, #666, #668, #399), and none of them is complete.

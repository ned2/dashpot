---
status: research
date: 2026-12-29
---

# Claude Code credential reach experiment

The Claude Code half of [Issue #659](https://github.com/ned2/dashpot/issues/659)
measures, on **2.1.358**, which of a session's commands get a credential, by
where the credential is kept, and which command lines and files hold one that
was inherited or given with `--settings`.
Every credential in it is synthetic. The reusable facts live in the maintained
[server and client reference](../agent-harness-server-client-reference.md#credentials-at-21358),
and the advice in the
[installation guide](../installation.md#credentials-in-a-linked-worktree);
this document is the dated evidence record with its fixture and trace.

Three results matter most to someone choosing an arrangement:

- A linked Worktree is no obstacle. A terminal session, `claude -p`, a `--bg`
  session and a sub-agent of each all got the `env` of the *main* checkout's
  `.claude/settings.local.json` there, and what a `SessionStart` hook wrote to
  `CLAUDE_ENV_FILE`.
- What a `--bg` session inherits is the supervisor's environment, which
  changes only when a new supervisor starts.
- A secret given inline with `--settings` can reach a command line even where
  the dispatch first ran in a claimed spare, whose command line has none:
  Claude Code keeps the value, and passes it as an argument when it replaces a
  worker that died. `--settings <file>` keeps the value out.

## Reproduce

The experiment uses Node built-ins, Git, `gh`, util-linux `script`, this
checkout's own `.venv` and an installed Claude Code. The runner refuses a
Claude Code version other than 2.1.358 unless a second argument names one,
refuses to start under a harness process, and refuses `/tmp` as its `TMPDIR`.

```bash
mkdir -m 700 /var/tmp/claude-659
TMPDIR=/var/tmp/claude-659 setsid -f env -u CLAUDECODE \
  node "$PWD/scripts/experiments/claude-659/run.mjs" \
  "$HOME/.local/share/claude/versions/2.1.358"
node scripts/experiments/claude-659/verify.mjs \
  docs/spikes/measurements/issue-659-claude-2.1.358-trace.jsonl.gz
```

A whole run takes about 15 minutes, most of it spent waiting for one retention
sweep. Scenario names after the version run only those scenarios; the verifier
wants all five. The fixture root is left for inspection. It holds synthetic
values only.

## Tested configuration and evidence boundary

| Fact | Tested value |
| --- | --- |
| Date | 2026-12-29 |
| Dashpot base | `e855019a4833652be22aed84c75f5937001fe4d5` |
| Claude Code | `2.1.358`, the native Linux x86-64 build, through a fixture-local `PATH` symlink, updater off |
| `gh` | 2.108.0, with two logins stored by `gh auth login --with-token --insecure-storage` |
| Configuration | Isolated home, XDG directories and `CLAUDE_CONFIG_DIR`, so a supervisor of its own; no session bus, so no keyring |
| Model and GitHub | A loopback Messages API, and a stand-in for GitHub on a private socket that answers with the name of the credential it was sent |
| Hooks | Dashpot's own subscriptions, through its real publisher, and `CwdChanged`; the `SessionStart` and `CwdChanged` hooks also write an export to `CLAUDE_ENV_FILE` |
| Project | A Dashpot Project whose main checkout has a `.claude/settings.local.json`, with two linked Worktrees beside it, one of which has such a file of its own |
| umask | `0002`, so a mode of `0600` is its writer's own choice |

Each synthetic value has a length of its own, which names its source. The
[trace](measurements/issue-659-claude-2.1.358-trace.jsonl.gz) records sources,
names, modes, counts and times, and the runner refuses to write a value to it.
An argument that is JSON is recorded as the names of the values it holds.
The SHA-256 of the uncompressed trace is
`a1508d8904107b516dfcfc9a424b208b56e6dc12caceb4b2eb2b1abd9a46eeb0`.

The runner looked through the fixture's files for a value that a process only
inherited, and for one given with `--settings`.

Four conditions were arranged rather than waited for. The runner killed the
idle spare before two dispatches, so that Claude Code would spawn the worker
itself. It killed workers with SIGKILL, for a crash. It dated a stopped
session's files, and the times its job states, 29 or 31 days back. And it
removed `.last-cleanup`, the marker of a sweep that an earlier session of the
run had caused, so that another was due.

## Scenario results

| Scenario | Result |
| --- | --- |
| `clients` | In the linked Worktree, commands of `-p`, a resumed `-p`, a terminal session and a sub-agent held the launching terminal's variable, the main checkout's `settings.local.json` `env` and the hook's export. In the Worktree with its own `settings.local.json` both files applied, and the main checkout's value won for the variable both set. `--settings` applied as JSON and as a file. `gh` used the login the inherited `GH_CONFIG_DIR` names, its own without one, and `GH_TOKEN` over both. |
| `moves` | In `-p`, a terminal session and a `--bg` session, a `cd` fired `CwdChanged` and `EnterWorktree` and `ExitWorktree` did not, for a Worktree entered by path and for one made by name. The variables stayed as they were through each move. |
| `background` | Every worker held the supervisor's variable, not that of the terminal that dispatched it, and its own `--settings` value. Three dispatches claimed spares, the first one included, with no settings on the worker's command line or its PTY host's. The two dispatches that found no spare, and all four replacements of a killed worker, had `--settings` on the worker's command line and the PTY host's. `claude respawn` landed in a spare. |
| `refresh` | A supervisor kept its environment through a dispatch from another terminal. The next supervisor took the dispatching terminal's, after `daemon stop --any --keep-workers`, after a SIGKILL, and after the supervisor left by itself seconds after the last session was stopped. A worker kept across the change kept its old environment until it was replaced. |
| `retention` | The sweep ran about ten minutes into a terminal session. It removed the job and transcript dated back 31 days and kept those dated back 29. |

No request to the model carried a value. No file held a value that was only
inherited, at any of the 13 points where the run looked: none was in `moves`
or `refresh`.

## Not measured

- macOS, and any other Claude Code release.
- A `gh` login in a keyring, a browser login's renewal, and `gh` inside Claude
  Code's own Bash sandbox, which the fixture did not turn on.
- `--settings` with a terminal session, and the resume of one.
- What `daemon/roster.json` holds after `claude daemon stop --any
  --keep-workers`, or after the supervisor is killed.
- The PTY host's command line after `claude respawn`.
- An idle worker the supervisor evicts and later starts again.
- Which variables besides these a dispatch may forward: Claude Code's
  documentation names `PATH` and the model provider's.
- Everything that starts the retention sweep, and a `cleanupPeriodDays` other
  than the default. The trace has a terminal session run it. In an earlier
  run, whose trace was not kept, one ran as a `-p` session of a few seconds
  ended.
- Remote Control, the desktop app and the Agent SDK.

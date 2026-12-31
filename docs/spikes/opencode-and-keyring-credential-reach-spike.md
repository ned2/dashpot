---
status: research
date: 2026-12-29
---

# OpenCode and Codex keyring credential reach experiments

The second half of [Issue #659](https://github.com/ned2/dashpot/issues/659)
measures two things:

- on **OpenCode 2.6.7**, which environment and which `gh` login the commands of
  a session and of its child (Sub-agent) sessions get on the shared service,
  and what OpenCode writes to disk of a variable;
- on **Codex CLI 0.180.0**, whether a sandboxed command can use a `gh` login
  held in the system keyring.

Every credential is synthetic. The reusable facts live in the maintained
[server and client reference](../agent-harness-server-client-reference.md), and
the advice in the
[installation guide](../installation.md#credentials-in-a-linked-worktree); this
document is the dated evidence record.
[Claude Code's half](claude-code-credential-reach-spike.md) has its own.

Four results matter most to someone choosing an arrangement:

- An OpenCode child session gets the **service's** environment, not that of the
  client that ran its parent. A token or a `GH_CONFIG_DIR` that only the client
  has does not reach a Sub-agent, unless a TUI shows the child.
- With a login of its own in the client's `GH_CONFIG_DIR` and another at `gh`'s
  default place, a session and its Sub-agent use **different logins**.
- No file held a variable that OpenCode had only inherited. It does keep what a
  command prints, and some of that outlives the session.
- In Codex, the keyring follows the sandbox's network setting: with network
  access off, `gh` cannot reach a login there and reports it as invalid.

## Reproduce

Both runners use Node built-ins and `gh`, refuse to start under a harness
process, and print where they leave the fixture and its trace. The OpenCode one
also needs Git and tmux, and the keyring one Git, `dbus-daemon`, `gdbus`,
`gnome-keyring-daemon` and the system Python's `dbus` module.

```bash
setsid -f node "$PWD/scripts/experiments/opencode-659/run.mjs" \
  "$HOME/.opencode/bin/opencode"
node scripts/experiments/opencode-659/verify.mjs \
  docs/spikes/measurements/issue-659-opencode-trace.jsonl

setsid -f node "$PWD/scripts/experiments/codex-659-keyring/run.mjs" \
  "$HOME/.codex/packages/standalone/releases/0.180.0-x86_64-unknown-linux-musl/codex"
node scripts/experiments/codex-659-keyring/verify.mjs \
  docs/spikes/measurements/issue-659-codex-keyring-trace.jsonl
```

The OpenCode run takes under a minute, and the keyring run a few seconds.

## Tested configuration and evidence boundary

| Fact | Tested value |
| --- | --- |
| Date | 2026-12-29 |
| Dashpot base | `8cbbec87b0f948b419eb65544e65f3777091a01e` |
| Platform | Linux x86-64, umask `0002` for the OpenCode run |
| OpenCode | `2.6.7`, a copy of the installed binary, with a service, port, password and directories of its own, updater off |
| Codex | `codex-cli 0.180.0`, through `codex exec`, with its own `CODEX_HOME` |
| `gh` | 2.108.0, against a stand-in for GitHub on a private socket |
| Keyring | GNOME Keyring 51.1 on a private D-Bus 1.16.2 session bus at a socket path, unlocked |
| Model | A loopback fixture; nothing reached a hosted model |

Each owner's synthetic value has a length of its own, so a length says whose
value a command has. The traces
([OpenCode](measurements/issue-659-opencode-trace.jsonl),
[keyring](measurements/issue-659-codex-keyring-trace.jsonl)) hold names,
lengths, modes and counts, and the runners refuse to write a value to them.
Each run checked that the service or keyring was the fixture's own before it
started a session or stored a login.

## OpenCode: whose environment a command gets

The service, `opencode run` and a TUI each started with the same three
variables set to their own values, and one variable only they had. Every
command had exactly one owner's set, so each source replaces the last whole:
nothing is merged, and a variable the new source lacks is gone.

| Command of | Environment |
| --- | --- |
| A session, through `opencode run` | The client's |
| That session, once a TUI shows it, and once `opencode run` continues it again | The TUI's, then the client's |
| A session made and prompted only through the HTTP API | The service's |
| The `opencode run` session's child, during that run or prompted later through the API | The service's |
| A child made while a TUI shows its parent | The service's |
| A child that a TUI shows, whether opened on it or moved to it in the TUI | The TUI's; the parent keeps what it had |
| The child, after that TUI exits | Still the TUI's |
| The parent, after a TUI that was opened on the child exits | The TUI's: `Ctrl+C` in a child's view went to the parent first |
| Any earlier session, after a service restart | The new service's, until a client continues it |

A global plugin's `shell` `create.before` hook set a variable of its own for
every command, a child's too.

## OpenCode: a stored `gh` login

No token variable was set anywhere. Both logins were plain `hosts.yml` files.

| Login | Session's command | Child's command |
| --- | --- | --- |
| At `gh`'s default place | Works | Works |
| In a `GH_CONFIG_DIR` only the client has | Works | Finds no login |
| Both | Uses the client's | Uses the default one |

## OpenCode: what reaches the disk

The runner searched the fixture's files for the values' plain bytes, and read
each file it saw change. An encoded copy, a file outside the fixture, or one
gone before it could be read would not be found. It left out the OpenCode
binary and the three files it wrote a value into itself: the plugin and the two
`hosts.yml`. It searched while the service ran, after it stopped, with
it logging at `DEBUG`, and after a SIGKILL. No file held a value that a process
had only inherited, or that the plugin had set.

As a check of the search, one command then printed its token. OpenCode kept the
output in two places:

| Where, under OpenCode's data directory | Mode | After the session was deleted through the API and the service stopped |
| --- | --- | --- |
| `opencode.db`, first in its `-wal` file | `0600` | The value's bytes were still in the file, though the row that held it was gone |
| `shell/<project>/sh_<id>.out` | `0664`, in a `0700` directory | The file was still there, with the value |

This is the command's output, not its environment. In the
[2.6.7 source](https://github.com/anomalyco/opencode/blob/v2.6.7/packages/core/src/shell.ts#L54)
a sweep removes `.out` files older than seven days. That was read, not
measured.

## Codex: a login in the keyring

`gh` stored one login in the keyring and another in a plain `hosts.yml`. An
unrelated program stored a secret of its own in the same keyring.

| Where the command ran | Session bus | `gh` login in the keyring | The other program's secret | Plain `hosts.yml` |
| --- | --- | --- | --- | --- |
| Outside Codex, and `danger-full-access` | Connects | Works | Read | Read |
| `workspace-write`, network access on | Connects | Works | Read | Read |
| `workspace-write`, network access off | `connect` fails with `EPERM` | Not found | Not read | Read |
| `read-only` | `connect` fails with `EPERM` | Not found | Not read | Read |

Where the connection failed, `gh auth token` said "no oauth token found" and
`gh auth status` said "The token in default is invalid" and suggested logging
in again, though the login was sound.

Codex [documents](https://learn.chatgpt.com/docs/agent-approvals-security)
network access without its `network_proxy` feature as "unrestricted direct
outbound access". The run shows that this includes the session bus's Unix
socket. The command could then read what the first row shows any program of the
user can read while this keyring is unlocked.

## Not measured

- macOS, any other release, and any keyring but GNOME Keyring: KWallet,
  KeePassXC and the macOS Keychain among them.
- A locked keyring, writing to the keyring from a sandbox, and a session bus at
  an abstract address.
- Codex's `network_proxy` feature and its Unix socket rules, and a thread
  hosted by Codex's daemon: the run used `codex exec`. The
  [#862 run](../agent-harness-server-client-reference.md#a-workers-push-with-a-keyring-login-at-01800)
  later measured a daemon's thread.
- OpenCode with a keyring login, and `gh` renewing a browser login.
- OpenCode's removal of old `.out` files, and what else might clear the
  database's bytes.
- `opencode --standalone`, and the environment of a child after its parent
  moves to another directory.

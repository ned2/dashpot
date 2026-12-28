---
status: living
date: 2026-12-28
---

# Install and maintain Dashpot

The first release is being prepared. The PyPI commands below are the release
installation contract and work once `0.1.0` is published. Until then, use the
[development setup](../README.md#development-setup) or install a candidate wheel
with `uv tool install /absolute/path/to/dashpot-0.1.0-py3-none-any.whl`.

## Supported environments

| Component | Release target and evidence |
| --- | --- |
| Python | CPython 3.13–3.14. CI tests both on Linux for every code change, and on macOS too for a release or manual run. Later Python versions remain unvalidated. |
| Linux | x86-64; Ubuntu CI plus a real-host checklist before publication. |
| macOS | Apple Silicon; macOS CI for each release, though not for each pull request ([ADR 0189](adr/0189-run-the-macos-ci-jobs-for-releases-not-for-pull-requests.md)), plus real-host acceptance on `omar` in [#5](https://github.com/ned2/dashpot/issues/5). Host acceptance is pending. |
| Git | 2.39 or newer, with current vendor patches. The minimum-version CI leg exercises the full suite with Debian 12’s packaged Git 2.39.x, including content-based Branch integration. |
| GitHub CLI | gh 2.100.0 or newer for GitHub-backed Projects. 2.100.0 passed live collection during release planning; older versions are outside the initial support promise. |
| Codex | `codex-cli` 0.180.0 on Linux, the release its [acceptance run](../README.md#harness-acceptance-runs) passed on. Other releases are unsupported and not checked. |
| Claude Code | 2.1.358 on Linux, the release its [acceptance run](../README.md#harness-acceptance-runs) passed on. Other releases are unsupported and not checked. |
| OpenCode | 2.6.7 on Linux, the release its [acceptance run](../README.md#harness-acceptance-runs) passed on. 1.x is refused; another 2.x release is observed with a warning; a later major release is warned about and not observed ([Observe agent sessions](#observe-agent-sessions)). |

Windows, Intel macOS, other architectures, and other harness releases are not
part of the initial release target; supporting newer harness releases and
establishing lower bounds is tracked in
[#416](https://github.com/ned2/dashpot/issues/416). A passing automated TUI
test does not establish real-host process identity or lifecycle-hook
compatibility. Final evidence
belongs in [#5](https://github.com/ned2/dashpot/issues/5); complete the
[host checklist](releasing.md#host-acceptance) before publication.

The Git baseline is the maintained Debian 12 (Bookworm) package, rather than
unpatched upstream 2.39.0. CI installs current Bookworm updates and checks the
2.39.x series; the other Linux jobs, and the macOS jobs of a release or manual
run, exercise newer Git versions.
Git has [no guaranteed upstream long-term support policy](https://github.com/git/git/security/policy)
for older feature series. Vendor maintenance supplies the baseline's security
updates. Revisit this baseline by [Debian 12 LTS end, 30 June 2028](https://www.debian.org/releases/bookworm/),
or sooner if support for its Git package changes.

## Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```bash
uv tool install --python 3.14 dashpot
dashpot --version
dashpot --help
```

`--python 3.14` selects a supported interpreter; any supported version may be
used. uv can provision Python if necessary. Dashpot's exact Textual dependency
is isolated from other applications. If `dashpot` is not on PATH, run
`uv tool update-shell`, then open a new shell. Use `uv tool list` to inspect
the installation. Run `dashpot` directly in your Projects; `uv run dashpot` is
the contributor command for a Dashpot source checkout.

Verify external prerequisites with `git --version` and, for GitHub,
`gh --version`. Install Git and the [GitHub CLI](https://cli.github.com/) through
their supported installers or your operating system's package manager. Dashpot
does not install or upgrade those tools or the agent harnesses.

## Configure a Project

For a Git repository with a GitHub `origin`, authenticate `gh` and initialize:

```bash
gh auth login
gh auth status
cd /path/to/project
dashpot init
dashpot --json
dashpot
```

The authenticated account must be able to read the repository, its Issues, and
Pull Requests. Private repositories and organization SSO may require additional
authorization. No Dashpot-specific credential file is needed. Dashpot's GitHub
queries count against that account's hourly allowance, which `gh` and agents
acting as the same user share; see [GitHub rate limits](github-rate-limits.md).

For a Project without GitHub:

```bash
cd /path/to/project
mkdir -p issues
dashpot init --markdown issues
dashpot
```

An existing empty directory is a valid empty Issue Source. Add Issues using the
[Local Issue Markdown grammar](../conformance/issue/local-markdown.md); Dashpot
does not create or edit them. This mode requires Git but does not require gh.

Track `.dashpot/config.json` in the Project. The `.dashpot/state/` directory
beside it ignores itself: Dashpot writes a `.gitignore` containing `*` into it
whenever it writes state there, so it needs no rule in the Project's own
`.gitignore`. A state directory an earlier Dashpot wrote gains the file the
next time Dashpot writes state there. The ignored state contains the
Project-local Work Store and session records. Each linked Worktree owns its own
state. The Work Store holds
declared Issue work and is not a user-edited file format. Machine-local Workspace
inventory and settings remain outside Project configuration. See
[Project configuration](../README.md#project-configuration) for full discovery
and ownership rules.

## Machine-local settings

Edit `$XDG_CONFIG_HOME/dashpot/config.toml`, or
`~/.config/dashpot/config.toml` when `XDG_CONFIG_HOME` is unset or relative
(a leading `~` is expanded first). A relative value is ignored, as the XDG
specification requires, so every process reads the same file whatever its
working directory:

```toml
# Where newly prepared Issue Worktrees go.
worktree_root = '~/worktrees'
```

`worktree_root` names one directory for every Repository on the machine.
`worktree create` places each new Worktree directly under it, with no
Repository segment. The leaf is the Branch name with `/` replaced by `-`.
So every Repository's Worktrees share the directory. While another
Repository's Worktree occupies a path, `worktree create` refuses it.

Without the setting, each Repository gets its own default pool,
`<main name>.worktrees/`, beside its main working tree. A
Repository-specific value such as `~/projects/.worktrees/dashpot` suits
only a machine with one Repository. To keep a per-Repository root, leave
`worktree_root` unset. For the commands that should use another root,
pass `--worktree-root`, or set `DASHPOT_WORKTREE_ROOT` in the environment
of every checkout that runs them. `--worktree-root` overrides
`DASHPOT_WORKTREE_ROOT`, which overrides this setting.

An absent, empty, or comment-only file selects defaults. Omit an optional key
for its default; TOML has no null value. Unknown keys produce a warning and do
not override recognized keys. Use `worktree_root`, not `worktreeRoot`.
Invalid TOML, unreadable files, and invalid known values produce an error naming
the file. Worktree preparation reads settings before applying command-line or
environment overrides, so those overrides do not hide malformed configuration.

Use TOML 1.0 syntax: `#` begins a comment outside strings; single-quoted literal
strings preserve backslashes, while double-quoted strings interpret escapes
(for example, `"C:\\worktrees"`). TOML also supports multiline arrays. Configure a custom Worktree launcher with an argument array:

```toml
worktree_open_command = [
  '/absolute/path/to/my-launcher',
  '{path}',
]
```

Set how often the dashboard refreshes by itself, in seconds
([ADR 0056](adr/0056-refresh-github-queries-on-their-own-period.md)):

```toml
# Worktrees, Branches, Agent Sessions, and a Local Markdown Issue Source.
refresh_seconds = 15
# GitHub Issues, Pull Requests, Project Totals and bound Issues.
github_refresh_seconds = 60
# How long without a key or mouse event before GitHub refreshes pause.
unattended_seconds = 7200
```

Each is a finite number of seconds, zero or more; 0 switches that automatic
refresh off, and `r` still refreshes on demand. Omit a key for its default,
shown above. `--refresh-seconds`, `--github-refresh-seconds` and
`--unattended-seconds` override the settings for one run. The dashboard still
opens when the settings file cannot be read: the periods keep their defaults,
unless a flag sets one, and the dashboard shows the settings error as a
Diagnostic.

GitHub refreshes pause while nobody attends the dashboard: after
`unattended_seconds` without a key or mouse event, or, inside tmux, while no
client is attached to the dashboard's session. Any key, a mouse event, focus
returning to the terminal, or a client reattaching resumes them with a GitHub
refresh at once. An `unattended_seconds` of 0 turns off only the idle pause
([ADR 0068](adr/0068-pause-github-queries-while-the-dashboard-is-unattended.md)).

Parsing never performs shell or environment-variable expansion. For `worktree_root`, Dashpot
strips surrounding whitespace, expands `~`, and resolves relative paths against
the settings file's parent directory. Precedence remains `--worktree-root`,
then `DASHPOT_WORKTREE_ROOT`, then `worktree_root`, then the main working
tree's sibling default in [Issue Worktrees](../README.md#issue-worktrees).

For the one-time cutover, recreate an old setting such as
`{"worktreeRoot": "~/projects/.worktrees/dashpot"}` using the TOML example above.
Simply renaming the old JSON file is insufficient. Replace a previous null value
by omitting the key. Dashpot ignores `settings.json` entirely, even if malformed;
leaving only that file selects defaults and can change where new Worktrees go.
Remove the old file manually when convenient. Dashpot never rewrites or deletes
personal settings.

This file contains machine-local preferences only. Workspace inventory remains
`workspaces.json` in the same directory, or the file `--config` selects;
tracked Project configuration remains `.dashpot/config.json`. Work Store
records, public JSON output, and external harness configuration retain their
formats.

## Check a Codex Arc launch profile

After writing a Codex launch profile, check it from the checkout the new
Lead will use:

```bash
dashpot preflight codex --profile arc-sandbox
dashpot preflight codex --profile arc-sandbox --json
```

This explicit command checks an existing operator-written profile. It
resolves the Worktree Root by the same option, environment, machine-local
setting and main-checkout default as `worktree create`; `--worktree-root`
can select the directory for this check. It resolves the shared Git
directory through Git. Under `codex sandbox --profile`, it checks those
directories with write-free probes, verifies that both cache variables name
absolute writable directories, checks the selected push remote and its SSH
configuration where applicable, and runs `gh auth status` by exit status
only. `--remote` selects a remote other than `origin`.

Every failed check includes a remedy, and any failure exits non-zero. JSON
includes the same checks, remedies and limits, so an operator launcher can
call it. Raw command output and credential values are withheld. A failed
or timed-out sandbox probe is a failed check; it is never treated as a
passing profile.

The qualification is **Codex 0.180.0 on Linux**; it began at 0.166.0. Another
release or platform needs renewed qualification. The result predicts a fresh
launch with the checked profile. Its Worktree Root comes from the invoking
Dashpot's resolution; keep its settings and environment consistent with the
intended Lead. It cannot inspect a resumed thread's saved permissions, a
managed daemon's environment or a Worker's environment. Keep the skill's
in-session checks. Remote reads and authentication status do not establish
push, Issue/PR write or merge permission.

Filesystem probes create no files, and Dashpot directly changes no profile,
Repository, credentials, integration, Issue Binding or Cleanup state.
Operator-configured transport/authentication tools may execute configuration
commands and update their own state within the profile's existing grants,
including SSH known-hosts/control-socket state and credential-helper storage.
The command discloses these effects and withholds their output. Codex may also
refresh its helper binaries under `$CODEX_HOME/tmp/arg0-linux/`, as the
[launch qualification experiment](spikes/codex-lead-launch-qualification-spike.md)
measured,
[on 0.180.0 too](agent-harness-server-client-reference.md#codex-lead-launches-at-01800).
The ordinary Event Log remains ignored local Dashpot state. The operator still
chooses credential loading, snapshot filtering and permissions. See
[ADR 0159](adr/0159-check-a-codex-arc-launch-profile-on-explicit-invocation.md)
for the boundary; ordinary `integrate codex --status` does not run these
probes or contact the remote.

## Event Log

Every Dashpot process — the dashboard, each command, each lifecycle hook —
records what it does as Runtime Events in an Event Log on this machine.
Nothing is sent anywhere
([ADR 0058](adr/0058-record-runtime-events-locally-and-send-none.md),
[ADR 0059](adr/0059-keep-an-append-only-event-log-in-each-checkout.md)).

A process whose working directory is inside a configured checkout — one
whose Worktree root carries `.dashpot/config.json` — writes to that
checkout's `.dashpot/state/events/`, which is ignored with the rest of
`.dashpot/state/`. Any other process writes to
`$XDG_STATE_HOME/dashpot/events/` when that is an absolute path (a relative
one is ignored, as the XDG specification requires), else
`~/.local/state/dashpot/events/`, or
`~/Library/Application Support/dashpot/events/` on macOS. Hooks and
commands share one file per UTC day, `events-YYYY-MM-DD.jsonl`; each
dashboard run writes its own, `dashboard-<run>-YYYY-MM-DD.jsonl`. Each line
is one JSON event. Removing a Worktree removes its Event Log with it.

Choose how much is recorded with the `event_level` setting:

```toml
# off, standard (the default), or full.
event_level = 'standard'
```

`off` records nothing. `standard` records process starts and ends, hook and
command outcomes, Agent Session and Agent Run changes, Diagnostics, every
GitHub request and every failure: about 4 to 5.5 MB a day for a dashboard,
and about 1.6 KB for each hook run. `full` adds every refresh, local
observation, query and command, which is useful when developing Dashpot and
writes about 100 MB a day for a dashboard on a Repository with 16
Worktrees, so the `event-log-large` Diagnostic appears after about two days
at `full` (see [Remove old Event Log files](#remove-old-event-log-files)).
The `DASHPOT_EVENT_LEVEL` environment variable overrides the setting for the
processes that inherit it, hooks included. A settings file that cannot be
read leaves the level at `standard`; hooks and commands say nothing about
it, and the dashboard shows the settings error as a Diagnostic.

A write that fails is dropped, and never fails the work it describes. The
dashboard reports the first one as an `event-log-unavailable` Diagnostic;
hooks and commands stay silent. Each event is appended whole with one write,
which keeps concurrent writers' lines intact on a local filesystem; on NFS a
line written by two processes at once may be interleaved.

Runtime Events hold identifiers, not messages: paths (which include your
home directory), Branch names (which carry Issue title slugs), Issue and
Pull Request numbers, Agent Session Identities and exit statuses, never
tokens, command output, titles, prompts or error messages. Read an Event
Log before attaching it to a bug report, and remove anything you would not
share.

`gh` has telemetry of its own: GitHub CLI 2.100 sends usage data by
default, and the `gh` processes Dashpot starts send it like any other `gh`
run. Dashpot leaves that to your `gh` configuration. To turn it off, set
`GH_TELEMETRY=0`, or `DO_NOT_TRACK=1` for every tool that honours it, in the
environment Dashpot runs in.

### Read the Event Log

`dashpot events` prints the Runtime Events recorded in this Repository, one
per line, oldest first:

```sh
dashpot events --since 12h
dashpot events --session <agent-session-id> --level standard
dashpot events --issue <issue-identity> --json
```

It merges the Event Log of every Worktree of the Repository, as
`git worktree list` names them, with the machine-local fallback, ordered by
time; outside a Repository it reads the fallback alone. It prints as it reads,
one UTC day at a time, so `dashpot events | head` stops early. A span is
filed on the day it ended, so the one exception to the order is a span
stamped more than two days before that day, which prints once its day is
read ([ADR 0146](adr/0146-stream-the-event-log-by-utc-day-and-select-lines-before-validating-them.md)). It is the supported
route to a sibling Worktree's events for an agent whose sandbox cannot read
that Worktree directly. `--session` takes an Agent Session ID, `--issue` an
Issue Identity as `dashpot work show` prints it, and `--project` a Project
Identity, the `projectId` of `.dashpot/config.json`; each matches the field
wherever an event carries it. `--since` takes a UTC day (`2026-09-27`), an
instant (`2026-09-27T14:00:00Z`) or an age (`30m`, `12h`, `7d`); `--level
standard` keeps only the events the default level records. The command
leaves out its own events.

A dashboard records every event of its run in the checkout it was started
in, including its observations of the Workspace's other Projects, so read a
dashboard's events from the Repository it was started in; `--project` then
narrows them to one Project.

Reading is tolerant. A line that is not a Runtime Event this version knows —
a torn write, an event a newer Dashpot recorded, anything else — is skipped
and reported on standard error with its file, and a file that cannot be read
is reported the same way; the command still prints what it could read. A
filter is applied to each line before it is checked, so an event's line the
filters leave out is skipped unchecked; a line that is not a Runtime Event
this version knows is reported whatever the filters.
`--json` prints JSON Lines, one event per line in the same order, each under
the field names it has in the Event Log with an unknown field as `null`, so
`dashpot events --json | jq -c 'select(.["otel.status_code"] == "ERROR")'`
needs no unwrapping. With no matching event it prints nothing, and unreadable
lines and files are still reported on standard error. `dashpot events` reads only the
Event Log's own `.jsonl` files: a file that has been renamed or compressed,
by `logrotate` or anything else, is invisible to it.

`dashpot work show` ends with the current Agent Session's recent outcomes
from the same Event Log — at most 20 from the last 7 days, failures
included — reading back only as many days as it needs.

### Remove old Event Log files

Dashpot never deletes, compresses or renames an Event Log on its own, and the
dashboard shows an `event-log-large` Diagnostic when its checkout's Event Log
passes 200 MB. Remove old files explicitly:

```sh
dashpot events remove --before 2026-09-01 --dry-run
dashpot events remove --before 2026-09-01
```

`events remove` acts on the Event Log of the checkout it runs in, or on the
machine-local fallback when it runs outside every configured checkout. A
working directory that no longer exists, such as a removed Worktree a shell
is still in, is refused rather than read as outside every checkout. It
removes only files named as the Event Log names them whose UTC day is before
`--before`, never a file dated today or later, so a writer's current file is
always safe. It asks nothing, prints each file with its size, prints the
result as JSON with `--json`, and exits 2 when a file could not be removed.
Run it in each Worktree whose Event Log you want to trim; removing a
Worktree removes its Event Log with it.

Scheduled removal can run the same command, or `find`; a writer whose current
file was moved or deleted starts a new one. A daily `cron` entry keeping 30
days, naming `dashpot` by its full path since `cron` runs with a minimal
`PATH` (`command -v dashpot` prints it; GNU `date`; `cron` needs `%`
escaped):

```sh
0 3 * * * cd /path/to/project && ~/.local/bin/dashpot events remove --before "$(date -u -d '30 days ago' +\%F)"
```

A systemd user timer running `find`, as
`~/.config/systemd/user/dashpot-events.service`:

```ini
[Unit]
Description=Remove Dashpot Event Log files older than 30 days

[Service]
Type=oneshot
ExecStart=/usr/bin/find /path/to/project/.dashpot/state/events -name '*.jsonl' -mtime +30 -delete
```

and `~/.config/systemd/user/dashpot-events.timer`:

```ini
[Unit]
Description=Remove old Dashpot Event Log files daily

[Timer]
OnCalendar=daily
Persistent=true

[Install]
WantedBy=timers.target
```

Enable it with `systemctl --user enable --now dashpot-events.timer`. Where
`logrotate` already manages a machine's logs, a rule that removes each file
once it is 30 days old, and renames nothing, keeps the rest readable:

```text
/path/to/project/.dashpot/state/events/*.jsonl {
    daily
    minage 30
    rotate 0
    missingok
    nocreate
    nocompress
}
```

`missingok` and `nocreate` keep `logrotate` from complaining about a file
that is gone, or creating one a writer owns. Each file already holds one UTC
day, so a rule that keeps rotated copies — `rotate 7` with `maxage 30` — or
compresses them only leaves files `dashpot events` cannot read. Do not run
such a rule with `logrotate -f`, which ignores `minage` and removes today's
files too.

## Show a session's tmux pane

With the Sessions table focused, `Enter` shows the tmux pane running the
selected session, switching window or tmux session when needed. Mouse
selection alone does not. It sends the agent no input. Dashpot finds the pane
on each press by matching the terminal of the session's Host Process with those
of the panes ([ADR 0198](adr/0198-show-a-sessions-tmux-pane-on-explicit-key-press.md)).

It needs Dashpot and the session to run in the same tmux server. When Dashpot
stays put, the message says why:

- Dashpot is not running inside tmux.
- The session's Host Process is gone, cannot be observed, or has no terminal, as
  with the private server of an OpenCode `--standalone` client.
- No pane on this tmux server has its terminal, as when it runs in another
  terminal, a nested tmux server or a Claude Code `--bg` worker.
- The session runs on a shared server: Codex's managed daemon or another
  app-server, or an OpenCode server other than a `--standalone` client's.
- Showing the pane would change the window or active pane that a client of
  another tmux session is looking at. The message names the window instead.
- No tmux client is showing the dashboard, or two used in the same second are.

Other clients attached to the dashboard's own tmux session follow the switch,
as they follow any window change there. With tmux's `destroy-unattached` on,
switching away from a tmux session destroys it once no client is left, and a
dashboard running in it ends, as when you switch by hand.

## Open Worktrees and copy paths

With the Worktrees table focused, `Enter` opens the selected Worktree and `y`
sends its full absolute path to the terminal clipboard. Mouse selection alone
does not open anything. The same actions apply to main and linked Worktrees.

A configured `worktree_open_command` takes precedence inside and outside tmux.
It must be a nonempty argument array with a nonblank executable first. Bare
executables use PATH; explicit executable paths must be absolute. Each standalone
`{path}` argument is replaced with the complete path; zero or repeated occurrences
are allowed. Other arguments are literal, including empty arguments. There is no
shell evaluation, environment expansion, or interpolation inside `--dir={path}`.
The selected Worktree is also the command's working directory. The command runs
on Dashpot's host with its normal environment; Dashpot does not load ignored
Worktree configuration or translate remote paths. A terminal it opens in a
linked Worktree may therefore lack the main checkout's credentials: see
[Credentials in a linked Worktree](#credentials-in-a-linked-worktree).

For example, an executable wrapper at `/absolute/path/to/open-terminal` can
request a persistent terminal and return promptly:

```sh
#!/bin/sh
# Install kitty separately, or substitute your terminal's command.
nohup kitty --directory "$PWD" </dev/null >/dev/null 2>&1 &
```

Configure `worktree_open_command = ['/absolute/path/to/open-terminal']`.
Redirect all three streams and detach persistent children: a background child
that retains captured pipes can keep the request pending after its parent exits.
A zero exit reports that the request completed, not that a shell is ready.
Requests use Dashpot's command timeout. A timeout may follow an already-opened
terminal; Dashpot does not retry or undo terminal actions automatically.

Omitting the setting uses automatic tmux behavior: when Dashpot runs inside
tmux, `Enter` splits its originating pane below, approximately in half, and
focuses the new pane with the selected directory requested through `-c`. tmux's
shell/default-command configuration still applies. Paths are passed literally,
including format-like `#{...}` or `#(...)` text and trailing semicolons. If the
directory disappears after validation, tmux can fall back to home or `/`; shell
startup can also change directory. Dashpot does not track or reuse panes.
Outside tmux, configure a launcher or press `y` to copy the path.

Settings are read at dashboard startup; restart Dashpot after editing them.
Read/validation failures disable Open Worktree and show a Diagnostic, while
observation and Copy path remain available. A failed custom launcher never falls
back to tmux. Unknown fields alone warn without disabling a valid launcher.

Copy path sends an OSC 52 clipboard request using the same transport as existing
text-selection copying. Terminal/tmux support determines delivery; Dashpot cannot
acknowledge host clipboard success. Inside tmux, applications need
`set -g set-clipboard on` and an outer terminal with clipboard support.
`set-clipboard external` ignores application requests. Enabling `on` permits
applications inside tmux to request clipboard writes; set it yourself if desired.
Text-selection copying uses this same transport and cannot bypass a blocked one.

### Credentials in a linked Worktree

The terminal `Enter` opens is where a harness session for that Worktree
starts, and in a linked Worktree it may lack credentials the main checkout
supplies, such as the `GH_TOKEN` that `gh` reads. The Worktree Root lies
outside the main checkout (by default it is its sibling), so a
directory-scoped secret mechanism, such as a direnv `.envrc` in the main
checkout, does not apply there. The failure
surfaces late: at the first `gh` call, often when opening the pull request.
Changing directory does not carry the environment either. direnv's shell
hook unloads the main checkout's `.envrc` at the first prompt in a linked
Worktree, though a command on the same line as the `cd` still has it.

Which environment an agent's commands run with depends on how the harness is
hosted. The [linked Worktree environment experiment](spikes/linked-worktree-environment-spike.md)
measured it with synthetic variables, and the
[root-session Workers experiment](spikes/root-session-workers-spike.md#claude-code-21289)
measured the Claude Code `--bg` row:

| Harness and hosting | An agent's commands run with |
| --- | --- |
| Codex 0.160.0, managed daemon | The daemon's environment, fixed when it started: that of the terminal whose client autostarted it, or of `codex app-server daemon start`. A later client's environment never reaches them, whether that client starts a fresh session in a linked Worktree or resumes one there with `codex resume -C`, and every later session on the daemon gets the daemon's environment. |
| Codex 0.160.0, a terminal launched with `--disable daemon_auto_start` while no daemon runs | The terminal's own environment, for a fresh or a resumed session. |
| OpenCode 2.0.22, shared service | The environment of the TUI or `opencode run` client that last opened or continued the session, which the client sends to the service. A TUI or `opencode run` with variables the service lacks gives them to the session; an `opencode run` without variables the service has takes them away (a TUI doing so is not measured). A session moved with `session_move` runs with the moving client's environment. A session prompted only through the HTTP API, whether created there or prompted after a service restart dropped what its client sent, runs with the service's own environment. |
| OpenCode 2.0.22, `--standalone` | The client's environment. |
| Claude Code 2.1.287 and 2.1.289, `--bg` | The environment of the shell that first started the configuration directory's supervisor, for that session and every later `--bg` session under the supervisor, whichever session dispatches it ([how it was measured](agent-harness-server-client-reference.md#background-session-environment-at-21287-and-21289)). |
| Claude Code, other sessions | Not measured. |

Dashpot neither loads ignored Worktree configuration nor supplies
credentials. Two operator-local options give a terminal in a linked Worktree
the main checkout's environment:

- A pool-level `.envrc` in the Worktree Root, outside every checkout, that
  loads the main checkout's:

  ```sh
  source_env /absolute/path/to/main-checkout/.envrc
  ```

  Once you `direnv allow` it, direnv loads the main checkout's `.envrc`
  through it in a linked Worktree, both in a shell with direnv's hook and
  with `direnv exec <worktree>`.
- A launcher wrapper that opens the terminal through direnv, beside the
  `open-terminal` example above:

  ```sh
  #!/bin/sh
  nohup direnv exec "$PWD" kitty --directory "$PWD" </dev/null >/dev/null 2>&1 &
  ```

  `direnv exec "$PWD"` loads the `.envrc` that applies to the selected
  Worktree, which in a linked Worktree is the pool-level one: without it,
  nothing loads there. A wrapper that names the main checkout instead loads
  its `.envrc`, but a direnv hook in the terminal's shell unloads it at the
  first prompt.

Either option gives the terminal, and a harness client started in it, the
environment. Whether an agent's commands get it follows the table: an
OpenCode client gives it to the session it opens or continues, while a Codex
client gives it only to a managed daemon that the client itself starts or,
launched with `--disable daemon_auto_start` while no daemon runs, to its own
session; a daemon already running keeps the environment it started with.

#### Starting a session from another session

An agent that starts another Agent Session as its own process, rather than
as a Sub-agent, gives it whatever environment the process that creates it
has. Measured on Linux with synthetic variables, a private tmux server and
an isolated direnv allow store (tmux 3.6, direnv 2.37.1, bash 5.3):

- **A process the command starts itself**, such as with `setsid -f`,
  inherits that command's environment.
- **A window or pane that a running tmux server opens** gets the server's
  global environment merged with the tmux session's environment, not the
  environment of the `tmux` command that asked for it. tmux's
  `update-environment` copies only the variables it lists, by default
  display, SSH and Kerberos ones, and only when a tmux session is created or
  attached. `tmux new-window -e NAME=value` gives a value to that window
  alone and leaves it out of `tmux show-environment`, though it is on the
  command line of the short-lived `tmux` client that sends it.
  `tmux set-environment` stores a value in the tmux session's environment,
  where every later window of that tmux session gets it and
  `show-environment` lists it.
- **A terminal emulator's running instance**, asked to open a window, may
  give the window its own environment rather than the caller's. This depends
  on the terminal and was not measured.
- **direnv's shell hook runs at a prompt.** bash's lives in
  `PROMPT_COMMAND`, so a command handed to `bash -c`, `bash -lc` or
  `bash -ic` runs before any `.envrc` loads; an interactive shell that
  reaches a prompt loads it. Other shells' hooks were not measured.
- **`direnv exec <dir> <command>`** loads the `.envrc` that applies to
  `<dir>`. When that `.envrc` is blocked, it exits 1 without running the
  command, so a session launched through it never starts. When no `.envrc`
  applies, it unloads the direnv values it inherited and runs the command
  without them. Pointed at another checkout, it loads that checkout's
  environment, which can include `PATH` entries such as its `.venv/bin`.

Where the table above says a daemon, service or supervisor supplies the
environment, the new session's commands get that environment whatever its
client starts with. So only a check run inside the new session sees the
environment its commands run with.

## Observe agent sessions

Install and run the selected harness once so its configuration directory
exists. Register the desired integration explicitly:

```bash
dashpot integrate codex
dashpot integrate codex --status
dashpot integrate claude-code
dashpot integrate claude-code --status
dashpot integrate opencode
dashpot integrate opencode --status
```

One command can name several harnesses, as `dashpot integrate claude-code
codex`, and `dashpot integrate --status` with no harness reports every one.

Register only the harnesses you use, from the environment you mean to keep:
a tool installation or the Repository's main working tree, never a linked
Issue Worktree, whose `.venv` is removed with it. For Codex, then open
`/hooks` in it and approve each of Dashpot's hooks: Codex runs a hook only once
you have approved its exact definition, and `codex exec` skips an unapproved
one without a message ([approve Codex's hooks](#approve-codexs-hooks)). Start
or resume a session in the configured Project. The
integration installs lifecycle hooks and every agent skill Dashpot bundles,
such as `dashpot-issue-work` and the user-invoked `dashpot-execute-issues`,
each as a managed copy marked as Dashpot's. It
preserves unrelated settings; repeated installation refreshes its own entries.
Claude Code's and Codex's hooks go in the configuration directory each
harness reads: `$CLAUDE_CONFIG_DIR`, else `~/.claude`, and `$CODEX_HOME`,
else `~/.codex`. Run `integrate` with the same variables the harness runs
with; `--status` names the variable when one chose the directory. Claude
Code's skill copies go in that directory's `skills/`, and Codex's in
`~/.agents/skills` wherever `CODEX_HOME` points. A hooks file that is a
symbolic link, as a dotfiles manager leaves it, is changed where the link
leads: the link stays, and the file keeps its mode and any text outside
ASCII. A link into a directory Dashpot cannot write, such as the Nix store,
is refused before anything is written; add the hooks where that file is
generated instead
([ADR 0130](adr/0130-write-integrates-configuration-where-each-harness-reads-it.md)).
A directory of a bundled skill's name that Dashpot did not write is never
overwritten or removed: installation is refused until it is moved, `--status`
reports it as a conflict, and `--remove` leaves it in place. One that cannot
be inspected, such as a directory that cannot be listed, is refused too,
`--status` reports it as unreadable, and `--remove` leaves it in place. Each
managed copy keeps a manifest, `.dashpot-manifest.json`, of the files
Dashpot wrote into it: an update
leaves the copy holding exactly the files this Dashpot ships, removing one an
earlier release shipped, and `--remove` deletes every file the manifest
names. A file you add inside a managed copy is never touched
([ADR 0103](adr/0103-record-the-files-of-a-managed-skill-copy-in-a-manifest.md)),
and a directory inside a copy that links outside it refuses the
installation until it is moved, so nothing outside the copy is written.
Before writing anything, `integrate` checks that it can write every hook
file, plugin, skill copy and agent it would change, and refuses the whole
installation, naming each one it cannot write, so an unwritable copy never
leaves some copies updated and others not. A write that fails after that
check, such as on a full disk, does not stop the others: `integrate` prints
what it wrote, names every destination that failed, and exits with an
error; rerunning it once the cause is fixed finishes the installation
([ADR 0110](adr/0110-check-every-integrate-destination-before-writing-and-carry-on-past-a-failed-write.md)).
`--status` also reports each bundled skill as installed, missing, or with an
update available. An Agent Session declares Issue work with `dashpot work start`
from inside that session, as described in [Agent sessions](agent-sessions.md).

Dashpot observes OpenCode v2 only
([ADR 0090](adr/0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)),
and its OpenCode support is pinned to 2.6.7, the release its
[acceptance run](../README.md#harness-acceptance-runs) passed on.
`dashpot integrate opencode` refuses to install while the `opencode` on PATH
is a 1.x release, and installs for any other release with a warning. It
installs a managed plugin,
`plugins/dashpot.js`, the bundled skills, and a managed agent definition,
`agent/dashpot-worker.md`, in OpenCode's global
configuration directory (`$XDG_CONFIG_HOME/opencode`, by default
`~/.config/opencode`). The `dashpot-worker` agent is the one the
`dashpot-execute-issues` skill launches each worker Sub-agent as. Its
permissions deny `*session_move`, so a worker Sub-agent cannot move its lead
session, or its own, by mistake, and let it create no session
and launch no agent but `dashpot-worker`, so neither can an agent it starts. These denies are no
security boundary, since a
shell can still move a session through OpenCode's HTTP API
([ADR 0093](adr/0093-install-an-opencode-worker-agent-that-cannot-move-sessions.md),
[ADR 0186](adr/0186-let-an-opencode-worker-launch-only-its-own-agent.md)).
Codex and Claude Code get no agent definition. A plugin or an agent file of
that name that Dashpot did not write is refused and left in place.
`dashpot integrate opencode --status` reports the worker agent as installed,
missing, with an update available, or a conflict, and reports
whether the plugin is current and bound to an executable helper, the
`opencode` release on PATH, and the release of the shared OpenCode service
that `$XDG_STATE_HOME/opencode/service.json` registers, which can differ:
a client of another release replaces the service when it connects. It also
reports a differing copy of any bundled skill in
Claude Code's or the `.agents` directory that OpenCode would also discover,
a second copy of the plugin, under any name, in a `plugin/` or `plugins/`
directory OpenCode also reads (its global configuration directory,
`~/.opencode`, `$OPENCODE_CONFIG_DIR`, or a project `.opencode` directory),
each of which may publish through its own helper,
and an `OPENCODE_PURE` setting that keeps every plugin out. OpenCode loads
the plugin when it sets up a plugin instance. A running 2.0.22 server sets
its instances up again when installing or updating changes the plugin file;
after removing the plugin, run `opencode reload`, or restart the OpenCode
service, so that no instance keeps it. A 2.0.22 server also reloads its
agents when a file in its agent directory changes; if it still lists the
worker agent after its removal, the same reload or restart drops it. The
supported ways to run OpenCode, and what each one's state means, are in
[OpenCode hosting modes](agent-sessions.md#opencode-hosting-modes).

Each OpenCode release `--status` reports reads as one of:

- **the accepted release**: 2.6.7.
- **another 2.x release**, with a warning: the plugin observes it, but its
  plugin API or events may differ from what was measured. Install 2.6.7 to
  remove the warning.
- **refused**, for a 1.x release: OpenCode v1 loads the plugin's v1 entry,
  which publishes nothing and sets `DASHPOT_OPENCODE_REFUSAL=opencode-v1` on
  each shell its `shell.env` hook prepares, an agent's command among them, so
  `dashpot work start` there says that OpenCode v1 is refused. Install
  OpenCode 2.6.7, run `dashpot integrate opencode`, and start OpenCode
  again. A session a v1 server ran reads gone once that server
  exits, and any Issue work it held is an Orphaned Agent Run, ended with
  `dashpot work stop --session <session-key>`.
- **another major release**, with a warning: the plugin observes nothing
  under it.
- **unreadable**, with a warning, when `opencode --version` names no
  release Dashpot can read.

The service is reported as one of:

- **none registered**: no shared service runs, or none has run.
- **none running**, when the registration names a pid that has exited or
  that another process now holds: a killed service leaves its registration
  behind. The next client starts a service again.
- **its pid and release**, read as above.
- **cannot read**, naming the file and what is wrong with it.
- **unknown**, while `XDG_STATE_HOME` is a relative path, which OpenCode
  resolves from whichever process writes the registration. Set it to an
  absolute path, or unset it.

Run inside an OpenCode session whose Agent Session Identity it confirms,
`--status` also prints an `OpenCode Host Process mode:` line naming the
server that runs the session as `shared-service`, `standalone` or `unknown`
([OpenCode hosting modes](agent-sessions.md#opencode-hosting-modes)).

A Codex integration installed before Dashpot subscribed Codex's
`SubagentStart` and `SubagentStop` still works, but its sub-agents neither
hold their parent running nor block Worktree Cleanup:
`dashpot integrate codex --status` lists both events as missing. Run
`dashpot integrate codex` again to add them, and
[approve the new hooks](#approve-codexs-hooks). `dashpot integrate
--installed` reports such an installation as partial and leaves it unchanged,
since it predates the record that would show those hooks to be
[new rather than removed](#integrate-several-harnesses). One installed before
Dashpot subscribed Codex's matched `PostToolUse` lists
`PostToolUse(collaborationfollowup_task|multi_agent_v1send_input)` as
missing the same way, and `--installed` leaves it unchanged as partial too:
its sub-agents' follow-up turns are not observed
([ADR 0161](adr/0161-observe-a-codex-sub-agents-follow-up-turn-from-the-call-that-starts-it.md))
until `dashpot integrate codex` runs again.

Codex lists each of Dashpot's hooks in its `/hooks` review as `Dashpot session
tracking`. A Codex integration installed before Dashpot named them is listed
there as `Unnamed hook`. It still works, and `dashpot integrate codex` adds the
name, as does `dashpot integrate --installed` when none of its hooks is missing.
The name is part of what Codex approves, and Codex skips a hook that changed
until it is approved again, so open `/hooks` in Codex and approve Dashpot's
hooks once after that update. `--status` reports `hook update available` while
the name is missing.

A Claude Code integration installed before Dashpot subscribed `Interrupt` and
`StopFailure` lists both as missing, and is partial in the same way: a turn
that is interrupted, or that an API error ends, leaves its session reading
running
([ADR 0162](adr/0162-end-a-claude-code-turn-cut-short-only-when-it-is-the-one-running.md))
until `dashpot integrate claude-code` runs again. `Interrupt` needs Claude
Code 2.1.335 or later, as the supported 2.1.358 is. 2.1.317, the release
supported before it, ignores that one subscription, but opens a warning about
it at every interactive start and runs no hook until it is answered
([diagnosis](#diagnose-an-installation)).

Claude Code stops a hook that runs longer than its `timeout`, shows `timed out
after 3s` in the session and can lose the event. Dashpot gives its Claude Code
hooks 10 seconds; an integration installed when it gave them 3 can lose events
on an overloaded machine. `--status` reports `hook update available` for it, and
`dashpot integrate claude-code` updates it, as does `dashpot integrate
--installed` when none of its hooks is missing. Both set the timeout of
Dashpot's own hooks back to 10 if you have changed it, and leave every other
hook alone. A lower `CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS` in Claude Code's
environment still cuts `SessionEnd` hooks short.
Dashpot's Codex hooks keep 3 seconds, because the timeout is part of what Codex
approves, and Codex limits `SessionEnd` and `Interrupt` to 3 seconds in any case.

### Approve Codex's hooks

Codex keeps your approval of each hook against its exact definition, so a new
hook, a new name, another timeout or a publisher at another path, as after
moving from a checkout's `.venv` to a tool installation, needs approving again.
Dashpot never approves a hook for you. `dashpot integrate codex`, `dashpot integrate
--installed` and `--status` ask Codex how each registered hook stands, and
report:

- **every registered hook is approved in Codex**;
- **hooks not approved**, **hooks changed since they were approved** or **hooks
  disabled**, naming each: Codex skips them. Open `/hooks` in Codex and review
  them;
- **hooks not loaded by Codex**, with the warning or error Codex gave. A
  `config.toml` or `hooks.json` that Codex cannot parse keeps every hook out.
  So does `hooks = false` under `[features]` in `config.toml`, for which Codex
  gives no reason;
- **could not check whether the hooks are approved in Codex**, with why. It
  does not mean that they are approved: look in `/hooks`.

None of these changes the exit status, or whether Codex counts as integrated.

To ask, Dashpot runs the `codex` on PATH for a moment as `codex app-server
--disable plugins`, and stops waiting after ten seconds. As it starts, Codex
opens its own databases in its configuration directory, and creates them, an
`installation_id` and its system skills where they are missing. The check
therefore cannot run where `CODEX_HOME`, or `~/.codex`, is read-only, as in
some sandboxes; run `dashpot integrate codex --status` outside the sandbox
instead. The check reads your own Codex configuration: a project whose
`.codex/config.toml` turns hooks off for itself is not reported
([ADR 0175](adr/0175-ask-codex-whether-it-runs-the-registered-hooks.md)).

Codex keeps an approval by the hook's position in its file as well, so
`dashpot integrate` updates each of Dashpot's hooks where it stands, and adds a
missing one after every other hook of its event. Taking one out can still move
another tool's hook: with `--remove`, or when `integrate` drops a duplicate or
one for a matcher Dashpot no longer uses. The command then names the events of
the hooks it moved, which Codex may skip until you approve them again in
`/hooks`.

### Integrate several harnesses

`dashpot integrate` takes several harnesses at once, and `dashpot integrate
--installed` refreshes every harness already integrated
([ADR 0111](adr/0111-integrate-several-harnesses-and-every-integrated-one-in-one-command.md)):

- **Integrated** means every one of Dashpot's lifecycle hooks is registered
  for the harness, or for OpenCode its managed plugin is installed.
  `--installed` refreshes such a harness even when a skill, agent, plugin,
  hook name or hook timeout is behind, and installs a skill, agent or hook
  event a new release adds.
- **Partial**, with some hooks missing, or a managed skill or agent left
  without any hook, is left unchanged and reported, naming `dashpot
  integrate <harness>` to complete it and `dashpot integrate <harness>
  --remove` to clear it.
- **Not integrated** gets one line. `--installed` never installs into a
  harness you have not integrated, even one on `PATH`.

To tell a hook event a new release adds from one you removed, `integrate`
records the events it registers for Codex and Claude Code in
`.dashpot-hooks.json`, beside `hooks.json` or `settings.json`
([ADR 0197](adr/0197-record-the-hook-events-integrate-registers.md)). While
every recorded event is still registered, `--status` reports a new one as
`hook update available` and `--installed` adds it. When a recorded event is
missing, or there is no record, as for an installation from before Dashpot
kept one, a harness lacking any event is partial: run `dashpot integrate
<harness>` once, which adds what is missing and writes the record.
`--installed` writes it too for a harness that lacks nothing, and `--remove`
deletes it. A record that cannot be written, as in a read-only configuration
directory, is reported and does not stop the installation.

The harnesses run in the order Claude Code, Codex, OpenCode, whatever order
they are named in, so OpenCode's check of the skill copies it also discovers
reads copies the same command has just refreshed. Each harness stands alone:
one refused, such as OpenCode while the `opencode` on PATH is a 1.x release,
or left incomplete does not stop the others. The output is grouped under
each harness's name, a refusal is printed as `dashpot: <harness>: <error>`,
and the command exits non-zero when any harness was refused or left
incomplete; a partial one alone does not. A publisher in a linked Worktree
refuses the whole command before any harness changes. `--remove` takes
exactly one harness.

`dashpot integrate --status`, with no harness or with `--installed`,
reports each integrated or partial harness in full, a line for each one
not integrated, and the session record stores once. When two or more
integrated harnesses have an update available, its last line names
`dashpot integrate --installed` to update them together.

## Diagnose an installation

| Symptom | Check and next action |
| --- | --- |
| `dashpot` is not found | Run `uv tool list` and `uv tool update-shell`, then reopen the shell. |
| A different Dashpot version runs | Inspect `command -v dashpot` and `uv tool list`; select the intended tool installation before integrating. |
| Git is missing or an option is unsupported | Check `git --version`, install Git 2.39+, and ensure that version is on PATH. Content-based integration requires `merge-tree --write-tree`. |
| GitHub collection fails | Check `gh --version` and `gh auth status`, repository access, network connectivity, and the reported Diagnostic. Authentication failures remain distinct from an empty Issue collection, and name the credential source `gh` used and whether the credential was missing or rejected. |
| GitHub observations go stale with a `github-rate-limit` Diagnostic | The account's hourly GraphQL allowance is spent. Close other dashboards or lengthen `github_refresh_seconds` (or `--github-refresh-seconds`), and wait for the reset; see [GitHub rate limits](github-rate-limits.md#staying-inside-the-limit). The dashboard sends no GitHub query until then and shows `github-rate-limit-paused` with the time it resumes; `r` tries once ([when the allowance runs out](github-rate-limits.md#when-the-allowance-runs-out)). |
| GitHub observations stopped refreshing, with `github-unattended-paused` in the Diagnostics | Nobody attended the dashboard for `unattended_seconds`, or every tmux client detached, so GitHub refreshes paused. Press any key to resume at once; lengthen `unattended_seconds` (or `--unattended-seconds`), or set it to 0, to pause later or only on detach; see [Machine-local settings](#machine-local-settings). |
| GitHub Issues or Pull Requests lag a change by up to a minute | GitHub queries refresh on their own period, 60 seconds by default, while Worktrees and Agent Sessions refresh every 15. Press `r`, or lower `github_refresh_seconds`; see [Machine-local settings](#machine-local-settings). |
| The repository is unconfigured | Run `dashpot init`, or `dashpot init --markdown issues`, and commit `.dashpot/config.json`. |
| An Issue Source is unavailable | Inspect Diagnostics in the TUI or `dashpot --json`; a bad Markdown file fails the complete collection. |
| Sessions are missing or Issue opt-in is refused | Run `dashpot integrate <harness> --status` inside the session's Worktree; inspect hook approval, publisher path, skill version, and the confirmed Agent Session Identity. |
| `--status` reports the hooks installed, yet the harness's sessions are missing, while `CLAUDE_CONFIG_DIR` or `CODEX_HOME` is set where the harness runs | `integrate` writes the configuration directory its own environment names. Run `dashpot integrate <harness>` and `--status` with the same variable the harness runs with: `--status` names the variable when it chose the directory, and shows the default directory when it did not. |
| Codex sessions are missing, and `--status` reports hooks not approved, changed since they were approved, or disabled in Codex | Codex skips those hooks, silently under `codex exec`. Open `/hooks` in Codex, approve or enable each of Dashpot's hooks, and run `dashpot integrate codex --status` again; see [Approve Codex's hooks](#approve-codexs-hooks). |
| `--status` reports hooks not loaded by Codex, or could not check whether they are approved | Fix the file Codex names, or remove `hooks = false` under `[features]` in its `config.toml`. A check that could not run says why: no `codex` on PATH, a release without the call, or a configuration directory Codex cannot write, as in some sandboxes; run `--status` outside the sandbox. |
| Every hook event fails after a Worktree was removed, or `--status` warns that the publisher lives in a linked Worktree | The hooks were bound to a publisher in that Worktree's `.venv`, which the Cleanup removed. Rerun `dashpot integrate <harness>` from the Repository's main working tree or from an installed tool environment; `integrate` refuses to bind a linked Worktree's publisher in the first place. |
| The dashboard shows an `event-log-unavailable` Diagnostic | It could not write its [Event Log](#event-log); the work carries on and the events are dropped. Check that the checkout's `.dashpot/state/events/`, or the machine-local fallback, is writable and its disk is not full, or set `event_level = 'off'`. |
| The dashboard shows an `event-log-large` Diagnostic | Its checkout's Event Log holds more than 200 MB. Preview with `dashpot events remove --before DATE --dry-run` in the directory the Diagnostic names, then remove, or schedule removal; see [Remove old Event Log files](#remove-old-event-log-files). |
| A `work-session-elsewhere` Diagnostic names two Worktrees | The session's freshest current hook record places it at one Worktree while its Issue work is recorded at another, and no Live Relocation carried it. From inside that session at the Worktree where it now runs, run `dashpot work start` with the same Issue to switch the work there, or `dashpot work stop` to end it; see [Agent sessions](agent-sessions.md#issue-work-opt-in). |
| Session liveness is unknown | Read the Diagnostic, which names the reason: `isolated-namespace` means the session's Host Process was recorded in another PID namespace than Dashpot runs in, such as a devcontainer's, or that its hook could not see it; observe from the session's own namespace to settle it ([agent sessions](agent-sessions.md#agent-session-observation)). Unknown does not mean the Agent Session ended. |
| Claude Code opens a Settings Warning, `Unknown hook event "Interrupt" was ignored`, at each start | The release is older than 2.1.335, which added that event; the supported release is 2.1.358. No hook runs until the warning is answered. Continue keeps every other hook; updating Claude Code removes the warning. |
| OpenCode sessions are missing | Run `dashpot integrate opencode --status`. Its plugin must be installed, current and bound to an executable helper, with no second copy of it and no `OPENCODE_PURE`; then run `opencode reload`, or restart the OpenCode service, so that it loads the plugin. |
| `dashpot integrate opencode` is refused because the `opencode` on PATH is OpenCode 1.x | Dashpot observes OpenCode v2 only. Install OpenCode 2.6.7, check that `opencode --version` prints `opencode v2.6.7`, and run `dashpot integrate opencode` again. |
| `--status` warns that an OpenCode release is not the accepted release | The plugin observes it, but it was measured on 2.6.7 only. When the warning names the service release, a client of that release replaced the service; run a 2.6.7 client, or restart the service with `opencode service stop` and a 2.6.7 client. |
| An OpenCode `dashpot work start` says the command runs in OpenCode v1 | The plugin's v1 entry marked the shell: OpenCode v1 is refused. Install OpenCode 2.6.7, run `dashpot integrate opencode`, and start a new session there. |
| An OpenCode `dashpot work start` is refused as having no supported agent session | Only a command OpenCode runs for a root session's model carries a claim; the refusal says when it ran in a shell the user started with the TUI's `!`, or in an OpenCode terminal, and when it carries OpenCode's variables without the plugin's mark, as on a server that has not loaded the plugin. A child session's command is refused as `delegated-session`. Check `dashpot integrate opencode --status`, run `opencode reload` if the server has not loaded the plugin, then ask the agent to run the command. |
| An OpenCode session reads unknown while its server runs | Its server's last plugin instance was cleaned up and none was set up again, as when the plugin is removed, while the session was running or held Sub-agents; its next event restores it, with its Issue work unchanged. See [OpenCode hosting modes](agent-sessions.md#opencode-hosting-modes). |

## Upgrade and uninstall

Before upgrading, finish active Issue work and pending Relocation Intents, and
exit harness clients that would keep invoking the old publisher during the
upgrade. Review the [changelog](../CHANGELOG.md), then:

```bash
uv tool upgrade dashpot
dashpot --version
dashpot integrate --installed
dashpot integrate --status
```

`--installed` refreshes only the integrations you installed, adding any hook
event the new release subscribes
([Integrate several harnesses](#integrate-several-harnesses)); then check
their `--status` and restart the harnesses. Codex skips a hook the upgrade
changed until you [approve it in `/hooks`](#approve-codexs-hooks), and both
commands name each one. The hooks contain absolute
publisher paths, and the managed skill must match the installed version.
`uv tool upgrade` respects the original version constraint; an installation
pinned to an exact release must be reinstalled with the desired version. Within `0.1.x`, documented commands,
JSON, and user configuration remain compatible; a breaking change requires a
new minor release and release notes. Downgrades across changed Work Store
versions are not promised.

To uninstall, finish active Issue work, exit harness clients, and remove the
integrations while Dashpot is still available:

```bash
dashpot integrate codex --remove
dashpot integrate claude-code --remove
dashpot integrate opencode --remove
uv tool uninstall dashpot
```

Remove only integrations you installed. These commands preserve unrelated
harness settings, and change a linked hooks file where its link leads. A
step `--remove` cannot finish, such as a file in a directory it cannot
write, does not stop the others: it prints what it removed, names each
failure, and exits with an error; rerun it once the cause is fixed
([ADR 0130](adr/0130-write-integrates-configuration-where-each-harness-reads-it.md)).
Uninstalling the tool does not delete Project configuration,
Local Issues, Worktrees, or Work Stores. Any later state removal is a separate
person-selected action; inspect active Agent Runs and pending Relocation
Intents first. Session records outside configured Projects use the documented
global fallback, which is not a global authority for Issue Bindings.

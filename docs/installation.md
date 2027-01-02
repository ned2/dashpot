---
status: living
date: 2027-01-02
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
| macOS | Not supported by the first release. Apple Silicon is planned for a later release, once its [acceptance checklist](releasing.md#macos-acceptance) passes on a real host, tracked in [#911](https://github.com/ned2/dashpot/issues/911) ([ADR 0240](adr/0240-support-only-linux-in-the-first-release.md)). Until then you can try Dashpot there without support: it has code for macOS, and CI runs there for each release ([ADR 0189](adr/0189-run-the-macos-ci-jobs-for-releases-not-for-pull-requests.md)). |
| Git | 2.39 or newer, with current vendor patches. The minimum-version CI leg exercises the full suite with Debian 12’s packaged Git 2.39.x, including content-based Branch integration. Before 2.40, a landed Branch that later undid some of its work still reads as integrated ([ADR 0222](adr/0222-read-a-landed-branch-that-later-undid-work-as-unintegrated.md)). |
| GitHub CLI | gh 2.100.0 or newer for GitHub-backed Projects. 2.100.0 passed live collection during release planning; older versions are outside the initial support promise. |
| Codex | `codex-cli` 0.180.0 on Linux is the last verified release. |
| Claude Code | 2.1.358 on Linux is the last verified release. A release below 2.1.335 is [warned about](#the-codex-or-claude-code-release-on-path). |
| OpenCode | 2.7.0 on Linux is the last verified release. 1.x is refused; a major release after 2 is warned about and not observed ([Observe agent sessions](#observe-agent-sessions)). |

For each harness, the last verified release is the one its
[acceptance run](../README.md#harness-acceptance-runs) last passed on. You do
not need that exact release. A newer one is expected to work, and if it breaks
something that is a bug to [report](https://github.com/ned2/dashpot/issues). An
older one may work, and is not checked
([ADR 0245](adr/0245-expect-newer-harness-releases-to-work.md)). `integrate` and
`--status` say whether yours is newer or older.

Windows, Intel macOS and other architectures are not part of the first release.
A passing automated TUI test does not establish real-host process identity or
lifecycle-hook compatibility. Final evidence belongs in
[#5](https://github.com/ned2/dashpot/issues/5); complete the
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
[Some things differ](#how-a-local-markdown-project-differs) from a GitHub
Project.

If the Project's Pull Requests are on GitHub, name their repository too. This
needs `gh`, [authenticated](../README.md#github-authentication), and changes
nothing about the Issues:

```bash
dashpot init --markdown issues --pull-requests OWNER/NAME
```

In a Project that is already configured, [add the key by
hand](../README.md#pull-requests-of-a-local-markdown-project).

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

### Run Dashpot from a Git alias or hook

Dashpot reads and changes the Repository of the directory it runs in, or of the
checkout you name. It ignores an inherited `GIT_DIR`, `GIT_WORK_TREE`,
`GIT_INDEX_FILE` or other variable that would choose another
([the full list](adr/0280-let-the-directory-not-an-inherited-variable-choose-the-repository.md)).
Git sets these for its aliases and hooks, so `git dash`, with
`alias.dash = !dashpot`, shows the same in every Worktree as `dashpot`.

Your configuration and credentials in the environment still apply, such as
`GIT_CONFIG_COUNT`, `GIT_CONFIG_GLOBAL`, `GIT_SSH_COMMAND` and `GIT_ASKPASS`.

You therefore cannot choose a Repository for Dashpot by setting `GIT_DIR`. If
its files are in a directory without a `.git`, write a `.git` file there that
holds `gitdir: <path of the Git directory>`. If that directory was made bare, also
run `git config core.bare false` there.

### How a Local Markdown Project differs

Worktrees, Branches, Agent Sessions and Issue work are the same whichever Issue
Source a Project has, apart from what is below. The differences come from keeping
Issues in files.

**Pull Requests are opt-in.** Dashpot does not work out their repository from
`origin`, even when that is on GitHub. It depends on
[`pullRequestSource`](../README.md#pull-requests-of-a-local-markdown-project):

| | Without the key | With it |
| --- | --- | --- |
| Pull Requests pane, `dashpot pr list` | Not configured | As in a GitHub Project |
| `⚑` and `X`, for [finished Worktrees](../README.md#remove-finished-worktrees-together) | Nothing is marked or listed. Remove Worktrees one at a time, with `x` or `dashpot worktree remove` | As in a GitHub Project |
| Removing a Worktree while sub-agents are listed as working | Blocked until they stop, or until a person who has checked uses the [Sub-agent Override](agent-sessions.md#the-sub-agent-override) | A person can also remove one whose Pull Request [has merged](agent-sessions.md#a-finished-worktree) |
| GitHub and `gh` | Never asked | Asked about Pull Requests only |

**With or without the key:**

- **You keep the Issue files up to date.** Neither Dashpot nor GitHub edits
  them, so merging a Pull Request closes no Local Issue. Set `state`,
  `stateReason`, `closedAt` and `updatedAt` in the file, in the same Pull Request
  if you can. `LAST ACTION` shows the `updatedAt` you wrote.
- **There is one copy of the Issues, in the main working tree.** That is the
  checkout you cloned or ran `git init` in. The dashboard and every command read
  it from whichever Worktree they run in, uncommitted edits included
  ([ADR 0259](adr/0259-read-local-issues-from-the-main-working-tree.md)). An Issue
  added or edited on another Branch shows once it reaches that checkout: after a
  merge, and after a pull there.
- **The main working tree must have the Issues.** While it is on a Branch
  without the Issue files or `.dashpot/config.json`, no Worktree can read any
  Issue. The message names the checkout and the path.
- **You need not commit the Issue files.** Tracked, untracked and ignored files
  work the same, and `dashpot worktree create` does not look for the Issue in
  its base. Files kept out of Git have no history and no backup, and
  `git clean -fdx` deletes them. Commit `.dashpot/config.json` either way, since
  every Worktree needs it.
- **Some Repositories have no main working tree that Git can name.** In a bare
  Repository, each Worktree reads its own Issue files. So does a linked Worktree
  of a Repository made with `git init --separate-git-dir`, until you record the
  main checkout there:
  `git --git-dir=<git directory> config core.worktree <main checkout>`.
- **Some facts are not kept:** comments, Linked Pull Requests and label
  colours. Issues cannot be ordered by `COMMENTS`, and the row of a Lead's
  Worker names no Pull Request. Put what matters in the Issue's body.
- **Search is simpler.** It matches text in the title, body, number, labels,
  assignees, author, milestone, type and Project label. Of GitHub's qualifiers
  only `sort:created` and `sort:updated` work. Choose open, Ready or closed
  Issues with the lifecycle selector, or with `--state`.
- **Relationships are written by hand.** For a blocker, either Issue's file is
  enough. A blocker that is not among the Project's Issues counts as open, so the
  Issue naming it is not Ready until you correct the entry.
- **One bad file holds up every Issue.** Every `.md` file under a source
  directory must be a Local Issue, so keep a `README.md` somewhere else. The
  Diagnostic names the bad file. Until it is mended or moved, an open dashboard
  keeps the Issues and counts it last loaded, marked stale. A search, lifecycle
  or ordering it had not loaded before lists nothing, and neither does a
  dashboard started meanwhile or `dashpot issue list`.
- **`dashpot-execute-issues` does not run there.** That skill needs GitHub
  Issues, and stops. `dashpot-issue-work` works with both.

## Machine-local settings

Edit `$XDG_CONFIG_HOME/dashpot/config.toml`, or
`~/.config/dashpot/config.toml` when `XDG_CONFIG_HOME` is unset or relative
(a leading `~` is expanded first). A relative value is ignored, as the XDG
specification requires, so every process reads the same file whatever its
working directory. A `~name` whose user has no home directory is refused by a
command that needs the settings, and reported by the dashboard as a Diagnostic:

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
`<main name>.worktrees/`, beside its main working tree. A submodule's main
working tree is its checkout, so its pool lies inside the outer Repository's
checkout, where Git shows it as untracked. In a Repository made with
`git init --separate-git-dir`, the pool is beside the Git directory, so that
every Worktree gets the same one.

A Repository-specific value such as `~/projects/.worktrees/dashpot` suits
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

A command that [reviews a Worktree's changes](#review-a-worktrees-changes) is
set the same way, as `review_command`, and so is the
[editor that a map opens a place in](#open-a-place-in-your-editor), as
`editor_command`. The `[keys]` table
[changes the dashboard's keys](#change-the-dashboards-keys).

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
the settings file's parent directory. A `~name` whose user has no home directory
makes the settings file unusable, as any invalid value does. Precedence remains
`--worktree-root`, then `DASHPOT_WORKTREE_ROOT`, then `worktree_root`, then the
main working tree's sibling default in [Issue Worktrees](../README.md#issue-worktrees).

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

## Change the dashboard's keys

Give an action of the dashboard, or of a
[map in a terminal](#explore-a-checkouts-code), another key in the `[keys]` table of the
[machine-local settings](#machine-local-settings)
([ADR 0217](adr/0217-override-dashboard-keys-one-action-at-a-time.md)):

```toml
[keys]
app.refresh = "F5"
worktrees.remove-finished = "F8"
```

Each line names one action by its ID and gives it one key, which replaces its
built-in one. Every action you leave out keeps its built-in key. The Footer,
what `?` opens, the Legend, the header tooltips and every message that names the
key show the one you chose. The dashboard reads the table when it opens, so restart it
after an edit.

| ID | Built-in key | Where | What it does |
| --- | --- | --- | --- |
| `app.show-dashboard` | `1` | Every Peer Screen | Show Dashboard |
| `app.show-issues-pull-requests` | `2` | Every Peer Screen | Show Issues & Pull Requests |
| `app.show-code-map` | `3` | Every Peer Screen | Show the [Code Map](#explore-the-code-in-the-dashboard) |
| `app.previous-peer` | `Ctrl+Shift+Left` | Every Peer Screen | Move to the previous Peer Screen |
| `app.next-peer` | `Ctrl+Shift+Right` | Every Peer Screen | Move to the next Peer Screen |
| `app.quit` | `q` | Everywhere but in a dialog | Quit |
| `app.legend` | `?` | Everywhere but in a dialog | Explain the screen it is pressed on, or [the map that is shown](#read-what-a-map-says-of-itself), and close that again |
| `app.refresh` | `r` | Everywhere but in a dialog, and on the Code Map, where `r` reads the map again | Refresh everything |
| `app.runtime-events` | `e` | Every Peer Screen | Open the Runtime screen on its Events tab |
| `app.runtime-stats` | `s` | Every Peer Screen | Open the Runtime screen on its Stats tab |
| `dashboard.fetch` | `f` | Dashboard and the Cleanup preview | Fetch and prune the remotes |
| `dashboard.cleanup` | `x` | Dashboard | Preview a Cleanup of the selected Branch or Worktree |
| `dashboard.review-changes` | `d` | Sessions and Worktrees | Review the changes of the row's Worktree |
| `dashboard.map-changes` | `m` | Sessions and Worktrees | Show [what changed in the row's Worktree](#see-what-changed-in-a-worktree), as functions |
| `sessions.show-pane` | `Enter` | Sessions | Show the session's tmux pane |
| `sessions.copy-resume` | `y` | Sessions | Copy the command that resumes the session |
| `worktrees.open` | `Enter` | Worktrees | Open the Worktree |
| `worktrees.copy-path` | `y` | Worktrees | Copy the Worktree's path |
| `worktrees.remove-finished` | `X` | Worktrees | List the finished Worktrees to remove |
| `finished.toggle-all` | `a` | The list of finished Worktrees | Select all or none |
| `issues-pull-requests.search` | `/` | Issues & Pull Requests | Focus the search |
| `issues-pull-requests.lifecycle` | `o` | Issues & Pull Requests | Cycle the lifecycle listed |
| `issues-pull-requests.next-page` | `n` | Issues & Pull Requests | Next page |
| `issues-pull-requests.previous-page` | `p` | Issues & Pull Requests | Previous page |
| `issues-pull-requests.first-page` | `g` | Issues & Pull Requests | First page |
| `issues.open` | `Enter` | Issues | Open the Issue |
| `issues.columns` | `c` | Issues | Open the column editor |
| `columns.move-up` | `Ctrl+Up` | The column editor | Move the column up |
| `columns.move-down` | `Ctrl+Down` | The column editor | Move the column down |
| `runtime.events-tab` | `e` | Runtime screen | Show the Events tab |
| `runtime.stats-tab` | `s` | Runtime screen | Show the Stats tab |
| `runtime.change-level` | `l` | Runtime screen | Change the Event Level for this run |
| `runtime.reload-files` | `r` | Runtime Events | Read the Event Log files again |
| `runtime.follow-newest` | `End` | Runtime Events | Follow the newest event |
| `runtime.clear-filters` | `c` | Runtime Events | Clear the filters |
| `runtime.previous-row` | `Up` | Runtime Stats | Move to the previous row |
| `runtime.next-row` | `Down` | Runtime Stats | Move to the next row |
| `runtime.show-events` | `Enter` | Runtime Stats | Show the events behind a figure |
| `map.go-in` | `Enter` | [Every map](#move-over-the-map-of-a-function) | Go into what is selected |
| `map.go-back` | `Backspace` | Every map | Go back to the one before |
| `map.read-again` | `r` | Every map | Read the map again, with what is opened in it |
| `map.open-group` | `Space` | The maps of a function and of the imports, and what changed | Open or close a group, directory or file, or what is past an entry |
| `map.filter` | `/` | The map of a function | Filter by name or path |
| `map.change-order` | `o` | The map of a function | Change the order of what the function uses |
| `map.show-code` | `c` | The map of a function | Show or hide the code |
| `map.open-in-editor` | `v` | Every map | Open what is selected in your editor |
| `map.show-file-imports` | `i` | The map of a function, the functions of a file, and what changed | Show the file in the map of the imports |
| `map.show-all-imports` | `m` | The map of a function, the functions of a file, and what changed | Show the map of all imports |
| `map.mark-all-levels` | `a` | [The map of the imports](#move-over-the-imports) | Mark what the selected one leads to and what leads to it, or only its own imports |
| `map.only-marked` | `f` | The map of the imports | Show only what is marked, or everything |
| `map.show-tests` | `t` | The map of the imports | Show or hide the tests |
| `map.search` | `/` | The map of the imports | Search for a file or directory |
| `map.list-imports` | `c` | The map of the imports | List what the selected one imports and what imports it, or hide that |
| `map.show-marks` | `l` | Every map | Show or hide [what the marks mean](#read-what-a-map-says-of-itself) |

Write a key as the character it types, such as `x`, `X`, `?` or `/`, or by its
name: `Enter`, `Space`, `Up`, `Home`, `PageUp`, `Delete` or `F5`, for example.
Put `ctrl+`, `alt+`, `shift+` or `super+` before it to combine them. Names and
modifiers may be in any case, but `x` and `X` are different keys.

Some combinations never reach the dashboard. A terminal, tmux, the window
manager or the operating system can keep one for itself, and some terminals
send two combinations as the same key. If a key does nothing, try it in
another terminal, or choose a plain letter or a function key.

These keys are fixed, so no setting can leave you without a way out:

- `Escape` closes or cancels, and `Enter` also closes a Cleanup's report.
- `Tab` and `Shift+Tab` move the focus.
- `Ctrl+Q` always quits, `Ctrl+P` opens the command palette, which lists Quit
  and the Legend, and `Ctrl+C` copies.
- The arrow keys and the other keys that move within a list, a scrolling view
  or a removal dialog's tick boxes and buttons, apart from the two Runtime
  Stats rows above.
- The keys of a filter, a button, a checkbox or a menu while it has the focus.
  A letter you give to an action still types into a filter. An action whose
  built-in key is a character waits until you leave the filter, whatever key
  you give it.

### When a key is refused

The dashboard checks the whole table when it opens. It refuses a key that:

- it does not know, or that some terminals cannot tell from another, such as
  `Ctrl+M` from `Enter`;
- is one of the fixed keys where the action is offered;
- another action has in the same place. Two actions offered in different
  places may share a key. So may Refresh and Reload Files, and Refresh and the
  map's Read again, as they do built in, because only one of them is offered at
  a time;
- opens a Cleanup or the list of finished Worktrees and also does something
  inside it, so holding the key down can never confirm a removal.

If any key is refused, the dashboard opens with every built-in key and a
Diagnostic says what is wrong with each. An ID it does not know is only warned
about, since another version of Dashpot may know it. A value that is not text
makes the whole settings file invalid, as any other invalid value does.

### Go back to the built-in keys

Run `dashpot --default-keys` to open the dashboard with every built-in key for
that run, whatever the settings say. To go back for good, delete the action's
line, or the whole `[keys]` table.

## A GitHub login that expires

Since 2.103.0, `gh` can store a login that expires, and 2.108.0 makes that the
default for a new browser login. Any `gh` command renews such a login when it
is due, and Git does too when it uses `gh` for an HTTPS remote. Stopping `gh`
in the middle can lose the login, and you then have to run `gh auth login`
again. A token you supply, a login that does not expire, and `gh` before
2.103.0 are not affected, nor is Git over SSH.

So Dashpot never kills a `gh` request, or a Git command that reaches a remote:

- A request that outlives `--timeout` fails in the dashboard, while its `gh`
  runs on. Two minutes after it started, Dashpot asks it to stop.
- With eight such commands still running, Dashpot starts no other and says so.
  It tries again at every refresh.
- Quitting does not wait for a refresh's `gh`, and stops only one more than two
  minutes old. Quitting during a Remote Fetch or a Cleanup does wait, and says
  what for.
- A Remote Fetch or remote deletion that timed out is reported as unknown, since
  it may have taken effect.

**Prefer `gh` 2.108.0 or later.** From 2.103.0 to 2.107.0, `gh` also loses the
login when it is only asked to stop during a renewal. That can still happen
where GitHub leaves one unanswered for two minutes, or where a Git command
reaches its limit of five minutes or more during one
([ADR 0224](adr/0224-leave-a-command-that-may-be-renewing-a-gh-login-to-finish.md)).

**In a partial clone, some facts read unknown.** A clone made with
`git clone --filter` leaves files at the remote until a command needs them,
and Git would then ask `gh`. Dashpot does not let it, except in
`worktree create`. A Diagnostic that ends `could not fetch … from promisor
remote` names what Dashpot could not read, usually whether a squash-merged
Branch has landed, which the Branches pane shows as `⊘`. Cleanup does not offer
to remove a Worktree or Branch it cannot judge. To bring everything into a
clone whose remote is `origin`, with Git 2.36 or later:

```bash
git config --unset remote.origin.partialclonefilter
git fetch --refetch origin
```

**`worktree create` can still lose a login** with `gh` 2.103.0 to 2.107.0, if
you press `Ctrl-C` or close the terminal during a renewal. Git asks `gh` there
only in a partial clone, or through a hook or filter of yours that reaches the
remote. The same goes for a review tool that `d` opens, which runs its own Git
([ADR 0237](adr/0237-let-only-commands-for-a-remote-reach-one.md)).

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
configuration where applicable, and asks `gh auth status` whether the active
logins work. `--remote` selects a remote other than `origin`.

The check never renews a login of the `gh` on PATH; it cannot see another `gh`
that Git's configuration names. Since 2.103.0, `gh` can store a login
that expires, and renews it on use from ten minutes before then; stopping `gh`
during a renewal can lose the login, and the preflight stops a command that
outlives `--timeout`. So it asks with `--no-refresh`, and reports `unknown`,
neither passed nor failed, where that leaves the answer open:

- `authentication`, when the login has expired but `gh` may still renew it,
  when GitHub is out of reach, or when `gh` does not answer in time;
- `git-remote`, for a remote Git reads over HTTP or HTTPS while a login is due
  for renewal, or where `gh` is missing or cannot say, since Git may ask a `gh`
  for the login. `git ls-remote` is then not run.

Run `gh auth status` in your own terminal, let it finish, and check again. A
`gh` from 2.81.0 to 2.102 has no renewal to avoid and gives the same answers;
one older than 2.81.0, below the supported 2.100.0, cannot say why a login
failed, so its answer is `unknown`.

Every failed or unknown check includes a remedy, and either exits 2. JSON
includes the same checks, remedies and limits, so an operator launcher can
call it. Raw command output and credential values are withheld. A failed
or timed-out sandbox probe is a failed check; it is never treated as a
passing profile.

It also warns when the profile would run without your own permissions profile:
`default_permissions` in `$CODEX_HOME/config.toml` names one, and the launch
selects another that does not extend it, directly or through others. The same
goes for a profile file that sets `sandbox_mode` and no `default_permissions`,
which selects Codex's legacy sandbox. Your deny rules would then not apply. The
warning, listed under `warnings` in JSON, names the profiles and says which of
the two it is, without the value of `sandbox_mode` or anything else from your
configuration, and never changes the exit status. It compares those two files
only, and says nothing where they do not settle the answer, or on a release or
platform that is not qualified
([ADR 0257](adr/0257-warn-when-a-codex-launch-drops-the-users-own-permissions-profile.md)).

The qualification is **Codex 0.180.0 on Linux**; it began at 0.166.0. Another
release or platform needs renewed qualification, even a newer release, which is
otherwise expected to work with Dashpot. The result predicts a fresh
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
`~/Library/Application Support/dashpot/events/` on macOS. When
`XDG_STATE_HOME` names a user with no home directory, such a process records
nothing. Hooks and commands share one file per UTC day, `events-YYYY-MM-DD.jsonl`; each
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
dashpot events --harness codex --kind hook.outcome --errors-only
```

It merges the Event Log of every Worktree of the Repository, as
`git worktree list` names them (for a submodule, its checkout rather than the
Git directory Git lists), with the machine-local fallback, ordered by time;
outside a Repository it reads the fallback alone. It prints as it reads,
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

`--harness` takes `codex`, `claude-code` or `opencode`, and keeps that harness's
events. `--kind` takes a kind of event as the dashboard's Events tab names it:
the event's name, such as `hook.outcome`, or for a span the span's own name, such
as `github.request`. A harness or kind Dashpot does not know is refused, and the
refusal names those it knows. `--errors-only` keeps what **Errors only** keeps on
the Events tab: failed spans, hook runs and management commands, and events that
could not be written. A management command that refused is not counted as a
failure. A refusal is any command Dashpot ended with its own message, including
one GitHub or Git caused, so to find why a command did nothing, read
`--kind command.outcome` as well. The exception is an `integrate` that failed
part-way through installing or removing a harness, which is a failure. `--repository-only` leaves out the
machine-local fallback, which holds what ran outside every configured checkout,
wherever on this machine; outside a Repository there is then nothing to read. An
event must pass every filter given.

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

On the dashboard's Events tab, **Errors only** keeps failed spans, hook runs and
management commands, and events that could not be written. The **outcome**
column marks a failure in reverse video, which stays readable with `NO_COLOR`
set: `ERROR`, with the error's code or class where there is one, or `dropped`
for an event that could not be written. A management command that refused reads
`refused`, with its error's code or class where there is one; it is neither
marked nor kept by **Errors only**.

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
A Worker's row under its Lead is no session, so `Enter` does nothing there; use
the Lead's row.

An OpenCode session's Host Process is a server with no terminal, so Dashpot
asks the terminals instead. The terminal plugin `dashpot integrate opencode`
installs keeps a record of the session on each OpenCode terminal's screen, and
`Enter` goes to the terminal whose record names the selected session or one of
its Sub-agents, whether it runs on the shared service or with `--standalone`
([ADR 0220](adr/0220-find-an-opencode-sessions-pane-by-a-record-its-terminal-client-keeps.md)).
When several terminals show the session, it goes to the one in the dashboard's
own tmux session, if exactly one is there.

It needs Dashpot and the session to run in the same tmux server. When Dashpot
stays put, the message says why:

- Dashpot is not running inside tmux.
- The session's Host Process is gone, cannot be observed, or has no terminal.
  `isolated-terminal` means its terminal could not be shown to be one of this
  host's, as in a container with terminals of its own.
- No pane on this tmux server has its terminal, as when it runs in another
  terminal, a nested tmux server or a Claude Code `--bg` worker.
- The session runs on a shared Codex server: the managed daemon or another
  app-server.
- No OpenCode terminal reports showing the session. Its terminal may be on
  another session or the home screen, suspended, or closed, or it may not run
  the terminal plugin: `dashpot integrate opencode --status` says whether it is
  installed. An OpenCode terminal in a container, or started with another
  `XDG_STATE_HOME`, cannot be found from outside it.
- Several OpenCode terminals show the session, and not exactly one of them is
  in the dashboard's tmux session. The message names each one's pane, or its
  terminal when no pane of this tmux server has it.
- Showing the pane would change the window or active pane that a client of
  another tmux session is looking at. The message names the window instead.
- No tmux client is showing the dashboard, or two used in the same second are.

Other clients attached to the dashboard's own tmux session follow the switch,
as they follow any window change there. With tmux's `destroy-unattached` on,
switching away from a tmux session destroys it once no client is left, and a
dashboard running in it ends, as when you switch by hand.

## Review a Worktree's changes

With the Sessions or Worktrees table focused, `d` opens a review of everything
that changed on the row's Worktree since it left the Integration Branch,
whoever changed it: commits, and staged, unstaged and untracked changes. Mouse
selection alone does not. A Lead's row reviews the Lead's Worktree, not its
Workers' ([ADR 0210](adr/0210-review-a-worktrees-changes-on-explicit-key-press.md)).
On a Worker's own row `d` does nothing, since its Worktree is only declared:
review that Worktree from the Worktrees pane.

Without a setting, Dashpot needs two things. Otherwise it opens nothing and
says what is missing:

- Dashpot runs inside tmux 3.2 or later.
- [hunk](https://hunk.dev) is on `PATH`. Install it as its site describes;
  Dashpot neither installs nor requires it. Tested with hunk 0.26.0 and tmux
  3.8a.

It then runs `hunk diff <base> --watch` in a new window of the tmux session
showing the dashboard, named for what it compares, such as
`review: feat since origin/main`. Quitting hunk closes the window. If hunk
fails, the window stays open with its error; close it as any tmux window, with
the prefix key and `&`. Pressing `d` again opens another review.

To use another tool, inside or outside tmux, set `review_command` in the
[machine-local settings](#machine-local-settings) and restart Dashpot:

```toml
review_command = ["tmux", "new-window", "my-review-tool", "{base}"]
```

It has the rules of [`worktree_open_command`](#open-worktrees-and-copy-paths):
an argument array, no shell, and only whole arguments replaced. `{path}` is the
Worktree's full path, also the command's working directory, and `{base}` is the
commit to compare with. The command must open its own terminal or window and
return promptly: a terminal program named directly has no terminal to run in.
When it fails, or the settings file cannot be read, Dashpot says so and does
not try hunk.

The base is worked out on each press, in the Worktree and without fetching. It
is the commit where `HEAD` left the Integration Branch. With no Integration
Branch, or no commit in common with it, it is the commit at `HEAD`, so the
review holds uncommitted changes only and its window says so. On the
Integration Branch itself, commits not on `origin` show when `origin/HEAD` is
set; without it they do not.

An open review blocks removing its Worktree, as any
[process inside it](agent-sessions.md#processes-inside-a-worktree) does. hunk's
background daemon keeps the directory of the review that started it, and can go
on blocking the Worktree until about a minute after the last review closes.

## Explore a checkout's code

The Code Map shows how the code of a checkout fits together, and lets you go from one
place in it to the next. It is experimental: it reads Python only, and its screens, the
`dashpot map` command, its text and its JSON may change in any release. It changes
nothing in the checkout.

There are four places to start. From what changed and from the imports you go on into a
file, and from there into a function, and `Backspace` always comes back:

| To see | In the dashboard | In a terminal |
| --- | --- | --- |
| [What changed in a Worktree](#see-what-changed-in-a-worktree), as functions | `m` on a row of Sessions or Worktrees | None |
| [Which file imports which](#move-over-the-imports) | `3` | `dashpot map` |
| What one file defines | `Enter` on the file | `dashpot map src/app.py` |
| [What uses a function, class or value, and what it uses](#move-over-the-map-of-a-function) | `Enter` on one that either list names | `dashpot map src/app.py:42` |

`dashpot map` works in any Git checkout, configured for Dashpot or not. It can also
[print](#print-the-map-of-a-function) or draw a map and end.

Dashpot does not install the programs that read the code for it:

- The imports need [ruff](https://docs.astral.sh/ruff/) 0.8 or newer on `PATH`.
- The map of a function needs a Python language server.
  [ty](https://docs.astral.sh/ty/) on `PATH` works in every checkout. A project's own ty
  or [basedpyright](https://docs.basedpyright.com/) is used once you
  [trust the Repository](#trust-a-repository-to-run-its-own-code).
- What changed, and what a file defines, need neither.

```sh
uv tool install ruff
uv tool install ty
```

### Explore the code in the dashboard

Press `3` in the dashboard, or click `Code Map` in its status bar, for the same map of
the imports as `dashpot map` opens. It names the Worktree that it shows
at the top: the one you started `dashpot` in, also with `--workspace`, until you
press [`m` on a row](#see-what-changed-in-a-worktree) of another Worktree.

The imports are read when you first show the Code Map, so the dashboard starts as fast as
without it. `1`, `2` and `3` go between the screens, and the map stays as you left it.

The [keys of the map](#move-over-the-imports) work here as in the terminal:

- `Enter` opens a directory, goes into a file to a list of what it defines, and
  goes into one of those to its map. The dashboard asks you nothing: where only the
  project's own language server could answer, it shows the `dashpot trust add` command
  to [trust the Repository](#trust-a-repository-to-run-its-own-code). Run that in a
  terminal, and press `Enter` again.
- `r` reads the map again and refreshes nothing else of the dashboard. A refresh of
  the dashboard, by itself or from another screen, never changes the map. To refresh
  from here too, [give `map.read-again` another key](#change-the-dashboards-keys).
- `/` finds a file or directory, and takes every character you type, `1` and `q`
  among them, until `Enter` or `Escape`.
- `v` opens what is selected [in your editor](#open-a-place-in-your-editor).
  [`--goto`](#move-an-open-map-from-your-editor) moves this map too, once you have
  shown it, and switches to it from the other two screens. While something else is open
  over them, such as a Cleanup to confirm, `--goto` is refused and says so.

In a narrow terminal the last row leaves out the least used keys, here and in
`dashpot map`. They work all the same, and `?` lists every one.

The language server starts when you first go into a function, and there is never more
than one. It can hold hundreds of megabytes, so it is stopped when nothing was asked of
it for ten minutes. The map stays as it is, and the next question starts a server again,
which can take a few seconds. It also ends when you quit Dashpot, before the Code Map
goes to another Worktree, and before a Cleanup in the dashboard removes the Worktree it
is in. A Cleanup in another terminal, such as
`dashpot worktree remove`, names it as a process inside the Worktree. You can end it
with `kill` and its process ID, or quit the dashboard.

Where there is no map to show, such as outside a Git checkout, the screen says why,
and `r` tries again. If the checkout is removed, the map stays as it was last read, and
`In doubt` under it says `checkout is gone` when you come back to it.

### Read what a map says of itself

The top row of every map names the Worktree, and says in a few words what the marks on
the map mean:

```text
dashpot    ◆ unimported here  ← imports [it]  → [it] imports  ↔ both  ! partly read
```

In a narrow terminal the name is cut, and then some of the marks are left out. `l` hides
them all, and shows them again. That holds for every map until you quit.

The same row says what is being read, what came of the last key, and why something
failed. Such a message stays until your next key. If it is too long for the row, it ends
with `? has all of it`.

The three rows under every map are always there, and never move. At the left is what is
selected, and at the right what holds for the whole map, whatever is selected:

```text
Path         src/shop/orders.py               Left out  2 test files · t
Imported by  1 file                           In doubt  none here · 4 on the map
Imports      2 files                          Notes     1 · press ?
```

- `Path` is what is selected, with its line where it has one.
- `Imported by` and `Imports` count files among the imports, and with `a` those at
  `all levels`. In the map of a function they are `Used by` and `Uses`. The other lists
  have `Kind` or `Change` there.
- `Left out` is what is not on the map, with the key that shows it: tests, what `f` or a
  filter hides, and files that are not drawn. In the map of a function it always has
  `some uses`, since there are kinds of use that it does not look for.
- `In doubt` is what is on the map and may be wrong or incomplete, such as
  `18 not resolved`. Files that are not drawn are counted too: `4 in all`. In the map of a
  function it is also `files changed` once
  [a change was noticed](#move-over-the-map-of-a-function), with the key that reads the
  map again.
- `Notes` counts the other remarks on this map.

`none` is said only of what was looked for. What was not read yet, or could not be read,
says so, and `-` is for what this map does not look up. Where a value has more parts than
there is room for, it says how many more there are, and `In doubt` gives its whole number
in place of its parts. In a terminal of fewer than 76 columns the right side is one
value, such as `4 in doubt · 1 note · ?`, and in a very short one the three rows are one.

`?` opens the information screen of the map that is shown. `?` or `Escape` closes it. It
has in full:

- the message of the top row, such as a command to copy from it;
- the path of the checkout, and what this map leaves out, what on it is in doubt, file by
  file, and anything else to know of it;
- what each mark and colour means, how to read the map, and what it can never see;
- the keys that work where you are.

While you type in a search or filter, `?` is a character like any other. Press `Enter` or
`Escape` first.

### See what changed in a Worktree

`m` on a row of the Sessions or Worktrees pane shows what changed in its Worktree, as
functions, classes and values under the file they are in. It compares with the same
commit as [`d`](#review-a-worktrees-changes) does, so what is not committed and files
that Git does not track are included. A file that was moved is compared with what it was,
once `git mv` or `git add` has told Git of it.
Nothing of the project's is run for it.

```text
what changed in 42-faster-orders since origin/main
3 new or changed in 2 files outside tests, and 9 new or changed in 1 file of tests

▾ src/shop/orders.py  1 changed, 1 new, 1 deleted, code outside
    load_order        changed function :40
    _cached           new function :61
▾ src/shop/rows.py    1 changed
    read_rows         changed function :7
▸ tests               1 file, 9 new or changed
```

`code outside` is code in no function, class or value, such as an import. Functions are
compared by their name within each file, so a renamed one is new and deleted, and one that
only moved within its file is not listed.

The files with the most in them come first, and the tests are last, in one group that is
closed unless nothing else changed. Of a large change not every file is open. What was
deleted, files that the Code Map does not read, and any that could not be compared are
counted under the list, and `?` names each file.

| Key | What it does |
| --- | --- |
| `Up`, `Down`, `PageUp`, `PageDown` | Select another row |
| `Enter` | Go into [the map of the selected one](#move-over-the-map-of-a-function), or into a file: the list of all it defines |
| `Space` | Open or close the selected file, the file around the selected function, or the tests |
| `v` | [Open what is selected in your editor](#open-a-place-in-your-editor) |
| `i`, `m` | Show the file among [the imports](#move-over-the-imports), or all imports |
| `Backspace` | Go back. From anything you went to from the list, it comes back to the list, which is then read again |
| `r` | Read again what changed |
| `?` | Open [all there is to know of the list](#read-what-a-map-says-of-itself) |

`m` on the row of a Worktree that the Code Map has already keeps what you opened there:
the changes as they now are come on top, and `Backspace` goes back. On a row of another
Worktree the Code Map goes to that one, and starts anew.

Where nothing changed, or that could not be told, the map of the imports is shown
instead, and the top row says why. If a later read fails, the list from before
stays.

### Move over the imports

With a directory or nothing, `dashpot map` opens a map of every import between the
Python files of a checkout. From it you go into a file, then into a function of it,
and back:

```sh
dashpot map
dashpot map src/shop
dashpot map src/shop/app.py
```

A file without a line opens at the list of what it defines, and `Backspace` then goes to
the file among the imports.

```text
    ./                 src/shop/


    ┌──────────────┐   ┌────────────┐
    │   tools/ 2 ◆ │   │ ← cli.py ◆ │
    └──────────────┘   └────────────┘
                             └────────────────┐
                                              │
                       ┌─────────────┐ ┌──────────────┐
                       │   orders.py │ │  [reports/ 3]│
                       └─────────────┘ └──────────────┘
                                              │
                             ┌────────────────┘
                       ┌───────────┐
                       │ → rows.py │
                       └───────────┘


these import nothing else here

no imports to or from the rest
                       ┌───────────────┐
                       │   __init__.py │
                       └───────────────┘
```

Each box is above everything it imports, so what the rest builds on is at the
bottom. Files that import each other in a loop share a layer. A column holds the
boxes of one directory. A name that ends in `/` is a closed directory, with how
many files are in it. Directories are opened at first only as far as the whole
can still be taken in.

The selected box is in brackets, with the lines of its own imports: `←` marks what
imports it and `→` what it imports. An import can be missing or wrong, and the map says
[where it is unsure](#what-the-picture-can-have-wrong).

| Key | What it does |
| --- | --- |
| `Left`, `Right` | Select the box before or after, through all of them |
| `Up`, `Down` | Select the nearest box of the next row, and past the last, scroll to the end of the map |
| `Enter` | Open a directory, or go into a file: a list of what it defines |
| `Backspace` | Close the directory around the selected box, or go back to the map before. After `i` or `m` that leaves the directories alone that were open from the start |
| `/` | [Search](#search-the-imports) for a file or directory by any part of its path |
| `Space` | Open the selected directory, or close the one around the selected box |
| `a` | Mark all that the selected box leads to, and all that leads to it, or again only its own imports |
| `f` | Show only what is marked, or everything |
| `t` | Show or hide the tests |
| `c` | List what the selected box imports and what imports it, by file, or hide that list |
| `PageDown`, `PageUp` | Scroll that list, or where it is hidden the map |
| `r` | Read the imports again after an edit. What is opened and selected stays so where it still exists |
| `Tab` | With the list shown, go to it, to [select an import](#see-where-an-import-is) |
| `v` | [Open the selected file in your editor](#open-a-place-in-your-editor), or the line of the import selected in the list |
| `l`, `?` | Show or hide what the marks mean, and open [all there is to know of the map](#read-what-a-map-says-of-itself) |
| `q` | Quit |

Everything that the map leaves out or is unsure of is counted in the rows under the map,
without that list, and `?` has [all of it](#read-what-a-map-says-of-itself), for every
file. `c` has the doubts
about the selected box in full, up to 20 of them: open a directory to have those of each
file. The list is beside the map in a wide terminal and under it in any other. A short
pane keeps two rows of the map over it, with the selected box, and the arrows still
move.

With `a`, what a box leads to is followed from file to file. So a directory is marked
only if one of its files is on the way, not because some other file in it is.

The list of a file has its functions, classes and values in the order of the file,
each class's own under it, and `?` says what it leaves out. `Enter` goes into
[the map of the selected one](#move-over-the-map-of-a-function). In both, `i` goes the
other way: to the file among the imports.

The colours are those of your Dashpot theme, made darker or lighter where a word could
not be read in them. They say nothing that the words and marks do not.

#### Search the imports

`/` asks for part of a path, in any case, such as `view`, `ui/` or `.py`. What has it is
selected as you type, and every directory around it is opened. `Up` and `Down` go
through all that match, which are counted in the top row. A file or directory with that
very name comes first, then those whose name starts with it. `Enter` stays at what you
found, and `Escape` goes back to what was opened and selected before.

It looks at the paths of files and directories, not at the names of functions: go into a
file for those. A test that is left out of the map, or an imported file that is not drawn,
cannot be selected, but if its path matches the top row says so. `t` shows
the tests. If Git gave a warning while it listed the files, such as of a directory it could
not look in, a search that finds nothing says so.

#### See where an import is

The list that `c` shows names the line of each import's statement, in the file that has
it: `at app.py:3, 41` is two statements. `Tab` goes to the list, where `Up` and `Down`
select an import, marked `▸`, and a click does too. `v` then opens its first line
in your editor, and `Enter` goes into the file at the other end of it. `Escape` or
`Backspace` goes back to the map.

Lines are read as you select a box, from the files as they are then. After an edit, select
it again to have them anew. If files changed since the imports were read, an import that
is gone is `on no line that was found`; `r` reads the imports again. An import that
Python may not find, as where it is only found if the program is run from a certain
directory, is `supposed` under `In doubt`, and `?` says on what supposition.

#### When the imports are read

The imports are read once, when the map of them is first shown, and again only when you
press `r`. `--goto` [works from here too](#move-an-open-map-from-your-editor), and
`Backspace` then comes back.

### Move over the map of a function

Name a file and any line of a function, class or value, and `dashpot map` opens a map
with what uses it on the left and what it uses on the right. From there you move from one
function to the next:

```sh
dashpot map src/shop/app.py:42
```

A field that only methods set, as `self.size = 1` does, cannot be asked for, since its
line is the method's.

```text
CALLERS       FOCUS          CALLEES

     main ─┐
app.py:88  ├─ send_order ─── read_rows
           │  app.py:40      rows.py:7
 ▸ 1 test ─┘                 + 3 calls outside what is read
                             + 1 call not resolved
```

The line number of a user is that of its first call, or else of where it first
sets, reads or names the function or value, in that order. Any other is where the
name is defined. Users in the function's own file come
first, and what it uses is in the order it is first used. `▸` marks a group: the
tests, the values it uses and the possible users each have one, and where a side
has more than 12 entries the rest are grouped by file or directory. `↺` marks the
function itself, where it uses itself. A dashed line is for what is named, possible, an
override or a value that is used, rather than called. Paths leave off the
`src/<package>/` they share.

The selected name is in brackets, as in `[read_rows]`. Under the map is its code, and
under that [what uses it and what it uses](#read-what-a-map-says-of-itself), in numbers.
An entry beside the function has those once its own map was read ahead.

| Key | What it does |
| --- | --- |
| Arrows | Select the next entry that way. On an entry at the outer edge, the arrow outwards opens what is past it, beside the map as it is |
| `Enter` | Go into the selected entry: it becomes the Focus. On the Focus, read the map again, as `r` does |
| `Backspace` | Go back to the map before, with the same entry selected. While an entry is being read, stop waiting for it instead |
| `r` | Read the map again after an edit. The selected entry, and the entries and groups opened, stay so where they still exist |
| `Space` | Open or close the selected group. On any other entry, open what is past it, or close all that was opened there |
| `/` | Filter by name or path. `Enter` keeps the filter and returns to the map, and `Esc` clears it |
| `o` | List what the function uses by file, with the nearest first, or again in the order it uses them |
| `c` | Hide the code, or show it |
| `i`, `m` | Show the function's file among [the imports](#move-over-the-imports), or all imports. `Backspace` comes back to the map as it was |
| `v` | [Open what is selected in your editor](#open-a-place-in-your-editor) |
| `PageDown`, `PageUp` | Scroll the code |
| `l`, `?` | Show or hide what the marks mean, and open [all there is to know of the map](#read-what-a-map-says-of-itself) |
| `q` | Quit |

The arrows, `PageDown`, `PageUp` and `Esc` stay as they are, and the other keys
can be [changed](#change-the-dashboards-keys).

Many callers in one file, all tests, values and possible uses are each folded into
a group, which says how many it holds. `Enter` opens and closes one as `Space`
does, and so does the arrow outwards, which then goes into it.

A filter shows only the entries with its text in their name or path, in any case,
and opens every group so that none hides a match. Under each side it says how many
it hides. It stays on as you go in and back, until you clear it.

The code of the selected entry is between the map and the rows at the bottom, over the
whole width. Over it are
the file and lines, and where the link is: `→` marks the lines of a caller that use
the function and `?` those that only may, and for what a function uses,
`used at app.py:12` names the line. The
code is read from the file as it now is, and the line over it says so if files
changed since the map was read. Hiding the code moves nothing but what has to
scroll, and a terminal too short for both shows the map alone. Of a very long
function only the 1,000 lines on either side of the link are shown, and of a very
long line the first 500 columns.

`›` or `‹` beside an entry says that it leads further. Up to 40 entries of a map
are looked at before you ask, and one that was not says `not read past yet` when
it is selected, rather than that it leads nowhere. `↺` marks an entry that is
already on the way to where it stands, which the arrows do not open again.

A picture larger than the terminal scrolls with the selection.

One language server answers while the map is open. It is stopped when the map closes, also
where the terminal is closed or the command is told to stop, and when nothing was asked
of it for ten minutes. Where it stops or does not answer in time, the map says so and
stays as it was. The next key that needs an answer starts one again.

Files may change while the map is open. Anything read after a change is read from
the files as they then are, with a new server. A map already on the screen stays as it
was until you ask, and no more of it opens: once a change has been noticed,
`In doubt` under the map says `files changed`, and `r` reads it again. A change is
noticed when something is read, or when the file of the selected entry is the one that
changed.

### Open a place in your editor

`v` opens the selected entry in your editor: a caller at the line where it uses the
function, and anything else where it is defined. Which editor that is, only you say,
and nothing in a checkout can. Name it in your
[settings](#machine-local-settings) as an argument array:

```toml
editor_command = ['my-editor', '+{line}', '{path}']
```

`{path}` stands for the file's absolute path, and `{line}` for the line. At least one
argument has to be `{path}` or `{path}:{line}`, with nothing else in it. `{line}` can
be anywhere after the program. Dashpot runs the command without a shell, so a file may
have any name. Name no shell or remote login in it, which would read that name as code.

The command gets no terminal, so that it cannot take over the map's. Use one that
opens a window of its own, or that hands the file to an editor already running. One
that fails within ten seconds is told of over the map. One that runs for longer is
left alone, and stays open when the map closes.

Without `editor_command`, in tmux, `v` opens `$VISUAL`, or else `$EDITOR`, in a new
tmux window, as `$EDITOR +12 /path/to/app.py`. That suits an editor that runs in a
terminal, and the map is there again when you leave it. Outside tmux, or for an editor
that does not take a line as `+12`, set `editor_command`. Outside tmux, `v` starts
nothing until then, and says so.

The line is the one it was when the map was read. Where files changed since, the map
says so, and `r` finds the lines anew.

An editor that is the project's own is passed over on `PATH`, as
[a language server is](#trust-a-repository-to-run-its-own-code), also where you trust the
Repository. Your editor itself is not held back: what it runs for a file it
opens, such as a project's own editor settings, is between you and it.

### Move an open map from your editor

`--goto` has the map that is open on a checkout go to another function, class or value:

```sh
dashpot map /path/to/checkout/src/app.py:42 --goto
```

It needs no terminal, so an editor can run it. The map then has that as its Focus, and
`Backspace` goes back to what it showed before, with any filter it had. Where several
maps are open on the checkout, the one used last answers: opened, sent a place, or
pressed a key or clicked in. The dashboard's [Code Map](#explore-the-code-in-the-dashboard)
is one of them once you have shown it.

| Exit status | What it means |
| --- | --- |
| 0 | The map has the place, and reads it. If that fails, the map says so, and stays as it was |
| 3 | No map is open on the checkout |
| 2 | Anything else, such as a line in no function, class or value, or a map with something else open over it, such as what `?` shows. The reason is on standard error |

To have a key for it in your editor, bind one to a command that:

1. saves the file, since the map reads it from disk;
2. runs `dashpot` with the arguments `map`, the file's absolute path with `:` and the
   line, and `--goto`; and
3. shows what it printed if it did not exit with 0.

Open a map beside the editor first: `--goto` opens none. This is the whole of it for
Emacs, as an example:

```elisp
(defun dashpot-map-here ()
  "Show what is at point in the map that is open on its checkout."
  (interactive)
  (save-buffer)
  (let ((place (format "%s:%d" (expand-file-name buffer-file-name)
                       (line-number-at-pos nil t))))
    (with-temp-buffer
      (unless (eq 0 (call-process "dashpot" nil t nil "map" place "--goto"))
        (message "%s" (string-trim (buffer-string)))))))
```

With a running Emacs server, the way out is
`editor_command = ['emacsclient', '--no-wait', '+{line}', '{path}']`.

Both commands have to run as the same user on the same machine. They meet in
`$XDG_RUNTIME_DIR`, or where that is not set in `/run/user/<your user ID>` or `/tmp`, in a
directory that only you can use. Where one of them runs with another
`XDG_RUNTIME_DIR`, `--goto` finds no map
([ADR 0301](adr/0301-open-a-place-in-the-persons-editor-and-let-it-move-an-open-map.md)).

### Print the map of a function

Name a file and any line of the function, class or value. `--print` prints its
map as text:

```sh
dashpot map src/app.py:42 --print
```

```text
load_order  src/app.py:40
decorated with @traced

called by (2)
  main  src/app.py:88; also 90
  test_an_order_is_loaded  tests/test_app.py:12, 19
possibly used by (1)
  retry  src/retry.py:31
Where a use is only possible, ty cannot tell.

calls (1)
  read_rows  src/rows.py:7
reads (1)
  LIMIT  src/rows.py:3

3 calls of libraries, or of files that the Code Map does not read
1 call that could not be followed

ty was asked

Not shown:
  uses that do not write its name in code, as by a string or a framework
  imports of it, lists or statements that only name it, as an export does, and code that puts something else in its place
  what it names only as a type or to reach something in it, and fields it gives a value by keyword
  anything in a file whose name does not end in .py
```

What uses it is listed by what is done with it: `called by`; `set by` and
`read by`, for a constant, a field or a property; and `named by`, where a
function or class is passed along, kept or used as a type without being called.
Each user is listed once, under the first of these that it does. Its line
numbers are where it does that, and any after `also` are where it uses it in
another way.

What the function uses is listed the same way, by where each is defined and in
the order they are first called, set, read or named. What gives a call its
arguments is called first, so `save(load())` lists `load` before `save`. The
order is that of the code as it is written: it does not say which branch is
taken, how often a loop runs, that a comprehension reads what it goes through
first, that the test of `a() if b() else c()` runs before `a`, that a value is
worked out before it is set, or that a decorator is applied after what it
decorates is made. A class that is only named as a type, or to reach something in
it, is left out. So are fields given a value by keyword, as in `Point(x=1)`.

A language server says nothing of a use where it does not know the type, as in
`order.load()` for an `order` without an annotation, or where it takes the code
to be unreachable. So every file is searched for the name, and the server is asked about
each place. One that it cannot explain is listed under `possibly used by`, or
after `possibly` beside the other lines of the same user. Many of those are of
something else with the same name.

`ty found no use of it in the files that the Code Map reads` is said where
nothing is known to use it. Whether it is unused depends on the rest of what is
printed:

- what may use it, under `possibly used by`;
- what it overrides in a base class, and what overrides it in subclasses. A call
  through the base class is listed for the base class's method, and not for the
  one that overrides it. So is a call through a `Protocol`, which no line here
  names where the class does not list it as a base;
- `Python itself may call it`, for a name such as `__enter__`;
- files that could not be read, and what Git or the server said was wrong; and
- what is `Not shown`. In Python, an import line, `__all__`, and a `global` or
  `nonlocal` statement name it and are not counted, so a function that is only
  exported again has no use here. Nor is a line counted that puts something else
  in a function's place, as `module.save = fake` does. A use that only has the
  name in a string, as `getattr` can, or not at all, as a framework's, cannot be
  found.

Only `.py` files are searched, and so not a script without that ending.

`possibly overridden by` names a method or field of the same name in a class that
builds on something the server cannot tell, such as a library that is not installed or
what a call gives. That class may or may not be a subclass.

A call in a decorator, a default value, an annotation or a class's list of bases
counts for the code around the function or class, which is shown as `<module>` at
the top level of a file. What is only named there counts for the function or class
itself.

`--json` prints the same as one JSON document in place of the text. Its `checked`
says which kinds of link were looked for (`linkKinds`), what is not shown
(`notSought`, and `outgoingNotSought` of what the Focus uses), which files were
searched (`suffixes`), and what got in the way; `notListed` counts what the Focus
uses and no link tells of.

`--draw` prints the [picture](#move-over-the-map-of-a-function) instead:

```sh
dashpot map src/shop/app.py:42 --draw
```

The picture fits the terminal, or 120 by 40 where the output is not a terminal.
`--size WIDTH HEIGHT` sets another size. When space is short, paths shrink to file
names and the last entries to `12 more`, but a name is never cut, so a picture can
be wider than the terminal. `dashpot map src/shop/app.py:42 --draw | less -S` shows
one without wrapping it. What could not be followed or read, and what was not looked
for, is always said, even where that makes the picture taller than the terminal.
Colour is used only in a terminal, and not when `NO_COLOR` is set.

### Draw the imports of a checkout

`dashpot map --draw` prints [the picture of the imports](#move-over-the-imports). Name a
directory to have lines drawn from it to what it imports and what imports it:

```sh
dashpot map --draw
dashpot map src/shop/reports --draw
```

The directory you name is in brackets where it is a box of its own.
The picture fits the terminal, or 120 columns by 40 rows where the output is none.
`--size WIDTH HEIGHT` changes that. A checkout with more layers than fit is drawn
taller.

Tests are left out, and the picture says how many, unless you name a directory
that holds nothing else. A file is a test by its name, by a `tests` directory
around it, or by pytest's `testpaths`.

#### What the picture can have wrong

A project does not say where its imports start, so Dashpot guesses: in the
checkout's root, in `src`, in each directory that holds a package or a script,
and where pytest's `pythonpath` says. Then:

- An import can be missing where a project finds its modules some other way, such
  as a `PYTHONPATH`, a path set for a type checker, an import hook, or a package
  that is installed under another name.
- Where several directories hold a module of the same name, the import is drawn to
  the one Python would most likely find first, which can be the wrong one. Where
  that one lacks a part that another has, the import of that part can be missing.
- A module in a directory without an `__init__.py` can be missing where another
  directory has a file or package of that directory's name.
- The checkout's root and `src` count for every file, since a program can be run
  from either. So a `requests.py` or a `docker/` directory there is taken for what
  `import requests` or `import docker` means, even if that is a library.
- A package or a directory of modules, as in `import tools.load`, is also found by
  the files below the directory that holds it, or that has it in a `src`, since a
  program may be run from there. Of several with the name, the nearest counts. And a
  file that mentions `sys.path` may find any module. Such an import is wrong if the
  program is never run that way, so the picture names what it drew on that ground.
- Failing that, a package, with its `__init__.py`, that lies beside a
  `pyproject.toml`, `setup.py` or `setup.cfg`, or in a `src` beside one, is found by
  every file, since it can be installed. That is wrong if a library of the name is
  installed instead, so the picture names these too. Where several projects have a
  package of the name, none is drawn.
- A loose script anywhere else, in a directory that is no package, is found only
  by the files beside it, by tests below a `conftest.py` beside it, and by files
  that mention `sys.path`.
- Any other import of the name of a script or package in the checkout is taken for a
  library, and the picture names the file it passed over. So an import is missing
  where a project keeps its package in a directory such as `lib/` that only its
  build settings name.
- Of each of these lists the picture has the first 20, and says how many more there
  are.
- A name of the standard library is taken for the standard library, unless a file
  of that name is where the importing file itself, or pytest for a test, would look first.
- A relative import is missing in a directory whose name is no Python name, such as
  `my-tool`.
- Only import statements are read. A module imported by a name made up as the
  program runs is not seen.

A file that could not be read or parsed is marked `!`, and is never said to import
nothing. `--draw` names it under the picture, and the screen that `?` opens has it too.
The same goes for a file that is imported and not drawn: one that Git ignores, or of a
kind that the Code Map does not read, such as a `.pyi` stub with no module beside it.
What ruff or Git complains of is shown as well.

ruff is run with settings of Dashpot's own, kept in a temporary directory outside
the checkout, so the project's ruff settings change nothing
([ADR 0303](adr/0303-have-ruff-resolve-imports-under-dashpots-own-settings.md)).
That ruff is always your own, and you are never asked to
[trust](#trust-a-repository-to-run-its-own-code) the Repository. Where the project
has a ruff of its own, on `PATH` or in its `.venv`, the picture says that it was
passed over. A directory that pytest's `pythonpath` names outside the checkout is not
looked in. Each run of ruff and each Git command has 30 seconds, which `--timeout`
changes. A large checkout takes several runs, and with tens of thousands of files the
whole can take a minute.

### What is read

Untracked files that Git ignores are left out, as are `.pyi` stubs and files that
are not UTF-8. A file that cannot be opened is named, and where Git cannot look in
a directory, what it says is shown. Tests are always included, even where the
project's own settings exclude them.

Dashpot never lets ty run uv, even where the project's ty settings or `TY_UV` ask for
it, since uv can run the project's build code and change its files. The language server
is stopped when the command ends. Each of its answers, and each Git command, has 30
seconds, which `--timeout` changes.

### Trust a Repository to run its own code

A project decides what the programs in its checkout do, so Dashpot runs none of them
until you have said that you trust the Repository
([ADR 0297](adr/0297-trust-a-repository-before-running-its-own-programs.md)). That
includes a ty in the project's `.venv`, activated or not. It includes your own
basedpyright too, since that runs the project's Python to find its packages, and a `git`
of the project's own, for which Dashpot uses the next one on `PATH`.

```sh
dashpot trust add            # the Repository you are in, or give a checkout of it
dashpot trust list
dashpot trust remove
```

Trust covers all the Repository's Worktrees, every Branch, a stranger's that you check
out included, and any program the project has later. A submodule, or another clone inside
the checkout, is a Repository of its own.

`dashpot map` asks for it only where it finds no server that may run without, and only
at a terminal. A `y` or an `n` is kept, and `dashpot trust remove` takes either back.
It asks on standard error, so you can still send the map elsewhere. Where standard input
or standard error is not a terminal it does not ask, but says what it found and how to
trust it. `--goto` needs no server, and never asks.

An open map looks at your answer each time it starts a server, which it does after files
change. Where you have taken trust back by then and nothing else can answer, the map says
so and stays open. Until then the server that is running goes on answering.
A map that you opened [at the imports](#move-over-the-imports) needs a server only when
you first go into a function, and cannot ask you then. It stays where it is and shows the
`dashpot trust add` command: run that in another terminal, and press `Enter` again.

For a trusted Repository it asks the project's ty, or else its basedpyright, then yours.
It looks in the checkout's `.venv/bin` and on `PATH`. The line `ty was asked` names the
one that answered. Where the project has a server that was not used for want of trust,
the same line says so, as do the notes under the picture that `--draw` prints, the
information screen of an open map, and `serverPassedOver` in the JSON. A server of yours
that is a script finds no program on `PATH` that is in an untrusted checkout.

Your answers are in `trust/` in Dashpot's state directory,
`~/.local/state/dashpot` unless `XDG_STATE_HOME` is set, and never in the checkout. A
Repository that has been moved, copied or cloned again has no answer. An environment kept
outside the checkout counts as the project's where `UV_PROJECT_ENVIRONMENT` names it or
where the project is installed in it from its directory. Dashpot cannot tell any other
from your own, so keep one that you do not trust off `PATH`.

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
on Dashpot's host with its normal environment, except for the
[variables that would point Git at another
Repository](#run-dashpot-from-a-git-alias-or-hook); Dashpot does not load ignored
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

`gh` works in the main checkout but fails in a linked Worktree, or only in an
agent's commands there, often as late as the pull request. The usual cause is
a token that belongs to the main checkout's directory, such as one a direnv
`.envrc` there exports. The Worktree Root lies outside the main checkout (by
default it is its sibling), so that `.envrc` does not apply in a linked
Worktree, and direnv's shell hook unloads it at the first prompt after you
`cd` into one.

Dashpot uses the credential `gh` uses. It supplies none itself and loads no
ignored Worktree configuration. The steps below are yours to take: an agent
following Dashpot's Issue-work skill stops at a credentials failure and tells
you what failed.

#### Choose an arrangement

Dashpot supports each of these and recommends none over the others:

| | A token in the environment | `gh`'s own login | A `gh` login per project |
| --- | --- | --- | --- |
| **You set up** | `GH_TOKEN` or `GITHUB_TOKEN` | `gh auth login`, or `gh auth login --with-token` | `GH_CONFIG_DIR`, naming a directory for the project outside every checkout, then `gh auth login` with it set |
| **The token lives in** | The environment of each process that has it, and wherever you load it from | The system keyring, or the plain file `hosts.yml` in `~/.config/gh` where there is none or you pass `--insecure-storage` | The keyring, or `hosts.yml` in that directory |
| **A process inherits** | The token | Nothing: `gh` finds the login itself | The directory's path, not the token |
| **Accounts** | One token for each environment | One active account per host, for every project | One active account per host in each directory |
| **In a linked Worktree** | [Load the variable there](#load-a-variable-in-a-linked-worktree) | Works as it is | [Load the variable there](#load-a-variable-in-a-linked-worktree) |

Whichever you choose:

- **A token in the environment overrides any stored login** (`gh help
  environment`), and `gh auth login` refuses to store one while it is set.
  `gh auth status` shows which credential `gh` uses and where it is stored.
- **None hides the credential from an agent.** A command that can use `gh` can
  print its token with `gh auth token`, so what limits an agent is what the
  token is allowed to do.
- **Never put a secret on a harness's command line.**
  [`ps` can show it to other users](#keep-secrets-off-the-command-line).
- **Git has its own credentials.** `git push` uses `gh`'s over HTTPS once
  `gh auth setup-git` has run, and your SSH keys over SSH.

For a stored login, `gh` 2.108.0's help and source add:

- **The keyring ignores `GH_CONFIG_DIR`.** It names an entry by host and
  account, so two projects that log in as the same account
  [share one entry](https://github.com/cli/cli/blob/v2.108.0/internal/config/config.go#L556-L564),
  and the second token replaces the first.
- **One token per project for the same account** needs every login of that
  account kept out of the keyring, with `gh auth login --with-token
  --insecure-storage` in each project. If the keyring holds a token that does
  not expire, `gh`
  [uses that one](https://github.com/cli/cli/blob/v2.108.0/internal/config/config.go#L725-L758)
  and still reports that the new login succeeded. If it holds a browser login
  that expires, the new login deletes it, for every project that used it.
  Check with `gh auth status` in the project: it should name that project's
  `hosts.yml`, not the keyring.
- **A browser login expires by default, and `gh` renews it.** Whether that
  works in a harness's sandbox, which may not let `gh` write its store, was
  not measured. `--no-expiring` asks for a login that does not expire.
- **A fine-grained token** given with `--with-token` "may cause confusing
  behaviour" outside the resources it covers. `gh`'s help favours `GH_TOKEN`
  for one.

#### Load a variable in a linked Worktree

For `GH_TOKEN` or `GH_CONFIG_DIR`, any way of setting the variable in the
terminal works. With direnv, put the lookup in one file outside every
checkout, and have each `.envrc` load that file:

```sh
# /absolute/path/to/shared/credentials.sh: a path, or your own token lookup
export GH_CONFIG_DIR=/absolute/path/to/project-gh

# .envrc in the main checkout, above its other lines,
# and .envrc in the Worktree Root, as its only line
source_env_if_exists /absolute/path/to/shared/credentials.sh
```

Run `direnv allow` once for each `.envrc`. A linked Worktree with an `.envrc`
of its own needs `source_up` in it, since direnv loads only the nearest one:

```sh
# .envrc in one linked Worktree
source_up
PATH_add .venv/bin
```

Do not have the Worktree Root's `.envrc` run `source_env` on the main
checkout's: its relative directives resolve in the main checkout, which puts
that checkout's `.venv/bin` first on a linked Worktree's `PATH`, and it loads
a file you may never have allowed. direnv does not ask you to allow the shared
file either, so keep it where only you can write.

direnv's hook then loads the variable in a shell in a linked Worktree. To have
it from the start in the terminal that `Enter` opens, launch the terminal
through direnv, in place of the `open-terminal` example above:

```sh
#!/bin/sh
nohup direnv exec "$PWD" kitty --directory "$PWD" </dev/null >/dev/null 2>&1 &
```

#### What an agent's commands inherit

A variable in your terminal reaches a harness started there, but not always
the commands its agent runs. Those get the environment of whichever process
hosts them:

| Harness and hosting | An agent's commands run with |
| --- | --- |
| Codex, plain launch, on the managed daemon (0.160.0, 0.166.0) | The environment of the terminal that started the daemon, for every session on it. A later client's environment never reaches them, nor does `codex resume -C` from another terminal (0.160.0). `codex app-server daemon restart` replaces it with that of the terminal that runs it (0.180.0). |
| Codex launched with `--profile`, or with most `-c` options (0.166.0, 0.180.0) | The launching terminal's environment: the session runs in its own client. |
| Codex launched with `--no-daemon` (0.166.0) | Presumably the launching terminal's environment, which was not measured: the terminal [hosts its own session](agent-sessions.md#codex-hosting-modes), and the commands are its children. Resuming a thread the daemon still holds this way publishes no hooks (0.160.0). |
| Codex launched with `--disable daemon_auto_start` while no daemon runs (0.160.0) | The launching terminal's environment. While a daemon runs, Codex 0.166.0 and 0.180.0 stop first to ask how to run. |
| OpenCode, shared service (2.0.22, 2.6.7) | The environment of the client that last opened, continued or moved the session (a move was measured on 2.0.22 only). It replaces the earlier one whole, so a variable that client lacks is gone. A service restart drops what clients sent, so until a client continues the session, prompts through the HTTP API get the service's own environment, as does a session used only through that API. |
| OpenCode, a Sub-agent on the shared service (2.6.7) | The service's own environment, that of the terminal that started the service, whatever the session's client has. A terminal that shows the Sub-agent's session gives it its own. |
| OpenCode, `--standalone` (2.0.22) | The client's environment. |
| Claude Code, in a terminal or with `-p` (2.1.358) | The launching terminal's environment, in a linked Worktree too. |
| Claude Code, `--bg` (2.1.287, 2.1.289, 2.1.358) | The environment of the shell that started the supervisor, for every later `--bg` session too, whichever session dispatches it. A new supervisor takes the environment of the shell whose dispatch starts it. |

On Claude Code 2.1.358, a Sub-agent's commands get what its session's do.
Claude Code has three more sources, which reached `-p` and `--bg` sessions
there. The first and last were measured in a terminal session too:

- **`env` in the main checkout's `.claude/settings.local.json`** applies in its
  linked Worktrees too. A linked Worktree's own file applies beside it, but for
  a variable both set, the main checkout's value wins (measured with `-p`).
- **`env` in a `--settings` file** applies to the one session it is given to.
- **What a `SessionStart` hook writes to `CLAUDE_ENV_FILE`** reaches the
  session's commands. A `CwdChanged` hook can write there too, but
  `EnterWorktree` and `ExitWorktree` do not fire it: a session that moves with
  them keeps the variables it had.

These were measured on Linux with synthetic variables:
[Codex 0.160.0 and OpenCode 2.0.22](spikes/linked-worktree-environment-spike.md),
[OpenCode 2.6.7](agent-harness-server-client-reference.md#credentials-at-267),
[Codex 0.166.0](spikes/codex-lead-launch-qualification-spike.md#3-environment-and-host-process)
and [0.180.0](agent-harness-server-client-reference.md#codex-lead-launches-at-01800),
[a daemon restart](agent-harness-server-client-reference.md#shell-snapshots-at-01800),
and Claude Code
[2.1.287 and 2.1.289](agent-harness-server-client-reference.md#background-session-environment-at-21287-and-21289)
and [2.1.358](agent-harness-server-client-reference.md#credentials-at-21358).

#### Risks in each harness

**A token in the environment**

- **Codex writes it to disk.** By default each thread's shell snapshot, a file
  in `$CODEX_HOME/shell_snapshots`, holds every variable the thread's process
  inherited, and other users of the machine may be able to read it
  ([measured on 0.180.0](agent-harness-server-client-reference.md#shell-snapshots-at-01800)).
  Any one of these helps:

  | Do this | Effect | Cost |
  | --- | --- | --- |
  | `chmod 700` the `shell_snapshots` directory | Other users cannot reach the files, across daemon starts too | The token is still on disk |
  | Start the daemon, and any launch that runs in its own client, from a terminal under `umask 077` | Only you can read the files | The token is still on disk, files the agent creates are private too, and a later `daemon restart` from a terminal with another umask undoes it |
  | Set `shell_snapshot = false` under `[features]` in Codex's `config.toml` | New threads write no file | Every command runs your login files, and loses what only `.bashrc` exports if `.profile` does not source it. Files already there stay until you delete them |

  `dashpot integrate codex --status`
  [warns of a file that exposes a token](#codexs-shell-snapshots). No file mode
  stops the agent's own sandboxed commands from reading a
  snapshot. Excluding the variable in Codex's configuration, which by default
  keeps names containing `KEY`, `SECRET` or `TOKEN`, also takes it from `gh`.
- **Codex's daemon and Claude Code's supervisor keep the token they started
  with**, even one you have since replaced. For Codex, launch with
  `--profile <name>`, or run `codex app-server daemon restart` from a terminal
  that has the new one. The restart lets running turns finish and keeps the
  conversations, but
  [orphans the Agent Run](agent-sessions.md#codex-hosting-modes) of every
  session on the daemon. For Claude Code, run `claude daemon stop --any`, then
  dispatch from a terminal that has the new one. That stops every `--bg`
  session, unless you add `--keep-workers`, and a session kept that way keeps
  its old environment until its process is replaced.
- **OpenCode's shared service takes the token from the client.** Continuing a
  session from a terminal without the token, with `opencode run` or the TUI,
  takes it away; continue it from a terminal that has it. A Sub-agent has the
  service's token, unless a terminal shows its session, so start the service
  with `opencode service start` from a terminal that has it.
- **A token that OpenCode or Claude Code had only inherited was found in no
  file** (measured on [OpenCode 2.6.7](agent-harness-server-client-reference.md#credentials-at-267)
  and [Claude Code 2.1.358](agent-harness-server-client-reference.md#credentials-at-21358)).
  But what a command prints in OpenCode can stay on disk after you delete its
  session, so replace a token that was printed.

**`gh`'s own login**

- **A harness's sandbox has to let `gh` read it.** In Codex's, a plain
  `hosts.yml` in a `GH_CONFIG_DIR` directory worked
  ([measured on 0.166.0](spikes/codex-worker-push-transport-spike.md)). A
  login in GNOME Keyring worked in `workspace-write` with network access on.
  With it off, or in `read-only`, `gh auth status` calls the token invalid
  although the login is sound
  ([measured with `codex exec` 0.180.0](agent-harness-server-client-reference.md#a-keyring-login-in-the-sandbox-at-01800)).
- **With network access on, a command in Codex's sandbox can also read what
  other programs keep in GNOME Keyring while it is unlocked**, as any program
  you run can.
- **OpenCode's commands found a plain `hosts.yml` at `gh`'s default place**, a
  Sub-agent's too
  ([measured on 2.6.7](agent-harness-server-client-reference.md#credentials-at-267)).
  A keyring was not measured.
- **Claude Code's commands found a plain `hosts.yml`** from a terminal
  session, `-p` and `--bg`, and in a `GH_CONFIG_DIR` directory
  ([measured on 2.1.358](agent-harness-server-client-reference.md#credentials-at-21358)).
  Its own command sandbox was off, and a keyring was not measured.
- **Any program you run can read a plain `hosts.yml`.** Other users cannot:
  `gh` creates it with mode `0600`.
- **A token that a Codex daemon or Claude Code supervisor started with
  overrides it.** Start that process from a terminal without one.

**A `gh` login per project**

- The risks of `gh`'s own login apply here too. Codex's snapshot holds only
  the directory's path.
- **A shared process can use the wrong project's login.** By the table above,
  a Codex daemon or Claude Code supervisor gives every session the
  `GH_CONFIG_DIR` it started with, or the `GH_TOKEN`. Run `gh auth status`
  inside the session to check. A Codex launch with `--profile <name>` uses
  its own terminal's value, and a Claude Code `--bg` session can be given its
  own with `--settings`, since a path is no secret.
- **An OpenCode Sub-agent can use another login than its session.** A
  `GH_CONFIG_DIR` that only the client has does not reach it, so `gh` there
  uses the login at its default place, or finds none
  ([measured on 2.6.7](agent-harness-server-client-reference.md#credentials-at-267)).

#### Keep secrets off the command line

Do not start a harness with a secret among its arguments, as in
`claude --settings '{"env":{"GH_TOKEN":"…"}}'` or
`codex -c shell_environment_policy.set.GH_TOKEN=…`:

- `ps` can show the command line to other users while the process runs.
- For a `--bg` session, Claude Code keeps an inline `--settings` value itself,
  in two files only you can read: `daemon/roster.json` in its configuration
  directory, until `claude daemon stop --any` ends the sessions (not measured
  with `--keep-workers`), and `jobs/<job>/state.json` there, until `claude rm`
  or its clean-up of old sessions, 30 days by default.

A `--bg` session is no exception to the first. The command that dispatches
it shows the argument while it runs. The session's own command line often shows
no `--settings`, because Claude Code hands the session to a process that is
already running. But the argument is there when no such process is ready, and
whenever Claude Code replaces a session's process that died
([measured on 2.1.358](agent-harness-server-client-reference.md#credentials-at-21358)).

Give Claude Code a file instead, with `--settings <file>` and the file's
absolute path. Only the path is then on the command line and in those files.
The file holds the secret, so make it private to you with `chmod 600`, and keep
it for as long as the session may be restarted.

Dashpot keeps none of a harness's arguments in its own files. Before
[ADR 0239](adr/0239-keep-only-whether-a-host-process-is-the-managed-daemon-of-its-command-line.md),
its [hook record](agent-sessions.md#agent-session-observation) held the whole
command line, in a file only you can read (mode `0600`). Your harness's hooks
run the installed Dashpot, so records go on holding it until you
[upgrade](#upgrade-and-uninstall). After that, a record written before keeps it
until Dashpot next writes or removes that record:

- at the session's next event, its end included;
- after a crash, when the dashboard or `dashpot --json` next observes the
  Project. Issue work the session held keeps the record until you end that work
  with `dashpot work stop --session`, and a listed sub-agent can keep it until
  that sub-agent stops, or you run `dashpot work forget-subagents`.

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

Where [the hosting table](#what-an-agents-commands-inherit) says a daemon,
service or supervisor supplies the environment, the new session's commands get
that environment whatever its client starts with. So only a check run inside
the new session sees the environment its commands run with.

## Guard what an agent publishes to GitHub

An agent that writes Issues, Pull Requests and comments can put a token, a
private email address or a local path into one, and what a public repository
holds can be cached and indexed as soon as it is posted. Dashpot's bundled
`dashpot-execute-issues` skill tells agents to leave such details out, but an
instruction is not a check.

A hook that your harness runs before each tool call can check. **Dashpot ships
no such guard and maintains none**: it observes sessions and does not police
them. This section is a recipe for writing your own, which is then yours to
test and keep up to date.

### What the guard does

It reads the shell command an agent is about to run. When the command publishes
through `gh`, it scans the text to be published, and refuses the whole command
if it finds something private. It runs for every command, so it lets all others
through at once.

These commands publish text:

| `gh` command | Where the text comes from |
| --- | --- |
| `issue` or `pr` with `create`, `comment`, `edit`, `close` or `reopen`; `pr review`, `pr merge` or `pr revert` | `--title`, `--subject`, `--body`, `--comment`, `--body-file` |
| `discussion` with `create`, `comment` or `edit` | `--title`, `--body`, `--body-file` |
| `release` with `create` or `edit` | `--title`, `--notes`, `--notes-file` |
| `gist` with `create` or `edit` | `--desc`, and the files it names |
| `api`, when it sends fields or a body | `--raw-field`, `--field`, `--input` |

`new` is another name for most of the `create` commands, and most options have
a short form, such as `-F` for `--body-file`. The text is in the command
itself, here-documents included, or in a file the command names, as in
`-F body.md` or `-F body=@body.md`.

The guard looks there for:

- **the shape of a token**, for each service you hold tokens for;
- **private literals**, such as an email address or a machine's name;
- **the secrets in your secret files**, one to a line;
- **the values of environment variables** whose names say they hold a secret;
- **local paths**: your home directory, and Claude Code's scratchpad.

### An example for Claude Code

This is a starting point, not a finished guard. It needs only Python 3 and its
standard library. Save it outside any repository, for example as
`/home/example/.claude/hooks/publish_guard.py`:

```python
"""Refuse a gh command that would publish something private."""

import json
import os
import re
import sys
from pathlib import Path

CONFIG = Path("~/.config/publish-guard.json").expanduser()
QUOTED = r""""(?:\\.|[^"\\])*"|'[^']*'"""
WORD = rf"({QUOTED}|[^\s;|&<>()]+)"
SAME_COMMAND = rf"""\s(?:{QUOTED}|\\.|[^\n;|&"'\\])*?"""
OPTIONS = r"(?:\s+-\S+(?:\s+[^\s-]\S*)?)*"  # Such as -R owner/name.
PUBLISHES = re.compile(
    rf"\bgh{OPTIONS}\s+(?:issue|pr|discussion|release|gist){SAME_COMMAND}"
    r"\b(?:create|new|comment|edit|close|reopen|review|merge|revert)\b"
    rf"|\bgh{OPTIONS}\s+api{SAME_COMMAND}(?:-[a-zA-Z]*[fF]|--field|--raw-field|--input)"
)
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1([^\n]*)\n.*?\n\s*\2\b", re.DOTALL)
FILE_OPTION = re.compile(
    r"\s(?:--(?:body-file|notes-file|input|field)|-[a-zA-Z]*F)[ =]*" + WORD
)
FILE_READ = re.compile(r"(?:\bcat\s|\$\(<|\s<)([^\n;|&<>()]+)")
SECRET_NAME = re.compile(r"TOKEN|SECRET|PASSWORD|API_KEY")
SHORTEST = 8  # A shorter secret would match ordinary text.


def refuse(reason):
    print(f"Not published: {reason}", file=sys.stderr)
    sys.exit(2)


def plain(word):
    return os.path.expandvars(re.sub("[\"']", "", word))


call = json.load(sys.stdin)
command = call["tool_input"].get("command", "").replace("\\\n", " ")
shell = HEREDOC.sub(r"\3", command)  # Without the text of here-documents.
publishing = PUBLISHES.search(shell)
if not publishing:
    sys.exit(0)

config = json.loads(CONFIG.read_text())
folder = Path(call["cwd"])
# A leading `cd` and the name of a body file are not published.
if moved := re.match(r"\s*cd\s+" + WORD + r"\s*(?:&&|;|\n)", command):
    folder /= Path(plain(moved[1])).expanduser()
    command = command[moved.end() :]

files = []
for option in FILE_OPTION.finditer(shell, publishing.start()):
    name = plain(option[1])
    if field := re.match(r"[\w\[\]]+=(@?)", name):
        if not field[1]:
            continue  # A field given inline.
        name = name[field.end() :]
    command = command.replace(option[0], " ")
    if name == "-":
        continue  # Standard input.
    files.append(folder / Path(name).expanduser())
    if not os.path.isfile(files[-1]):
        refuse(
            "an option such as -F names no file that can be read. Write a body file"
            " in an earlier call, and keep text that mentions -F in the file."
        )
words = re.findall(WORD, "\n".join(FILE_READ.findall(shell)))
if re.search(r"\bgist\s", shell):
    words += re.findall(WORD, shell)
named = [folder / Path(plain(word)).expanduser() for word in words]
files += [path for path in named if os.path.isfile(path)]
text = "\n".join([command, *(path.read_text(errors="replace") for path in files)])

secrets = [value for name, value in os.environ.items() if SECRET_NAME.search(name)]
for name in config["secret_files"]:
    for line in Path(name).expanduser().read_text().splitlines():
        secrets += [line.strip(), re.split("[=:]", line, maxsplit=1)[-1].strip(" \"',")]

if any(re.search(pattern, text) for pattern in config["token_patterns"]):
    refuse("it holds something shaped like a token.")
if any(literal.casefold() in text.casefold() for literal in config["literals"]):
    refuse("it holds one of the user's private literals.")
if any(len(secret) >= SHORTEST and secret in text for secret in secrets):
    refuse("it holds the value of a secret.")
if re.search(re.escape(str(Path.home())) + r"\b|/tmp/claude-\d+/", text):
    refuse("it holds a local path. Use relative paths, in the command too.")
```

It reads what is private to you from `~/.config/publish-guard.json`. The values
here are placeholders:

```json
{
  "token_patterns": ["example_token_[0-9A-Za-z]{20}"],
  "literals": ["person@example.invalid"],
  "secret_files": ["~/.config/example/credentials"]
}
```

- `token_patterns` are Python regular expressions. Take each token's shape from
  the documentation of the service that issues it.
- `literals` match in any mix of upper and lower case.
- `secret_files` hold one secret to a line, alone or after `=` or `:`. Other
  lines of eight characters or more count as secrets too, so list files that
  hold little else. They are read afresh each time, so a renewed secret needs
  no edit here.

Make the configuration readable by you alone with `chmod 600`, and commit
neither it nor its contents. A refusal says what kind of thing was found, never
the value, because the agent reads that message.

Then register the script in `~/.claude/settings.json`, beside the hooks already
there, Dashpot's included:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "python3",
            "args": ["/home/example/.claude/hooks/publish_guard.py"],
            "timeout": 10,
            "onFailure": "block"
          }
        ]
      }
    ]
  }
}
```

Claude Code's [hooks reference](https://code.claude.com/docs/en/hooks) defines
this contract. The hook gets the tool call as JSON on standard input. Exit code
2 refuses the call, and the agent is shown what the script wrote to standard
error. Any other failure, such as a crash, a timeout or a missing configuration
file, lets the command run unless `onFailure` is `block`, which needs Claude
Code 2.1.295 or later. If Python or the script is missing, every Bash command
is then refused until you repair it.

Try the script by hand before you register it, and again after each change.
This should print a refusal and then `2`:

```bash
printf '%s' '{"cwd": "/", "tool_input": {"command": "gh issue comment 1 --body person@example.invalid"}}' |
  python3 /home/example/.claude/hooks/publish_guard.py
echo $?
```

The example was tried this way on made-up commands, not in a Claude Code
session. It took 30 to 50 ms per command on a Linux workstation, whether or not
the command publishes.

### What it does not catch

Treat the guard as a net under the instruction, not a replacement for it. It
misses:

- **Text it cannot see in the command**: another program's output, piped to
  `gh` or substituted into an option; a shell variable; the commit messages
  that `--fill` uses, a `--template`, or notes from a tag.
- **Some files**: what the same command writes to a body file before it
  publishes it; a relative name after any `cd` but one that starts the command,
  where it may read another file of that name; a file given to `cat` whose name
  holds a character such as `(` or `&`; and a gist's file given as a pattern or
  attached to its option, as in `--add=notes.md`.
- **Other ways to publish**: `gh` inside a script, an alias or a here-document
  that a shell runs, a `gh` command the table leaves out, a file uploaded to a
  release, `git push`, `curl`, or an MCP server's tools.
- **A secret it does not know**: one encoded or split across lines, one shaped
  like no pattern you listed, one in a secret file of another form, such as
  JSON on a single line, or one in a variable that the agent's shell has and
  the hook's environment lacks.
- **Sessions where the hook does not run**: another harness, a cloud session,
  or one with hooks turned off. What you type in a terminal is not checked
  either.

It also refuses some harmless commands: one with an absolute path under your
home directory, other than in a `cd` that starts it or as a body file's name;
and one where `-F` belongs to another program, as in `| awk -F:`, or is only
mentioned in an inline body. Each has a plain way round: a relative path, a
separate call, or a body file.

If a secret does get out, revoke it. Deleting the comment does not take back
what was already copied.

### Codex and OpenCode

Both document a hook that can do the same. Dashpot has not measured a guard in
either, so test yours before you rely on it.

- **Codex** has a `PreToolUse` hook too. Its
  [hooks documentation](https://learn.chatgpt.com/docs/hooks) says that shell
  commands match as `Bash`, that the input holds `cwd` and
  `tool_input.command`, and that exit code 2 refuses the call with the reason
  on standard error. By that account the script above can serve, but **don't
  copy the registration**. It goes in Codex's own `hooks.json`, and Codex skips
  the hook until you approve it in `/hooks`. The page describes neither `args`
  nor `onFailure`, so give the whole command as one string,
  `"command": "python3 /home/example/.claude/hooks/publish_guard.py"`, and have
  the script catch every error and exit with 2. The page calls `cwd` the
  session's working directory, so for a command run elsewhere the script may not
  find a file, or may read another of that name. It calls tool hooks "a useful
  guardrail, not a complete enforcement boundary".
- **OpenCode** documents plugins for this rather than command hooks. A
  [server plugin](https://opencode.ai/docs/build/plugins/server/) registers
  `ctx.tool.hook("execute.before", …)`, which sees each tool's input before it
  runs; the shell tool is named [`shell`](https://opencode.ai/docs/tools/). The
  [migration guide](https://opencode.ai/docs/build/plugins/migrate-v1/) shows
  one that stops a call by throwing an error. The documentation does not say
  what happens to the call when the plugin itself fails to load.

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
When they change or find the hooks in a linked file, `integrate`, `--status`
and `--remove` name both the link and the file it leads to. The hooks hold the
absolute path of this machine's hook publisher, so they break on any machine
where that path differs. If you share the linked file between machines, as in a
dotfiles repository, keep the hooks file as a regular file on each machine
instead of a link: run `dashpot integrate <harness> --remove` if the hooks are
already in the shared file, replace the link with a copy of that file, and run
`dashpot integrate <harness>` on each machine. For Claude Code that file is the
whole `settings.json`, so your other settings are then no longer shared either.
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
([ADR 0090](adr/0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)).
A 2.x release newer than the [last verified one](#supported-environments) is
expected to work. `dashpot integrate opencode` refuses to install while the
`opencode` on PATH is a 1.x release. It installs for any other, with a warning
when the release is not 2.x or cannot be read. It installs a managed plugin,
`plugins/dashpot.js`, a managed terminal plugin,
`plugins/dashpot-tui/tui.js`, the bundled skills, and a managed agent definition,
`agent/dashpot-worker.md`, in OpenCode's global
configuration directory: `$OPENCODE_CONFIG_DIR` when that is set and not empty,
else `$XDG_CONFIG_HOME/opencode`, by default `~/.config/opencode`
([where `OPENCODE_CONFIG_DIR` points](#where-opencode_config_dir-points)). The
`dashpot-worker` agent is the one the
`dashpot-execute-issues` skill launches each worker Sub-agent as. Its
permissions deny `*session_move`, so a worker Sub-agent cannot move its lead
session, or its own, by mistake. They let it create no session, launch no
agent but `dashpot-worker`, and make no request to OpenCode's API from a script
(`opencode_api`, since 2.7.0), so an agent it starts cannot move one either.
They also deny it `question`, since a worker's question would wait for a
person. These denies are no security boundary, since a
shell can still move a session through OpenCode's HTTP API
([ADR 0093](adr/0093-install-an-opencode-worker-agent-that-cannot-move-sessions.md),
[ADR 0186](adr/0186-let-an-opencode-worker-launch-only-its-own-agent.md),
[ADR 0241](adr/0241-deny-an-opencode-worker-questions-and-report-other-definitions-of-its-agent.md),
[ADR 0247](adr/0247-deny-an-opencode-worker-scripted-requests-to-opencodes-api.md)).
Codex and Claude Code get no agent definition. A plugin or an agent file of
that name that Dashpot did not write is refused and left in place.
The terminal plugin runs in each OpenCode terminal, not in the server, and
records which session it shows, so that `Enter` can
[show its tmux pane](#show-a-sessions-tmux-pane). An installation from before
Dashpot had one works as it did; `--status` says that the terminal plugin is
not installed, and `dashpot integrate opencode` or `--installed` adds it.
A running 2.6.7 terminal loads it when it is installed.
`dashpot integrate opencode --status` reports the worker agent as installed,
missing, with an update available, or a conflict, and reports
whether the plugin is current and bound to an executable helper, the
`opencode` release on PATH, and the release of the shared OpenCode service
that `$XDG_STATE_HOME/opencode/service.json` registers, which can differ:
a client of another release replaces the service when it connects. It also
reports a differing copy of any bundled skill in
Claude Code's or the `.agents` directory that OpenCode would also discover,
a second copy of the plugin, under any name, in a `plugin/` or `plugins/`
directory OpenCode also reads (its global configuration directory, or a
`.opencode` directory in the working directory or any directory above it),
each of which may publish through its own helper,
and an `OPENCODE_PURE` setting that keeps every plugin out.

`--status` also warns of every other definition of `dashpot-worker` it finds in
those configuration directories: an agent file, under any file name, or an
entry in an `opencode.json` or `opencode.jsonc` there, in the working directory,
or in any directory above it. OpenCode merges every definition of one agent, and the last
permission rule that matches decides. So one it reads after Dashpot's, as it
does every project's, can lift the denies above or turn the agent off, and one
it reads before cannot. Rename or remove the definition, or keep it if its
rules are what you want: Dashpot never changes one it did not install. A
configuration file it cannot parse is reported as unread. The report covers the
project it runs in, so run it in the checkout your lead session works in. It
does not look at `OPENCODE_CONFIG`, `OPENCODE_CONFIG_CONTENT`, system-wide
managed configuration, what a connected service supplies, or the personal
project directory OpenCode can keep beside its global configuration
([ADR 0241](adr/0241-deny-an-opencode-worker-questions-and-report-other-definitions-of-its-agent.md)).

OpenCode loads
the plugin when it sets up a plugin instance. A running 2.0.22 server sets
its instances up again when installing or updating changes the plugin file;
after removing the plugin, run `opencode reload`, or restart the OpenCode
service, so that no instance keeps it. A 2.0.22 server also reloads its
agents when a file in its agent directory changes; if it still lists the
worker agent after its removal, the same reload or restart drops it. The
supported ways to run OpenCode, and what each one's state means, are in
[OpenCode hosting modes](agent-sessions.md#opencode-hosting-modes).

Each OpenCode release `--status` reports reads as one of:

- **the last verified release**, or **newer** or **older than** it, for any 2.x
  release, on one line and with no warning. These mean what they do for
  [Codex and Claude Code](#the-codex-or-claude-code-release-on-path).
- **refused**, for a 1.x release: OpenCode v1 loads the plugin's v1 entry,
  which publishes nothing and sets `DASHPOT_OPENCODE_REFUSAL=opencode-v1` on
  each shell its `shell.env` hook prepares, an agent's command among them, so
  `dashpot work start` there says that OpenCode v1 is refused. Install
  OpenCode 2.x, run `dashpot integrate opencode`, and start OpenCode
  again. A session a v1 server ran reads gone once that server
  exits, and any Issue work it held is an Orphaned Agent Run, ended with
  `dashpot work stop --session <session-key>`.
- **another major release**, with a warning: the plugin observes nothing
  under it.
- **unreadable**, with a warning, when `opencode --version` fails or names
  no release Dashpot can read.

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
until `dashpot integrate codex` runs again. One installed before Dashpot
subscribed Codex's `PostModelRequest` shows a turn that a goal starts as
waiting
([ADR 0226](adr/0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md)).
`dashpot integrate codex` adds the hook, as does `dashpot integrate
--installed` where the installation
[records its hooks](#integrate-several-harnesses), and Codex runs it once you
approve it.

Codex lists each of Dashpot's hooks in its `/hooks` review as `Dashpot session
tracking`. A Codex integration installed before Dashpot named them is listed
there as `Unnamed hook`. It still works, and `dashpot integrate codex` adds the
name, as does `dashpot integrate --installed` when none of its hooks is missing.
The name is part of what Codex approves, and Codex skips a hook that changed
until it is approved again, so open `/hooks` in Codex and approve Dashpot's
hooks once after that update. `--status` reports `hook update available` while
the name is missing.

For Claude Code, the integration also installs a
[mod](https://code.claude.com/docs/en/plugins/mods/overview), a small module
that runs inside Claude Code, in `skills/dashpot-mod/` under the configuration
directory. It tells Dashpot when a session waits for you at a permission
prompt, and when it no longer does. It also tells Dashpot when a turn is at work
that no prompt's hook announced: one that goes on after it stopped, as while its
`/goal` is not met, or one that a prompt you queued starts. It changes nothing in
the session. It runs Dashpot's hook publisher once for each, and once more when
such a turn is cut short.
It needs Claude Code 2.1.287 or later, and a session loads it when it starts,
or when you run `/reload-plugins`. Claude Code lists it as
`dashpot-mod@skills-dir`; `claude plugin disable dashpot-mod@skills-dir` turns
it off, which `--status` reports and no later `dashpot integrate` undoes.
Without it a session at a permission prompt reads running, a turn that a goal
continues or a queued prompt starts reads waiting, and everything else works as
it did
([ADR 0223](adr/0223-show-a-claude-code-session-at-a-permission-prompt-as-asking-by-a-mod.md),
[ADR 0226](adr/0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md),
[ADR 0231](adr/0231-report-only-a-claude-code-turn-its-hooks-did-not-announce.md)).

A Claude Code integration installed before Dashpot subscribed `Interrupt` and
`StopFailure` lists both as missing, and is partial in the same way: a turn
that is interrupted, or that an API error ends, leaves its session reading
running
([ADR 0162](adr/0162-end-a-claude-code-turn-cut-short-only-when-it-is-the-one-running.md))
until `dashpot integrate claude-code` runs again. `Interrupt` needs Claude
Code 2.1.335 or later, as the last verified 2.1.358 is. 2.1.317, the release
verified before it, ignores that one subscription, but opens a warning about
it at every interactive start and runs no hook until it is answered
([diagnosis](#diagnose-an-installation)).

One installed before Dashpot subscribed `PreToolUse` works as it did, but
refuses no
[sub-agent's `work` command](agent-sessions.md#a-claude-code-sub-agents-work-commands).
`dashpot integrate claude-code` adds the hook, as does `dashpot integrate
--installed` where the installation
[records its hooks](#integrate-several-harnesses).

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

### Where `OPENCODE_CONFIG_DIR` points

OpenCode v2 reads the directory `OPENCODE_CONFIG_DIR` names in place of its
default configuration directory, not beside it. Plugins, terminal plugins,
agents, OpenCode's own skill copies and `opencode.json` then all come from
there, and nothing in `~/.config/opencode` is loaded. `dashpot integrate
opencode`, `--installed`, `--status` and `--remove` use the same directory
([ADR 0250](adr/0250-install-opencodes-integration-where-opencode-config-dir-points.md)),
so run them with the value OpenCode runs with. Dashpot reads an empty value as
unset, as OpenCode's service does, but an OpenCode 2.7.0 terminal does not start
with one, so unset the variable instead.

The shared OpenCode service keeps the environment it was started with, and each
terminal has its own. While the variable names another directory than the
default, `integrate opencode` and `--status` say so: "OPENCODE_CONFIG_DIR is set
here; an OpenCode service or terminal started without the same value does not
load what is installed in" that directory. Dashpot does not know what a running
service was started with. If sessions are missing after you set or change the
variable, run `opencode service restart` from a shell that has the new value. If
you start OpenCode both with the variable and without it, run
`dashpot integrate opencode` once each way.

A relative path is refused, and `--status` says why: OpenCode's server loads no
plugin from a relative directory, and each OpenCode process resolves it from its
own working directory. Set an absolute path, with your home directory written
out unless your shell expands `~`.

Before Dashpot followed this variable, it always installed in the default
directory. If the variable names another directory, and you never start OpenCode
without it, remove the copy left there:

```bash
env -u OPENCODE_CONFIG_DIR dashpot integrate opencode --remove
```

### The Codex or Claude Code release on PATH

`dashpot integrate codex`, `dashpot integrate claude-code` and their `--status`
name the release of the `codex` or `claude` on PATH, on one line. It reads as
one of:

- **the last verified release**, the one Dashpot's
  [acceptance run](../README.md#harness-acceptance-runs) last passed on;
- **newer than the last verified release**, naming both. It is expected to work.
  If what Dashpot shows of its sessions is wrong or missing, that is a bug to
  [report](https://github.com/ned2/dashpot/issues);
- **older than the last verified release**, naming both. It may work, and is not
  checked. Update it if what Dashpot shows is wrong or missing;
- **none found**, when PATH has no such program;
- **unreadable**, with why: `--version` failed, did not answer within five
  seconds, or printed no release Dashpot can read.

A session that is already running may use another release than the one on PATH,
as after an update.

A Claude Code older than 2.1.335 also gets a warning while Dashpot's `Interrupt`
hook is registered, since it does not know that event: each interactive start
opens a Settings Warning, and no hook runs until you answer it
([measured at 2.1.317](spikes/claude-code-cut-short-turns-spike.md#a-release-that-does-not-know-interrupt);
Claude Code's changelog names 2.1.335). Update Claude Code to remove it.

None of these refuses the integration or changes the exit status. `dashpot
integrate --status` asks only the harnesses it reports in full, and a report
that ends because the hooks file cannot be read names no release. Asking runs
`codex --version` or `claude --version`. Codex is asked with a `CODEX_HOME` that
does not exist, for that one command, so that it does not write to yours
([ADR 0243](adr/0243-ask-each-harness-on-path-for-its-release.md)).

### Failed hook runs

When any of a harness's hook runs in this Repository failed in the last seven
days, `dashpot integrate <harness> --status` says so in one line, such as:

```text
3 Codex hook runs failed in this Repository in the last 7 days, the latest at 2026-12-30T09:14:02.518340Z (Stop, HookRecordError); to list them, run: dashpot events --harness codex --kind hook.outcome --errors-only --repository-only --since 7d
```

It gives how many failed, then the latest one's time in UTC, its hook event and
its class of error. A failed run never stops the session, but Dashpot may not
have what that hook reported, so a session can read wrong or be missing. The
line does not say why the runs failed: a state directory Dashpot cannot write
and a harness release that changed what it sends can each cause it. It does not
change the exit status, and it is printed even when the harness's hooks file
cannot be read. `dashpot integrate --status`, with no harness named, has no such
line for a harness that is not integrated.

The runs are read from the [Event Log](#event-log) of every Worktree of the
Repository. These are not counted:

- a run outside every configured checkout, since its record does not say which
  directory it ran in;
- a hook that recorded no outcome, because the harness stopped it at its timeout,
  it crashed, or the Event Log could not be written, as on a full disk;
- a run in an Event Log file or line that cannot be read, which `--status` does
  not mention and `dashpot events` reports.

While `event_level` is `off`, `--status` says nothing of failed runs, older ones
included.

### Codex's shell snapshots

Codex saves the environment each thread starts with to a file in
`$CODEX_HOME/shell_snapshots`, tokens included
([what that risks](#risks-in-each-harness)). `dashpot integrate codex --status`
warns, on one line for each, when files there that hold a credential:

- **can be read by other users of the machine**: the file lets everyone read
  it, and every directory above it lets everyone through. `chmod 700` the
  `shell_snapshots` directory, with the command the line gives;
- **could not have been written by any running Codex process seen here**: the
  file is older than every one of yours, as when a Codex process was killed.
  Codex removes such a file only when another thread writes a snapshot, and
  only once its own thread's conversation is missing or three days unchanged.
  To clear them yourself, close every Codex session, run `codex app-server
  daemon stop`, and delete the files that are still in the directory.

```text
2 Codex shell snapshots in /home/example/.codex/shell_snapshots hold GH_TOKEN (mode 0644, 0664), and other users of this machine can read them: run 'chmod 700 /home/example/.codex/shell_snapshots'; see "Risks in each harness": https://github.com/ned2/dashpot/blob/main/docs/installation.md#risks-in-each-harness
```

A credential is a variable that has a value and whose name contains `KEY`,
`SECRET` or `TOKEN`. The line gives names and file modes, never a value, and the
Event Log gets neither. Dashpot changes nothing, opens only a file that one of
the two conditions may apply to, and does not change the exit status. If a token
was exposed, replace it.

No warning is not proof that nothing is exposed. The check does not see:

- a credential under another name, such as `DATABASE_URL`;
- access given to a group, or by an access control list, so a file that a
  shared group can read gets no warning;
- a variable whose value is empty, which it passes over as holding nothing;
- a Codex that is not integrated, when `dashpot integrate --status` names no
  harness: it gets one line, and its snapshots are not checked;
- a file left behind that is newer than your oldest running Codex process, as
  after its thread was resumed on the same daemon.

The second warning can be wrong if a Codex in a container shares the directory:
its processes may not be seen, so check before you delete. **Could not tell**
says what was not checked, and why: a directory or file that cannot be read, a
file in a form Dashpot does not know, more than 1000 files, 4 MiB in one file or
64 MiB in all, or processes that cannot be listed, as inside a sandbox
([ADR 0261](adr/0261-warn-when-a-codex-shell-snapshot-exposes-a-credential.md)).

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
  for the harness, or for OpenCode its server plugin, `plugins/dashpot.js`,
  is installed.
  `--installed` refreshes such a harness even when a skill, agent, plugin, mod,
  hook name, timeout or `if` is behind, and installs a skill, agent, mod or
  hook event a new release adds.
- **Partial**, with some hooks missing, or a managed skill, agent, OpenCode
  terminal plugin or Claude Code mod left without any hook, is left unchanged
  and reported, naming `dashpot integrate <harness>` to complete it and
  `dashpot integrate <harness> --remove` to clear it.
- **Not integrated** gets one line. `--installed` never installs into a
  harness you have not integrated, even one on `PATH`.

Only hooks that are absent count as not integrated. Dashpot cannot tell where
the hooks file or plugin is there but is not valid or not a file, or where it or
the configuration directory is behind a link that leads to nothing or in a
directory you may not search. `--installed` then refuses that harness, still
refreshes the others, and exits non-zero, and `--status` says that the hooks
could not be read. Both name the path and the reason.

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
reports each integrated or partial harness in full, what it could not read of
one whose hooks cannot be read, a line for each one not integrated, and the
session record stores once. When two or more integrated harnesses have an
update available, its last line names `dashpot integrate --installed` to update
them together.

## Diagnose an installation

| Symptom | Check and next action |
| --- | --- |
| `dashpot` is not found | Run `uv tool list` and `uv tool update-shell`, then reopen the shell. |
| A different Dashpot version runs | Inspect `command -v dashpot` and `uv tool list`; select the intended tool installation before integrating. |
| Git is missing or an option is unsupported | Check `git --version`, install Git 2.39+, and ensure that version is on PATH. Content-based integration requires `merge-tree --write-tree`. |
| `INTEGRATED` is unknown, with `no temporary directory for a comparison merge` in the Diagnostics | Dashpot compares a Branch's content by a merge whose result it writes outside the Repository. The Diagnostic names each temporary location it tried and why it could not be used. Make `/tmp` writable, or set `TMPDIR` to an absolute path of a writable directory outside the Repository. Until then `worktree check` and a Cleanup preview say that they could not compare the content of a Branch with commits the Integration Branch does not reach, and give the same reason. Neither then offers to remove that Branch. |
| GitHub collection fails | Check `gh --version` and `gh auth status`, repository access, network connectivity, and the reported Diagnostic. Authentication failures remain distinct from an empty Issue collection, and name the credential source `gh` used and whether the credential was missing, could not be read, or was rejected. |
| GitHub observations go stale with a `github-rate-limit` Diagnostic | The account's hourly GraphQL allowance is spent. Close other dashboards or lengthen `github_refresh_seconds` (or `--github-refresh-seconds`), and wait for the reset; see [GitHub rate limits](github-rate-limits.md#staying-inside-the-limit). The dashboard sends no GitHub query until then and shows `github-rate-limit-paused` with the time it resumes; `r` tries once ([when the allowance runs out](github-rate-limits.md#when-the-allowance-runs-out)). |
| GitHub observations stopped refreshing, with `github-unattended-paused` in the Diagnostics | Nobody attended the dashboard for `unattended_seconds`, or every tmux client detached, so GitHub refreshes paused. Press any key to resume at once; lengthen `unattended_seconds` (or `--unattended-seconds`), or set it to 0, to pause later or only on detach; see [Machine-local settings](#machine-local-settings). |
| GitHub Issues or Pull Requests lag a change by up to a minute | GitHub queries refresh on their own period, 60 seconds by default, while Worktrees and Agent Sessions refresh every 15. Press `r`, or lower `github_refresh_seconds`; see [Machine-local settings](#machine-local-settings). |
| The repository is unconfigured | Run `dashpot init`, or `dashpot init --markdown issues`, and commit `.dashpot/config.json`. |
| Pull Requests are reported as `pull-requests-not-configured` | The Project's Issues are in Markdown and it names no GitHub repository for its Pull Requests. If they are on GitHub, [add `pullRequestSource`](../README.md#pull-requests-of-a-local-markdown-project). |
| A `github-pull-requests` Diagnostic says the repository `pullRequestSource` names no longer exists or cannot be seen | GitHub gives the same answer for both. Check that `gh auth status` names an account that can see the repository, and that `gh api repos/OWNER/NAME --jq .node_id` prints the `repositoryId` in `.dashpot/config.json`. |
| An Issue Source is unavailable | Inspect Diagnostics in the TUI or `dashpot --json`; a bad Markdown file fails the complete collection. |
| Sessions are missing or Issue opt-in is refused | Run `dashpot integrate <harness> --status` inside the session's Worktree; inspect hook approval, publisher path, skill version, and the confirmed Agent Session Identity. |
| The Sessions pane says `no integrated harness found` | Run `dashpot integrate <harness>` for each harness you use. If you have, the harness may run with another `CLAUDE_CONFIG_DIR`, `CODEX_HOME` or `OPENCODE_CONFIG_DIR` than the dashboard, which looks only where its own environment points. Its sessions are listed all the same once its hooks run. |
| `--status` reports the hooks installed, yet the harness's sessions are missing, while `CLAUDE_CONFIG_DIR`, `CODEX_HOME` or `OPENCODE_CONFIG_DIR` is set where the harness runs | `integrate` writes the configuration directory its own environment names. Run `dashpot integrate <harness>` and `--status` with the same variable the harness runs with: `--status` names the variable when it chose the directory, and shows the default directory when it did not. A running OpenCode service keeps the value it was started with ([where `OPENCODE_CONFIG_DIR` points](#where-opencode_config_dir-points)). |
| Claude Code sessions are missing, and `--status` says that `disableAllHooks` is true, or finds nothing wrong | Claude Code's [`disableAllHooks`](https://code.claude.com/docs/en/settings-reference#disableallhooks) turns off Dashpot's hooks and its mod. Remove it from the file `--status` names. Dashpot reads only the `settings.json` in the configuration directory. A project's `.claude/settings.json` or `.claude/settings.local.json`, `--settings` and an organization's managed settings [take precedence](https://code.claude.com/docs/en/settings#settings-precedence) and can also set it, so check those too. |
| Codex sessions are missing, and `--status` reports hooks not approved, changed since they were approved, or disabled in Codex | Codex skips those hooks, silently under `codex exec`. Open `/hooks` in Codex, approve or enable each of Dashpot's hooks, and run `dashpot integrate codex --status` again; see [Approve Codex's hooks](#approve-codexs-hooks). |
| `--status` reports hooks not loaded by Codex, or could not check whether they are approved | Fix the file Codex names, or remove `hooks = false` under `[features]` in its `config.toml`. A check that could not run says why: no `codex` on PATH, a release without the call, or a configuration directory Codex cannot write, as in some sandboxes; run `--status` outside the sandbox. |
| Every hook event fails after a Worktree was removed, or `--status` warns that the publisher lives in a linked Worktree | The hooks were bound to a publisher in that Worktree's `.venv`, which the Cleanup removed. Rerun `dashpot integrate <harness>` from the Repository's main working tree or from an installed tool environment; `integrate` refuses to bind a linked Worktree's publisher in the first place. |
| `--status` says that hook runs failed | Run the command the line gives. Each event names the hook event, the Agent Session where the payload did, and the class of error: an errno name such as `EACCES` points at the state directory. If they started when the harness updated, [report the break](https://github.com/ned2/dashpot/issues) with the release `--status` names; see [Failed hook runs](#failed-hook-runs). |
| The dashboard shows an `event-log-unavailable` Diagnostic | It could not write its [Event Log](#event-log); the work carries on and the events are dropped. Check that the checkout's `.dashpot/state/events/`, or the machine-local fallback, is writable and its disk is not full, or set `event_level = 'off'`. |
| The dashboard shows an `event-log-large` Diagnostic | Its checkout's Event Log holds more than 200 MB. Preview with `dashpot events remove --before DATE --dry-run` in the directory the Diagnostic names, then remove, or schedule removal; see [Remove old Event Log files](#remove-old-event-log-files). |
| A `work-session-elsewhere` Diagnostic names two Worktrees | The session's freshest current hook record places it at one Worktree while its Issue work is recorded at another, and no Live Relocation carried it. From inside that session at the Worktree where it now runs, run `dashpot work start` with the same Issue to switch the work there, or `dashpot work stop` to end it; see [Agent sessions](agent-sessions.md#issue-work-opt-in). |
| Session liveness is unknown | Read the Diagnostic, which names the reason: `isolated-namespace` means the session's Host Process was recorded in another PID namespace than Dashpot runs in, such as a devcontainer's, or that its hook could not see it; observe from the session's own namespace to settle it ([agent sessions](agent-sessions.md#agent-session-observation)). Unknown does not mean the Agent Session ended. |
| Claude Code opens a Settings Warning, `Unknown hook event "Interrupt" was ignored`, at each start | The release is older than 2.1.335, which added that event, and `dashpot integrate claude-code --status` warns of it; the last verified release is 2.1.358. No hook runs until the warning is answered. Continue keeps every other hook; updating Claude Code removes the warning. |
| A Claude Code session at a permission prompt reads running, or one that a goal keeps going or that works on a prompt you queued reads waiting | Run `dashpot integrate claude-code --status`: the mod must be installed, current, turned on and bound to a publisher that exists. It needs Claude Code 2.1.287 or later. A session started before the mod was installed loads it on `/reload-plugins`. `--safe-mode`, a directory you have not trusted, and an organization's settings that refuse mods or hooks all keep it from loading. |
| A Codex session a goal keeps going reads waiting | Run `dashpot integrate codex --status`: `PostModelRequest` must be registered and approved. Run `dashpot integrate codex` if it is missing, then approve it in `/hooks`. A goal turn also reads waiting until its first model response arrives. |
| OpenCode sessions are missing | Run `dashpot integrate opencode --status`. Its plugin must be installed, current and bound to an executable helper, with no second copy of it and no `OPENCODE_PURE`; then run `opencode reload`, or restart the OpenCode service, so that it loads the plugin. |
| `dashpot integrate opencode` is refused because the `opencode` on PATH is OpenCode 1.x | Dashpot observes OpenCode v2 only. Install OpenCode 2.x, check that `opencode --version` prints a release that starts `opencode v2.`, and run `dashpot integrate opencode` again. |
| A harness's sessions are missing or wrong after it updated | Run `dashpot integrate <harness> --status` and follow what it says to repair. It also names the release on PATH, and for OpenCode the shared service's, which can differ: after `opencode service stop`, which orphans every Agent Run on it, the next client starts it at its own release. A release newer than the last verified one is expected to work, so if the integration is in order, [report the break](https://github.com/ned2/dashpot/issues) with the release `--status` names. An older one is not checked: update it. |
| An OpenCode `dashpot work start` says the command runs in OpenCode v1 | The plugin's v1 entry marked the shell: OpenCode v1 is refused. Install OpenCode 2.x, run `dashpot integrate opencode`, and start a new session there. |
| An OpenCode `dashpot work start` is refused as having no supported agent session | Only a command OpenCode runs for a root session's model carries a claim; the refusal says when it ran in a shell the user started with the TUI's `!`, or in an OpenCode terminal, and when it carries OpenCode's variables without the plugin's mark, as on a server that has not loaded the plugin. A child session's command is refused as `delegated-session`. Check `dashpot integrate opencode --status`, run `opencode reload` if the server has not loaded the plugin, then ask the agent to run the command. |
| `Enter` on an OpenCode session says that no OpenCode terminal reports showing it | Bring the session up in an OpenCode terminal in the foreground of a tmux pane. If one shows it already, run `dashpot integrate opencode --status`: the terminal plugin must be installed and current, with no `OPENCODE_PURE`. Close and reopen a terminal that has not loaded it. |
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
JSON, and user configuration remain compatible, except what is called experimental; a breaking change requires a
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

# Dashpot

_Useful damping for agent-assisted projects._

A terminal dashboard for agent-assisted projects that brings your Issues, Pull
Requests, Branches, Worktrees, and live Codex, Claude Code, and OpenCode Agent
Sessions together in one view. Issues can come from GitHub or from Local Issue
Markdown in the repository. Dashpot makes the small but important project-management
pause visible before another prompt or agent adds more motion.

Like its [mechanical namesake](https://en.wikipedia.org/wiki/Dashpot), Dashpot is
intended to reduce oscillation without stopping progress. Observation never
mutates: the view, every refresh, and `dashpot --json` never assign or edit
Issues, change the Git Repository, or control agent sessions. Dashpot's named
management commands — `init`, `integrate`, `work start`, `work relocate`,
`work stop`, `work forget-subagents`, `work assign`, `work unassign`,
`branch delete`, `worktree create`, `worktree remove`,
`events remove`, `trust add`, and `trust remove` — and its three mutating keys — `f`, which fetches Git remotes, `x`, which deletes a Branch or
removes a Worktree, and `X`, which removes a Project's finished Worktrees — mutate only what their name says, on explicit invocation,
and report what they changed
([ADR 0008](docs/adr/0008-let-management-commands-mutate-on-explicit-invocation.md),
[ADR 0014](docs/adr/0014-fetch-remotes-on-explicit-key-press.md)). A Cleanup
goes one step further: it deletes only the targets a person selected from a
read-only preview and confirmed
([ADR 0019](docs/adr/0019-remove-branches-and-worktrees-on-explicit-confirmation.md)).

> [!NOTE]
> Dashpot 0.1.0, for Linux only, is being prepared as its first alpha release.
> Publication and real-host acceptance are tracked in
> [#5](https://github.com/ned2/dashpot/issues/5).
> The [release policy](docs/adr/0034-publish-an-alpha-with-patch-compatible-interfaces.md)
> preserves documented interfaces within 0.1.x, except those called experimental.

## What it observes

Everything below is read, never changed: observation's only writes are
Dashpot's own ignored runtime state, such as
pruning the hook record of a session that has ended, and a short-lived directory
in the system's temporary location for the merges that tell whether a Branch's
work has landed.

- Projects with either GitHub Issues or Dashpot's Local Issue Markdown
- GitHub Pull Requests across their lifecycle, including review, checks, and mergeability
- git Branches, Remote-Tracking Branches, worktrees, HEAD, and dirty state
- Codex and Claude Code lifecycle records published through opt-in hooks, and
  OpenCode's through an opt-in plugin
- source freshness, failures, and last-good state
- durable Agent Run bindings through opaque Issue Identity
- how a checkout's Python code fits together, when asked: which file imports which, what
  uses a function and what it uses, and which functions a Worktree changed. This
  [Code Map](docs/installation.md#explore-a-checkouts-code) is experimental

Each source remains independent in the read model. A failed Pull Request
refresh, for example, retains its last good collection without degrading a
healthy Issue Source or hiding repository facts. A Local Issue Markdown
Project reports Pull Requests as not configured rather than inferring a host
from its Git remotes, unless it [names their GitHub repository](#pull-requests-of-a-local-markdown-project).

## Supported harnesses

Dashpot observes Agent Sessions of three coding-agent harnesses, on Linux. You
do not need the exact release named here:

- **The last verified release** is the one the harness's
  [acceptance run](#harness-acceptance-runs) last passed on.
- **A newer release is expected to work.** If one breaks something, that is a
  bug: please [report it](https://github.com/ned2/dashpot/issues). The newest
  releases are checked about every two weeks.
- **An older release may work**, and is not checked.

`dashpot integrate <harness>` and its `--status` say which release you have and
whether it is newer or older than the last verified one
([ADR 0245](docs/adr/0245-expect-newer-harness-releases-to-work.md)).

| Harness | Observed through | Last verified release | Exceptions |
| --- | --- | --- | --- |
| [Codex](docs/agent-sessions.md#codex-hosting-modes) | Lifecycle hooks | `codex-cli` 0.180.0 | `dashpot preflight codex`, an optional check, passes only on this release ([details](docs/installation.md#check-a-codex-arc-launch-profile)) |
| [Claude Code](docs/agent-sessions.md#claude-code-hosting-modes) | Lifecycle hooks | 2.1.358 | Below 2.1.335, a warning: no hook runs until you answer a prompt at each start ([details](docs/installation.md#the-codex-or-claude-code-release-on-path)) |
| [OpenCode](docs/agent-sessions.md#opencode-hosting-modes) | A plugin | 2.7.0 | 1.x is refused; a major release after 2 is warned about and not observed ([details](docs/installation.md#observe-agent-sessions)) |

Install a harness's integration with `dashpot integrate codex`,
`dashpot integrate claude-code`, or `dashpot integrate opencode`, or several
at once, and refresh every integrated one after an upgrade with `dashpot
integrate --installed`; see
[Agent session observation](#agent-session-observation).

## Installation

New to Dashpot? [Get started](docs/getting-started.md) goes from installing it to
seeing your own Agent Session work on an Issue.

Once the first release is published, install Dashpot in an isolated tool environment:

```bash
uv tool install --python 3.14 dashpot
```

The first release supports Linux x86-64 only, with CPython 3.13–3.14, Git 2.39+,
and gh 2.100.0+ for GitHub-backed Projects. macOS on Apple Silicon is planned
for a later release, once its
[acceptance checklist](docs/releasing.md#macos-acceptance) passes
([ADR 0240](docs/adr/0240-support-only-linux-in-the-first-release.md)). See
[installation and support](docs/installation.md) for current host-validation
status, candidate installation before publication, PATH setup, harness setup,
diagnosis, upgrades, and uninstall instructions.

For a repository with a GitHub `origin`, authenticate `gh`, run `dashpot init`,
commit `.dashpot/config.json`, then run `dashpot`. For a Project
without GitHub, create an `issues` directory and use `dashpot init --markdown
issues`; that source uses the [Local Issue Markdown grammar](conformance/issue/local-markdown.md).
No Agent Session appears until you run `dashpot integrate <harness>` for the
[harness](#supported-harnesses) you use.

### GitHub authentication

A GitHub-backed Project requires an authenticated GitHub CLI. Dashpot keeps
no credential of its own: it asks GitHub every question through `gh`, as
whichever account `gh auth status` reports. Run `gh auth login` before
`dashpot init`. The account must be able to read the repository, its Issues
and its Pull Requests. A Project whose Issue Source is Local Issues needs
neither `gh` nor a login. A `GH_TOKEN` that a directory-scoped mechanism such
as a direnv `.envrc` supplies in the main checkout may not reach a linked
Worktree, or an agent's commands there:
[Credentials in a linked Worktree](docs/installation.md#credentials-in-a-linked-worktree)
compares the ways to supply a credential and says what each harness's commands
receive.

GitHub's rate limit constrains how Dashpot can be used. Nearly every query
Dashpot sends is GraphQL, and a personal account gets 5,000 GraphQL points an
hour whatever its plan. That allowance is shared by every tool acting as the
same user, including `gh` run by agents. An open dashboard spends points on
every automatic refresh of its GitHub queries, once a minute by default, so
several dashboards at once or a short `--github-refresh-seconds` can exhaust
the hour, leaving GitHub observations stale until it resets. [GitHub rate limits](docs/github-rate-limits.md) gives the
limits for each authentication method, how Dashpot spends them, and how to
stay inside them.

## Usage

Open the TUI for a Project — Dashpot observes exactly one Project per run:

```bash
cd /path/to/configured/project
dashpot

dashpot --workspace personal=/path/to/project
dashpot --workspace personal=/path/first-clone \
  --workspace personal=/path/second-clone
```

Without arguments, Dashpot observes the current directory when it contains
`.dashpot/config.json`. Outside a configured Project it loads explicit Repository
Anchors from Dashpot's `~/.config/dashpot/workspaces.json`
(`$XDG_CONFIG_HOME/dashpot/workspaces.json` when that variable, with `~`
expanded, is an absolute path). Where Git cannot say whether the directory is in
a Repository, because it is missing, timed out or refuses the checkout, Dashpot
reports that instead
([ADR 0286](docs/adr/0286-tell-a-git-failure-from-no-repository-by-the-files-git-searched.md)).
Explicit `--workspace` arguments each name one
anchor and take precedence; repeat the same Workspace name to include
independent clones of the same Project. Anchors that resolve to more than one
Project are refused with a message naming them
(see [ADR 0004](docs/adr/0004-observe-one-project-per-run.md)). Use `--config`
to select a different Workspace inventory.

Two Refresh Periods pace automatic refresh
([ADR 0056](docs/adr/0056-refresh-github-queries-on-their-own-period.md)).
Local observation (Worktrees, Branches, Agent Sessions, and a Local Markdown
Issue Source) refreshes every 15 seconds, set by `--refresh-seconds`. GitHub queries
(both pages, Project Totals and bound Issues) refresh every 60 seconds, set by
`--github-refresh-seconds`. Each query follows its own source, so a Local
Markdown Project with Pull Requests on GitHub refreshes its Issues on the first
period and its Pull Requests on the second. Each can also be set in the
[machine-local settings](docs/installation.md#machine-local-settings) as
`refresh_seconds` and `github_refresh_seconds`. A flag overrides its setting,
and zero disables that period's automatic refresh; `r` refreshes both at once.
GitHub refreshes pause while nobody attends the dashboard: when every tmux
client has detached from its session, or after two hours without a key or
mouse event, set by `--unattended-seconds` or `unattended_seconds`, where zero
disables the idle pause. Any key resumes them at once
([ADR 0068](docs/adr/0068-pause-github-queries-while-the-dashboard-is-unattended.md)).
`--timeout` bounds every external `git` and `gh` command (default 10
seconds); a named mutation's Git commands — a Remote Fetch, a confirmed
Cleanup, `worktree create`'s `git worktree add` — get at least five minutes
([ADR 0014](docs/adr/0014-fetch-remotes-on-explicit-key-press.md)).
A command without the option, such as `work stop`, gives each Git command five
seconds or less.
Dashpot never kills a `gh` that outlives it, which may be
[renewing your login](docs/installation.md#a-github-login-that-expires).
`--state-dir` overrides where session records land outside a
configured Project (the flag form of `DASHPOT_STATE_DIR`), and `--version`
prints the installed version. `dashpot --help` describes every command and
option, and each command has its own `--help`; an option belongs to the
command it follows, so the timeout for `init` is given as `dashpot init
--timeout 5`, not before `init`. Every command failure — invalid input, a
startup error, or a refused operation — is a one-line `dashpot: ...`
diagnostic on stderr and exit code 2, with no traceback. Beside observation,
the management commands `init`, `integrate`, `work start` / `relocate` /
`stop` / `forget-subagents` / `assign` / `unassign`, `worktree create` /
`remove`, `branch delete`, `events remove`, and `trust add` / `remove`, and the
read-only commands `work show`, `issue show`, `worktree check`, `events`, `trust list`,
and `map`, are documented in
[Project configuration](#project-configuration),
[Agent session observation](docs/agent-sessions.md#agent-session-observation),
[Issue work opt-in](docs/agent-sessions.md#issue-work-opt-in),
[Issue Worktrees](#issue-worktrees),
[the Event Log](docs/installation.md#read-the-event-log), and
[Explore a checkout's code](docs/installation.md#explore-a-checkouts-code).

### Keys

These are the built-in keys. You can
[give an action another key](docs/installation.md#change-the-dashboards-keys);
the Footer, `?` and the Legend always show the keys in effect, and
`dashpot --default-keys` opens the dashboard with the built-in ones.

| Key | Action |
|---|---|
| `1` / `2` / `3` | Switch directly between Dashboard, Issues & Pull Requests and the experimental [Code Map](docs/installation.md#explore-the-code-in-the-dashboard), which has [keys of its own](docs/installation.md#move-over-the-imports); the complete labels in the top status bar are clickable too |
| `Ctrl+Shift+Left` / `Ctrl+Shift+Right` | Move to the previous or next Peer Screen, wrapping at either end; these global shortcuts remain active while editing a query |
| `r` | Restart both submitted queries from page one, refresh Project Totals, relevant Issue identities and local observations. On Code Map, read only the map again |
| `Enter` in Worktrees | Open the selected Worktree in a new tmux pane or through the configured launcher |
| `y` in Worktrees | Send the full Worktree path to the terminal clipboard |
| `Enter` in Sessions | Show the tmux pane running the selected session, or say why it cannot be shown ([what it needs](docs/installation.md#show-a-sessions-tmux-pane)) |
| `y` in Sessions | On an Orphaned Agent Run, send the command that resumes its session to the terminal clipboard |
| `d` in Sessions or Worktrees | Review everything changed on the row's Worktree since it left the Integration Branch, in [hunk](https://hunk.dev) in a new tmux window or through the configured command ([what it needs](docs/installation.md#review-a-worktrees-changes)) |
| `m` in Sessions or Worktrees | Show what changed in the row's Worktree since it left the Integration Branch, as functions by file, on Code Map ([what it lists](docs/installation.md#see-what-changed-in-a-worktree)) |
| `f` on Dashboard | Fetch and prune the Git remotes of the Repository Anchor behind the Branches pane; also available inside both Cleanup dialogs |
| `x` on Dashboard | Preview removing the highlighted Worktree or deleting the highlighted Branch, then confirm; `Escape` cancels. Optional additional targets start unchecked ([ADR 0036](docs/adr/0036-keep-cleanup-subjects-fixed-and-fetch-in-previews.md)) |
| `X` in Worktrees | List the finished Worktrees of the row's Project, all ticked, and remove those left ticked after one confirmation ([below](#remove-finished-worktrees-together)) |
| `Tab` / `Shift+Tab` | Cycle through only the active peer's tables: Sessions → Worktrees → Branches, or Pull Requests → Issues |
| `/` on Issues & Pull Requests | Focus the active query pane's search, or the Issue search where that pane has nothing to search |
| `o` on Issues & Pull Requests | Cycle the focused query pane's lifecycle — open, Ready (Issues only), closed, and all records (the selector beside its search does the same) |
| `n` / `p` on Issues & Pull Requests | Move the focused query pane to its next or previous retained page |
| `g` on Issues & Pull Requests | Restart the focused query pane from its first page |
| `c` with Issues focused | Open the column editor: toggle the other Issue columns and reorder them with `Ctrl+Up` / `Ctrl+Down`; `Escape` cancels |
| Arrow keys | Move or scroll the focused list; `Down` at the last row and `Up` at the first row cycle within the active peer; the newly focused pane's cursor is where it was last left |
| Arrow keys in a removal dialog (`x` or `X`) | `Up` and `Down` move between the tick boxes, then `Down` from the last one goes to **Cancel** and `Up` from a button goes back; `Left` and `Right` move between the buttons. With no tick box to move to, `Up` and `Down` scroll the text and `Left` or `Right` goes to **Cancel** |
| `Enter` | On an Issue, read it full-screen (`Escape` returns); opens a Worktree only from the Worktrees pane, shows a session's tmux pane only from the Sessions pane, and is unbound on Pull Requests |
| `?` | Explain the screen you are on: its keys, then each of its columns with the Glyphs in it, then what every screen shares; `?` or `Escape` closes, `End` and `Home` scroll. On Code Map, open [all there is to know of the map](docs/installation.md#read-what-a-map-says-of-itself) instead. The command palette (`Ctrl+P`) has the Legend, which explains every screen at once. Resting the mouse on any column header shows the same description as a tooltip |
| `e` on a Peer Screen | Open the full-screen Runtime screen on its Events tab: this dashboard's last hour of Runtime Events at every level, newest last, with every field of the selected event beside the table (below it under 90 columns). Source switches to the Event Log files of one Project's Repository, for today and yesterday, 7 days or all, where the newest 2,000 matching events are shown; changed files are read again as the dashboard refreshes, and `r` reads them all again. Show, Kind, Program, Period and Errors-only filters last until the dashboard exits, as the Source does, and `c` clears them; the table follows new events until you move back through it, and `End` follows again. The command palette (`Ctrl+P`) offers it as Runtime Events ([design](docs/observability-design.md#reading)) |
| `s` on a Peer Screen | Open the Runtime screen on its Stats tab: the GitHub allowance and the points each operation spent, refresh health by trigger and by key, commands by program, and this dashboard's version, uptime, memory and Event Log, computed from its last hour of Runtime Events and updated while open; the palette offers it as Runtime Stats. The arrow keys move through its rows, and `Enter` or a click on a row ending in `→` opens the Events tab on the events it counts. Inside the screen `e` and `s` switch tabs, `l` changes the Event Level for this run only, and `Escape` alone closes it |
| `q` | Quit |

Dashboard is the default peer. Its Sessions, Worktrees and Branches panes are
separate from the Pull Requests and Issues query peer. Each long-lived peer
keeps its focused control, row cursors, scroll positions, lifecycle choices,
submitted queries and unsubmitted search text while the other is active; a
pane's first entry starts at its first row. Passive refreshes preserve selected
row identity. Issue Detail, Legend, Runtime, Cleanup and what `?` opens cover their
originating peer, and `Escape` returns there; all Peer Screen keys, `e` and `s`
included, are inactive on those temporary screens. Code Map, the third peer, keeps the
map as it was left, and no refresh changes it. `1`, `2` and `3` insert text normally while an editable input has focus;
`Ctrl+Shift+Left` and `Ctrl+Shift+Right` remain global screen navigation there
rather than selecting query text by words.

The shared status bar shows exactly `Open PRs: N | Open Issues: N` from Project
Totals. `-` means a total is unavailable. `◆` means every displayed number is
fresh and `◇` means at least one is retained and stale; no freshness mark is
shown when neither total is numeric. The aggregate Glyph follows one final `|`,
and both states use a muted neutral colour so freshness remains available
without competing with signal-bearing Glyphs. At compact widths the summary
wraps below the complete peer labels. One blank terminal row separates the
status bar from the first content pane and separates each later pane from its
predecessor.

Dashboard panes grow toward their complete inventories when terminal height is
available. A small or empty pane keeps only the height it needs and donates the
rest; when the inventories cannot all fit, panes with remaining rows share the
live height and scroll independently. Pull Requests remains bounded to eight
content lines so the Issues table keeps its minimum height.

Cleanup previews open with the subject's name — hover it for the Worktree's
full path, or the Repository Anchor's for a Branch — and how long ago the Repository
was last fetched, with the exact fetch time as its tooltip. A fetch in any of its
Worktrees counts. One that could not reach its remote does not, and can leave the
time unknown, which the preview then says. Each target's
availability sits in a right-hand gutter, and its reasons and consequences wrap
beside it; its **Details** list its path or ref, commit, and each blocker with
its suggested next command. Recovery commands stay with the command-line
report. The concrete primary target shows without a redundant checkbox, and the
Worktree's Branches follow under **Also remove**. When nothing can be deleted,
the preview says so above its targets.
Removing a Worktree is finishing its work, so its attached local Branch starts
selected, as does the same Branch at the remote a plain `git push` reaches when
it is integrated and at the local Branch's tip; untick either to retain it.
Ignored paths and their contents are listed rather than acknowledged. The
confirm button always reads `Remove Worktree` or `Delete Branch`; a callout at
the end of the preview states exactly what confirming removes and deletes.
Occupied, dirty, locked, protected, and otherwise blocked Worktrees remain
unavailable, and hold their Branches unavailable with them. That includes
every Worktree of a Repository while an Agent Session in it lists a
live sub-agent, even after that session ended, since Dashpot cannot tell which Worktree a sub-agent works in
([sub-agents and Worktree Cleanup](docs/agent-sessions.md#sub-agents-and-worktree-cleanup)),
unless a person asks and the Worktree is finished (below),
a Worktree with a process running inside it
([processes inside a Worktree](docs/agent-sessions.md#processes-inside-a-worktree)),
and one that holds another registered Worktree
([ADR 0125](docs/adr/0125-block-removing-a-worktree-that-holds-another-worktree.md)).
When listed sub-agents are all that would hold a Worktree whose Branch's own
Pull Request has merged at its tip, and Git finds the work on the Integration
Branch, the Worktree is a Finished Worktree: the dialog offers it, names the
Pull Request, and warns of the sub-agents. Dashpot asks GitHub for that Pull
Request when the preview opens and once more before removing anything. A
sub-agent that starts or stops meanwhile does not make the preview stale, and a
dashboard an agent started keeps the block
([a Finished Worktree](docs/agent-sessions.md#a-finished-worktree),
[ADR 0213](docs/adr/0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md)).
When they hold any other Worktree, the dialog names each
session and its count of sub-agents beside an unticked toggle, "I have
checked that none of these sub-agents works in this Worktree"; ticking it is
a person's Sub-agent Override, and frees the Worktree, and the Branch held
only by it, to be confirmed
([ADR 0112](docs/adr/0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md)).
A Branch blocked as unintegrated against a Remote-Tracking Branch says that
`f` checks again if the work has since merged
([ADR 0054](docs/adr/0054-finish-a-worktree-with-its-branch-by-default.md)).

For a Branch row, the local Branch is primary when present, otherwise the sole
remote Branch. A remote-only row with several remotes, or a blocked local Branch
with an available remote target, keeps explicit concrete choices. Nothing
starts selected beyond the primary there: that pane is a general Branch editor.

Press `f` in either dialog to fetch and prune without leaving it. The dialog
shows progress and per-remote outcomes. The fetch timestamp is the Repository's
and verifies no single remote; failed remotes retain last-known facts. Confirmation waits for fresh Git
observation and re-inspection of the same subject. Unchanged optional targets
keep your choice; changed or new targets are unchecked, even one a first
preview would have selected. A missing primary never becomes another Branch
implicitly.

A message on the dashboard says what a successful Cleanup removed. It goes when
the next removal dialog opens, by `x` or `X`; a warning or an error does not.
While a removal dialog is open, messages show at the top of the screen, clear of
its buttons.

Fetch completion after cancellation only updates observation. Confirmed Cleanup
and Remote Fetch remain mutually exclusive for a Project; every deletion still
re-inspects and requires the ordinary explicit confirmation.

#### Remove finished Worktrees together

In the Worktrees pane, `⚑` marks a row that looks finished, and the pane's
title counts them. The mark uses only what the dashboard already observes: a
clean linked Worktree with no session, no assigned Worker and no Worktree
inside it, whose Branch was pushed and is on the Integration Branch. It asks
GitHub nothing and changes nothing, so it is a hint and can be wrong either way.

`X` checks each linked Worktree of the row's Project against every condition of
[a Finished Worktree](docs/agent-sessions.md#a-finished-worktree), the merged
Pull Request included, and lists those that pass. For each it shows the
Branches and the ignored content that go with it, chosen as for a single
Worktree. All start ticked: `Space` unticks one, `a` ticks all or none, and
**Remove Worktrees** confirms once for those left ticked. **Not listed** names
every other linked Worktree and why it is not there. When GitHub cannot be
asked, the list says so in place of the Worktrees it could not check. A
Worktree whose merge is not fetched yet is counted: close the list, press `f`,
and press `X` again.

Each Worktree is checked again just before its own removal. One that changed
since the list is skipped, and the others go on. The result says what happened
to each. `Escape` during the removals stops after the Worktree in progress and
leaves the rest in place. If you quit meanwhile, Dashpot finishes that Worktree
and then prints the result in the terminal.

There is no command for this, and a dashboard an agent may have started lists
nothing. The list of a Local Markdown Project is empty unless it
[names the GitHub repository of its Pull Requests](#pull-requests-of-a-local-markdown-project)
([ADR 0214](docs/adr/0214-remove-finished-worktrees-together-after-one-confirmation.md)).

Both source queries submit on `Enter`; typing leaves the submitted query intact.
Lifecycle changes use the submitted expression and start at page one. GitHub
Projects use GitHub advanced syntax for both Issues and Pull Requests; Markdown
Projects retain local whitespace/quoted text matching. Both default to Open.
Choose All when lifecycle belongs to the raw expression. Clearing search submits
the default source query, without restoring a background inventory.

The Issue lifecycle selector also offers Ready: the open Issues none of whose
blockers is still open, so they can be picked up now. A GitHub Project asks
GitHub for `is:open -is:blocked`, which counts only open blockers; a Markdown
Project judges each blocker against its own Issues. There a blocker counts when
either Issue's file names it, under `blockedBy` or `blocking`, and one that is
not among the Project's Issues counts as open, so an Issue is never shown Ready
on a guess.

`n` requests Next, `p` returns to Previous, and `g` restarts the focused query
pane from page one. Eight accepted pages are retained; an evicted Previous is
unavailable and requires restart. The page displays its own observation time. The count separates
rows shown from all matching results; `Open N · Closed M` always reports Project-wide
totals, independently of search, lifecycle selection and page, with unavailability
or stale status when appropriate. GitHub exposes only the first 1,000 search results:
a query with 2,400 matches can show its first 50, and the final accessible page
explains the provider limit and invites a narrower query.

GitHub column sorts are enabled only for exact source equivalents: `CREATED`
maps to `sort:created-asc/desc`, `LAST ACTION` to `sort:updated-asc/desc`, and
`COMMENTS` to `sort:comments-asc/desc`. A submitted `sort:` owns ordering and disables
competing header sorts. Other GitHub header sorts are unavailable. Markdown sorts
its complete local query result before pagination, by any sortable column but
`COMMENTS`, a fact Local Issues do not keep. It defaults to latest action and
retains local `sort:created` / `sort:updated` qualifiers.

Sessions, Worktrees, Branches, and Issues share a fixed first `◈` column:
`▲` asking a person for permission (OpenCode and Claude Code), `●` running, `◐` waiting,
and `○` unknown. It stays visible when scrolling horizontally. Worktrees and
Branches summarize the liveliest located Agent Session and show the total in
the next `SESSIONS` column (`-` when none).
Issues summarizes explicitly bound Agent Runs and assigned Workers, without a
count. An empty aggregate has a blank Glyph. The Issue column editor always keeps
agent activity first and preserves the order of your other choices.

In Sessions, each Worker that a Lead assigned with `dashpot work assign` has a
row under its Lead until the assignment ends. The row shows the Worker's Issue
and its Pull Request, what the Lead's hooks report of the Worker, and after `⇢`
the Worktree the Lead declared for it. The title counts Workers apart from
sessions, with how many wait for you, and how many might with nothing to say so.
`asks ?` marks a Worker whose harness does not say which Worker asks; only
OpenCode does. A Worker's row is no session, so it offers no keys and relates to
no other row.

While Sessions, Worktrees, or Branches has keyboard focus on Dashboard, the row
under its cursor emphasizes direct relationships in the other Dashboard panes:
a related row lights its `◈` agent-activity cell and bolds its identifying
cells (HARNESS and TARGET for Sessions, PATH for Worktrees, BRANCH for
Branches), and the rest of the row keeps its own background.
Sessions emphasizes its observed Worktree and Branch. Worktrees emphasizes its
located Sessions and checked-out Branch. Branches emphasizes its Worktrees and
directly associated Sessions. Worktree–Branch topology also works
without Sessions; shared locations never recursively add unrelated Sessions.

Arrow keys and mouse selection update this cue. Entering or re-entering a pane
re-emphasizes from the row its cursor stayed on; refresh preserves a surviving
cursor key.
Controls, the query peer, and temporary screens clear Dashboard emphasis.
Issues and Pull Requests are never sources or destinations. Other cursors,
filters, pagination, scroll positions, activity Glyphs, and counts stay
unchanged. Selection performs no observation or mutation. Paths and Branch
names are scoped to Project Identity; associations use accepted Agent Run
membership.
Distinct native Agent Session identities remain separate even on a shared
backend. Issue Hints and process identities do not establish relationships.

The Issue table's columns are `◈` (agent activity), `◉`
(Issue state), both unsortable, then `#`, `TITLE`, `WAITING ON`,
`PRIORITY`, `LABELS`, `PROJECT`, `ASSIGNEES`, `AUTHOR`, `MILESTONE`, `TYPE`,
`COMMENTS`, `CREATED`, and `LAST ACTION`. Clicking a sortable column's
header sorts by it, and clicking it again reverses the sort. `TITLE` keeps the first 70
characters of a title and clips the rest with an ellipsis, so the default
columns fit at a glance; the Issue view shows the whole title. `PRIORITY` is read from a
recognized priority label (`priority/p0` … `priority/p3`, or `critical`,
`high`, `medium`, `low`) and shown as a `P0`–`P3` chip in that label's colour;
the label leaves `LABELS` so it is not rendered twice. The column is
conditional: it appears only while some Issue in the table carries such a
label, an Issue without one shows nothing there, and a table with none omits
the column rather than invent a default, so an Issue Source that does not use
priority labels pays no width for it.

`WAITING ON` lists an open Issue's Open Blockers by number — `#12 #15`, the
first three and then `+2` for the rest — naming a blocker in another
Repository by its whole Reference. It is blank for a Ready Issue and for a
closed one, and like `PRIORITY` it appears only while some listed Issue waits.
An open Issue that waits is also dimmed, so the Ready rows stand out; the
column, not the colour, is what says it waits. The column is not sortable,
because no Issue Source orders by it.

`COMMENTS`, and the Issue view's `Comments` and `Linked Pull Requests`, read
`not kept` for a Local Issue, whose file has no such fact. In those places
`not fetched` and `unavailable` are said only of a GitHub Issue, whose facts did
not arrive.
The Issue view of a Local Issue also names, under `Blocked by`, an Open Blocker
that only the blocking Issue's file names.

The `PULL REQUESTS` pane defaults to open Pull Requests of a GitHub-backed
Project, in provider search order. Its lifecycle selector offers `Open`, `Closed`,
and `All`; Open includes drafts and non-drafts, while Closed includes merged
Pull Requests and those closed without merging.

Enter a GitHub Pull Request query in its search box and press `Enter` to
submit it. Use `draft:true` for drafts or `draft:false` for non-drafts; there
is no separate draft selector. Queries run through GitHub's advanced search
within this Project's configured repository, using the signed-in `gh` account.
GitHub evaluates the operators, including labels, assignees, review requests,
comments, dates and numeric ranges, `@me`, negation, Boolean `AND` / `OR`,
parentheses, and `sort:`. For example:

```text
(label:bug OR label:regression) draft:false comments:>2 sort:updated-desc
```

See [GitHub's qualifier reference](https://docs.github.com/en/search-github/searching-on-github/searching-issues-and-pull-requests)
and the [search research](docs/research/github-pull-request-search-research.md) for the
operator inventory. GitHub's permissions, indexing, query limits, and search
ordering apply. Scope qualifiers can narrow this Project's results; they do
not expand the pane to other repositories. Lifecycle filtering happens at the
source before pagination. Project-wide counters do not change with the query.
A failed refresh retains last-good rows only for the same verified page request;
a failed navigation leaves the previous page available with the error and restart
guidance. Periodic refresh repeats the displayed page and independently refreshes
totals and relevant bound/selected Issues, on the GitHub period for a GitHub
source; a change in which Issues are bound resolves as soon as the Agent Runs
that show it are observed.

The columns are `STATE`, `#`, `TITLE`, `HEAD`, `BASE`, `AUTHOR`, `REVIEW`,
`CHECKS`, `MERGE`, and `UPDATED`. The state uses the same `■` character as
Issues, with GitHub's foreground colours: green for open, grey for draft, red
for closed without merging, and purple for merged. State labels remain visible,
including closed drafts. Mergeability is not applicable after closure. The
`?` key and the header tooltips explain every column and its Glyphs, and long
content scrolls horizontally.

Complete history is collected only by explicit `--json` / `--compact-json`
Workspace Snapshot export, using repository pagination under a Refresh Budget.
No partial export is placed in complete inventory fields. The existing wire
contract retains all Issue Profiles and Pull Request lifecycle distinctions.

Paged CLI queries share the dashboard's source semantics:

```bash
dashpot issue list --query 'label:bug' --state open --page-size 50
dashpot pr list --query 'draft:true' --state open --page-size 50
dashpot issue list --query 'is:closed OR author:@me' --state all --compact-json
dashpot issue list --state ready
```

`--state ready` lists Ready Issues; a Pull Request list has no Ready state. Each
Issue's auxiliary facts carry its `openBlockers`, each with its identity and,
when known, its Reference and number; the field is `null` when the blockers
were not observed, which is not the same as an empty list.

Use `--cursor` with the same query, lifecycle and page size to continue. Page sizes
range from 1 to 100, default 50. Each document contains `page` and the Project-wide
`totals` the same request counted; pages expose request/context, complete
records, auxiliary facts, counts, continuation, limit, status, attempt time,
last-good time and Diagnostics.
`more`, `end`, `provider-limit` and `unavailable` distinguish continuation outcomes.
These commands never exhaust pages implicitly. Valid observation documents return
exit zero, including unavailable or provider-limited observations; inspect status.
Invalid arguments or malformed/mismatched/expired continuation return stderr and
exit 2, without a success document. Authentication/network failure is unavailability,
not proof of token mismatch. Markdown file edits, renames, insertion or deletion
expire continuation and require restart. `issue show` still resolves one complete
Issue Profile by Issue Hint.

A Workspace inventory stores named groupings of anchor paths for one Project —
independent clones, never discovered or persisted worktree paths:

```json
{
  "workspaces": [
    {
      "name": "personal",
      "anchors": [
        "/home/me/projects/dashpot",
        "/home/me/independent-clones/dashpot"
      ]
    }
  ]
}
```

Relative anchor paths are resolved relative to the inventory file. Every anchor
is validated independently, and clones with the same Project Identity and
Repository Identity are presented as one Project. Anchor order is significant:
the first valid anchor for a Project supplies its display label and is the
checkout through which Issues and Pull Requests are collected. Local Issues are
read from [that Repository's main working tree](docs/installation.md#how-a-local-markdown-project-differs).

On every refresh, Dashpot asks Git for the main and linked worktrees reachable
from every configured anchor. These runtime Observation Targets are deduplicated
by path and report branch or detached state, HEAD, dirty state, availability,
elapsed time, and target-specific diagnostics. Locked, prunable, missing, and
inaccessible targets remain visible without degrading the Project's Issue
Source. A Worktree locked by a running process is a coding agent working in
it, which is the steady state and is reported as nothing at all; the lock is
diagnosed once the process it names has exited, because that lock outlives its
session and keeps the Worktree from being pruned. Target inventory is never persisted, and Project-level Issues are still
collected exactly once, through that first anchor.

In a Repository made with `git init --separate-git-dir`, Git lists the Git
directory in place of the main checkout and does not record where that checkout
is. Dashpot shows the checkout as the main Worktree when it is an anchor.
Otherwise the Git directory stays listed as unavailable, with a Diagnostic that
says how to name the checkout
([ADR 0233](docs/adr/0233-name-the-checkout-of-a-separate-git-directory-only-from-a-path-dashpot-is-given.md)).
Until it is named, Dashpot removes no linked Worktree of that Repository
([ADR 0235](docs/adr/0235-refuse-a-worktree-removal-while-the-main-checkout-is-unknown.md)).

The same collector has a headless JSON interface:

```bash
dashpot --workspace my-project=/path/to/project --json
```

The TUI uses each Project's mutable display label. Headless snapshots also
include its durable `projectId` and `repositoryId`, along with Workspace names
and Repository Anchors, so automation and diagnostics do not depend on labels or
paths for identity.

The headless JSON key set is a stable contract, for `dashpot --json` and for
the `--json` of `issue show`, `issue list` and `pr list` (the Query Page and
its Project Totals), `worktree create`,
`worktree check`, `worktree remove`, `branch delete`, `events`,
and `events remove`: keys are camelCase,
every documented field is present, and
an unknown value is an explicit `null` rather than an omitted key, so a
consumer can tell "unknown" from "not emitted by this version". A shape change
is a compatibility change, and within `0.1.x` the key sets stay compatible
([ADR 0034](docs/adr/0034-publish-an-alpha-with-patch-compatible-interfaces.md)).
The one exception is `dashpot events --json`,
which prints JSON Lines rather than one document: one Runtime Event per line,
oldest first, each under the field names it has in the Event Log, with every
field present and an unknown one as `null`, and nothing at all when no event
matches. Unreadable lines and files are reported on standard error
([ADR 0064](docs/adr/0064-publish-runtime-events-under-their-event-log-field-names.md),
[ADR 0099](docs/adr/0099-print-runtime-events-as-json-lines.md)).
`src/dashpot/serialization.py` owns the documents,
`tests/test_cleanup.py` pins the Cleanup documents of `worktree remove` and
`branch delete`, and `tests/test_serialization.py` pins every other command's
key set.
`--compact-json` prints the same document without indentation.

## Domain language

The terms used in the interface, code, and documentation — Agent Session versus
Agent Run, Work Store, Issue Binding, Worktree versus Repository Anchor — and the
phrasings to avoid, are defined in [`docs/domain-language.md`](docs/domain-language.md).

## Development setup

Dashpot requires Python 3.13 or newer and uses
[uv](https://docs.astral.sh/uv/) for its locked development environment.

```bash
uv sync --locked --group dev
git config core.hooksPath .githooks
uv run pytest -q
# Run serially for debugging or reproduction:
uv run pytest -q -n 0
```

The `git config` step is needed once per clone, from any checkout: it is
shared by the main checkout and every linked Worktree. It points Git at the
tracked hook scripts in [`.githooks/`](.githooks/pre-commit), which run
pre-commit through `uv run --locked` in whichever checkout Git commits or
pushes in, so each checkout uses its own `.venv`. Git resolves the relative
path in each checkout, so each runs the scripts its own branch carries, and a
branch older than `.githooks/` runs none. Do not use
`uv run pre-commit install`: its scripts, written to the `.git/hooks` every
checkout shares, record the Python of the checkout that ran it. Once that
checkout's `.venv` is removed with its Worktree, every checkout's hooks fall
back to whatever `pre-commit` is on `PATH`, or fail. With `core.hooksPath`
set, pre-commit refuses to install them, and Git ignores any an earlier
install left behind. This is development setup, not a product decision, so
no ADR records it. The commit hooks warn, without failing, while
`core.hooksPath` is unset or names anything else.

Bind the harnesses' hooks to a non-editable tool installation of a chosen
revision, not to a checkout's editable `.venv`: every session on the machine
runs that publisher, so a pull into the main checkout then changes nothing
that observes a running Arc.
[`scripts/refresh_tool.sh`](scripts/refresh_tool.sh) makes that installation,
and refreshes it later:

```bash
scripts/refresh_tool.sh
```

With no arguments it refreshes every harness
[already integrated](docs/installation.md#integrate-several-harnesses). Name
harnesses, as in `scripts/refresh_tool.sh claude-code codex opencode`, to
integrate one for the first time, to complete a partial one, or to refresh
only those.

It fetches, installs the commit at `origin/main` whatever the checkout holds,
with the dependency versions that commit's `uv.lock` pins, and prints the
commits it moved from and to and the log between them. uv records the commit
in the tool's `direct_url.json`; an installation made any other way may have
none, and reads as unknown. It then runs that tool's `dashpot integrate` for
the harnesses you named, or `dashpot integrate --installed`, and
`dashpot integrate --status`. If a run fails, fix the cause and run it again:
every run does every step.

Run it only when no Arc has a live Worker
([AGENTS.md](AGENTS.md#leading-parallel-issue-work)): a hook that fires while
the tool is swapped can be lost. Afterwards, approve any changed hooks in
Codex's `/hooks` and restart the dashboard. Never run `dashpot integrate` from
a linked Worktree's own `.venv`, which is removed with it; the script itself
can run from any checkout.

Tests run in parallel by default, reserving half the available CPUs and using
at most eight workers (at least one). The count is `os.process_cpu_count()`,
which respects CPU affinity where the platform reports it. Override with `-n N`, or `-n 0`
for serial execution. CI explicitly uses two workers. Higher counts require
measurement: sixteen failed locally despite eight passing repeatedly; see
[CI and test performance](docs/ci-performance.md).
When a test fails only in a full run,
[turn off the settings that save time](docs/ci-performance.md#settings-that-save-time)
one at a time.

The dashboard aside, a command starts often enough for its start-up time to
matter: [ADR 0190](docs/adr/0190-load-only-what-a-command-runs-and-read-records-without-models-for-a-key.md)
gives a command bound to a key, an ordinary command and a hook event a target
each. The suite checks what each path imports, through
`LIGHT_PATHS` in `tests/test_module_boundaries.py`, and never a time. To
measure the times, compare non-editable installations, each in an environment
of its own, with
[`scripts/measure_startup.py`](scripts/measure_startup.py):

```bash
uv run python scripts/measure_startup.py --install before=DIR --install after=DIR
```

Every Git command a test starts reads the suite's own global configuration
(`GIT_CONFIG_GLOBAL`, with `GIT_CONFIG_NOSYSTEM`): a committer identity, no
signing, `main` as the initial branch, no hooks, and no automatic maintenance.
Your own Git settings never reach a test repository, so a test that commits
needs no per-call `-c` overrides.

### Quality gates

[`.pre-commit-config.yaml`](.pre-commit-config.yaml) is the shared quality
gate. The [development setup](#development-setup)'s
`git config core.hooksPath .githooks` enables two sets of hooks for every
checkout:

- **On commit**: repository hygiene checks (whitespace, line endings, YAML,
  TOML and JSON syntax, merge-conflict markers, stray debug statements, private
  keys, large files), then [Ruff](https://docs.astral.sh/ruff/) lint with safe
  fixes, then `ruff-format`, then [ty](https://docs.astral.sh/ty/) static type
  checking. Ruff and ty run through `uv run --locked`, so the hooks use the
  versions [`uv.lock`](uv.lock) pins, as the pre-push gate and every other
  `uv run` do. Ruff's rule selection and ty's rule levels live in
  [`pyproject.toml`](pyproject.toml). ty reports nothing in code it takes to be
  unreachable, so [`scripts/check_unreachable.py`](scripts/check_unreachable.py)
  then asks it which statements it skipped, and fails on any that the script does
  not list with a reason. Its message gives the usual fixes.
  Then
  [`scripts/maintain_docs.py`](scripts/maintain_docs.py) resolves every in-repo
  Markdown link (its path, heading anchor, or `#L` line fragment) in the
  tracked Markdown and in the docstrings and comments of the tracked Python
  under `src/` and `scripts/`, outside code blocks, code spans and HTML
  comments, requires
  the frontmatter described in the
  [documentation map](#documentation-map), requires each ADR's number to
  be its own, requires the [ADR index](docs/adr/README.md) and each `docs/`
  kind index to be what the script generates, and requires the
  [module index](docs/module-index.md) to link every module and asset the
  package ships; it always reads the whole document set, because a link resolves
  against files the commit need not touch, and neither an ADR's number nor
  an index's completeness is a property of one document.
  Then [`scripts/check_local_paths.py`](scripts/check_local_paths.py) refuses
  an absolute local path in the text files and gzipped traces committed: one
  under a home directory, unless that has a placeholder's name, or in a Claude
  Code scratchpad ([the rule](AGENTS.md#code-conventions)).
  Last, a hook that never fails warns while `core.hooksPath` does not name
  `.githooks`, outside CI.
- **On push**: the pushed-revision gate in
  [`scripts/check_quality.py`](scripts/check_quality.py), which verifies the
  lockfile, Ruff lint and formatting, ty and the code it skips, the documents,
  the tracked files' local paths, and the distribution build for the exact
  revision being pushed, in a temporary detached worktree. The test suite
  runs in CI, on the platforms [Continuous integration](#continuous-integration)
  gives for each kind of run. Before that it refuses
  [a local path in any commit being pushed](#local-paths-in-a-push), and
  [any of those commits that is unsigned](#unsigned-commits-in-a-push).

Run the commit hooks across every tracked file:

```bash
uv run pre-commit run --all-files
```

#### Local paths in a push

`git commit --no-verify` skips the commit hooks, and so does every commit that
`git rebase` replays. The pre-push gate therefore runs
`scripts/check_local_paths.py` again, with the same rules and exemptions, on
two things:

- every tracked file of the revision being pushed, unless that revision is
  older than this check, since its own gate reads them;
- what each commit adds, for the commits that no remote has. A push publishes
  every commit in it, so a path that one commit adds and a later one removes
  is public all the same, and no later commit takes it out of the Branch's
  history. The commit's message is read too.

A refusal of the second kind names the commit, and the file and line or the
message's line. Rewrite that commit: on the Branch that holds it, run
`git rebase -i --rebase-merges <commit>^`. For a file, mark the commit `edit`,
or if it is a merge add a `break` line after its `merge` line. Replace the path,
then `git commit --amend` and `git rebase --continue`. For a message, mark the
commit `reword`, or if it is a merge change `-C` to `-c` on its `merge` line, and
replace the path in the editor Git opens. The rebase makes each merge
after a rewritten commit again, without what was changed by hand in it, so compare
the result with the old head. Where the Branch's files are
clean already and its separate commits need not be kept,
`git reset --soft <base>` and one new commit do the same.

A Remote-Tracking Branch, of any remote, is how the gate knows that a remote has
a commit, along with the commit the pushed Branch has at its remote. A commit
that only a private remote has therefore counts as published. The gate reads:

| Push | Commits read |
| --- | --- |
| A new Branch | Those no remote has |
| A force-push after a rebase | The replayed commits, and not those of `main` they now follow |
| A merge commit | The commits it brings in that no remote has, and in the merge itself only lines that no parent's version of the file has |
| To a remote whose Branches were never fetched | Those no other remote has either. If no remote was ever fetched, the whole history, which holds paths from before this rule: run `git fetch` first |
| Deleting a Branch | None, and no other gate runs |

The gate runs in full, one ref after another, for each that brings the remote a
new commit, whether `git push origin a b`, `--all`, `--tags` or `--follow-tags`
lists them. The first that fails stops the whole push, and the refusal names the
ref.

Three things are still not read: the target of a symlink, the name of a file,
and the message of an annotated tag.

Reading fifty commits of this Repository took 0.8 seconds, and every tracked
file 1.1 seconds, on a Linux workstation in December 2026.

#### Unsigned commits in a push

`main` accepts only signed commits, yet a Pull Request that holds an unsigned
one passes every check and then reads `BLOCKED` with no reason given. So the
pre-push gate also runs
[`scripts/check_signatures.py`](scripts/check_signatures.py) on the
[commits that no remote has](#local-paths-in-a-push). It names each that is
unsigned and prints the command that signs them again. That command changes no
file, so the coverage evidence still stands. Where a merge has to be signed
again it is a `git filter-branch`, which keeps the old head under
`refs/original/`, because a rebase would make the merge anew.

The gate looks for a signature in the commit, and does not verify it: whether
GitHub accepts the signature is GitHub's to decide. An unsigned commit that a
remote already has is not reported.

#### Harness acceptance runs

Each supported harness release is pinned by an acceptance run: a runner that drives the real harness in an isolated, disposable fixture through Dashpot's real hook publisher and `dashpot work` commands, and a verifier that checks the documented claims against the runner's metadata-only trace, which records the SHA-256 of the runner and of the Dashpot sources it exercised. They launch real harness processes, so they run by hand when the pinned release or the lifecycle code changes, or to check a newer release, never in CI. The release a harness's run last passed on is its last verified release, and the run's trace is retained in [`docs/spikes/measurements/`](docs/spikes/measurements/README.md).

- **Codex 0.180.0**: [runner](scripts/experiments/codex-161/run.mjs) and
  [verifier](scripts/experiments/codex-161/verify.mjs),
  [trace](docs/spikes/measurements/issue-161-codex-0.180.0-trace.jsonl), including
  sub-agents that outlive their parent's turn and interrupted ones
  ([supported modes](docs/agent-sessions.md#codex-hosting-modes)).
- **Claude Code 2.1.358**: [runner](scripts/experiments/claude-162/run.mjs) and
  [verifier](scripts/experiments/claude-162/verify.mjs),
  [trace](docs/spikes/measurements/issue-162-claude-2.1.358-trace.jsonl) and
  [idle-eviction trace](docs/spikes/measurements/issue-162-claude-2.1.358-idle-trace.jsonl),
  a [session-ends trace](docs/spikes/measurements/issue-530-claude-2.1.358-trace.jsonl.gz)
  of how a `--bg` session ends, a
  [background-Lead trace](docs/spikes/measurements/issue-989-claude-2.1.358-trace.jsonl.gz)
  of one whose sub-agents outlast its turn, an
  [attach-clients trace](docs/spikes/measurements/issue-702-claude-2.1.358-trace.jsonl.gz)
  of several `claude attach` clients on one, and a
  [language-server trace](docs/spikes/measurements/issue-697-claude-2.1.358-trace.jsonl)
  of the server a session leaves in a Worktree
  ([supported modes](docs/agent-sessions.md#claude-code-hosting-modes)).
- **OpenCode 2.7.0**: [runner](scripts/experiments/opencode-163/run.mjs) and
  [verifier](scripts/experiments/opencode-163/verify.mjs),
  [trace](docs/spikes/measurements/issue-163-opencode-2.7.0-trace.jsonl.gz), including
  the shared service, `--standalone` clients, background Sub-agents, moves,
  plugin instance churn, a TUI of 2.6.7 replacing the service, and commands
  that outlast OpenCode's idle timeout
  ([supported modes](docs/agent-sessions.md#opencode-hosting-modes)). The
  Issue-work skill's self-move has its own
  [runner](scripts/experiments/opencode-423/run.mjs),
  [verifier](scripts/experiments/opencode-423/verify.mjs) and
  [trace](docs/spikes/measurements/issue-423-opencode-2.7.0-trace.jsonl), on
  2.7.0 ([acceptance](docs/spikes/opencode-v2-self-relocation-acceptance.md)).
  An experiment on 2.0.22 measures background commands,
  `opencode run` under default permissions, and retried and failed
  executions:
  [runner](scripts/experiments/opencode-379/run.mjs),
  [verifier](scripts/experiments/opencode-379/verify.mjs) and
  [trace](docs/spikes/measurements/issue-379-opencode-trace.jsonl)
  ([experiment](docs/spikes/opencode-v2-background-permissions-spike.md)).

To check a release newer than the last verified one, do its harness's runs
below. Every script takes the release it expects as an argument. Without one it
expects the last verified release, except `codex-678`'s verifier, which expects
0.166.0, so always give it the release.

| Harness | Run | Arguments of `run.mjs` | Arguments of `verify.mjs` | Takes about |
| --- | --- | --- | --- | --- |
| Codex | [`codex-161`](scripts/experiments/codex-161/run.mjs) | `<codex> <release>` | `<trace> <release>` | 5 minutes |
| Codex | [`codex-678`](scripts/experiments/codex-678/run.mjs), how a Lead is launched | `<codex> <release>` | `<trace> <release>` | 5 minutes |
| Claude Code | [`claude-162`](scripts/experiments/claude-162/run.mjs) | `<claude> <release>` | `<trace> <release>` | 4 minutes |
| OpenCode | [`opencode-163`](scripts/experiments/opencode-163/run.mjs) | `<opencode> <older opencode 2.x> <opencode 1.18.30> <release> <older release>` | `<trace> <release> <older release>` | 12 minutes |
| OpenCode | [`opencode-423`](scripts/experiments/opencode-423/run.mjs) | `<opencode> <release>` | `<trace> <release>` | 2 minutes |

Do both Codex runs: `codex-678` found both breaks in Codex 0.180.0, which
`codex-161` passed on. Claude Code's idle-eviction run takes an hour more, its
session-ends run about 11 minutes, its background-Lead run about 80, its
attach-clients run about 2 and its language-server run about 1; all five can
wait until the release is to become the last verified one.

Before a Codex run, read what the
[measurements index](docs/spikes/measurements/README.md) says about a Codex
runner's hook subscription: `codex-161`'s verifier does not yet accept the
`PostModelRequest` hook that its runner now subscribes.

Name each executable by its absolute path, in the directory its own installer
gives it: `~/.codex/packages/standalone/releases/<release>-<platform>/bin/codex`
or `~/.local/share/claude/versions/<release>`. An OpenCode executable can be
anywhere. Start a runner from a checkout whose environment is installed,
detached so that no harness session is above it, outside any harness's sandbox,
and with only the variables it needs: `PATH`, `TMPDIR` naming a private
directory, and any `SPIKE_*` variable the run takes.
[Who launches it](AGENTS.md#leading-parallel-issue-work) is an agent rule:

```bash
env -i PATH="$PATH" TMPDIR=<private dir> setsid -f node scripts/experiments/codex-161/run.mjs <codex> <release> > <log> 2>&1
node scripts/experiments/codex-161/verify.mjs <trace> <release>
```

The log ends by naming the `Metadata trace`, and says `All scenarios
completed` before that if the run got to its end.

Do not commit the trace: one is retained only when its release becomes the last
verified one. A verifier stops at the first claim that fails, so the claims
after it are unchecked. A person judges the failure, because some claims follow
the harness's wording or how one release behaves, and a changed one is not
always a break. If it is a break, open an Issue for it.

#### Local review gate

Before every commit, run the all-files checks and the full suite with coverage
(a documentation-only change skips coverage, as described below):

```bash
review_base=$(git rev-parse origin/main)
uv run pre-commit run --all-files
uv run --locked python scripts/review_coverage.py --base "$review_base"
```

Pin the review base for the engagement and include it in the review request.
The coverage helper runs pytest once, replacing ordinary pytest in this gate.
It inherits pytest's automatic parallel default and combines worker coverage.
Use `--workers N` to choose a count, or `--workers 0` for serial execution.
Choose a worker count appropriate to local CPU and memory capacity. Worker crashes fail
the run without restarting. The evidence records the exact command. It prints
missing lines and writes `.review-coverage/coverage.json` plus `evidence.json`.
Evidence records the base, source content digest and the mode and hash of each
file it covers, coverage report digest, command, Python/coverage versions,
platform, and completion time. A failed run
removes prior success evidence; changes during the run prevent new evidence.
Generated files are ignored. Use the checkout's locked environment; Python
3.14 is preferred for its lower-overhead coverage backend. Other supported
versions remain usable, and targeted `uv run pytest ...` development runs
remain uninstrumented.

The run measures the maintenance scripts under `scripts/` beside the `dashpot`
package (`[tool.coverage.run]` in [`pyproject.toml`](pyproject.toml)), so a
change to a script carries evidence about its own lines through this same
gate, with no separate command. The experiments under `scripts/experiments/`
are left unmeasured: they run by hand, outside the suite, and no test runs
them, though `tests/test_experiment_runners.py` runs their inline Python and
checks that the Dashpot imports and sources they name still exist. Coverage
does not follow subprocesses, so a line a test reaches only by running a
script as a command reports as missed, as does a script that only
the pre-push gate and CI run as a command, such as `check_distributions.py`
and `smoke_install.py`.

Before completing review and after commit hooks, verify the evidence without
running the suite again:

```bash
uv run --locked python scripts/review_coverage.py --base "$review_base" --check
```

The source digest includes every tracked and non-ignored new file, `scripts/`
as well as `src/` and `tests/`, including modes and symlink targets. Staging
and committing the same files preserves it; source edits, a different review
base, or a replaced report require fresh evidence. A change since the run
that touches only documentation paths, as CI's lane classifier defines them
(`documentation_path` in [`scripts/ci_lane.py`](scripts/ci_lane.py)), or
[`CHANGELOG.md`](CHANGELOG.md), leaves the evidence standing: `--check`
accepts it, prints the recorded digest, and lists each path it accepted.
Rerun the all-files pre-commit checks after such a change all the same: they
rerun the documentation gate, the only part of the suite that reads the
changelog. CI's documentation lane still excludes the changelog, since the
release checks read it. Skill text under `src/`, the experiments and the
traces are not documentation paths, so a change to one requires fresh
evidence.
Ignored local state is excluded. This verifies freshness, not reviewer approval.
Keep one writer and one coverage run per Worktree. Supply both reports to the
reviewer and record useful conclusions in the PR; generated evidence is not
committed. Coverage has no percentage threshold and does not establish the
quality of assertions or coverage of every branch outcome.

A documentation-only change, one CI's [documentation lane](#continuous-integration)
classifies as `docs`, skips the coverage run and its check;
[AGENTS.md](AGENTS.md#quality-gates-and-integration) says what it still
requires. Confirm the classification before pushing with CI's own classifier,
run from the checkout root. It reads the committed `$review_base...HEAD` diff
and prints `docs`, or `full` when the coverage run is required:

```bash
uv run --locked python -c 'import sys; sys.path[:0] = ["scripts"]; import ci_lane; print(ci_lane.classify("pull_request", sys.argv[1], "HEAD"))' "$review_base"
```

The pushed-revision gate can also run against the working tree. Its default
includes pytest with the same automatic parallel policy; `--skip-tests` uses already completed local coverage
and avoids another test run. It covers the lockfile, Ruff, ty and the code it
skips, documentation, local paths in tracked files, and distributions, but
omits hygiene hooks, the commits a push would publish, and coverage collection:

```bash
uv run --locked python scripts/check_quality.py --skip-tests
```

Ruff fixes and formatting are idempotent: a second `--all-files` run after the
first has fixed something is clean. The hygiene hooks' revision is pinned to a
frozen commit SHA; refresh it with

```bash
uv run pre-commit autoupdate --freeze
```

Ruff and ty have no hook revision of their own: `uv.lock` is their single
version source, so upgrading them (`uv lock --upgrade-package ruff
--upgrade-package ty`) moves the hooks, CI's quality job, and the pre-push gate
together. First-time hook setup downloads the pinned hygiene hook environment,
so it needs network access.

### Continuous integration

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs on pull requests
targeting `main` and on manual dispatch.
Integration into `main` does not trigger a duplicate run. It runs the all-files
pre-commit quality gate once on Ubuntu, tests the locked environment under
Python 3.13 and 3.14, exercises Debian 12’s maintained Git 2.39.x package in a container, and builds
the package once per run. Installed-artifact jobs
install the wheel and source distribution
independently on the same platforms and Python versions as the tests,
including TUI and hook-publisher checks and a start of the installed `dashpot`
command in a pseudo-terminal
([`scripts/pseudo_terminal.py`](scripts/pseudo_terminal.py)). No
credentials are provided and no live GitHub collection happens in CI; the test
suite exercises Issue collection against fakes. Ubuntu/Python 3.14 collects
line coverage during its test run and writes the report to the job summary.
Coverage has no percentage threshold; tests and report generation must pass.
The CI report is additional diagnostic evidence; unchanged reviewed code does
not need another review when that report becomes available.

The tests and the installed-artifact jobs run on Ubuntu only for a pull
request. A manual dispatch and a release run them on Ubuntu and macOS, and
`CI required` then needs the macOS jobs too
([ADR 0189](docs/adr/0189-run-the-macos-ci-jobs-for-releases-not-for-pull-requests.md)).
A defect that only macOS has can therefore pass a pull request's CI. To check
a change that touches macOS-specific code, such as reading processes through
`lsof` or signalling a process group, run the full set on the pushed branch by
hand:

```bash
gh workflow run ci.yml --ref <branch>
```

Its jobs do not appear among the pull request's checks and do not satisfy
`CI required` there
([GitHub's documentation](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)),
so record the run's URL and result in the pull request.

A macOS test job has 30 minutes, and slow runners have used up a limit before.
A job cut off at its limit proves nothing either way: it shows neither a defect
nor a pass. GitHub reports the job as `cancelled`, with the annotation "The job
has exceeded the maximum execution time", and `CI required` then fails. A job
that never got a runner is `cancelled` too, and proves as little. Unless
the log shows a failing test, run it again on the same commit, within 30 days of
the run:

```bash
gh run rerun <run-id> --failed
```

`--failed` keeps the jobs that passed. It reruns the cancelled ones too:
[GitHub's documentation](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs)
names only failed jobs, but the second attempt of
[run 52382477484](https://github.com/ned2/dashpot/actions/runs/52382477484)
started a macOS job that the first had cut off. Without `--failed`, the command
runs every job again. Until the macOS jobs finish, the macOS check is still to do.

A pull-request run checks out the exact branch head and does not require the
branch to contain `main`
([ADR 0045](docs/adr/0045-drop-the-up-to-date-rule-where-a-merge-queue-is-unavailable.md)),
so a semantic conflict between two independently green PRs surfaces on the
next PR run that contains both rather than before merge.
The quality job publishes the verified head, base, and run identity in the
`ci-revision-<attempt>` artifact.
A PR changing only root Markdown or Markdown under `docs/` or
`conformance/` runs the documentation lane: quality and revision-artifact
checks still run, while tests, build, installation, and minimum-Git jobs are
skipped. The root Markdown the build reads is not documentation to the lane:
[`README-pypi.md`](README-pypi.md), the package description that
`check_distributions.py` and `twine check --strict` inspect, and
[`CHANGELOG.md`](CHANGELOG.md), whose entry for the current version
`check_release.py` requires, both select full verification. The complete diff
(including both sides of renames) is classified by
[`scripts/ci_lane.py`](scripts/ci_lane.py). Mixed, empty, unavailable, or
non-Markdown diffs run full verification; manual and reusable invocations do too.
Full verification means every job, on the platforms that kind of run covers.
`CI required` accepts only successful jobs and the exact skips authorized by a
successful classification; failures, cancellations, and unexpected skips fail.

Full verification runs tests in two independent processes per job, including
Debian compatibility, and combines worker coverage on Ubuntu/Python 3.14.
The same parallel command is available locally; `-n 0` keeps debugging serial.
See [CI and test performance](docs/ci-performance.md) for benchmark commands,
worker selection, UI profiling, and measured results. It is the
required-check context to configure for `main`; repository administration
setup is described in [development integration](docs/development-integration.md).
The operator's half of that setup is the `Protect main` ruleset: the
`CI required` check without a strict up-to-date requirement
([configure required CI](docs/development-integration.md#configure-required-ci)).

Every CI verification step has an exact local equivalent:

```bash
# Verify uv.lock matches pyproject.toml
uv lock --check

# Install the locked development environment
uv sync --locked --group dev

# Run the all-files quality gate
uv run pre-commit run --all-files

# Run the full test suite
uv run pytest -q

# Build the wheel and source distribution into dist/
uv build
```

The [release workflow](.github/workflows/release.yml) reuses CI at the exact
release revision and publishes its verified artifacts only after environment
approval. [Releasing](docs/releasing.md) documents setup, rehearsal, real-host
acceptance, and recovery. The local artifact checks are:

```bash
uv run python scripts/check_distributions.py dist
uvx --from twine==7.0.0 twine check --strict dist/*
uv run python scripts/smoke_install.py dist/*.whl dist/*.tar.gz
```

## Project configuration

Configure a repository as a Dashpot Project with `dashpot init`, run from
anywhere inside its worktree. With a GitHub `origin` remote it asks nothing:
the Issue Source defaults to GitHub Issues and the durable repository identity
is resolved through the authenticated `gh` CLI. Without one, declare a Local
Issue Markdown source instead:

```bash
dashpot init
dashpot init --markdown issues
dashpot init --markdown issues --pull-requests OWNER/NAME
```

The last also declares the GitHub repository the Project's
[Pull Requests](#pull-requests-of-a-local-markdown-project) are in. `init` does
not create the Markdown directory, and says so when it does not exist yet.

`dashpot init` never overwrites an existing configuration, not even one that
another `dashpot init` writes while it runs, and never writes through a symbolic
link in its place. Running
`dashpot` in an unconfigured repository never writes anything; it reports how
to proceed.

Every Repository Anchor has a tracked `.dashpot/config.json` containing stable
Project and Repository identities, a mutable display label, the active Issue
Source and, in some Projects, a Pull Request Source. The `.dashpot/state/` directory holds local runtime state,
including the Work Store. It ignores itself: Dashpot writes a `.gitignore`
containing `*` into it whenever it writes state there, as `.venv` does, so it
never dirties the worktree or gets committed whatever the repository's own
`.gitignore` says. A state directory written by an earlier Dashpot gains the
file the next time Dashpot writes state there.

A GitHub-backed Project looks like this:

```json
{
  "projectId": "project:01947e42-3f67-7c38-a41c-218df18a169b",
  "displayLabel": "Dashpot",
  "repositoryId": "R_kgDOUEerrg",
  "issueSource": {
    "kind": "github",
    "reconciliationSeconds": 300
  }
}
```

The Repository Anchor must have a GitHub `origin`; collection uses the
authenticated `gh` CLI. `reconciliationSeconds` is deprecated and unused.
Existing positive finite values remain readable; the setting no longer schedules
whole-source sweeps or constrains `--refresh-seconds`, and the loaded model
declares the field deprecated
([ADR 0105](docs/adr/0105-raise-the-python-floor-to-3-13.md)).
A Local Issue Markdown Project selects a repository-relative file or directory:

```json
{
  "projectId": "project:01947e42-3f67-7c38-a41c-218df18a169b",
  "displayLabel": "Dashpot",
  "repositoryId": "repository:01947e42-4f18-74d1-b25f-329ef29b270c",
  "issueSource": {
    "kind": "markdown",
    "path": "issues"
  }
}
```

The path is read in the Repository's main working tree, from every Worktree and
whether or not Git tracks the files, and that checkout's configuration names it
([ADR 0259](docs/adr/0259-read-local-issues-from-the-main-working-tree.md)).
The owned file grammar is documented in
[`conformance/issue/local-markdown.md`](conformance/issue/local-markdown.md).
Both adapters collect the complete source inventory, including open and
closed Issues; source collection does not apply a lifecycle filter. The TUI
defaults its Issues pane to open Issues. Both adapters are currently read-only.

### Pull Requests of a Local Markdown Project

A Local Issue Markdown Project whose code is on GitHub can name the repository
of its Pull Requests, beside `issueSource`
([ADR 0246](docs/adr/0246-let-a-local-markdown-project-name-the-github-repository-of-its-pull-requests.md)):

```json
"pullRequestSource": {
  "kind": "github",
  "repositoryId": "R_kgDOUEerrg"
}
```

`repositoryId` is GitHub's durable id, which a rename does not change;
`OWNER/NAME` is refused. `dashpot init --markdown issues --pull-requests
OWNER/NAME` looks the id up and writes the key. To add it to an existing
configuration, print the id with:

```bash
gh api repos/OWNER/NAME --jq .node_id
```

The Pull Requests pane, `dashpot pr list`, `⚑`, `X`, and the merged Pull Request
check of `dashpot worktree check` and `dashpot worktree remove` then work as in a
GitHub Project. If `gh` is missing, logged out or refused, only the Pull
Requests are affected: the Issues stay readable and fresh.

Without the key Dashpot never asks GitHub about such a Project, whatever its
`origin` is; the Pull Requests pane says that Pull Requests are not configured
and its search box is disabled. A GitHub Project refuses the key, since its Pull
Requests come from its own `repositoryId`.

## Agent session observation

Dashpot observes Codex and Claude Code sessions through opt-in lifecycle hooks,
and OpenCode sessions through an opt-in plugin, installed once per user with
`dashpot integrate`. The same command installs the agent skills Dashpot
bundles in the harness's user skill directory, and updates, checks and removes
them with the hooks. Among them, the model-invoked `dashpot-issue-work` skill
resolves and declares Issue work, dispatches Worktree handoffs, and holds the
Issue Binding through the repository's delivery workflow. The
user-invoked `dashpot-execute-issues` skill lands an arc of GitHub Issues, an
epic's sub-issues or a list, through background workers that each take one
Issue to a PR in its own Issue Worktree, under Claude Code, Codex or
OpenCode. It needs GitHub as the Project's Issue Source and stops in a Local
Markdown Project. The skill's working record stays in a local Arc Ledger under
`.dashpot/state/skills/dashpot-execute-issues/`, and reviewed outcomes go to
GitHub
([ADR 0147](docs/adr/0147-keep-an-arcs-working-record-in-a-local-arc-ledger.md)).
Its lead assigns each worker to its Issue with `dashpot work assign`, so the
Issues pane shows that Issue running while the worker, or under Claude Code a
sub-agent it started, works, and asking while an OpenCode worker waits on a
permission ask
([ADR 0096](docs/adr/0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md),
[ADR 0209](docs/adr/0209-count-a-workers-own-sub-agents-as-its-issues-activity.md),
[ADR 0249](docs/adr/0249-show-a-worker-that-its-harness-names-as-asking-as-asking.md)).
A declared
Codex resume can preserve the same Agent Run and `startedAt` across client
processes; Claude Code continues to relocate its live client. The
commands, the Work Store, and how a session is identified are documented in
[`docs/agent-sessions.md`](docs/agent-sessions.md).

## Issue Worktrees

Two source-neutral commands prepare Issue work in a linked Worktree, so an
agent or a person never has to choose between `gh` and Local Issue Markdown
or re-derive Git's collision rules. Both run from any directory of a
configured Worktree, which is the Repository Anchor of the result:

```bash
dashpot issue show 35                 # resolve an Issue Hint, print the profile
dashpot issue show '#35' --json       # the complete Issue Profile as JSON
dashpot worktree create 35            # a linked Worktree on Branch 35-<title-slug>
dashpot worktree create 35 --dry-run  # the same report, creating nothing
dashpot worktree create 35 --branch 35-alternate --base main --worktree-root ~/w
dashpot worktree check ~/w/35-alternate   # read-only: removable, or why not
dashpot worktree check                    # the same for every linked Worktree
dashpot worktree remove ~/w/35-alternate --delete-ignored   # unforced, after that check
dashpot worktree remove ~/w/35-alternate --delete-branch --delete-ignored --dry-run
dashpot worktree remove ~/w/35-alternate --delete-branch --delete-remote-branch --delete-ignored
dashpot branch delete 35-alternate --local   # the local Branch, once integrated
dashpot branch delete 35-alternate --local --remote origin   # and at origin, leased
```

`issue show` accepts the Issue Hints `work start` accepts — a bare Issue
Number, `#35`, a full Issue Reference, or a Local Issue slug — and prints the
reference, title, state, and location, or with `--json` the complete Issue
Profile with the snapshot's camelCase keys. A source that is not fresh, no
match, or an ambiguous hint is refused with exit code 2; nothing is written.

`worktree create` is a management command under
[ADR 0008](docs/adr/0008-let-management-commands-mutate-on-explicit-invocation.md):
it creates one linked Worktree at one path outside every Worktree of the
Project, on one new Branch, and never fetches, pushes, merges, deletes, or
moves anything. Only in a partial clone does Git fetch: the files it lacks,
to read the base's configuration, even under `--dry-run`, and to check the
Worktree out. Its conventions are recorded in
[ADR 0011](docs/adr/0011-prepare-issue-worktrees-by-convention.md):

- **Worktree Root:** `--worktree-root DIR`, else `DASHPOT_WORKTREE_ROOT`,
  else `worktree_root` in the machine-local `~/.config/dashpot/config.toml`
  (`$XDG_CONFIG_HOME/dashpot/config.toml` when that variable, with `~`
  expanded, is an absolute path), else the sibling directory
  `<main parent>/<main name>.worktrees/` of the Repository's main working
  tree — the same pool whether the command runs in the main checkout or in
  a linked Worktree
  ([ADR 0039](docs/adr/0039-anchor-the-default-worktree-root-on-the-main-working-tree.md)).
  The machine-local setting, unlike that default, names one directory for
  every Repository on the machine. Each Worktree goes directly under the
  root, at a path named from its Branch
  ([machine-local settings](docs/installation.md#machine-local-settings)).
  The root is real-path normalised, refused inside any Worktree of the
  Project, and reported with its source; the default names the main working
  tree it sits beside.
- **Base:** `--base REF`, else `origin/HEAD`, else the one local `main` or
  `master` when exactly one exists, else a refusal naming `--base`; resolved
  to an exact commit, never fetched, and reported with its source. The base
  revision's `.dashpot/config.json` must carry the anchor's Project and
  Repository Identity, checked before anything is created. It need not hold
  the Issue: every Worktree reads
  [Local Issues from the main working tree](docs/installation.md#how-a-local-markdown-project-differs).
- **Branch:** `--branch NAME`, else `<number>-<title-slug>` (a Local Issue's
  slug), validated with `git check-ref-format --branch`; a name that extends
  an existing Branch with `/` is refused. The path leaf is the Branch with
  `/` replaced by `-`.
- **Refusals**, all before Git is called and each reported: a non-empty
  path, an empty directory Dashpot did not create, an existing or
  checked-out Branch, a registered Worktree at the path (one locked
  `initializing` by a killed `git worktree add` is reported with the
  `git worktree remove -f -f` and `git branch -D` recovery), and, for the
  default name, an existing Worktree whose Branch starts with the Issue
  Number — listed as a hint; pass `--branch` for a second approach.
- **Rollback:** when `git worktree add` fails, only a Branch this invocation
  created that still points at the base commit and is checked out nowhere,
  and the empty directories it created, are removed; a populated path, a
  lock, or another creator's Worktree is reported and left alone. When the
  Branch exists but this invocation did not confirm creating it, the empty
  directories stay too, since another creator may be about to add its
  Worktree there. The
  command verifies the result: a registered, unlocked, clean Worktree at the
  base commit on the new Branch, with the main Worktree unchanged.

`--dry-run` reports the path, Branch, base commit and source, root and
source, and every refusal, without creating anything. `--json` prints the
same facts (`issueId`, `issueReference`, `path`, `branch`, `baseRef`,
`baseSource`, `baseCommit`, `worktreeRoot`, `worktreeRootSource`,
`mainWorktree`, `dryRun`, `created`, `refusals`, `hints`, `warnings`); a
refusal exits 2 in either mode. `warnings` carries non-fatal observations, such as unknown fields in
the machine-local settings file, which are ignored rather than fatal so a
settings file written by a newer Dashpot never stops this one.

Worktrees supports `Enter` to open a terminal and `y` to copy its full path.
See [Open Worktrees and copy paths](docs/installation.md#open-worktrees-and-copy-paths)
for custom launchers, tmux behavior, and clipboard requirements, and
[Review a Worktree's changes](docs/installation.md#review-a-worktrees-changes)
for `d`. Opening or reviewing a Worktree does not create or relocate an Agent
Session or establish Issue work.

Machine-local settings use flat snake_case TOML keys. See the
[settings guide](docs/installation.md#machine-local-settings) for syntax and
one-time setup when replacing `settings.json`. Workspace `--config` and public
JSON fields such as `worktreeRoot` retain their existing meanings.

`worktree check [path]` is read-only. With no path it reports every linked
Worktree of the Repository, one after another (`--json` gives a list). It
assesses a Worktree by the sequence a Cleanup preview applies, protecting the
same checkouts, so a Worktree it reports removable is one `worktree remove`
would offer
([ADR 0129](docs/adr/0129-disclose-what-a-cleanup-gates-on-and-share-one-removability-verdict.md)).
It reports the Worktree removable, or
each reason it is not with the command that acts on it: dirty state, a lock
with its reason and whether the holding process is alive (`initializing`
names the forced removal), Agent Sessions whose hooks place them there
(each named as live there or of unknown liveness, with how to free the
Worktree from it: [Agent Sessions and Worktree Cleanup](docs/agent-sessions.md#agent-sessions-and-worktree-cleanup)),
Agent Runs recorded there (an Orphaned Agent Run, whose session is gone,
names its `dashpot work stop --session` command, while a run whose
relocation is pending is named as moving, with the resume that carries it),
a `sub-agent` that an Agent
Session elsewhere in the Repository still lists as working, which may be
working here because Dashpot cannot tell which Worktree a sub-agent works in
(it names the session with its Issue Binding, each assigned Worker's Issue
and declared Worktree with how many sub-agents work under it, and how many are
unassigned:
[what a `sub-agent` blocker says](docs/agent-sessions.md#what-a-sub-agent-blocker-says);
it also names how to end that session if none is still working, with the
`dashpot work forget-subagents` command to run after that end where another
process than the session's own, Codex's managed daemon, or one Dashpot cannot
read runs one (for OpenCode, without that end), for a session that has already
ended, that same command, or for one whose process is gone, the exit of the
other process that may run them, with the command where no exit can be waited
for:
[ADR 0066](docs/adr/0066-block-worktree-removal-while-a-sub-agent-is-working.md),
[ADR 0095](docs/adr/0095-keep-an-ended-sessions-sub-agents-listed-until-they-stop.md);
for a [Finished Worktree](docs/agent-sessions.md#a-finished-worktree) a person
checks, it is a warning instead),
a `process` whose working directory is inside the Worktree, named by pid,
command and directory
([processes inside a Worktree](docs/agent-sessions.md#processes-inside-a-worktree)),
another linked Worktree registered inside it, named with the
`dashpot worktree remove` that removes it first, or a stale record of one,
named with the `git worktree prune` that drops it (preceded by
`git worktree unlock` for a locked record, which prune leaves alone)
([ADR 0125](docs/adr/0125-block-removing-a-worktree-that-holds-another-worktree.md)),
a Work Store (`work-store`) or a store of hook records (`hook-store`) that
could not be listed, which may hold an occupant unseen
([how to repair it](docs/agent-sessions.md#a-store-that-cannot-be-listed)),
a main checkout Git does not record, whose records could not be read
(`checkout-unknown`:
[a main checkout Dashpot does not know](docs/agent-sessions.md#a-main-checkout-dashpot-does-not-know)),
the checkout the command runs from or a configured Repository Anchor,
whether it is the Worktree or lies inside it, or only its Repository does
(`protected`:
[ADR 0283](docs/adr/0283-block-removing-a-worktree-that-holds-a-protected-checkout.md),
[ADR 0309](docs/adr/0309-block-removing-a-worktree-that-holds-a-protected-checkouts-repository.md);
where the files that say where its Repository is cannot be read, every linked
Worktree is blocked),
and commits not on the upstream or the Integration Branch, with Git's reason
where it could not tell whether their content has landed there.
Every command it names is quoted for a POSIX shell. Like the Cleanup
commands, it refuses when the Workspace config cannot be read, since it
could not tell which Repository Anchors to protect. A removable
Worktree's text report says that its remove commands also delete the ignored
paths inside it, which `--json` lists as `ignored`, and adds that sub-agents
of Agent Sessions outside the Repository, and Claude Code sub-agents waiting
on background work of their own, are not checked. It names each Claude Code
Worker whose Lead declared it to work there and that is not listed as working,
which `--json` lists as `unlistedWorkers`: a warning to check with the Lead,
which leaves `removable` true
([an assigned Worker that is not listed](docs/agent-sessions.md#an-assigned-worker-that-is-not-listed)).
It also names each Work Store of another Worktree, or record in one, that could
not be read and so may hide such a Worker. `--json` lists these as
`unreadAssignments`, and `removable` stays true.
When the host's processes
could not all be read, as inside a sandbox, it says so beneath that, and
`--json` carries the sentence as `uncheckedProcesses`; `removable` stays
true, so a caller that reads only `removable` should read
`uncheckedProcesses` too. Where sub-agents are listed, `check` asks GitHub
whether the Branch's Pull Request merged, if everything else shows the
Worktree finished. For a finished one it names the sub-agents as a
warning and not an obstacle. While any are listed the remove
command it gives a person is `dashpot worktree remove` rather than Git's, since
that checks it all again; `--json` gives it for a Worktree that is not
removable too. `--json` carries the warnings as
`subAgentWarnings`, the verdict as `finished`, and why the command may be an
agent's, which keeps the block, as `personDoubt`. `check` removes nothing.

`worktree remove PATH` and `branch delete NAME` are the Cleanup commands of
[ADR 0019](docs/adr/0019-remove-branches-and-worktrees-on-explicit-confirmation.md).
Each takes the same read-only preview the dashboard's `x` opens — every
target with its integration state, blockers, and consequences — then
re-inspects and performs only the targets its flags name, only if nothing
observed has changed in between. `worktree remove` removes one linked Worktree with an unforced
`git worktree remove`, so a dirty or locked Worktree is refused, and with
`--delete-branch` deletes its local Branch afterwards;
`--delete-remote-branch` first deletes the same Branch at the remote a plain
`git push` of it reaches (its `pushRemote`, `remote.pushDefault`, its upstream
remote, else `origin`), leased as `branch delete --remote` is, and is refused
when that remote has no Remote-Tracking Branch for it; `--delete-ignored`
acknowledges that the Worktree's ignored content (`.venv`, `.dashpot/state/`,
hook records, and the Work Store there) goes with it, and the command is
refused without it when such content exists.
`--despite-subagents SESSION_ID:AGENT_ID,AGENT_ID` (one per session) is a
person's Sub-agent Override: it removes the Worktree despite exactly the
sub-agents the preview lists as working, when they are all that hold it and
the processes inside it were all checked. A refused removal prints the
exact value to pass. The listed set is compared again on confirmation, and
the Worktree's occupants and processes are inspected again before each step,
so a changed set or a process inside refuses; no other blocker is lifted,
and each performed override is recorded in the Event Log as
`cleanup.subagents_acknowledged`. An agent never passes it
([ADR 0112](docs/adr/0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md)).
A [Finished Worktree](docs/agent-sessions.md#a-finished-worktree) needs no
override from a person. The removal prints a warning of the listed sub-agents
before its first step without stopping, so use `--dry-run` to read it first.
GitHub is asked again before the first step, and each step up to the removal
first checks the other conditions again. The report names the sub-agents
listed when the Worktree was removed. No flag is implied: the
dashboard's default selections
([ADR 0054](docs/adr/0054-finish-a-worktree-with-its-branch-by-default.md))
never apply to the command line. `branch delete --local` deletes
the local Branch with `git update-ref -d` guarded by the previewed commit, so a
Branch that moved is refused rather than deleted, and drops its `branch.NAME.*`
configuration. `branch delete --remote REMOTE` (repeatable) deletes the Branch
at that remote with `git push --no-follow-tags --recurse-submodules=no
--force-with-lease=refs/heads/NAME:<oid> REMOTE :refs/heads/NAME`, the
lease being the Remote-Tracking Branch's tip as of the last fetch, before any
local deletion; it needs the canonical fetch mapping and exactly one push URL,
honours the pre-push hook, and never fetches. Git rejects the push with `stale
info` when the remote moved and when the Branch is already gone there, so that
rejection is followed by one `git push --dry-run`, which changes nothing, to
report `refused` (press `f`, or `git fetch --prune`, then confirm again) or
`already-absent` (the stale Remote-Tracking Branch is pruned the same way); a
successful delete push drops the Remote-Tracking Branch itself.
The preview names the URL that push goes to, the
[Push Destination](docs/domain-language.md), and warns when it is not the URL
the Branch was fetched from, as `pushurl` or `pushInsteadOf` can make it:
check then that both are the same repository. If either URL changed since the
preview, nothing is deleted and the revised preview is shown. A credential in
a URL is never shown, and a change to it alone is not noticed. The command
that recreates the Branch is `git push --no-follow-tags
--recurse-submodules=no REMOTE <oid>:refs/heads/NAME`, which publishes nothing
else whatever your Git configuration says
([ADR 0281](docs/adr/0281-show-and-recheck-where-a-remote-branch-deletion-goes.md)).
Neither command deletes the Integration Branch, a Branch checked out, being
rebased (including one `rebase --update-refs` moves), or being bisected in
any Worktree, as Git tells it, a
Branch with commits the Integration Branch does not reach, or a Worktree that
is the main one, dirty, locked, occupied by an Agent Session or Agent Run,
possibly occupied by a live sub-agent of a session in the
Repository (unless a person removes a Finished Worktree or gives the
override), one a process is running inside, one that holds another
registered Worktree, one whose ignored content Git could not list, one whose
Work Store or a hook store that serves it could not be listed, one of a
Repository whose main checkout Dashpot does not know, the
checkout the command runs from or its Worktree root, or a configured
Repository Anchor (every anchor of the Workspace config; the dashboard
protects its Project's anchors by the same rule), or one that holds such a
checkout or its Repository. Every target reports its own outcome —
`deleted`, `already-absent`, `refused`, or `unknown` when Git did not answer —
with the command that recreates a deleted one, and after a refused or unknown
outcome the remaining targets are not attempted. `--dry-run` validates the
selection and lists what would be attempted, in order; `--json` prints the
report (`kind`, `subject`, `anchor`, `dryRun`, `performed`, `changed`,
`refusals`, `planned`, `results`, `succeeded`, `subAgentWarnings` for those
listed when a Finished Worktree was removed, and the `preview`, whose
`sub-agent` blockers carry `sessionId`, `harness`, `agents` and a
[`listing`](docs/agent-sessions.md#what-a-sub-agent-blocker-says), and which
carries `subAgentWarnings`, `finished` and `personDoubt` as `check` does, and
whose targets at a remote carry `pushDestination` and `fetchedFrom`). The exit
code is 0 only when every selected target was deleted or already absent.

The created Worktree carries no harness. The installed Issue-work skill moves
a running Claude Code session with `EnterWorktree`, has a root OpenCode
session on the shared service move itself with OpenCode's own session move
and confirm the move in its next step before any Dashpot work there
([ADR 0094](docs/adr/0094-let-a-root-opencode-session-move-itself-for-issue-work.md),
[ADR 0108](docs/adr/0108-keep-opencode-self-move-and-leading-workers-on-the-shared-service.md)),
or hands a Codex session
off through sequential `codex resume <session-id> -C <path>` when that version
supports it. An active Codex run first declares the target with `dashpot work
relocate <path>`; after the old client exits, the resumed hook moves the same
run only when it proves the same Agent Session Identity at that target and no
client remains live or unobservable elsewhere. The resumed session verifies
the preserved binding with `work show`; an unbound session uses `work start`.
A fresh `codex -C <path>` session is the disclosed compatibility fallback and
cannot preserve another session's Agent Run; a person's `/cd <path>` in the
live Codex client likewise starts a new Agent Session, keeping the model's
context but not the run
([Issue work opt-in](docs/agent-sessions.md#issue-work-opt-in)). Claude Code's
own `--worktree` is not used because it places, names, bases, and may reset
Worktrees by its own rules. Each Worktree owns its own `.venv` and
`.dashpot/state/`.

## Design

How the pieces fit — the observation pipeline, the read model, the source and
store seams, and the Textual layer over them — is described in
[`docs/design.md`](docs/design.md). The decisions behind them are in
[`docs/adr/`](docs/adr/), listed in its
[index](docs/adr/README.md).

## Contributing

Every change lands on `main` the same way, whether a human or an agent makes
it:

1. Branch from `main` for the change.
2. Complete the [local review gate](#local-review-gate) and independent review
   as specified in [AGENTS.md](AGENTS.md#independent-review-before-integration).
   Address findings and refresh affected validation and review. Commit with
   the commit hooks installed, then verify coverage evidence still matches,
   unless AGENTS.md exempts the change.
   A commit message line `Closes #N`
   is what closes the Issue on GitHub once the commit reaches `main`.
3. Push the branch and open a pull request targeting `main` after local
   validation and review. The pre-push hook runs the pushed-revision gate in
   [`scripts/check_quality.py`](scripts/check_quality.py) against the pushed
   revision in a detached worktree, so a red gate stops the push. That gate
   deliberately skips the test suite; local coverage has already run it and
   pull-request CI confirms it on Ubuntu under both Python versions, except for
   a documentation-only change, which touches no code and runs neither. Fill in the PR template
   with the review base, source digest, final commit, checks, coverage
   observations, and review findings/dispositions.
4. Watch the latest pull-request CI run to completion with
   `gh run watch <id> --exit-status`. Every required job must pass before
   integration. If the branch changes, validate and review the changes and
   wait for its new CI run. `main` advancing beyond the branch's base is not
   a reason to update the branch; only a textual conflict is.
5. The operator reviews the PR and squash-merges it following the
   [integration procedure](docs/development-integration.md#integrate-a-verified-pr).
   An agent's work ends before this step, with the PR open, its validation
   section recorded, and CI green
   ([AGENTS.md](AGENTS.md#integration-and-rebase)); it neither
   merges the PR nor enables auto-merge. The messages of the branch's commits,
   not the PR body, become the squash commit's body on `main`, so write each to
   be kept. Its title is the subject of the branch's commit when there is only
   one, and the PR title otherwise. Nothing runs CI on
   `main` itself, so the merged result is not verified before it lands. After
   the merge, the operator verifies that remote `main` carries the squash
   commit, synchronizes the local main checkout only through an authorized
   fast-forward, and leaves Worktree cleanup separate.

Issues are labelled and triaged as [`docs/issue-labels.md`](docs/issue-labels.md)
describes.

Agent sessions use the `dashpot-issue-work` skill to declare and verify the
Issue they are working on (see
[Issue work opt-in](docs/agent-sessions.md#issue-work-opt-in)); the expectations
on agents themselves are in [`AGENTS.md`](AGENTS.md).

## Documentation map

These `living` documents carry the detail this README points at:

- [`docs/getting-started.md`](docs/getting-started.md) takes a new user from
  installing Dashpot to seeing their first Agent Session and its Issue work.
- [`docs/installation.md`](docs/installation.md) covers installation, support,
  configuration, diagnosis, upgrades, and removal.
- [`docs/github-rate-limits.md`](docs/github-rate-limits.md) records GitHub's
  rate limits for each authentication method, how Dashpot spends them, and how
  to stay inside them.
- [`docs/releasing.md`](docs/releasing.md) covers release gates, publishing, and recovery.
- [`docs/development-integration.md`](docs/development-integration.md) covers
  Dashpot's required CI ruleset and the integration procedure.
- [`docs/issue-labels.md`](docs/issue-labels.md) defines this Repository's
  Issue labels and how Issues are triaged with them: what each label means,
  who may apply and clear it, and how to tell whether an Issue is free to
  pick up.
- [`docs/domain-language.md`](docs/domain-language.md) defines the terms used in
  the interface, code, and documentation, including the phrasings to avoid.
- [`docs/agent-sessions.md`](docs/agent-sessions.md) documents `dashpot
  integrate` and `dashpot work`, the Work Store, and how a session is
  identified.
- [`docs/agent-harness-server-client-reference.md`](docs/agent-harness-server-client-reference.md)
  compares Claude Code, Codex CLI, and OpenCode hosting, clients, conversation
  identity, and lifecycle, with source and experiment boundaries.
- [`docs/design.md`](docs/design.md) describes how the pieces fit — the
  observation pipeline, the read model, and the seams beneath the interface.
- [`docs/module-index.md`](docs/module-index.md) names the module that owns each
  domain concept, with a line on each module's role, and lists every module
  and asset the package ships.
- [`docs/observability-design.md`](docs/observability-design.md) records how
  Dashpot records its own behaviour as Runtime Events in a local Event Log:
  levels, content, the on-disk fields, and the measurements behind them.
- [`docs/design-research/README.md`](docs/design-research/README.md) indexes
  the design research — the research and analysis behind Dashpot's
  direction: keeping understanding of a codebase, held by a person and by a
  team, as agents author more of it; the friction that keeps it; and the
  work rather than the session as the unit.

[`docs/adr/`](docs/adr/) records architectural decisions, one ADR per
decision, indexed by number in
[`docs/adr/README.md`](docs/adr/README.md).

The top level of [`docs/`](docs/) holds only `living` documents: those above,
[`ci-performance.md`](docs/ci-performance.md), and
[`textual-implementation-notes.md`](docs/textual-implementation-notes.md).
The other documents are grouped by kind, never by `status`, so a document
keeps its path when its status changes. Each kind directory has a `README.md`
index giving every document's title, `status`, and date, newest first. Its
introduction is written by hand; its frontmatter and the table below it are
generated from the documents beside it, as the ADR index is, so a new
document or a changed title, `status` or `date` is listed by running
`uv run python scripts/maintain_docs.py --write-indexes` in the change that
makes it:

- [`docs/research/`](docs/research/README.md) — investigations of upstream
  capabilities, of Dashpot's data access, and of tools Dashpot could build on or
  learn from, made to inform a decision or an implementation.
- [`docs/spikes/`](docs/spikes/README.md) — dated, reproducible experiments
  against a harness, GitHub, or the development suite, with their raw traces
  indexed in [`docs/spikes/measurements/`](docs/spikes/measurements/README.md).
- [`docs/reviews/`](docs/reviews/README.md) — point-in-time reviews and audits
  of the codebase, its models, and its open Issues.
- [`docs/proposals/`](docs/proposals/README.md) — designs and the evidence
  assembled for them, open or superseded.

Two directories sit outside this grouping. The design research above stays a
self-contained corpus in [`docs/design-research/`](docs/design-research/README.md),
with its own index, dating conventions, and cross-links, rather than joining
`docs/research/`: it studies Dashpot's direction, not an upstream capability
behind one decision. [`docs/agents/`](docs/agents/) holds the documents
installed skills read by path, listed below.

[ADR 0042](docs/adr/0042-group-leaf-and-domain-modules-into-subpackages.md)
records the completed package layout and application composition seam.
[ADR 0043](docs/adr/0043-retain-distinct-query-and-collection-adapters.md)
records why query and complete-collection adapters retain distinct contracts,
and [ADR 0047](docs/adr/0047-keep-the-dashboard-screen-as-one-textual-adapter.md)
why the dashboard screen stays one Textual adapter.
[ADR 0105](docs/adr/0105-raise-the-python-floor-to-3-13.md)
records why the Python floor is 3.13, superseding the typing backports
[ADR 0048](docs/adr/0048-adopt-python-3-13-typing-backports-on-the-3-12-baseline.md)
adopted on the 3.12 baseline.
[ADR 0049](docs/adr/0049-interrupt-observation-commands-at-dashboard-exit.md)
records why quitting interrupts the observation commands in flight,
[ADR 0050](docs/adr/0050-describe-every-pane-column-once-for-the-tooltip-and-the-legend.md)
why every pane column describes itself once for both its header tooltip and
the Legend, and
[ADR 0051](docs/adr/0051-adopt-long-lived-peer-dashboard-screens.md)
why the dashboard adopts two long-lived peer screens over shared application
state.
[`CHANGELOG.md`](CHANGELOG.md) records release notes;
[`README-pypi.md`](README-pypi.md) is the compact package-index description.
[`conformance/`](conformance/) documents owned file grammars, and
[AGENTS.md](AGENTS.md) is the working guidance for coding agents.
[`docs/agents/issue-tracker.md`](docs/agents/issue-tracker.md) tells
`code-review` and other skills that look it up by path how to reach this
Repository's Issues.

Every document under `docs/` declares in its frontmatter how it should be read,
so its standing is visible without reading it:

| `status` | Meaning |
| --- | --- |
| `living` | Maintained alongside the code; expected to be current. |
| `research` | A dated investigation. True as of its `date:`, never updated. |
| `proposal` | A direction under review; nothing has been accepted yet. |
| `superseded` | Kept as evidence, and no longer describes the code. |

An ADR's `status` is `proposed`, `accepted`, `amended`, or `superseded`
instead; an `amended` ADR still holds, with the change recorded in its own
Consequences. The `date:` is the decision or research date, not the last edit —
a document that keeps up with the code is `living`, and its date moves with it.

A `superseded` document names its replacement in `superseded-by:`, and an
`amended` one names every ADR that changed it in `amended-by:`. Both are
comma-separated paths written relative to the naming document's own directory,
the way its prose links are, and both are resolved by the gate: a replacement
that is renamed or removed fails the build rather than rotting quietly.

Each ADR's filename opens with the zero-padded four-digit number that prose
and code comments use to name it, and no two ADRs may claim the same one: a
shared number leaves every bare "ADR NNNN" identifying neither document.

[`docs/adr/README.md`](docs/adr/README.md) indexes every ADR by number, with
its title, `status`, and whatever resolved it. It is generated from the ADRs
themselves and gated against them rather than maintained by hand, so it cannot
describe a set of decisions that no longer exists; it carries no number of its own, because it
records no decision, and it declares a document `status` for the same reason.
Its `date:` is its newest ADR's, which makes the file a function of its inputs
and lets the gate compare it whole. A kind index is generated the same way
between two marker comments, below its hand-written introduction, and its
`date:` is its newest document's. The documents of a subdirectory are not its
kind's: [`docs/spikes/measurements/`](docs/spikes/measurements/README.md)
keeps a hand-written index of the retained traces, whose provenance no
frontmatter carries. Run
`uv run python scripts/maintain_docs.py --write-indexes` after adding or
changing an ADR or a document of a kind; it rewrites every generated index, so
it also resolves a rebase conflict confined to them. `--write-adr-index` is
its older name and does the same.

`uv run python scripts/maintain_docs.py` enforces the frontmatter, every
in-repo Markdown link, ADR numbering, the generated indexes' freshness, and the
[module index](docs/module-index.md)'s coverage of every shipped module and asset,
and runs as part of the [quality gates](#quality-gates).

## License

MIT

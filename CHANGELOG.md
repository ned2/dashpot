# Changelog

## 0.1.0 — First release (not yet published)

Dashpot's first alpha release provides a terminal view of declared Issue work,
Git Repository state, Pull Requests, and active coding-agent sessions.

- Observe GitHub Issues or Local Issue Markdown, with complete profiles,
  freshness, and actionable Diagnostics.
- Keep Issues in Markdown and still see the Pull Requests a Project has on
  GitHub. `pullRequestSource` in `.dashpot/config.json` names their repository,
  and `dashpot init --markdown issues --pull-requests OWNER/NAME` writes it. The
  Pull Requests pane, `dashpot pr list`, `⚑`, `X` and the merged Pull Request
  check of `worktree check` and `worktree remove` then work as in a GitHub
  Project. Without the key such a Project still never asks GitHub. An earlier
  development build refuses a configuration that has the key.
- Name the cause when GitHub authentication fails. Every command that fails
  for it, and the Diagnostic the dashboard, `dashpot issue list` and
  `dashpot pr list` show, says on one line which source `gh` used —
  `GH_TOKEN`, `GITHUB_TOKEN` or their GitHub Enterprise Server
  counterparts, or its stored login and the configuration directory that
  holds it — and whether the credential was missing or rejected, with a
  link to "Credentials in a linked Worktree". A command run in a linked
  Worktree says so too. No token is ever printed. A missing credential is
  now read from `gh`'s exit code, whatever its text.
- List the Ready Issues — open, with no blocker still open — from the Issue
  lifecycle selector or `dashpot issue list --state ready`, and see what each
  open Issue waits on in the `WAITING ON` column, with waiting rows dimmed. In
  a Local Markdown Project an Issue waits on an open one that names it under
  `blocking`, even where its own `blockedBy` does not say so.
- See what a Local Markdown Project does not have said as that, not as a
  failure. A Local Issue's comments and Linked Pull Requests read `not kept`,
  and its Issues can no longer be ordered by `COMMENTS`. Without a
  `pullRequestSource` the Pull Requests pane says that Pull Requests are not
  configured and its search box is disabled, and Runtime Stats does not wait
  for GitHub's rate limit. `dashpot init --markdown` says when the directory
  does not exist yet, and the `dashpot-execute-issues` skill stops when the
  Project's Issues are not on GitHub.
- Learn from an empty Sessions pane that no harness is integrated. Where it
  finds none, the pane says `no integrated harness found` and names `dashpot
  integrate <harness>`, instead of `no active sessions`.
- Keep a Local Markdown Project's Issues on show when one of its files is bad.
  An open dashboard keeps the Issues and counts it last loaded, marked stale,
  where it used to empty the Issues pane, and the Diagnostic names the file even
  when it is not valid UTF-8. Searching such a Project now also finds text in an
  Issue's body.
- Learn when a directory of Local Issues cannot be read. The Issues last loaded
  stay, marked stale, or none are shown, and the Diagnostic names the directory.
  Its Issues used to disappear while the rest read as complete, so `dashpot
  issue list --state ready` could list an Issue that was blocked.
  Where the configured path is below a directory that cannot be searched, the
  Diagnostic says that permission was denied, not that the path does not exist.
- See every Open Blocker of a Local Issue in the Issue view, including one that
  only the blocking Issue's file names.
- See which OpenCode or Claude Code session waits for you to answer a
  permission ask. It reads `asking`, with the Glyph `▲` and how long it has
  waited, and comes before every other state in the Sessions pane and the `◈`
  columns. A Sub-agent's ask shows on its session. `dashpot --json` gives an
  Agent Run the state `asking` and gains `askedAt`. For Claude Code, `dashpot
  integrate claude-code` installs a small mod in the configuration directory's
  `skills/dashpot-mod/`, which needs Claude Code 2.1.287 or later and loads
  when a session starts. An existing integration gains it from `dashpot
  integrate --installed`. Without the mod, and in Codex, a session at a prompt
  still reads `running`.
- See which OpenCode Worker waits for you to answer a permission ask. The Issue
  it is assigned to shows `▲` in the Issues pane, where it used to read as
  running, and `dashpot work show` says since when the Worker has been asking.
  In `dashpot --json`, a Worker in an Agent Run's `workers` can have the state
  `asking`, and gains `askedAt`. A Claude Code or Codex Worker at a prompt
  still reads `running`, since Dashpot is not told who asks.
- See each Worker of a Lead in the Sessions pane. Every Worker the Lead assigned
  with `dashpot work assign` has a row under it until the assignment ends, with
  the Worker's Issue and linked Pull Request, what it is doing, and the Worktree
  the Lead declared for it. The title counts the Workers and how many wait for
  you, however short the terminal. A Claude Code or Codex Worker reads
  `working, asks ?`, since Dashpot is not told whether it is the one asking.
  `ISSUE` and `ACTIVITY` now come before `TARGET`, so both stay in view at 80
  columns, and `ISSUE` is clipped at 32 characters.
- See a session that a goal keeps going as running. A turn a Codex goal starts,
  and a Claude Code turn that goes on because its `/goal` is not met, used to
  read `waiting`. For Codex, run `dashpot integrate codex` again and approve the
  new `PostModelRequest` hook in `/hooks`. For Claude Code, `dashpot integrate
  --installed` updates the mod, which a session loads when it starts.
- See a Claude Code session as running while it works on a prompt you queued in
  its terminal. Once the turn before it was over, it used to read `waiting`. The
  same `dashpot integrate --installed` brings the mod that reports it.
- See which waiting Claude Code session has a background command running, whose
  end wakes it without you. `ACTIVITY` reads `waiting on command 5m`, or
  `waiting on 2 commands 5m`, in place of `idle 5m`, and an Agent Run in
  `dashpot --json` gains `backgroundCommands`, `null` when there is none. Codex
  and OpenCode sessions read as before.
- Inspect Worktrees, local and Remote-Tracking Branches, integration state,
  and GitHub Pull Requests. Fetch explicitly; preview and confirm Cleanup.
- Run Dashpot from a Git alias or hook and get the same answers as from the
  shell. Git sets `GIT_DIR` or `GIT_INDEX_FILE` for these, mostly in a linked
  Worktree, and Dashpot then showed clean Worktrees as dirty. With such a
  variable naming another checkout, `branch delete`, `worktree remove` and
  `init` could change a Repository you had not named, or remove a Worktree with
  uncommitted work. The directory now decides. A `GIT_DIR` you set on purpose no
  longer selects a Repository. Git settings and credentials in the environment
  still apply.
- Observe Branches without adding objects to your Repository. The merges that
  tell whether a Branch's work has landed left unreachable objects in it each
  time a Branch moved. They now write to a temporary directory that Dashpot
  deletes. A Repository whose object database you can only read now gets an
  answer in `INTEGRATED`, where it read `⊘`.
- Read a squash-merged Branch as unintegrated once a later commit undoes some
  of what landed, so the Branches pane shows `↑`, `worktree check` lists the
  commits as unmerged, and Cleanup does not offer to delete them. This needs
  Git 2.40. A Branch that changed a file with a name Git quotes, such as
  `café.txt`, is now recognised by its squash commit.
- List a ref under `refs/remotes/` as a Remote-Tracking Branch only when it
  belongs to a configured remote, taking the longest remote name that fits, so
  a remote whose name contains `/` is named whole. A ref such as
  `refs/remotes/pr/511` with no `pr` remote is no longer a Branches row that
  Cleanup cannot delete, is never the Integration Branch, and does not keep a
  detached Worktree's commit. A Cleanup that still names it is refused because
  the ref belongs to no configured remote, not as an unknown Branch.
- Delete a Branch at a remote without publishing your tags. With Git's
  `push.followTags` set, the deletion also pushed annotated tags you had not
  selected, and a remote that refused one made the deleted Branch read as
  refused. With `push.recurseSubmodules=only`, the deletion was skipped yet
  reported as done; it now happens.
- See where the deletion of a Branch at a remote is pushed before you confirm
  it. A remote's `pushurl`, or an `insteadOf` or `pushInsteadOf` rule, can send
  it to another repository than the one the Branch was fetched from. The Cleanup
  preview, its `--json` (`pushDestination`, `fetchedFrom`) and the dialogs name
  the URL and warn when it differs, and a confirmation is refused when either
  URL changed since the preview. When the remote refuses the deletion, the
  reason now comes from the repository it was pushed to. A password or token in
  a URL is no longer shown in a preview, a report or Git's error text.
- Restore a deleted Branch with the printed recovery command and publish nothing
  else. With `push.followTags` set it also pushed tags, and with
  `push.recurseSubmodules=only` it restored nothing.
- Refuse to remove a Worktree while a process the person can see has its
  working directory inside it, such as a sub-agent's command, a background
  command, or a shell. The `process` blocker names each process. The host
  is read through `/proc` on Linux and `lsof` on macOS. When the processes
  could not all be read, as inside a sandbox, a removable Worktree's
  preview and `worktree check` report say so, and their JSON carries it as
  `uncheckedProcesses`.
- Refuse to remove a Worktree that holds another registered Worktree, such
  as one Claude Code's `EnterWorktree` created under `.claude/worktrees/`,
  which an unforced `git worktree remove` would delete unchecked. The
  `nested-worktree` blocker names each one and the command that removes it
  first. The ignored-content inventory no longer follows
  `status.showUntrackedFiles`, so `no` cannot hide it and drop the
  `--delete-ignored` gate, and an inventory Git refuses is an
  `ignored-content` blocker rather than no ignored content.
- Refuse to remove a Worktree that holds a configured Repository Anchor or the
  checkout Dashpot runs from, such as an independent clone in an ignored
  directory, which went with the Worktree, uncommitted work included. The
  `protected` blocker names it. An anchor whose directory is gone does not
  block.
- Refuse to remove a Worktree that holds the Repository of such a checkout
  outside it: the clone it is a linked Worktree of, or its Git directory kept
  apart with `--separate-git-dir`. The checkout kept its files and lost every
  commit that only that Repository had. The `protected` blocker says where the
  Repository is. Where that cannot be read, no linked Worktree is removed.
- Remove a Worktree despite the sub-agents its preview lists as working,
  as a person's Sub-agent Override for exactly that set:
  `dashpot worktree remove PATH --despite-subagents SESSION_ID:AGENT_ID,…`,
  or the Cleanup dialog's toggle. It lifts no other blocker, refuses while
  the processes inside could not all be checked, refuses again when the
  listed set changes or a process appears before a step, and is recorded in
  the Event Log as `cleanup.subagents_acknowledged`. The blockers in the
  Cleanup and `worktree check` JSON gain `sessionId`, `harness` and
  `agents`, set on a `sub-agent` blocker and `null`, `null` and `[]` on
  every other. The bundled skills
  forbid an agent from passing the override.
- Say whose sub-agents hold a Worktree. The `sub-agent` blocker, in the
  Cleanup preview and dialog, `dashpot worktree check` and a refused
  `dashpot worktree remove`, names the session with its location, liveness
  and Issue Binding, then each assigned Worker's Issue and declared
  Worktree, then how many sub-agents are assigned to no Issue, and points to
  the Sub-agent Override. Agent IDs move out of its text into the dialog's
  Details and the JSON's `agents`. The blockers in the Cleanup and
  `worktree check` JSON gain `listing`, which holds the same facts on a
  `sub-agent` blocker and is `null` on every other.
- Remove a finished Worktree while sub-agents are listed as working, without
  the Sub-agent Override. When the Branch's own Pull Request merged its tip
  into the Integration Branch, Git finds the work there, nothing else holds the
  Worktree, no Worker is assigned to it and every record that could say
  otherwise was read, the Cleanup preview and dialog, `dashpot worktree check`
  and `dashpot worktree remove` name the sub-agents as a warning instead of a
  blocker. GitHub is asked at the preview and once more before the first step,
  and the local conditions are checked again before each step. A sub-agent that
  starts or stops in between does not make the preview stale, and the report
  names those listed at the removal. Whatever cannot be told keeps the block,
  and the message says why. Only a person gets this: for an agent the block
  stands. While sub-agents are listed, the remove command `worktree check`
  gives a person is `dashpot worktree remove` rather than Git's. The Cleanup
  and `worktree check` JSON gain `subAgentWarnings`, `finished` and
  `personDoubt`.
- See which Worktrees look finished, and remove them together. The Worktrees
  pane marks each with `⚑` and counts them in its title, from what is already
  observed. `X` there checks every linked Worktree of the Project against the
  conditions above, lists those that pass, all ticked, with the Branches and
  ignored content that go with each, and removes the ones left ticked after one
  confirmation. Each is checked again just before its removal: one that changed
  is skipped with its reason and the others go on. `Escape` stops after the
  Worktree in progress, and quitting then prints the result in the terminal. A
  person has this in the dashboard only; there is no command for it.
- Reach the tick boxes and buttons of the `x` and `X` removal dialogs with the
  arrow keys.
  `Down` from the last tick box goes to Cancel, never to the button that
  confirms, `Left` and `Right` move between the two, and the box that vouches
  for sub-agents is no longer skipped. A message no longer covers the buttons:
  the last removal's goes when the next dialog opens, and any other shows at
  the top of the screen while a dialog is open.
- Observe Codex and Claude Code through opt-in hooks, and OpenCode v2
  through an opt-in plugin. OpenCode v1 is refused. Declare Issue work through a
  Project-local Work Store and the bundled Issue-work skill.
- Name Dashpot's hooks `Dashpot session tracking` in Codex's `/hooks` review,
  which listed each as `Unnamed hook`. Rerun `dashpot integrate codex`, then
  approve them once more in `/hooks`: Codex skips a changed hook until then.
- Give Dashpot's Claude Code hooks 10 seconds rather than 3, so that an
  overloaded machine does not lose their events and show `timed out after 3s` in
  the session. Rerun `dashpot integrate claude-code` to update an existing
  integration; until then `--status` reports a hook update. Codex's hooks keep
  3 seconds, because another timeout would need approving again in `/hooks`.
- Name the file a linked hooks file leads to. `dashpot integrate`, its
  `--status` and its `--remove` name both paths, as `…/settings.json, a link to
  …`, so a change to a file in a dotfiles repository is not missed. The
  installation guide says why hooks in a file shared between machines break.
- Say when a harness's hooks cannot be read. Where the hooks file, OpenCode's
  plugin or the configuration directory is a link that leads to nothing, or the
  file is a directory or in one you may not search, `dashpot integrate <harness>
  --status` names the path and the reason, and `dashpot integrate --installed`
  refuses that harness, refreshes the others and exits non-zero. Both used to call
  it not installed or not integrated.
- Say when Claude Code's hooks are turned off: `dashpot integrate claude-code
  --status` warns when `disableAllHooks` is true in your user settings. It does
  not read a project's settings, `--settings` or managed settings, which take
  precedence and can set it either way.
- Ask Codex whether it runs Dashpot's hooks: `dashpot integrate codex` and its
  `--status` name each hook that is unapproved, changed since it was approved,
  disabled or not loaded, or say that approval could not be checked. `--status`
  also says when a hook update is available.
- Update Dashpot's hooks where they stand in Codex's and Claude Code's hooks
  files. Rerunning `dashpot integrate` moved each after every other hook of its
  event, and Codex keeps approvals by position, so it skipped the hooks that
  moved, another tool's included, until they were approved again. When taking
  out one of Dashpot's Codex hooks still moves another tool's, as `--remove`
  can, the command names the events to review in `/hooks`.
- A session that starts, resumes or is cleared and has not been prompted
  reads waiting, not running with a turn clock ticking from its start. A
  sub-agent it lists still holds it running, and its first prompt starts its
  turn. This covers a Claude Code `/fork` copy and an OpenCode root that is
  created or forked.
- A Claude Code session whose turn is interrupted, or ends in an API error,
  reads waiting rather than running until its next turn stops, unless a
  sub-agent is still working. A sub-agent that ends in an API error no longer
  holds its session running. Run `dashpot integrate claude-code` again to
  subscribe the two events this needs. `Interrupt` needs Claude Code 2.1.335
  or later; 2.1.317, the release verified before, warns about it at every start.
- A Claude Code interrupt or API error that Dashpot's hook reports late, on a
  busy machine, no longer changes what came after it. It could show a working
  session as waiting, list a conversation `/clear` had ended, or lift a
  Cleanup blocker by placing the session at a Worktree it had left or by
  dropping a sub-agent since resumed. A few orders in which the event does not
  say it is late remain, such as a sub-agent resumed within the very turn it
  failed in.
- A `SessionEnd` that Dashpot refuses, because it is older than what the session
  did since or comes from another process, no longer ends the session's Issue
  work. It changes nothing, and its `hook.outcome` says `unchanged`.
- A session that ends after a hook could not observe its process no longer
  stays listed at a Worktree it had left. Its end now also removes its older
  records there that name its process or none, and keeps the sub-agents they
  list as working.
- Use a newer Codex, Claude Code or OpenCode 2.x than the last verified release
  that the README names: it is expected to work, and a break on one is a bug to
  report. The newest releases are checked about every two weeks. An older
  release may work and is not checked. `dashpot integrate opencode` and its
  `--status` no longer warn about another 2.x release.
- The last verified Claude Code release is 2.1.358, up from 2.1.317.
- The last verified OpenCode release is 2.7.0, up from 2.6.7. Where
  `dashpot integrate opencode` or its `--status` refuses OpenCode 1.x or warns
  about a later major release, or `dashpot work start` is refused inside
  OpenCode 1.x, it now says to install OpenCode 2.x rather than one release of
  it.
- A validation gate can run for longer than an hour in OpenCode 2.1.2 or later.
  Dashpot's documents and the `dashpot-execute-issues` skill wrongly said that
  OpenCode kills a command after about an hour. The skill also now says that,
  since 2.7.0, a worker's hand-back arrives only when the background work the
  worker started has ended.
- A lead running the `dashpot-execute-issues` skill under OpenCode no longer
  warns you that every worker edit will ask for permission, nor offers a
  permission rule you don't need. OpenCode has allowed paths outside a session's
  location by default since 2.0.25. The lead offers the rule only if your own
  configuration asks for or denies `external_directory`, and says where in it
  the rule must go to take effect.
- See which Codex or Claude Code release you have, and how it compares with the
  one Dashpot was last verified on. `dashpot integrate` and `--status` name the
  release on `PATH` and say whether it is the last verified one, newer or older,
  as `--status` already did for OpenCode. A Claude Code older than 2.1.335 gets
  a warning, because no hook runs there until a Settings Warning is answered.
  Nothing is refused for it, and a release that is absent or cannot be read is
  reported without failing the command. An `opencode` on `PATH` that fails to
  answer now reads as unreadable, with why, not as absent.
- See when a harness's lifecycle hooks have been failing. `dashpot integrate
  <harness> --status` says in one line how many of its hook runs in the
  Repository failed in the last seven days, with the latest one's time, event and
  class of error and the command that lists them. **Errors only** on the Events
  tab now keeps failed hook runs too, and the outcome column shows each hook
  run's result, marking a failed one `ERROR` as it does a failed span.
- Learn when Codex leaves a token where it can be read. `dashpot integrate codex
  --status` warns when a shell snapshot, the file Codex saves each thread's
  environment to, holds a variable named like a credential and other users of the
  machine can read it, or no running Codex process could have written it. It
  names the variables and the file modes, never a value, and says what to do.
- See how each management command ended in the outcome column of the Events tab:
  `OK`, `refused` or `ERROR`, the last two with the class of error where there is
  one. **Errors only** and `dashpot events --errors-only` now keep a command that
  failed, but not one that refused. Failures there are marked in reverse video
  instead of red, so they are readable with `NO_COLOR` set. An `integrate` that
  failed part-way through a harness counts as failed, whether you named one
  harness or several.
- Read the dashboard's Diagnostics in both default themes, with or without
  `NO_COLOR`. An error or a warning now colours the box behind its text instead
  of the text, which was faint in red and nearly invisible in the light theme's
  yellow.
- Read why a removal is blocked, and what it would cost, in the light default
  theme too. In the dialogs `x` and `X` open, a warning and the `BLOCKED` and
  `AVAILABLE` markers now colour the box behind their text instead of the text,
  which was nearly invisible there.
- Open the Legend in the `ansi-dark` and `ansi-light` themes, where it ended the
  dashboard.
- Tell the coloured symbols of the panes and the Legend from their background in
  every theme that sets one. An Issue's state block now has the same green,
  purple or grey as a Pull Request's, and red is lighter in dark themes. In the
  `ansi-dark` and `ansi-light` themes, the "Confirming will" box of a removal is
  no longer solid red behind its text.
- Read the Event Log with `dashpot events`, merged across a Repository's
  Worktrees and filtered by Agent Session, harness, Issue, Project, kind of
  event, failure, time or level, with or without what ran outside every
  configured checkout; see
  an Agent Session's recent outcomes in `dashpot work show`; and remove old
  Event Log files with `dashpot events remove --before DATE`. The dashboard
  warns with an `event-log-large` Diagnostic past 200 MB.
- `dashpot events --json` prints JSON Lines, one Runtime Event per line under
  its Event Log field names, rather than one `{directories, events,
  unreadable}` document. Unreadable lines and files are reported on standard
  error only, and `directories` is gone. This breaks the earlier `--json`
  shape before the first release. `dashpot events remove --json` still prints
  one document.
- `dashpot events` prints as it reads, one UTC day at a time, so
  `dashpot events | head` stops early. It holds about three days of events
  in memory rather than every event, and it checks only the lines its
  filters may keep. A span stamped more than two days before the day it
  ended prints out of order, and a malformed line of an event the filters
  leave out is no longer reported.
- See a running dashboard's own recent Runtime Events on the Runtime screen,
  opened with `e` or from the command palette: filter them by kind, level or
  errors, follow new events or read back through them, and see every field
  of one. Its Stats tab, on `s`, shows what the dashboard spends on GitHub
  and how its refreshes run.
- Open the events behind a Runtime Stats figure. The Stats tab's rows take
  the arrow keys, and `Enter` or a click on a row ending in `→` — failed
  refreshes, the GitHub requests of the last refresh or of the window, or a
  program's commands — opens the Events tab on the events it counts. Two new
  filters there, Program and Period, can also be set by hand, and `c` clears
  every filter.
- Read a Project's Event Log files on the Runtime screen's Events tab, beside
  the dashboard's own recent events: what hooks, commands and other dashboards
  recorded, for today and yesterday, the last 7 days or all days, through the
  same filters. Only files that changed are read again, `r` reads them all
  again, and the tab counts what it left out and what it could not read.
- Count a dashboard refresh as failed when the work of any observation or
  query it asked for failed; every refresh used to be recorded as successful.
  Its `refresh` span carries the failure's code, so the Event Log gains one
  line per failed refresh at the `standard` level.
- Say when a GitHub rate limit reading was taken. The `github-rate-limit-low`
  Diagnostic and the Stats tab's allowance rows stay until a newer reading
  arrives, so they now give the points left "as of" a time, and no longer
  read as current once the hour has reset. A reading whose reset time cannot
  be read is ignored; it could end the dashboard when the Stats tab showed it.
- Show the dashboard's Open Worktree, copied resume command and refresh
  failure messages as written. Square brackets in a path or an error were read
  as formatting, which dropped the text or ended the dashboard.
- Show Issue and Pull Request titles, Worktree paths, Diagnostics and errors as
  written in every list, the Diagnostics box, the alert and the tooltips,
  including those over a table in an Issue's body. An Issue titled `a[/x]`
  ended the dashboard as soon as its row was drawn, and one titled `a[bold]b`
  read `ab`. A title's `:bug:` now shows as typed rather than as an emoji.
- Review what changed on a Worktree with `d` in the Sessions or Worktrees pane:
  commits since it left the Integration Branch, and staged, unstaged and
  untracked changes. Inside tmux it opens [hunk](https://hunk.dev) in a new
  window; the `review_command` setting runs another tool, inside or outside
  tmux.
- Change the dashboard's keys. The `[keys]` table of the machine-local
  `config.toml` gives an action another key by its ID, such as
  `app.refresh = "F5"`, and the Footer, the Legend, the tooltips and the
  messages name the key in effect. A key that is unknown, fixed or taken by
  another action in the same place keeps every key built in, with a
  Diagnostic that says why. `dashpot --default-keys` opens the dashboard with
  the built-in keys, and the command palette (`Ctrl+P`) now lists the Legend.
- See OpenCode sessions when OpenCode Desktop started the shared service. Desktop
  starts it from its own bundled `opencode-cli`, which Dashpot did not take for
  an OpenCode server, so neither Desktop's sessions nor those of a terminal that
  joined that service were listed, and their agents' `dashpot work start` was
  refused. [OpenCode hosting modes](docs/agent-sessions.md#opencode-hosting-modes)
  now says which other OpenCode clients are observed, and how.
- Show the tmux pane of an OpenCode session with `Enter` in the Sessions pane,
  on the shared service or with `--standalone`, also while the terminal shows
  one of its Sub-agents. Run `dashpot integrate opencode` again to install the
  terminal plugin it needs. When no terminal shows the session, or several do
  and none is the clear choice, Dashpot stays put and says so.
- Install as an isolated Python application with `uv tool install dashpot`.
  Hook publishers work when their installation path contains spaces or shell
  metacharacters. `dashpot integrate` refuses to bind the hooks to a publisher
  inside a linked Worktree, whose removal would break every hook event, and
  `--status` warns about such a binding while its file still exists.
- The Issue-work skill has a root OpenCode session move itself into the
  Issue's Worktree with OpenCode's own session move, carrying a bound Agent
  Run, and back to the main Worktree when the work is done, freeing the
  Issue Worktree for Cleanup. It confirms each move in its next step and
  hands off to a fresh session when a move fails. `integrate --status` now
  reports an Agent Session identity whose freshest hook record is in another
  Worktree as `elsewhere`, not confirmed.
- `dashpot integrate opencode --status` names a confirmed session's Host
  Process mode: the shared service, a `--standalone` client's private
  server, or unknown. A session moves itself, and a `dashpot-execute-issues`
  lead launches workers, only on the shared service; a `--standalone`
  session hands off instead, and a `--standalone` lead stops before any
  worker. Issue work itself stays supported in both modes.
- Document why a session in a linked Worktree can lack the main checkout's
  credentials, such as a direnv-supplied `GH_TOKEN`, and compare the ways to
  supply them: a token in the environment, `gh`'s own login, and a `gh` login
  per project. The guide says which environment each measured harness hosting
  gives an agent's commands, each arrangement's risks in each harness, and how
  direnv can load one shared lookup in every Worktree. The Issue-work skill
  says when `gh` keeps working across a Codex resume or an OpenCode move, and
  where to run an OpenCode handoff.
- The Issue-work skill checks that a session can still reach the Issue Source
  whenever it keeps an Agent Run, after a move or a resume, rather than
  leaving a missing credential to surface when the Pull Request is opened. On
  a credentials failure the agent stops and tells you what failed; it never
  loads another checkout's environment, exports a token, points
  `GH_CONFIG_DIR` elsewhere or runs `gh auth login` for you. Any arrangement
  you set up, or mechanism the repository's agent instructions name, still
  applies.
- The `dashpot-execute-issues` skill says how a sandboxed Codex lead launches
  an experiment that a repository wants run outside every harness session and
  sandbox: by one approved command that leaves the sandbox, or by giving you the
  command where approvals are off. Its workers never launch one.
- The bundled skills tell a Claude Code session, and each worker of a lead,
  to load `EnterWorktree`, `ExitWorktree` and `SendMessage` with `ToolSearch`
  when Claude Code lists only their names, so a tool that is not loaded yet
  is not taken for a refused move, or for no way to report.
- `dashpot integrate <harness>` installs, updates and removes every agent
  skill Dashpot bundles, and `--status` reports each one as installed,
  missing, or with an update available. A directory of a bundled skill's name
  that Dashpot did not write, or one it cannot inspect, is reported and never
  overwritten or removed. A manifest in each managed copy keeps it to exactly
  the files this Dashpot ships across updates, and lets `--remove` take every
  file an earlier release shipped and none the user added.
  `integrate` checks that it can write every hook file, plugin, skill copy
  and agent it would change before writing any, so an unwritable copy refuses
  the installation instead of leaving it part-updated; a write that still
  fails does not stop the others, and every failure is reported together.
  `dashpot integrate --installed` refreshes every harness already
  integrated, and never installs into another; one command can also name
  several harnesses, each standing alone, and `--status` with no harness
  reports every harness. `integrate` records the hook events it registers in
  `.dashpot-hooks.json`, beside the harness's hooks file, so that
  `--installed` adds an event a later release subscribes, and still leaves
  alone a harness whose hooks were partly removed.
- `dashpot integrate opencode` also installs, updates, checks and removes the
  `dashpot-worker` OpenCode agent, whose permissions deny `*session_move` so
  that a worker Sub-agent the `dashpot-execute-issues` skill launches cannot
  move its lead's session by mistake. Three more denies close other ways to do
  that by mistake: creating a session, launching any other agent, and the
  requests a script can make to OpenCode's own API since 2.7.0. A fourth keeps a
  worker from asking a question, which would wait for a person. An agent file of
  that name that Dashpot did not write is reported and never overwritten or
  removed.
- `dashpot integrate opencode --status` warns of every other definition of the
  `dashpot-worker` agent it finds, in OpenCode's agent directories and
  `opencode.json` files, the project's included. OpenCode merges them all, so
  one can undo what Dashpot's denies a worker. Dashpot never changes them. Both
  this report and the one on other copies of Dashpot's plugin cover each
  `.opencode` directory from the working directory up to the filesystem root, as
  OpenCode reads them, not only up to the Git root.
- `dashpot integrate opencode` installs where `OPENCODE_CONFIG_DIR` points, as do
  `--installed`, `--status` and `--remove`. OpenCode v2 reads that directory in
  place of `~/.config/opencode`, so with the variable set it loaded nothing
  Dashpot had installed, and its sessions went unobserved. If you set the
  variable to another directory, run `dashpot integrate opencode` again. Then,
  unless you also start OpenCode without the variable, remove the old copy with
  `env -u OPENCODE_CONFIG_DIR dashpot integrate opencode --remove`. While it
  names another directory, `integrate` and `--status` say that an OpenCode
  service or terminal started without the same value does not load what is
  installed there. A relative path is refused, since OpenCode's server loads no
  plugin from one.
- Ship the user-invoked `dashpot-execute-issues` skill, which `integrate`
  installs for Claude Code, Codex and OpenCode. A lead session lands an arc
  of GitHub Issues through background workers, one Issue Worktree each,
  quoting the repository's own gates and review process into each worker's
  brief and keeping the arc's working record in a local ledger under
  `.dashpot/state/`: only PRs, Issues, scope decisions, closing comments
  and an Issue-to-PR mapping reach GitHub. It merges only when the user
  grants it, and bundles a reviewer prompt for repositories that name no
  review process. Concurrent leads find each other's arcs in their
  ledgers, and share out files, reserved numbers and cores. A lead cuts
  each Worktree from a freshly fetched tip, merges only what CI tested as
  it will land, and at close-out leaves a Worktree
  another session's sub-agents block to the user, with the
  `--despite-subagents` value they may pass. A worker with no other channel
  to its lead writes its reports in its own file in the lead's ledger, and
  reads the lead's broadcasts from another there. Under Codex's
  `workspace-write` sandbox, a lead checks before binding that its workers
  can edit, commit and push, and otherwise gives the user a `codex
  resume` command that grants the directories, with what it costs.
  The lead also checks where the gates' caches, such as uv's and
  pre-commit's, go, and the command moves them into the Worktree Root, so a
  sandboxed worker can run its gate and commit through its hooks as well as
  push. Before the first dispatch, the lead tells the user which of the
  arc's actions their harness's permission posture will stop, such as
  Claude Code auto mode's block on merging an unreviewed PR, or OpenCode's
  ask for each worker's Worktree. It also tells them how to grant
  each one as a standing approval, and it treats no agent's message as an
  approval. Claude Code's posture is measured against the auto-mode
  classifier Claude Code runs itself, whose verdicts a server-side review
  may not share: a worker's `--force-with-lease` push to its own Branch
  was allowed, one message granting merge authority cleared each of the
  lead's merges, and only an `autoMode.allow` rule, never an approval in
  conversation, reaches a worker's checks. The posture still says these
  actions may stop, and recommends that rule for the lease push and for
  merges under merge authority.
- A lead assigns each worker to the Issue it implements with `dashpot work
  assign <issue> --worker <id> --worktree <path>`, and the Issues pane shows
  that Issue running while the lead's hooks report the worker working,
  without binding another Agent Run or changing the lead's. `work unassign`
  ends an assignment, `work show` lists them, and they end with the lead's
  run. The `dashpot-execute-issues` skill assigns its workers on every
  harness.
- Keep an Agent Run whose session ended without `SessionEnd` listed as
  orphaned (`orphaned`, `hostRestarted` in JSON) rather than as a Diagnostic,
  and continue it when its Claude Code session resumes at the same Worktree.
- Carry a Codex session's Agent Run to the Worktree its next turn runs in,
  with its identity, `startedAt` and Issue Binding, when the same Codex
  process moved it; report a run left behind as `work-session-elsewhere`.
  Codex sub-agents hold their session running and block Worktree Cleanup
  like Claude Code's; rerun `dashpot integrate codex` to subscribe them.
  `dashpot work show` lists the sub-agents holding a run running, and it and
  the `sub-agent` blocker say one may have been interrupted, or have failed,
  without Codex reporting its stop, and how to end the session if none is
  still working.
- Say in the `sub-agent` blocker, `work show`, and every offered Worktree
  removal that a Claude Code sub-agent waiting on background work of its own
  is not listed until it resumes: Claude Code reports the same stop for it as
  for a finished one.
- Warn, beside a Worktree offered for removal, of a Claude Code Worker whose
  Lead declared it to work there and that is not listed as working, since it
  may be waiting rather than finished. The Cleanup preview and dialog and
  `dashpot worktree check` name its Issue and the Lead to check with, and
  their JSON gains `unlistedWorkers`. It blocks nothing. The
  `dashpot-execute-issues` skill has a Lead run `dashpot work unassign` for a
  finished Worker, which ends the warning.
- Learn when that warning may be missing. Where another Worktree's Work Store,
  or a record in it, cannot be read, the same places name it and say why, and
  the JSON gains `unreadAssignments`. It blocks nothing.
- Say what happens when one Pull Request closes several Issues. The Agent Run,
  or the Worker, belongs to the primary Issue alone, and the Pull Request names
  the others, which show no Agent Run of their own. Both bundled skills say so.
- Keep a sub-agent listed, holding its session running and blocking
  Worktree Cleanup, while the Host Process that runs it lives, when another
  Host Process takes its session on, as an OpenCode `--standalone` client
  does with a root whose child the shared service runs; it was dropped at
  that process's `SessionStart`, and its exit then cleared the blocker while
  the child still worked.
- Move an OpenCode root's working sub-agents with it when it moves to another
  Project: the other Project's Cleanup now sees them until they stop, where
  they were listed only in the record the root left behind, which their
  stop never reached.
- Support Codex `codex-cli` 0.160.0 on Linux in each measured hosting mode:
  the managed daemon a plain terminal starts, an App Server with attached
  clients, a standalone terminal, and `codex exec`. A real-harness acceptance
  run checks this support on a release bump.
- Keep a Codex Agent Run orphaned, recoverable with `dashpot work start`,
  when its managed daemon is stopped or restarted; an idle unload, a `codex
  exec` exit and a standalone `/exit` still end it.
- Keep a Codex Agent Run when its session is resumed at the same Worktree as
  its managed daemon unloads it. The resumed session's first turn must start
  within 10 s of that unload, which comes about 60 s after the last client
  leaves. A session resumed in its own client takes the run over, with its
  `startedAt`, Issue Binding and Worker Assignments.
- Keep the Agent Run of a Claude Code `--bg` session whose supervisor starts it
  again after its worker is terminated. The run of a `--bg` session that is
  stopped or `/clear`ed now ends 30 s later, once the session has not started
  again; other Claude Code sessions' runs still end at once.
- Tell a resumed Codex session that its Agent Run ended, when its first turn
  comes after that or its own client's exit ended the run. The hook tells the
  agent once, naming the Issue and the `dashpot work start` that starts the
  work again. Dashpot starts nothing itself.
- Tell a Codex session whose managed daemon restarted, or whose client was
  killed, that its Agent Run is orphaned. The hook names the Issue and the
  `dashpot work start` that recovers the run when the session starts again.
  Dashpot starts nothing itself.
- Tell an OpenCode session that its Agent Run is orphaned, once another server
  takes the session up after its own exited. Tell a Claude Code session the
  same at its first prompt when it is resumed at another Worktree than its
  run's. For OpenCode, run `dashpot integrate opencode` again to update the
  plugin.
- Read a Host Process's whole command line when its hooks inherit a narrow
  `COLUMNS`, which had cut a managed Codex daemon's `--managed-daemon` flag
  and could misclassify any Host Process whose adapter reads its arguments.
- Resolve a command a Codex sub-agent runs to its root Agent Session, by the
  `CODEX_SESSION_ID` its shell carries beside its own thread: `dashpot work
  show` lists that session's recent events, and `work start`, `relocate`,
  `stop`, `assign` and `unassign` refuse it as `delegated-session`, naming
  the sub-agent and its session, instead of finding no session at all.
- State a failed Work Store write, such as a permission denied or a full
  disk, as one `dashpot:` line that names the record, with exit 2, from `work
  start`, `relocate`, `stop`, `assign` and `unassign`. All but `relocate`
  printed a traceback and exited 1, which the Event Log read as a crash.
- Forget named sub-agents of a session that is still live, with `dashpot work
  forget-subagents SESSION_ID --agent ID`, repeated for each one. A sub-agent
  that was stopped or interrupted, or a Codex one that failed, may never report
  it, and until now only its session's end freed the Worktrees it blocked. A
  person runs it, having checked that the sub-agent no longer works; the
  bundled skills forbid an agent from running it. The command's Event Log
  outcome names the sub-agents it forgot, as `dashpot.sub_agent.ids`, with or
  without `--agent`.
- Say in the `sub-agent` blocker and `work show`, for a live Codex session the
  managed daemon hosts, that ending the session does not by itself clear a
  sub-agent that never reported its stop, and name the `dashpot work
  forget-subagents` command to run once the session has ended. The blocker's
  `listing` in the Cleanup preview JSON gains `managedDaemon`.
- Say what clears each listed sub-agent by the process that runs it, the same
  in the `sub-agent` blocker, the Cleanup dialog and `work show`. A Codex
  session resumed in its own client was told to end that client, which did not
  clear a sub-agent the managed daemon runs; it is now also given the `dashpot
  work forget-subagents` command to run after. So is a session with a sub-agent
  that another process runs, or whose process Dashpot cannot read; for OpenCode
  the command needs no end first. For a session whose process is gone, `work
  show` no longer says to end its client. `dashpot integrate <harness>
  --status` promises no exit for an unreadable process. The blocker's `listing`
  in the JSON gains `hosts` and `forgetByName`.
- Describe a session by the client that still runs it, in the `sub-agent`
  blocker, the Cleanup dialog and `work show`, when another client of it has
  gone or ended more recently and left a sub-agent listed. They said that the
  session's own process was gone, or that the session had ended, and named what
  clears the listing for the client that had left. Where both ran in one
  Worktree, they say that one process ended the session and that Dashpot cannot
  tell whether another still runs it. The blocker's `listing` in the JSON gains
  `mayRunElsewhere`.
- Suggest `codex --no-daemon`, in the `dashpot-issue-work` skill, for a session
  that should run in its own terminal, and warn against it on the resume of a
  thread the daemon still holds, where it publishes no hooks.
- Tell a lead running the `dashpot-execute-issues` skill how a goal keeps an
  arc going on Codex and Claude Code, how to recover from a Codex worker that
  was interrupted, and that Codex's own `create_worktree` never stands in for
  `dashpot worktree create`.
- Have each Codex worker of the `dashpot-execute-issues` skill first report
  its shell's cache variables and whether `gh auth status` succeeds there,
  never a credential. A lead whose own shell differs, or whose worker cannot
  use `gh`, holds the workers it has not dispatched yet and reports one
  remedy.
- Have each worker of the `dashpot-execute-issues` skill run the repository's
  quickest gate before its first edit, and report a failing baseline instead
  of fixing it. A lead short of cores can skip it. The lead also offers a
  choice of model for each class of Issue, and passes one to a worker only
  where the user directed it.
- Read GitHub's refusal of a request that `gh` sent without a token, as when
  its stored login's keyring is locked, as an authentication failure. GitHub
  words it as a rate limit, so Dashpot told the person to wait for a reset
  that would not help, and held its GitHub queries. The message now says to
  unlock the keyring or log in again, and no Rate Limit Pause starts. A
  signed-in account's rate limit is read as before.
- Name the cause of a GitHub authentication failure in the headless snapshot
  (`dashpot --json`) and in a Repository Anchor's Diagnostic too, as `dashpot
  issue list` does.
- Read an empty `GH_HOST` as unset, as `gh` does. It ended `dashpot issue
  list` with a traceback.
- Print every command failure as one `dashpot:` line, never wrapped, and each
  refusal of an `integrate`, `worktree` or `branch` command as one, even when
  `gh`, Git or a path put several lines in its text. JSON output keeps the
  text as it was.
- State a hook record that `dashpot work forget-subagents SESSION_ID` cannot
  remove as one `dashpot:` line, with exit 2, that names the record, the
  sub-agents already forgotten and those that were not. It printed a
  traceback and exited 1. The command also counts an unreadable record once,
  where it could report one as three.
- Take a Git submodule for the main working tree it is, not for a linked
  Worktree: `dashpot integrate` binds a hook publisher in a submodule's
  `.venv`, and `--status` no longer warns of it. `dashpot worktree create` in
  a submodule now puts Issue Worktrees beside the submodule's checkout by
  default, not inside the outer Repository's `.git/modules/`.
- Read a Local Markdown Project's Issues from the Repository's main working tree
  in every Worktree, so the dashboard and the commands agree wherever they run.
  Issue files may be tracked, untracked or ignored, and
  `dashpot worktree create` needs no commit that holds the Issue. An Issue
  edited on another Branch shows once it reaches the main working tree. A
  message about a missing or malformed file gives its full path. GitHub Projects
  are unchanged.
- List a Git submodule's checkout among its Repository's Worktrees, not its Git
  directory. In a submodule, `dashpot work start` and `work stop` no longer say
  no Agent Session encloses them, `work show` names the run's sub-agents, and
  a session that moves to a linked Worktree takes its one Agent Run along.
  `dashpot worktree check` accepts the checkout, and the dashboard shows it as
  the main Worktree with its Agent Sessions. The `work` commands also find
  what a checkout made with `--separate-git-dir` holds when run in it.
- Refuse a Workspace inventory nested too deeply to read in one line, as any
  other unreadable one, and start with an unknown source revision when a Git
  file of Dashpot's own checkout names a path holding a NUL byte. Both ended
  the command in a traceback.
- Start faster: `dashpot work show` and `dashpot work start` take a little
  over half the time they took, and a Claude Code hook about two thirds. A
  command no longer loads the other commands' modules. Nothing else about any
  command or hook changes.
- Keep an assigned Worker's Issue running in the Issues pane while a sub-agent
  the Worker started, such as its reviewer, is still working, although Claude
  Code reports the waiting Worker as stopped. The `sub-agent` blocker and
  `dashpot work show` group a session's sub-agents under the Worker they work
  for, and count apart those whose parent Dashpot does not know: all of
  Codex's and OpenCode's, and a Claude Code one until its session's next hook
  event. What blocks a Cleanup is unchanged. `workers` in `dashpot --json`
  gain `listed` and `descendants`; in a `sub-agent` blocker's `listing`,
  `workers` gain `listed` and `subAgents`, and the listing gains
  `unknownParentage`.
- Show an OpenCode session whose turn a restarted service resumed as running,
  and let that turn's `dashpot work start` bind, without a fresh prompt. The
  session read unknown under the service that had exited, and `work start` was
  refused as stale. Rerun `dashpot integrate opencode` to update the plugin.
- Show a running OpenCode session where it is after it was moved while Dashpot's
  plugin was not loaded, as in a reload, and only there. It used to stay at the
  old location, with everything it did next, until it was moved again. An idle
  session moved then is shown at its new location from its next activity on.
  Rerun `dashpot integrate opencode` to update the plugin.
- End an OpenCode turn that finished while Dashpot's plugin was not loaded, as in
  a reload. The session went on reading running, and a Sub-agent stayed listed as
  working and blocked Cleanup of the Project's other Worktrees, until it next
  finished a turn. Rerun `dashpot integrate opencode` to update the plugin.
- Never renew, and so never lose, a `gh` login in `dashpot preflight codex`.
  It stops a command that takes too long, and stopping `gh` during a renewal
  can lose the login. A login that `gh` may still renew, or that could not be
  checked, is now `unknown`, with a remedy, where it was `failed`; the
  preflight still exits 2. An inactive account no longer counts. The
  `dashpot-execute-issues` skill tells a Codex lead, as it told each worker,
  never to interrupt `gh auth status`.
- Warn in `dashpot preflight codex` when a launch profile drops your own
  permissions profile, and so its deny rules: when `default_permissions` in your
  Codex configuration names one, and the launch neither selects nor extends it,
  or selects Codex's legacy sandbox, with a profile file that sets
  `sandbox_mode` without `default_permissions`. The warning names the profiles
  only and leaves the exit status alone. The `dashpot-execute-issues` skill now
  offers a Codex user with such a profile the launch that extends it first.
- Never kill a `gh` that may be renewing your login. A GitHub request that timed
  out, quitting the dashboard, or a Remote Fetch that timed out could each stop
  `gh` in the middle and lose the login. Such a command is now left to finish,
  and asked to stop only after two minutes; quitting no longer waits for one.
  Prefer `gh` 2.108.0 or later, since 2.103.0 to 2.107.0 can lose the login even
  when only asked to stop. A Remote Fetch that timed out reads as unknown, not
  failed, and quitting during one says what it waits for.
- Never fetch in a partial clone (`git clone --filter`) while observing or
  cleaning up, where Git could ask `gh` for a login and a Cleanup that timed out
  could then lose it. What Dashpot cannot read there is now unknown, with a
  Diagnostic, and blocks a removal that depends on it; see "A GitHub login that
  expires" for how to bring everything into the clone. `dashpot worktree
  create` still fetches what it needs, and says when it cannot read the base's
  configuration, where it said the base had none.
- Show `⊘`, a comparison unavailable, for a Branch whose commits were counted
  but whose content Git could not compare. It showed `↑`, as if its work had not
  landed. A Cleanup preview says the same; in its `--json`, such a target's
  integration `state` is now `unknown` and its blocker `unknown-integration`,
  where both were `unintegrated`; it still blocks, and still counts the commits.
- Learn why a Branch's content could not be compared with the Integration
  Branch. `dashpot worktree check` said only that its commits were not reachable,
  as for work that has not landed. It now says that it cannot tell whether the
  Branch is integrated and gives Git's reason, such as an object Git could not
  read. The Cleanup preview, its `--json` and the dialogs give the reason too.
  What was blocked stays blocked.
- Read a GitHub GraphQL error typed `RATE_LIMIT` as a rate limit whatever its
  message says, as one typed `RATE_LIMITED` is.
- Refuse a Workspace inventory whose anchor cannot be resolved, such as one in
  an unknown user's home directory or holding a NUL character, in one line that
  names the Workspace and the anchor. It ended the command in a traceback.
- Refuse any other path that names an unknown user's home directory, such as
  `~nosuchuser/x`, in one line that names what gave it: `--workspace`,
  `--config`, `--state-dir`, `--worktree-root`, the paths `dashpot worktree
  check`, `worktree remove`, `work relocate` and `work assign` take, and
  `DASHPOT_WORKTREE_ROOT`. Each ended in a traceback. The dashboard still opens
  when `XDG_CONFIG_HOME` or the `worktree_root` setting names one, on default
  settings, with a Diagnostic that says why, and when `XDG_STATE_HOME` or
  `DASHPOT_STATE_DIR` does, without Agent Runs.
- Say why `dashpot work start` is refused when a command carries OpenCode's
  variables without the mark Dashpot's plugin gives an agent's command, also in
  a shell under an `opencode-pty` daemon whose own server has been replaced, as
  an update can do. There the refusal said only that no session encloses the
  command. `dashpot integrate opencode --status` now gives the same reason as a
  refused command, there and below a running server.
- Keep a sub-agent listed, and its Worktree out of Cleanup, when its session's
  record says another process runs it but not readably which, or names the
  session's own process unreadably. The session's next event took the sub-agent
  as its own process's, or dropped it. The same holds for every sub-agent of a
  record whose `subagentProcesses` as a whole is damaged: they were let go when
  the session's own process exited. Each is now listed until it stops, or until
  you run `dashpot work forget-subagents`.
- Keep a listed sub-agent's block on a finished Worktree for a command in a
  shell under an `opencode-pty` daemon whose own server has been replaced, as
  below a running server. A command there that carried none of OpenCode's
  variables was taken for a person's. The message now names OpenCode's shell
  daemon. A dashboard started there no longer lists finished Worktrees to remove
  together with `X`. What you type yourself with OpenCode's `!` is held back
  too, as it is below a running server: use a shell of your own.
- Recognise the checkout of a Repository made with
  `git init --separate-git-dir`. `dashpot worktree check` accepts it, and the
  dashboard and `dashpot --json` show it as the main Worktree, where they showed
  the Git directory as an unavailable one. Git does not record where that
  checkout is, so the dashboard must run in it or have it as a Repository
  Anchor. Otherwise the Git directory stays listed, with a Diagnostic that says
  so. Where Dashpot knows the checkout, a sub-agent listed there now blocks the
  removal of the Repository's other Worktrees, as in any Repository. Where it
  does not, as from a linked Worktree with no anchor that is the checkout,
  Cleanup refuses to remove a linked Worktree, since it cannot read the
  sub-agents and Worker Assignments recorded there. The `checkout-unknown`
  blocker says to run it from the main checkout or to list that as an anchor.
- Refuse to remove a Worktree when a store Dashpot reads for its occupants
  cannot be listed, as when its permissions were changed. It used to read as
  empty, so an occupied Worktree could be removed. The `work-store` blocker, or
  the new `hook-store` one, names the store, the reason and how to repair it.
  While the machine's global hook store cannot be listed, no Worktree can be
  removed. The dashboard and `dashpot work show` say which store they could not
  read.
- Name the checkout, not the Git directory, in a Branch's `checkedOutAt` in
  `dashpot --json`, for a Git submodule and for a Repository made with
  `git init --separate-git-dir`.
- Keep a sub-agent listed, and its Worktree out of Cleanup, while the process
  that runs it is still running, in three more cases where a session has run in
  two processes: the second process moves the session onto the record that lists
  the sub-agent, the session ends without its hook finding a process, or that
  record names no process and the second process exits. Dashpot forgot the
  sub-agent in each.
- Refuse `dashpot work start`, and every other `work` command that needs its
  session, in a shell OpenCode runs that inherited another harness's session,
  such as Codex's, when OpenCode's server has been replaced since, as an update
  does. The command acted for the other session, which could start, switch or
  end its Issue work. It was already refused while the server ran, and where
  Dashpot's OpenCode plugin is loaded these shells make no such claim.
- Say in `dashpot integrate <harness> --status` that an identity is rejected,
  and why, where `dashpot work start` refuses it because the command runs in
  another harness, such as Codex's identity in a shell OpenCode runs. The report
  called it confirmed.
- Say in `dashpot integrate <harness> --status` that an identity is confirmed
  only where `dashpot work` goes by it. When the environment claims live
  sessions of two harnesses, the report calls each ambiguous, names both, and
  gives the `DASHPOT_AGENT_SESSION` setting that chooses one. When
  `DASHPOT_AGENT_SESSION` names another harness's session, it calls the
  harness's own identity overridden and names the session that `work` goes by
  instead. It could call any of these confirmed.
- Say in `dashpot integrate <harness> --status` when the record of an ended or
  exited session is kept because it supersedes an older one that still lists a
  working sub-agent, and name that sub-agent. The report called every ended
  record that lists no sub-agent a legacy one that the next observation prunes.
  It now also says when it cannot tell, and names a store of session records it
  cannot read instead of counting it as empty.
- Keep a harness's command line out of Dashpot's files. A session's hook record
  held the whole of it, with any secret among the arguments, such as an inline
  `claude --settings` value. It now holds only whether the process is Codex's
  managed daemon. A record written before loses the rest when Dashpot next writes
  or removes it, once you have upgraded. `ps` can still show a command line, so
  keep secrets off it.
- Switch between the Dashboard and Issues & Pull Requests with much less lag.
  Each switch rebuilt both screens' Footers and restyled every widget of the screen
  it showed, though neither had usually changed.
- Refuse a Claude Code sub-agent's `dashpot work start`, `stop`, `relocate`,
  `assign`, `unassign` and `forget-subagents`, which would change the Issue work
  of the whole session, and tell it that they belong to the main session. `work
  show` and the main session's own commands run as before. `dashpot integrate
  claude-code` adds the `PreToolUse` hook that does it, as does `dashpot integrate
  --installed` where no hook is missing. It is a safety net: it reads the common
  ways to write such a command and lets any other run.
- Trust the age of the last fetch in the Branches pane and the Cleanup preview. A
  fetch in any Worktree now counts, whichever one Dashpot runs in. A fetch that
  could not reach its remote no longer reads `just now`, nor does `git fetch .`.
  Where Git has kept no time the pane says `remote fetch time unknown`, and
  `dashpot --json` gives `fetchedAt` as `null` with the new `fetchedAtUnknown` as
  `true`. `remote never fetched` now means that Git has no record of a fetch.
- See a shallow clone's `INTEGRATED` answers change as soon as you fetch the
  history it lacked. An open dashboard kept the old ones until a Branch moved.
- Combine a GitHub search that quotes a value with a column sort. A `sort:`
  inside the quotes, as in `label:"needs sort: review"`, no longer stops the
  Issue headers from sorting, and one typed after a value such as
  `milestone:"v1 (beta)"` is no longer missed, which left a header claiming an
  order the rows did not have. A `SORT:` or `Sort:` no longer stops the headers
  either: GitHub reads only the lowercase `sort:` as an order.
- Read one line, not a traceback, when `dashpot events --since` is given an age
  or an instant outside the possible dates, or a command is given an Issue Number
  of thousands of digits. A number of more than 18 digits matches no Issue.
- Observe a Repository whose Worktree lock reason gives a process id of
  thousands of digits. Whether that process still runs reads as unknown, and the
  Worktree stays locked and cannot be removed. One such lock ended `dashpot
  --json` and `dashpot worktree check` in a traceback.
- Run `dashpot init` twice at once without losing a configuration. The second
  run now says `already configured`. It used to replace the first one's file with
  new Project and Repository identities, or delete it when its own write failed.
  A symbolic link in the file's place is left alone.
- See why Git failed when you start `dashpot`, or run `dashpot --json` or `dashpot
  init`, below the root of a checkout. When Git timed out, was not installed, or
  refused a checkout another user owns, Dashpot showed the Projects in
  `workspaces.json` instead, and `init` said that it must run inside a Git
  repository. `--timeout` now also bounds the first Git command of every command
  that takes it, which always had five seconds.
- See what in a checkout's Python code uses a function, class or value, and what
  it uses, with `dashpot map FILE:LINE --print`, or `--json` for a program: calls,
  what reads and sets a value, where a function is named without being called, and
  which methods override which. A use that cannot be told for certain is shown as
  possible, and what was not looked for or could not be read is said. It needs [ty](https://docs.astral.sh/ty/),
  which you install yourself. It never lets a project's settings have ty run uv, which
  could run the project's own build code.
  It is experimental, and may change in any release.
- See the same as a picture with `dashpot map FILE:LINE --draw`, with callers on
  the left and what the function uses on the right. It fits the terminal, or the
  `--size` you give. This is experimental too.
- Move over that picture in the terminal with `dashpot map FILE:LINE` alone: the
  arrows select and open what is past an entry, `Enter` goes into one, and
  `Backspace` goes back. This is experimental too.
- Read the code of what is selected under that map, with the lines that make the
  link marked. `c` hides it, `Space` opens and closes a group, `/` filters by name
  or path and says how many entries it hides, and `o` changes the order of what a
  function uses. This is experimental too. A `[keys]` setting that gives one of
  these keys to `app.quit` now clashes with the map's own, and is refused as any
  clash is.
- Go from that map to your editor and back. `v` opens what is selected at its line,
  with the `editor_command` of your settings, or in tmux with `$VISUAL` or `$EDITOR`.
  `dashpot map FILE:LINE --goto`, which any editor can run, moves the map that is open
  on the checkout to that place. This is experimental too.
- Have `dashpot map` ask a project's own ty or basedpyright, once you have said that you
  trust its Repository. Nothing that a project can change runs before that, and your own
  ty needs no trust. Where nothing else can answer, the command asks you at a terminal;
  `dashpot trust add`, `remove` and `list` give, take back and show your answers, which
  are kept outside the Repository.
- See how the Python files of a checkout build on each other with
  `dashpot map --draw`: every import in layers, each file or directory above
  what it imports, with lines for a directory you name. It names any file that
  could not be read. It needs [ruff](https://docs.astral.sh/ruff/) 0.8 or newer,
  which you install yourself outside the Repository's Worktrees. It is
  experimental, and may change in any release.
- Find your way into a checkout's code from the top: `dashpot map`, with a directory or
  nothing, opens the map of all imports. `Enter` opens a directory, goes into a file to
  what it defines, and from there into a function's map, and `Backspace` comes all the
  way back. `dashpot map FILE` starts at what that file defines. `a` marks all that a
  file leads to, `f` shows only that, and `c` lists the imports file by file. In a
  function's map, `i` shows its file among the imports and `m` shows them all. The new
  keys can be changed under `[keys]`. This is experimental too. A `[keys]` setting that
  gives one of these keys to `app.quit` or to another key of the map now clashes, and
  is refused as any clash is.
- Find any file or directory in the map of a checkout's imports: `/` searches by part of
  a path, and `Up` and `Down` go through what matches. It says so where a match is a test
  or another file that the map leaves out. The list that `c` shows now names the line of
  each import: `Tab` goes to it, and `v` opens the selected import's line in your editor.
  The maps, their code and `--draw` can be read in light and dark themes alike, and a
  terminal of 80 columns shows the most used keys. This is experimental too. `[keys]`
  has the new `map.search`, which clashes with another key of that map set to `/`.
- Explore the code of a checkout without leaving the dashboard: `3` shows the Code
  Map of the one you started it in, beside the Dashboard and Issues & Pull Requests.
  Nothing of it is read before you first show it, and `r` there reads the map again.
  `Enter` goes from the imports into a file and on into a function's map, and
  `dashpot map FILE:LINE --goto` reaches this map too. The language server starts with
  the first function, and is stopped after ten minutes without a question, before a
  Cleanup removes its Worktree, and when Dashpot ends. This is experimental too. A
  `[keys]` setting that gives `3` to another action of these screens or of the map, or a
  key of the map to an action offered on every Peer Screen, now clashes, and is refused
  as any clash is.
- Stop the dashboard with `SIGTERM`, `SIGINT` or `SIGHUP` as with `q`: it restores the
  terminal, ends what it runs, and exits with 128 and the signal's number. Like `q`, it
  waits for a fetch or a Cleanup that is under way.
- See what changed in a Worktree as functions rather than lines: `m` on a row of the
  Sessions or Worktrees pane lists each new or changed function, class and value by file,
  since the commit that `d` compares with. Tests are folded, and what was deleted is
  counted. `Enter` goes into a file or function, and `Backspace` comes back. This is
  experimental too. `[keys]` has the new `dashboard.map-changes`, which clashes with
  another key of those panes set to `m`.
- See what the marks on the Code Map mean without leaving it, in the dashboard and in
  `dashpot map`: a row on top names the Worktree and has a few words for each mark, which
  `l` hides. Messages, and what you type to search or filter, are in that row too, so the
  map no longer changes its size for them. `?` opens everything that is known of the map
  in full: what it leaves out, what is in doubt file by file, every mark, and the keys.
  A file that could not be read in full is marked `!` and no longer `?`. This is
  experimental too. `[keys]` has the new `map.show-marks`. If you gave `l` to another
  key of the map, or to an action offered on every Peer Screen, it now clashes: Dashpot
  says so and uses its built-in keys until you choose another.
- Read what the screen you are on shows, and nothing of the others: `?`, now "Info" in the
  key bar, opens that screen's keys, then its columns and symbols, and last what every
  screen shares. It used to open the whole Legend, with every column of every pane before
  the first key. That is still in the command palette (`Ctrl+P`) as Legend. The key keeps its
  ID, `app.legend`, so a `[keys]` setting for it needs no change.
- Read what is selected on the Code Map, and what the map leaves out or doubts, in three
  rows under it that never move: `Path`, `Imported by` and `Imports` at the left, and
  `Left out`, `In doubt` and `Notes` at the right. They take the place of the sentences
  that were over and under every map, which `?` has in full, so more of the map fits.
  What was not looked for is never called `none`. This is experimental too.
  `dashpot map --draw` prints the same sentences as before.

This release establishes the first compatibility baseline. Documented commands,
JSON key sets and semantics, Local Issue Markdown, and `.dashpot/config.json`
remain compatible within 0.1.x, except what is called experimental. Breaking changes require a new minor version and
release notes. Python internals and exact terminal layout are not extension
interfaces.

The release supports Linux x86-64 only, with CPython 3.13–3.14, Git 2.39+, and
gh 2.100.0+ for GitHub-backed Projects. macOS is planned for a later release. See
[installation and support](docs/installation.md) for the required host/harness
acceptance and [the release checklist](docs/releasing.md) for publication gates.

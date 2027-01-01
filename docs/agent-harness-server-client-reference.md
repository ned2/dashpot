---
status: living
date: 2027-01-02
---

# Agent harness server and client reference

This reference explains how Claude Code, Codex CLI, and OpenCode host
conversations, connect clients, execute tools, and report lifecycle changes.
Use it to distinguish conversation identity from the processes and connections
that serve it, and to choose the right upstream interface without repeating
three separate investigations.

Dashpot's proposed integration behavior belongs in the
[agent runtime lifecycle design](proposals/agent-runtime-lifecycle-design.md), the
[OpenCode integration design](proposals/opencode-integration-design.md) and the
[Codex relocation and handoff design](proposals/codex-relocation-handoff-design.md), not
in this reference. The [domain language](domain-language.md#observation) defines
Dashpot's Agent Session and Agent Run; upstream products' terms are preserved
below where their meanings differ.

## Scope and evidence

This reference consolidates the Codex workflow research supplied from the main
checkout, the Codex and Claude comparison notes, and the reusable findings from
the [OpenCode experiment](spikes/opencode-identity-lifecycle-spike.md), the
[Claude Code experiment](spikes/claude-code-identity-lifecycle-spike.md), the
[Codex experiment](spikes/codex-identity-lifecycle-spike.md), the
[Cleanup handoff feasibility experiment](spikes/cleanup-session-handoff-feasibility-spike.md)
on both, and the
[Claude Code 2.1.285 changes experiment](spikes/claude-code-2-1-285-changes-spike.md). Each
experiment remains a dated evidence record with its fixtures and trace;
maintain general server/client facts here instead of creating another
comparison note.

Each evidence entry below dates what it measured or read. Current
documentation and source branches can change independently of an installed
binary. Version-sensitive commands and identity mappings need checking when
the last verified release changes. Statements marked as inference or unverified
are not runtime findings.

What the evidence leaves unmeasured, by harness:

| Harness | Limits |
| --- | --- |
| Codex | `/cd`, `/new` and `/resume` inside a terminal, `/worktree`, the interactive `codex --worktree`, Codex Desktop's worktree setup and cleanup, Remote Control pairing, the Code Mode remote host, general stdio behavior beyond the linked 0.162.0 permission controls, and other operating systems unmeasured; the pinned source reading remains the only account of those modes |
| Claude Code | Remote Control attachment, SDK, agent teams, cloud, and plugin-distributed channels untested; supervised process shapes on macOS unmeasured; Remote Control server mode refused to start without a claude.ai login; resume of a mid-turn background session, the desktop app, and `--setting-sources` forwarding to spawned sessions unmeasured |
| OpenCode | `opencode web`, ACP, the SDK's own server, `--server <url>`, remote servers, the desktop app, editor extensions and other operating systems unmeasured; OpenCode 1.x is refused, so its measurements describe no supported mode |

Each harness's evidence below is a list, oldest first, with one entry per
measurement or source reading. A new measurement, a rerun of an earlier one
included, adds its own entry at the end of its harness's list and edits no
other. Two measurements added at once then conflict only at the list's end,
and keeping both sides' entries resolves it
([integration and rebase](../AGENTS.md#integration-and-rebase)).

### Codex evidence

- Current official documentation, reviewed on 2026-09-13, and the pinned
  `rust-v0.154.0` source and post-release `main` PRs, read statically the
  same day.
- An isolated Linux experiment on `0.155.1` (2026-09-19): two root threads on
  one `app-server --listen`, fork, sub-agent, second client, client
  departure, interrupt, unsubscribe and unload, `codex exec` and
  `exec resume`, competing resume on both routes, SIGKILL and SIGTERM of the
  server, and stored-thread resume with a `cwd` override.
- A second isolated experiment the same day on the managed daemon: `--remote`
  and plain terminals attached to it, a controller's `thread/resume` and
  `turn/start` `cwd` overrides on a loaded thread, a turn queued behind a
  running one, terminal exit and unload.
- A third isolated experiment (2026-09-20) on the sequential
  `codex resume <id> -C <path>` route with no daemon, with the daemon holding
  the thread loaded, and after the daemon unloaded it.
- The [#161 acceptance run](#hosting-modes-and-daemon-autostart-at-01593) on
  `0.159.3` (2026-10-01): daemon autostart, standalone and plain terminals,
  `remote-control start`, input joined to a running turn, and Dashpot's
  lifecycle through the managed daemon, extended (2026-10-02) for
  [#355](https://github.com/ned2/dashpot/issues/355) with sub-agents that
  outlive their parent's turn and a sub-agent's interrupt, and rerun on
  `0.160.0` (2026-10-02) for [#375](https://github.com/ned2/dashpot/issues/375)
  with the fixture daemon's updater off, for
  [#374](https://github.com/ned2/dashpot/issues/374) with a child interrupted
  while its sibling works and the parent's own turn interrupted, and for
  [#356](https://github.com/ned2/dashpot/issues/356) with the managed
  daemon's `SessionEnd` deferred to a settler and the daemon's hooks
  inheriting a terminal's `COLUMNS`.
- The [#356 acceptance run](#managed-daemon-restart-and-stop-at-01600) on
  `0.160.0` (2026-10-02): the managed daemon's unload, `daemon restart` and
  `daemon stop` with a turn running, the `SessionEnd` hook clamp, a detached
  process outliving the hook and the daemon, and threads reloaded into the
  replacement.
- The [#479 run](#codex-exec-signals-at-01600) on `0.160.0` (2026-10-05):
  SIGINT, SIGTERM and SIGKILL to detached `codex exec` processes.
- The [9 October changelog review](research/harness-arc-orchestration-research.md#codex-changelog-since-01600-2026-10-09)
  (2026-10-09) of the stable releases after the measured 0.160.0 baseline
  through 0.162.0. It identifies changes to Worker mail, permissions, unload
  and history inheritance, and the experiments needed before updating these
  runtime claims.
- The [0.162.0 permission and Guardian experiment](spikes/codex-worker-permissions-spike.md)
  (2026-10-13): waiting-Lead approvals, denied-read/network preservation
  after write escalation, code-mode turn-grant isolation, and strict/default
  Guardian stops beside ordinary interruption. Strict Guardian mail wakes a
  waiting parent; decline, default Guardian and ordinary interruption do not.
  Every interruption still lacks `SubagentStop` in that run's observed
  windows, leaving Dashpot's Worker activity and Sub-agent Cleanup blocker in
  place. The local reconnect protocol control preserves full-access launch
  parameters, but does not qualify workspace-write restoration; its server
  executes no commands.
- The #161 acceptance run rerun on `0.166.0` (2026-11-03) for
  [#701](https://github.com/ned2/dashpot/issues/701).
- The [#666 run](#fresh-worker-dynamic-tools-and-delegation-metadata-at-01660)
  on `0.166.0` (2026-11-03): a client-defined dynamic tool reaching fresh and
  full-history multi-agent v2 Workers with `multi_agent_v2_dynamic_tools` off
  and on, across follow-up, compaction and an app-server restart, with
  Sub-agent creation activity and turn lineage.
- The [#668 run](#managed-worktrees-at-01660) on `0.166.0` (2026-11-03): the
  managed-worktree tools in standalone, daemon-attached, untrusted,
  `codex exec` and app-server-client threads, asynchronous creation, a
  duplicate request, a second request at the default base, a missing ref, an
  interrupted creation, failed registration, resume, an independent
  app-server and a daemon restart reading the attachments,
  `codex exec --worktree`, and Dashpot's preparation and Cleanup preview
  beside them.
- The [#663 run](#unload-and-resume-at-01660) on `0.166.0` (2026-11-03),
  recorded in the [unload and resume experiment](spikes/codex-unload-and-resume-spike.md):
  the managed daemon's idle unload, a sequential resume with the
  execute-issues grants straight after the client exits, at the same
  Worktree and after `work relocate`, an unload whose cleanup is slowed past
  the ten-second shutdown warning and past the writer lock's thirty-second
  coordination wait, and a thread whose starting client disconnected during a
  blocked required MCP startup.
- The [#399 run](#sub-agent-interruption-at-01660) on `0.166.0`
  (2026-11-03): Esc on a parent's own thread and on a child chosen in the
  agent picker, in daemon-attached and standalone terminals, and the parent
  model's `interrupt_agent` on a working child.
- The [#398 run](#managed-daemon-restart-with-a-turn-running-at-01660) on
  `0.166.0` (2026-11-03), extending the #356 acceptance run:
  `daemon restart` with one thread's turn running and another idle, and every
  scenario of the 0.160.0 run repeated.
- The #161 acceptance run and the
  [#678 launch qualification](#codex-lead-launches-at-01800) rerun on `0.180.0`
  (2026-12-27) for [#738](https://github.com/ned2/dashpot/issues/738), the
  second with the launches that replace a resume command 0.180.0 refuses, and
  resumes started while the managed daemon still holds the thread.
- The [#717 run](#resume-inside-the-settlers-window-at-01800) on `0.180.0`
  (2026-12-27): sessions with a bound Agent Run resumed as the managed daemon
  unloads them, in their own client and on the daemon, against Dashpot before
  and after its fix. [#753](https://github.com/ned2/dashpot/issues/753) reran it
  (2026-12-28) with what the resumed session's model is told once its run ended.
- The [shared-server terminal spike](spikes/shared-server-session-terminal-spike.md)
  on `0.180.0` (2026-12-28) for
  [#770](https://github.com/ned2/dashpot/issues/770): what a daemon-attached
  terminal's title, arguments, files and connection say about the thread it
  displays, through `/new`, `/resume`, exit, a killed client and a second client
  on the same terminal.
- The [#659 run](#shell-snapshots-at-01800) on `0.180.0` (2026-12-28): which
  inherited variables Codex writes to its shell snapshot files, who can read
  them, when they go, and what each way of avoiding them costs.
- The [status line spike](spikes/codex-status-line-terminal-spike.md) on
  `0.180.0` (2026-12-28) for [#776](https://github.com/ned2/dashpot/issues/776):
  what a daemon-attached terminal's status line, read with tmux, says about the
  thread it displays, in each state of the composer and while one client takes
  the terminal over from another, beside the title and its tmux hook.
- The [#659 keyring run](#a-keyring-login-in-the-sandbox-at-01800) on `0.180.0`
  (2026-12-29): what a `codex exec` command can reach of an unlocked GNOME
  Keyring in each sandbox, with network access on and off.
- The [#720 run](#goal-turns-at-01800) on `0.180.0` (2026-12-29): which hooks a
  goal turn runs, completed, failed and interrupted, and what Dashpot shows of
  it.
- The `rust-v0.180.0` source, read on 2026-12-31 for
  [#927](https://github.com/ned2/dashpot/issues/927) and not measured: a
  [failed sub-agent](#a-failed-sub-agent-at-01800) publishes no `SubagentStop`.
- The [#942 run](#the-first-turn-after-a-daemon-restart-at-01800) on `0.180.0`
  (2027-01-01): the first turn of a thread the managed daemon's replacement
  reloaded, with and without a client's resume, and a turn cut off by a short
  `shutdownGraceSeconds` that Codex continued by itself.
- The [#862 run](#a-workers-push-with-a-keyring-login-at-01800) on `0.180.0`
  (2027-01-01): a Worker's `gh` and its pushes with a login only in the
  keyring, in the Lead's own client and under the managed daemon, with network
  access on and off.

### Claude Code evidence

- Current official docs, reviewed on 2026-09-13, and Python SDK source.
- An isolated Linux experiment on `2.1.276` (2026-09-18): headless, resume,
  fork, subagent, and background supervisor/worker modes.
- A second on `2.1.278` (2026-09-19): interactive sessions on a
  pseudo-terminal with a development channel, `EnterWorktree` and
  `ExitWorktree` from each launch state, channel delivery during a turn and
  beside a background job.
- A third on `2.1.285` against `2.1.280` (2026-09-30): sub-agents under bypass
  and auto mode, interactive turns, resume of a running background session,
  `--desktop`, `--bg` workspace trust, and `--setting-sources`.
- A fourth on `2.1.285` (2026-10-01): `ps` process names and argument vectors
  of the supervisor, PTY hosts, spares, and workers through abrupt exit and
  respawn.
- A fifth on `2.1.285` (2026-10-01): what sub-agent hooks carry and where a
  sub-agent's hooks place it.
- A sixth on `2.1.286` (2026-10-01), through Dashpot's real publisher:
  worktree tools, a shell `cd`, supervised worker replacement, respawn and
  idle eviction, repeated on `2.1.287` (2026-10-02).
- A seventh on `2.1.286` (2026-10-02), also through Dashpot's real publisher:
  when `EnterWorktree` accepts a linked Worktree outside `.claude/worktrees/`,
  from each launch state and after resume, repeated on `2.1.283` and
  `2.1.287`.
- The [#479 run](#background-session-environment-at-21287-and-21289) on
  `2.1.287` and `2.1.289` (2026-10-05): `--bg` sessions dispatched from
  headless sessions' shells, the environment they get, a `--settings` `env`,
  and the dispatching session's `cd`.
- The sixth experiment's run repeated on `2.1.317` (2026-11-03) for
  [#701](https://github.com/ned2/dashpot/issues/701).
- The [#736 run](#turns-cut-short-at-21358) on `2.1.358` (2026-12-27): turns
  ended by an interrupt or an API error in a headless client, a terminal and
  an attached background worker, and what `2.1.317` makes of a subscription
  to `Interrupt`.
- The [#530 run](#how-a-background-session-ends-at-21358) on `2.1.358`
  (2026-12-28), through Dashpot's real publisher: a `--bg` session's worker
  terminated, killed, crashed, stopped and cleared, and when its supervisor
  starts it again. The sixth experiment's run was repeated with it.
- The sixth experiment's run repeated on `2.1.358` (2026-12-27) for
  [#737](https://github.com/ned2/dashpot/issues/737).
- The [#787 run](#turns-cut-short-at-21358) on `2.1.358` (2026-12-28), through
  Dashpot's real publisher: an `Interrupt` or `StopFailure` hook that finishes
  after a later turn, a `/clear`, an `EnterWorktree` or a sub-agent's
  resumption.
- The third experiment's run and the
  [worker mechanics run](spikes/claude-code-worker-mechanics-spike.md#on-21358)
  repeated on `2.1.358` (2026-12-28) for
  [#755](https://github.com/ned2/dashpot/issues/755).
- The [#472 run](#sub-agents-waiting-on-their-own-background-work-at-21358) on
  `2.1.358` (2026-12-28): sub-agents that end a turn with a background
  command, a monitor or a sub-agent of their own still running, in a
  terminal, through Dashpot's real publisher.
- The [#474 run](#sub-agent-placement-and-parentage-at-21358) on `2.1.358`
  (2026-12-28), extending the fifth experiment: which Worktree a sub-agent
  touches and which agent started it, by hook, shell, metadata file and
  transcript, in headless, interactive, auto and `--bg` sessions.
- The [#531 run](#permission-prompts-at-21358) on `2.1.358` (2026-12-29):
  when a session's transcript is written while a permission prompt is open and
  once it is answered, in interactive, auto and `--bg` sessions.
- The [#531 listing run](#what-claude-agents---json-changes-at-21358) on
  `2.1.358` (2026-12-29): what running `claude agents --json` costs, whether it
  takes the login refresh lock, and what it changes in a configuration
  directory.
- The [#531 mod run](#what-a-mods-sessionstate-event-says-at-21358) on
  `2.1.358` (2026-12-29): what a mod hears of permission prompts and their
  answers, in terminal, `--bg` and stdio sessions, what watching costs, and
  where a mod does not load.
- The [#531 asking run](#permission-prompts-through-dashpot-at-21358) on
  `2.1.358` (2026-12-29): what Dashpot keeps and shows of a permission prompt
  with its managed mod installed, in terminal and `--bg` sessions, with
  sub-agents, across a Worktree move and after a kill.
- The [#659 run](#credentials-at-21358) on `2.1.358` (2026-12-29): which
  sessions' commands get a credential, by where it is kept, when a supervisor
  takes a new environment, and which command lines and files hold a value that
  was inherited or given with `--settings`.
- The [#518 run](#how-a-headless-client-exits-at-21358) on `2.1.358`
  (2026-12-29), through Dashpot's real publisher: whether a `claude -p` client
  publishes `SessionEnd` as it exits, in each output mode, and what a bound one
  leaves when it is killed.
- The [#720 run](#goal-continuations-at-21358) on `2.1.358` (2026-12-29): what
  hooks and a mod hear when a goal that is not met continues a turn, and what
  Dashpot shows of it.
- The [#517 run](#waiting-on-a-background-command-at-21358) on `2.1.358`
  (2026-12-29): what a session's `Stop` lists of the commands it left running,
  whether a `/clear`, an exit to the background or a `/compact` goes on listing
  them, and what Dashpot shows of it.
- The [#879 run](#queued-prompts-at-21358) on `2.1.358` (2026-12-30): what a mod
  hears of a prompt queued in the terminal, taken in or run as a turn of its
  own, and what Dashpot shows of that turn.
- The [#944 run](#refusing-a-sub-agents-command-at-21358) on `2.1.358`
  (2026-12-31): which Bash calls run a hook with an `if`, how Dashpot's refuses
  a sub-agent's `dashpot work` commands and no other's, what the model is shown,
  and what a hook that fails lets through.
- The [#937 run](#background-leads-and-their-sub-agents-at-21358) on `2.1.358`
  (2026-12-31), through Dashpot's real publisher: whether a `--bg` session whose
  turn has ended keeps its process for 75 minutes while a sub-agent works, and
  what becomes of a sub-agent when that process is killed.
- The [#702 run](#several-clients-on-one-background-session-at-21358) on
  `2.1.358` (2027-01-01), through Dashpot's real publisher: what two
  `claude attach` clients on one bound `--bg` session change, and what each way
  of leaving one does.
- The [#697 run](#where-a-language-server-runs-at-21358) on `2.1.358`
  (2027-01-01), with a stub server: where a session's language server runs once
  the session has left the Worktree it started the server in, and whether it
  outlives the session.
- The #937 run [repeated](#background-leads-and-their-sub-agents-at-21358) on
  `2.1.358` for #989 (2027-01-01), under a stricter verifier.
- The [#1014 run](#resuming-away-from-an-orphaned-run-at-21358) on `2.1.358`
  (2027-01-02), through Dashpot's real publisher: what the model is told when a
  killed session is resumed at another Worktree, and when a killed `--bg`
  session's process is replaced.

### OpenCode evidence

- An isolated Linux experiment on `1.18.30`, legacy plugin path
  (2026-09-12), with that release's source and the official docs, the docs
  reviewed again on 2026-09-13.
- The [#393 experiments](spikes/opencode-v2-spike.md) on `2.0.22` (2026-10-02
  and 2026-10-03): the shared service and its plugin instances, shell
  identity, Sub-agents, moves, `--standalone`, idle eviction, and the plugin
  API Dashpot's plugin uses.
- The [#407 acceptance run](#the-shared-service-through-dashpot-at-2022) on
  `2.0.22` (2026-10-03), through Dashpot's real plugin and helper: the TUI,
  `opencode run` and the API against the shared service, `--standalone`
  clients, the npm layout, foreground and background Sub-agents, forks,
  moves, plugin edits, repairs, reloads and removal, deletion, and the
  service replaced by 2.0.21 and back, stopped and killed.
- The [#423 self-move acceptance run](spikes/opencode-v2-self-relocation-acceptance.md)
  on `2.0.22` (2026-10-04).
- The #407 acceptance run rerun on `2.2.5` with `2.2.4`, and the #423 run
  rerun on `2.2.5`, both on 2026-11-03 for
  [#701](https://github.com/ned2/dashpot/issues/701).
- The #407 acceptance run rerun on `2.6.7` with `2.6.6`, and the #423 run
  rerun on `2.6.7` with nested Sub-agents added, both on 2026-12-28 for
  [#759](https://github.com/ned2/dashpot/issues/759).
- The [shared-server terminal spike](spikes/shared-server-session-terminal-spike.md)
  on `2.6.7` (2026-12-28) for
  [#770](https://github.com/ned2/dashpot/issues/770): a TUI plugin's view of
  its client's session, the shared tab strip, titles, the service's API, and a
  `--standalone` server's terminal and parent.
- The [#526 run](#a-service-restart-with-turns-running-at-267) on `2.6.7`
  (2026-12-29), through Dashpot's real plugin and helper: the shared service
  stopped, and killed, with sessions working, waiting on an ask, interrupted
  and idle, what the next service resumes, and what a plugin can ask of it.
- The [#527 run](#permission-asks-at-267) on `2.6.7` (2026-12-29), through
  Dashpot's real plugin and helper: permission asks answered each way, two at
  once, a Sub-agent's, interrupted, deleted, and open when the plugins reload
  and the service stops or is killed; and a question.
- The [#775 run](#which-session-a-terminal-displays-at-267) on `2.6.7`
  (2026-12-29), through Dashpot's real terminal plugin, installer and `Enter`:
  clients of the shared service and `--standalone` ones that switch, are
  suspended, closed, killed and reloaded, and records that cannot be written.
- The [#659 run](#credentials-at-267) on `2.6.7` (2026-12-29): whose
  environment and which `gh` login the commands of a session and of its
  Sub-agents get on the shared service, and which files hold a value.
- The [#865 run](#an-inherited-identity-below-an-orphaned-shell-daemon-at-267)
  on `2.6.7` with `2.6.6` (2026-12-30), through Dashpot's real hook, plugin and
  helper: whose session identity a shell carries on a server started from
  another harness's shell, before and after another release replaces that
  server.
- The #407 acceptance run rerun on `2.7.0` with `2.6.7`, with commands that
  outlast the idle timeout added, and the #423 run rerun on `2.7.0` with a
  worker's requests to OpenCode's API added, both on 2026-12-30 for
  [#935](https://github.com/ned2/dashpot/issues/935).
- A [#912](https://github.com/ned2/dashpot/issues/912) check on `2.7.0`
  (2026-12-30), whose runner and trace are not retained: what the shared
  service, a terminal and a `--standalone` one load
  [with `OPENCODE_CONFIG_DIR`](#configuration-and-connection-ownership) unset,
  empty, absolute, relative, or set on one of the two.
- The [#1014 run](#telling-a-session-that-its-run-is-orphaned-at-270) on `2.7.0`
  (2027-01-02), through Dashpot's real plugin and helper: which model request
  first carries a message the plugin adds to a session that another server ran.

## Shared concepts

The following are explanatory terms for comparing the products, not additional
Dashpot domain entities:

| Concept | What it describes | What it does not establish |
| --- | --- | --- |
| Conversation | Stored history and its native identity; possibly loaded for execution | A live process, active turn, or attached client |
| Turn and tool execution | Work performed for a request within a conversation | Permanent conversation lifetime |
| Executing worker | Process hosting the agent loop or tool execution | A unique conversation in every harness mode |
| Server or supervisor | Service exposing control or managing workers | That each conversation shares that service's PID |
| Client and subscription | A terminal, editor, browser, or protocol connection controlling or observing work | Ownership of the conversation's entire lifetime |
| Checkout / Worktree | Files against which commands execute | Conversation identity, process identity, or exclusive access |

“Restart the backend” is ambiguous across these products. Name whether it means
replacing a shared agent runtime, restarting a supervisor while workers survive,
or restarting one conversation's worker. Likewise distinguish a disconnected
client, an idle conversation, an unloaded conversation, and deleted history.
The product sections below supply the evidence for these distinctions.

### Hosting comparison

| Mode | Controller and execution | Conversation concurrency | Evidence of ownership |
| --- | --- | --- | --- |
| Codex App Server | TUI/custom client to app-server; execution host is a separate connection | Multiple threads per app-server, measured as one `codex` process hosting root, forked, and sub-agent threads with their shells and hooks below it | Native thread IDs and thread/turn events; measured: a departing client changes nothing, a second client attaches to a loaded thread without a hook, and a competing resume from another process is refused while the server holds the thread |
| Claude interactive Remote Control | Web/mobile controls an existing local session | One remote session per interactive process | Local conversation continues when Remote Control disconnects |
| Claude Remote Control server | Anthropic-routed clients to a local server | Multiple sessions; exact worker ancestry unverified, and the server refused to start under an API key alone | Server session management, distinct from browser attachment |
| Claude background supervisor | Agent view/attach controls supervised workers | One worker process per background session, measured as supervisor → PTY host → worker | Measured: a replacement supervisor adopts surviving workers with unchanged pids and session IDs |
| Claude Python Agent SDK | Application controls its default CLI subprocess | Persistent client keeps one conversation; separate calls can own separate workers | Transport owns subprocess lifecycle |
| OpenCode serve | HTTP/SSE or attached CLI to one backend | Multiple native sessions sharing the measured backend PID | Native session events and command-scoped plugin context |

Source details, deployment boundaries, and caveats are in each harness section.
Sharing a server is independent of sharing history, sharing checked-out files,
or having multiple clients operate on the same conversation. It does not by
itself establish inter-agent collaboration, lower model costs, or safe parallel
edits. Distinct Worktrees isolate ordinary checked-out files while retaining
shared Git metadata; process isolation does not supply file isolation.

### Compaction and conversation switches with a sub-agent working

Measured under [#448](https://github.com/ned2/dashpot/issues/448) at Claude
Code 2.1.289, Codex 0.160.0 and OpenCode 2.0.22, each with a sub-agent
holding a command open across the action
([spike](spikes/session-start-on-a-live-session-spike.md)). In every case the
sub-agent kept working.

| Action | Claude Code | Codex | OpenCode |
| --- | --- | --- | --- |
| Compaction, by command or automatic | `PreCompact`, a `SubagentStop` for the summarizer with no `SubagentStart`, `SessionStart` `compact` on the same session and process, `PostCompact`; no `SessionEnd`, and no `Stop` for a manual `/compact` | `PreCompact`, `PostCompact`; `SessionStart` `compact` on the same session and process at the next turn, or mid-turn for automatic compaction; no `SessionEnd` | Runs as, or inside, an execution of the root; compaction events of its own, and no `session.created` |
| Clear or new conversation | `/clear`: `SessionEnd` `clear`, then `SessionStart` `clear` with a new id in the same process; the sub-agent reports under the new id | `/clear`: `SessionStart` `clear` on a new thread, `/new`: `SessionStart` `startup`; the old thread gets no `SessionEnd` then, and its sub-agent stops on it | Not measured |
| Switch conversation | `/resume <id>`: `SessionEnd` `resume`, then `SessionStart` `resume` naming the other session; `/branch`: `SessionEnd` `resume`, then `SessionStart` `fork`; the sub-agent follows to the new session | A second client resuming a loaded thread publishes no `SessionStart` | A client or TUI attaching to the root publishes no `session.created` |

### Sub-agent mechanics

How a session starts background sub-agents, hears from them and continues them.
The session that starts one is its parent here. Each harness's experiment
measured it with a loopback model in place of a real one:
[Claude Code 2.1.287](spikes/claude-code-worker-mechanics-spike.md),
rerun on [2.1.358](spikes/claude-code-worker-mechanics-spike.md#on-21358),
[Codex 0.160.0](spikes/codex-worker-mechanics-spike.md) on the managed daemon, and
[OpenCode 2.0.22](spikes/opencode-v2-worker-mechanics-spike.md) on the shared
service. What a cell says is measured unless it is marked documented, which
means read from the harness's source or tool schema, as the experiments mark it.

| Harness | Launch and limit | Messages while it runs | Completion | Resume | Location | Interruption |
| --- | --- | --- | --- | --- | --- | --- |
| Claude Code | `Agent` with `run_in_background: true` returns at once with an id; the background is the default (documented). A launch past `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS` fails; the default's value was not measured ([launch](spikes/claude-code-worker-mechanics-spike.md#1-launch)) | `SendMessage`, either way. To `main`, it starts a turn in an idle parent. A busy receiver gets it at its next tool round ([report](spikes/claude-code-worker-mechanics-spike.md#2-mid-flight-report)) | A `<task-notification>` with the final message wakes an idle parent, and reaches a busy one at its next tool round ([completion](spikes/claude-code-worker-mechanics-spike.md#3-completion)) | `SendMessage` to the finished sub-agent's id, with its transcript kept ([resume](spikes/claude-code-worker-mechanics-spike.md#4-resume)) | Every command starts in the parent's directory; `EnterWorktree` is refused ([location](spikes/claude-code-worker-mechanics-spike.md#6-location)) | `Esc` leaves it running. A headless interrupt or the parent's `TaskStop` stops it with no `SubagentStop` ([interruption](spikes/claude-code-worker-mechanics-spike.md#7-interruption-and-session-end-or-delete)) |
| Codex | `spawn_agent` returns at once. By default v2 holds 3 sub-agents open at once and v1 6 (v1's documented); `agents.max_threads` sets the number ([launch](spikes/codex-worker-mechanics-spike.md#1-launch)) | v2: `send_message` to `/root` only queues. An idle parent is not woken, and a busy one sees it at its next model request. v1: a sub-agent has no tool for it ([report](spikes/codex-worker-mechanics-spike.md#2-mid-flight-report)) | Starts no parent turn, so the parent stays in its turn and calls `wait_agent` ([completion](spikes/codex-worker-mechanics-spike.md#3-completion)) | v2: `followup_task`; v1: `send_input`. Each starts a turn with the earlier context ([resume](spikes/codex-worker-mechanics-spike.md#4-resume)) | Every command starts in the parent's directory; no spawn argument sets another (documented) ([location](spikes/codex-worker-mechanics-spike.md#6-location)) | Interrupting the parent's turn leaves it running. `interrupt_agent` lets its running command finish, with no `SubagentStop` ([interruption](spikes/codex-worker-mechanics-spike.md#7-interruption)) |
| OpenCode | `subagent` with `background: true` returns at once. Its source sets no limit on how many run (documented); a parent and three sub-agents ran at once. By default a sub-agent could start none of its own ([launch](spikes/opencode-v2-worker-mechanics-spike.md#1-launch-and-concurrency)) | From its shell, `opencode run --session <parent>` starts a turn in an idle parent. A busy one gets it at its next step, and the call blocks until that turn ends. A prompt to a running sub-agent steers it ([report](spikes/opencode-v2-worker-mechanics-spike.md#2-mid-flight-report), [steering](spikes/opencode-v2-worker-mechanics-spike.md#4-resume)) | A synthetic message with the final text wakes an idle parent, and reaches a busy one at its next step ([completion](spikes/opencode-v2-worker-mechanics-spike.md#3-completion)) | `subagent` with the child's `sessionID`, in the same child session with its history ([resume](spikes/opencode-v2-worker-mechanics-spike.md#4-resume)) | Its shell starts in the parent's directory. Its `session_move` tool can move itself, or the parent, unless a permission rule denies it ([location](spikes/opencode-v2-worker-mechanics-spike.md#6-location)) | Interrupting the parent's turn leaves it running; deleting the parent deletes it ([interruption](spikes/opencode-v2-worker-mechanics-spike.md#7-interruption)) |

**Codex has two sets of sub-agent tools,** and a thread gets one when it starts
([how it is chosen](spikes/codex-worker-mechanics-spike.md#choosing-the-tool-set),
documented). `features.multi_agent_v2` selects v2; otherwise the model's catalog
entry decides, and a model whose entry names no version gets v1.

| | v2, namespace `collaboration` | v1, namespace `multi_agent_v1` |
| --- | --- | --- |
| Tools | `spawn_agent`, `send_message`, `followup_task`, `wait_agent`, `interrupt_agent`, `list_agents` | `spawn_agent`, `send_input`, `wait_agent`, `resume_agent`, `close_agent` |
| `wait_agent` | Takes `timeout_ms`: 30 s by default, 10 s at least and an hour at most (documented). Returns on any message or completion, and does not name the sub-agent | Takes `targets` and `timeout_ms`, and returns each finished sub-agent's final text |

`agents.max_threads` is another name for
`agents.max_concurrent_threads_per_session` (documented). A finished sub-agent
counts until Codex unloads it. From 0.162.0 unread mail no longer prevents that,
and `followup_task` reloads one
([measured](spikes/codex-worker-mail-eviction-spike.md#answers)).

A v2 spawn that names no `fork_turns` forks the parent's full history into the
sub-agent
([documented](#fresh-worker-dynamic-tools-and-delegation-metadata-at-01660)).

**Measured on later releases:**

- **Claude Code 2.1.358** offers interactive and `--bg` sessions
  [no `run_in_background`](#sub-agent-placement-and-parentage-at-21358). It
  sends the parent the same `completed` notice for a sub-agent that
  [waits on its own background work](#sub-agents-waiting-on-their-own-background-work-at-21358)
  as for one that has finished.
- **OpenCode 2.6.7** runs every sub-agent in the background, lets a sub-agent
  start its own, and sends the parent a `<background-result>` when one goes idle
  ([boundaries at 2.6.7](#the-shared-service-through-dashpot-at-2022)).

The experiments also measured how a sub-agent loads skills
([Claude Code](spikes/claude-code-worker-mechanics-spike.md#8-skill-loading-and-disable-model-invocation),
[Codex](spikes/codex-worker-mechanics-spike.md#8-skill-loading),
[OpenCode](spikes/opencode-v2-worker-mechanics-spike.md#8-skill-loading)).

## Codex CLI and App Server

### Entry points and hosting choices

| Entry point | What it selects |
| --- | --- |
| `codex`, `codex resume <id>`, `codex fork <id>` | Interactive start, resume, or history fork |
| `codex --remote <endpoint>` | TUI attached to an existing app-server |
| `codex app-server --listen <endpoint>` | Explicit protocol listener for a client integration |
| `codex remote-control` | Foreground managed Remote Control |
| `codex remote-control start` / `stop` / `pair` | Managed daemon lifecycle and short-lived device pairing |

These are distinct CLI routes. Bare `codex` selects the interactive UI; that
alone does not prove one process per conversation. Managed Remote Control and
custom protocol listeners serve different integrations.
[Developer commands][commands] The
[Codex experiment](spikes/codex-identity-lifecycle-spike.md) exercised
`codex app-server --listen` with raw protocol clients, `codex exec`, and
`codex exec resume` on `0.155.1`; the
[handoff feasibility experiment](spikes/cleanup-session-handoff-feasibility-spike.md)
measured `codex --remote` and plain `codex` terminals on the managed daemon
at the same release; Remote Control pairing is documented and source-read,
not measured.

Installed `0.154.0` help additionally exposes `codex agents` for browsing the
shared local daemon, and `codex app-server daemon` with `start`, `restart`,
`stop`, `version`, `bootstrap`, and Remote Control enable/disable subcommands.
See [the managed daemon](#the-managed-daemon-and-attached-terminals-at-01551)
for what `0.155.1` measured of it.

### Documented server model

App Server multiplexes threads with separate turns and tool items. Its
bidirectional JSON-RPC wire format omits the `jsonrpc` field; initialize each
connection. `thread.id` identifies a conversation, whereas `thread.sessionId`
identifies its live session-tree root; the documentation says forks share it,
but the pinned `0.154.0` code and fork test give a forked root thread its own,
and the `0.155.1` measurement agrees with the code: a fork's `sessionId` is
its own `id`, and only a sub-agent thread reports its parent's
(see [Transport, execution host, and identity boundaries](#transport-execution-host-and-identity-boundaries)).
[App Server protocol][server]

| Operation or field | Meaning |
| --- | --- |
| `thread/start`, `thread/resume`, `thread/fork` | Create, reload stored identity, or copy history into a new identity |
| `thread/read`, `thread/loaded/list` | Read without loading/subscribing; enumerate loaded threads |
| Thread status | `notLoaded`, `idle`, `systemError`, or `active` |
| `turn/interrupt` | Stop a turn |
| `thread/delete` | Delete history |
| `thread/closed` | Unload runtime |
| Thread/turn cwd | Conversation execution context, distinct from one command's cwd |

Subscriptions are connection-scoped. After the last subscriber leaves, the
documentation says a thread can remain loaded until thirty minutes without
subscribers or activity; the pinned `0.154.0` code default is sixty seconds,
and the `0.155.1` measurement unloaded an unsubscribed root thread after
60,067 ms
(see [Loaded threads, overrides, and unload](#loaded-threads-overrides-and-unload)).
Ephemeral threads have different persistence. Apart from the measured unload
delay, these are current protocol contracts, not local measurements.
[App Server lifecycle][server]

### When this arrangement is useful

**Several independent efforts in one interface.** The desktop app presents
parallel work across projects and lets a person switch among chats. A server
hosting several conversations is a natural implementation of that workflow:
each conversation can retain its own progress while the interface changes focus.
The workflow is documented; this explanation of its architectural fit is an
inference, not a claim about every desktop release's process topology.
[Desktop app documentation][app]

**Foreground work plus background changes.** OpenAI recommends Worktrees for
independent parallel chats and for scheduled tasks that should not disturb the
foreground checkout. Handoff moves a chat between Local and its Worktree for
inspection, testing, or continued background work. A managed Worktree is
typically dedicated to one chat; a permanent Worktree can host multiple chats.
[Worktree documentation][worktrees]

**An interface on another device.** Remote lets a phone start or continue work,
send instructions, approve actions, and inspect changes. Execution and files stay
on the connected computer or its development environment. This is a concrete
product example of separating the controller from execution; the documentation
does not establish that every Remote connection uses the public app-server
transport. [Remote documentation][remote]

**A custom terminal or embedded client.** A protocol client can present
several threads' progress and approval requests in one interface.
[App Server clients][server]

### Compared with separate sessions in feature Worktrees

The practical comparison below is an architectural inference from those APIs,
the CLI connection options, and the documented Worktree workflows.
[Developer commands][commands] [Worktree documentation][worktrees]

| Concern | Separate Codex sessions | Conversations on a shared app-server |
| --- | --- | --- |
| Parallel feature work | Independent conversations can work in parallel. | Independent conversations can also work in parallel. |
| File isolation | Separate Worktrees separate checked-out files. | The same Worktree separation applies. |
| Context | Each conversation has its own history. | Sharing a server does not merge conversation histories. |
| Supervision | Separate terminal clients typically require switching among tabs or windows. | A client can combine progress and approval handling for several conversations. |
| Programmatic control | A controller needs a connection or integration for each separately hosted runtime. | A controller can address individual conversations through one server connection. |
| Remote access | Depends on the terminal or remote-client arrangement. | Clients can explicitly connect to the server over a supported transport. |

For independent feature implementation, the principal benefit of shared hosting
is easier supervision and control. It does not inherently improve the coding
work itself. A client could, for example, show that one conversation is running
tests, another needs approval, and a third has finished, with controls for each.
This is an integration opportunity: the benefit depends on a client using the
protocol, rather than merely on the conversations sharing a PID.

### Conversation and server lifetimes

OpenAI documents `SessionEnd` for the main thread when an open conversation is
archived or deleted, Codex closes normally, or the conversation has been idle
without a connected client for thirty minutes. Switching away or unsubscribing
does not immediately end it. Hook common fields include `session_id`; subagent
hooks use the parent's session ID. The `0.155.1` measurement confirms the
parent's `session_id` on every sub-agent hook, `SessionEnd` at the unload of
an unsubscribed root thread and at graceful server exit, and no `SessionEnd`
after SIGKILL of the server; the archive, delete, and thirty-minute
interactive cases remain documented, not measured. [Hook documentation][hooks]

Consequently, a live server process alone cannot establish whether a particular
conversation is loaded, active, or waiting. A conversation can end while the
server continues hosting others. These are lifecycle inferences from the
documented separation between the server and its conversations.

[server]: https://learn.chatgpt.com/docs/app-server
[app]: https://learn.chatgpt.com/docs/app
[worktrees]: https://learn.chatgpt.com/docs/environments/git-worktrees
[remote]: https://learn.chatgpt.com/docs/remote
[commands]: https://learn.chatgpt.com/docs/developer-commands?surface=cli
[hooks]: https://developers.openai.com/codex/hooks

### Transport, execution host, and identity boundaries

For a custom connection, a documented loopback pair is:

```bash
codex app-server --listen ws://127.0.0.1:4500
codex --remote ws://127.0.0.1:4500
```

The commands run in separate terminals. Stdio uses JSONL; Unix sockets use
WebSocket handshakes. WebSocket listeners use `ws://`; clients can use `wss://`
through TLS termination, with `--remote-auth-token-env` for bearer authentication.
App-server is an experimental integration surface. [Developer commands][commands]

App-server normally starts a local Code Mode host. `--code-mode-host` selects
an outbound remote host connection shared by its threads, independently of the
inbound `--listen` endpoint. Consequently, the client machine, orchestration
server, and tool execution host need not be the same machine. A client's local
checkout and environment should not be assumed to configure remote execution;
the exact remote configuration and hook execution mapping remains unmeasured.
With the default local host on Linux at `0.155.1`, every measured shell and
hook was a direct child of the single `codex app-server` process, and process
sweeps of the fixture `CODEX_HOME` taken while the threads were idle found no
other process; that the local Code Mode host is not a separate process in
that configuration is an inference from those idle snapshots, since a helper
alive only during a turn would not appear in them. `--code-mode-host` was not
exercised. [Code Mode host][server]

Shell `CODEX_THREAD_ID`, hook `session_id`, per-conversation `thread.id`,
shared `thread.sessionId`, and delegated `agent_id` must not be assumed
interchangeable across every mode. At `rust-v0.154.0` the pinned source
establishes the root-thread mapping: hook `session_id` is the session's
`SessionId`, which equals `thread.sessionId`; a new or forked root thread
takes `SessionId::from(thread_id)`, so for root threads hook `session_id`,
`thread.id`, `thread.sessionId`, and shell `CODEX_THREAD_ID` carry the same
UUID, and the fork test asserts `thread.session_id == thread.id`. A non-root
delegated agent reuses its parent's session ID. The documentation sentence
that forked threads keep the root's session ID does not match this code. The
mapping across remote execution hosts remains unverified.
[Identity source][identity-source] [Fork test][fork-test]

The `0.155.1` measurement confirms the root and fork mapping and supplies the
child mapping the source reading left open. For a root thread and for a fork,
`thread.id`, `thread.sessionId`, hook `session_id`, shell `CODEX_THREAD_ID`,
and the shell `CODEX_SESSION_ID` that `0.155.1` exports beside it are one
UUID, and a fork's UUID is new. A sub-agent spawned with `spawn_agent` is its
own loaded thread whose `thread/read` reports `parentThreadId` and
`sessionId` = the root; its shell exports `CODEX_THREAD_ID` = the child id and
`CODEX_SESSION_ID` = the root id; every hook it triggers carries `session_id`
= the root, `agent_id` = the child id, `agent_type` = `default`, and its own
`turn_id`; and it publishes no `SessionStart` or `SessionEnd`. A hook's
`session_id` is therefore parent-scoped and does not identify the executing
child; only `agent_id` and the child's own shell claim do. Hook processes
receive `CODEX_HOME` and no thread variable
([measured identity](spikes/codex-identity-lifecycle-spike.md#scenario-results)).

### Thread ownership and competing resume

Evidence in this subsection is static reading of `rust-v0.154.0`, which
includes [PR #43253][pr-43253], except where a paragraph names the `0.155.1`
measurement.

The local thread store takes one advisory OS lock per thread,
`<CODEX_HOME>/thread-writer-locks/<thread_id>.lock`, when a `Session` is
constructed for a new or resumed thread. A second process's `try_lock`
receives `WouldBlock` and the resume fails with `thread <id> already has an
active writer` (JSON-RPC `-32600`). The lock carries no PID, heartbeat, or
expiry; it is released when the guard drops at thread shutdown or when the
process exits, and a leftover file after an abrupt exit is reclaimed by the
next acquisition's stale sweep. Ownership persists while the owner is idle:
the regression tests complete a turn in the first app-server, still receive
the conflict from a second app-server on the same `CODEX_HOME` (even with a
different SQLite directory), and succeed only after the first shuts down.
Different `CODEX_HOME`s never conflict. [Writer lock][writer-lock]
[Ownership tests][ownership-tests]

Measured at `0.155.1`: while an app-server held an idle thread, `codex exec
resume <id>` exited 1 with `thread-store conflict: thread <id> already has an
active writer` and ran no command or hook, and a second app-server's
`thread/resume` returned `-32600` with the same message while its
`thread/read` succeeded with status `notLoaded`. The lock directory then held
`.coordination.lock` and one `<thread_id>.lock` per loaded thread, the
sub-agent's included. After SIGKILL of the server the lock files stayed on
disk, and a replacement server's `thread/resume` of the same thread succeeded
without any cleanup; after SIGTERM only `.coordination.lock` remained
([measured ownership](spikes/codex-identity-lifecycle-spike.md#scenario-results)).
The TUI's read-only fallback below is source reading only.

The interactive TUI at this tag is backed by an embedded app-server, so bare
`codex resume <id>` takes the same lock. On conflict the TUI falls back to a
`thread/read` snapshot: it shows the transcript read-only with a notice that
the conversation is open in another app, disables the composer, preserves a
draft or positional prompt, and offers `R` to retry, `Esc`/`q`/`Ctrl-C` to
exit. Retry sends a fresh `thread/resume`; there is no polling. `-C`/`--cd`
does not interact with the lock; on a successful resume the override wins
over the stored rollout cwd, so the resumed session's `turn_context.cwd` is
the new directory. [Read-only startup][read-only-startup]
[External-writer view][external-writer] [Retry keys][retry-keys]
[Resume cwd override][resume-cwd]

Measured at 0.166.0: a `codex resume <id> -C <path>` with sandbox options
runs in its own client, which takes the same lock, so while the managed
daemon still holds the thread after its last client exits, the client shows
the read-only transcript and every retry is refused with `active writer`
until the daemon's idle unload, about 60 s after that exit. The retry that
resumed it sent no prompt within the 5 s the run waited, so the prompt the
command line carried had to be typed again. While the
daemon is shutting the thread down, its own `thread/resume` is refused with
`-32600` `thread <id> is closing; retry thread/resume after the thread is
closed` ([unload and resume at 0.166.0](#unload-and-resume-at-01660)). At
0.180.0 that retry also drops the permissions the command line gave
([Codex Lead launches at 0.180.0](#codex-lead-launches-at-01800)).

Hook consequences follow from where hooks live. Every Codex hook is dispatched
from a core `Session` (the `codex_hooks` feature must be enabled): the lock is
acquired inside `Session::new`, `SessionStart` is queued there and run at the
start of the next turn, `UserPromptSubmit` runs in the turn input path,
`Stop` at turn end, and `SessionEnd` from the shutdown handler. A read-only
competing client therefore has no `Session`, runs no `SessionStart`,
`UserPromptSubmit`, or `SessionEnd`, and publishes no `cwd` evidence; after a
successful retry the new `Session`'s `SessionStart` (`source: resume`) fires
on the first turn submitted, not at retry time. On the owning client's
graceful exit, `SessionEnd` is awaited inside the shutdown handler before the
live thread releases the lock, so the hook completes before a competitor can
acquire ownership; shutdown timeouts (ten seconds per thread) can let the
process exit with the hook unfinished, after which process exit releases the
lock. An abrupt kill releases the lock with no `SessionEnd`; the `0.155.1`
measurement saw no hook of any kind after SIGKILL, the lock files left in
place, and the next resume succeed, and saw `SessionEnd` with `reason` =
`other` for the loaded thread on SIGTERM.
[Session construction][session-new] [Hook dispatch][hook-runtime]
[Shutdown ordering][shutdown-order]

### Working-directory change and worktree commands

`/cd <path>` is a human-only TUI command; no tool or app-server method changes
a live thread's cwd. Its target must be an existing, trusted directory; there
is no Git or same-repository check, so an arbitrary pre-existing linked
worktree is a valid target. When the current thread has a saved rollout, `/cd`
forks it with `thread/fork` at the new cwd: core allocates a fresh thread ID,
copies the history into the child's rollout, and records
`forked_from_thread_id` in the store. The TUI then only unsubscribes from the
old thread. The child's hooks carry the new `session_id` and cwd, and its
`SessionStart` reports `source: startup` at this tag (the payload schema has
no parent or fork field); at `0.155.1` a `thread/fork` child's first turn
reports `source: fork`, still with no parent field, and takes its own
`sessionId`. At 0.160.0, `/cd` with a background terminal running left the
session where it was, and once the terminal had ended, `/cd` started a
`source: fork` session in the new directory
([measured under #466](spikes/background-commands-and-cleanup-spike.md#codex-01600)). The old thread's `SessionEnd`, with the old ID and
cwd, runs when the subscriber-less thread unloads after the unload delay or
when the client exits. Shell subprocesses of the child export the new
`CODEX_THREAD_ID`. Preconditions: an idle primary thread with no queued input,
pending steers, active background terminals, running side agent, loading MCP
inventory, named profile, or untrusted destination, otherwise the user sees
`Changing directories requires an idle primary session without queued input.`
or the specific blocker. [Directory change][cd-impl] [Idle conditions][cd-idle]
[Fork identity][fork-identity] [Session start source][start-source]

`/worktree` (feature `worktrees`, experimental and off by default at this tag)
creates a managed checkout with `git worktree add --detach` under
`~/.codex/worktrees/<hex>/<repo>` (or `desktop.git-worktree-root`), on a
detached HEAD with no branch, then forks or starts a thread there through the
same directory-change path and records the owner thread beside the checkout.
Its browser lists only managed checkouts and offers resuming their owner
threads; it cannot carry the current conversation into an existing worktree.
[Worktree creation][worktree-create] [Worktree picker][worktree-picker]
By `0.166.0` the flag is removed and no longer gates managed Worktrees;
[Managed Worktrees at 0.166.0](#managed-worktrees-at-01660) records the
model's tools and the measured behavior.

### Loaded threads, overrides, and unload

`thread/resume` on a thread already loaded in the app-server subscribes the
caller to the existing runtime. Overrides in that request, including `cwd`,
are honoured only when the thread has no subscribers, is idle, and is not
running; then the cached runtime is shut down and a cold resume applies them.
Otherwise the server logs that the overrides were ignored. `turn/start` may
override `cwd` for that turn and subsequent turns; the override becomes the
thread's sticky environment, is persisted per turn, and later hooks report it
as their `cwd`, while the original `SessionMeta.cwd` is not rewritten. There
is no `thread/unload` or `thread/close` request; `thread/unsubscribe` and a
dropped connection only remove the subscription. A thread with no subscribers
and no activity is unloaded after `thread_unload_delay_secs`, whose code
default is sixty seconds at this tag although the documentation says thirty
minutes; unload, archive, delete, resume-with-overrides of an idle
unsubscribed thread, and server exit each run `SessionEnd` before
`thread/closed`. Per-thread state is held in maps keyed by thread ID, and every
request resolves its own thread, which is the isolation evidence for sibling
conversations on one server. `codex --remote` attaches as a subscriber and
closes its connection on exit, so the thread ends only after the unload delay
unless another subscriber remains. [Loaded-thread resume][loaded-resume]
[Turn cwd override][turn-cwd] [Unload lifecycle][unload]

Measured at `0.155.1` with raw protocol clients: a second client's
`thread/resume` of loaded threads returned the same ids and ran no hook; when
the first client's socket closed mid-command, the command finished and the
second client received `turn/completed` with no `Interrupt` or `SessionEnd`;
`turn/interrupt` killed the running command, ended the turn as `interrupted`,
and ran `Interrupt` with `session_id` and `turn_id` but no `PostToolUse` or
`Stop`. After the last subscriber's `thread/unsubscribe`, the root fork ran
`SessionEnd` `other` after 60,067 ms and its `thread/closed` still reached the
unsubscribed client; an idle sub-agent thread unloaded with `thread/closed`
and no hook. A replacement server resumed a `notLoaded` thread with a `cwd`
override; the resume ran no hook, and the first turn's `SessionStart`
(`source` = `resume`) and every later hook and shell reported the new cwd
under the same thread id. `codex exec resume` from another directory behaved
the same way for a stored `exec` thread
([measured lifecycle](spikes/codex-identity-lifecycle-spike.md#scenario-results)).
The [handoff experiment](spikes/cleanup-session-handoff-feasibility-spike.md#scenario-results-codex)
then exercised the two remaining paths on the managed daemon: `thread/resume`
of a loaded, terminal-subscribed thread ignored its `cwd` override and ran no
hook, while `turn/start` with a `cwd` override ran that turn's hooks and shell
at the new directory, `thread/read` reported it afterwards, and the terminal's
own next turn ran there too, all under the same thread id. A `turn/start`
issued while a turn was running was answered with the running turn's own id
and `inProgress`: its input joined that turn, ran after the active command in
that turn's directory, and only then did `thread/read` report the requested
one.

At 0.166.0 the default is still sixty seconds: the managed daemon began
each idle unload 60.0 s after the thread's last terminal exited, and closed
an auxiliary ephemeral thread 60 s after it started. `SessionEnd` comes from
the shutdown at its start and `thread/closed` at its end. A cleanup slowed
by writer-lock contention held `thread/closed` back by up to about thirty
seconds more; one slowed by a hook or an MCP server that will not stop has
no bound in the source and was not measured
([unload and resume at 0.166.0](#unload-and-resume-at-01660)).

### Measured lifecycle at 0.155.1

The [Codex experiment](spikes/codex-identity-lifecycle-spike.md) measured
`codex app-server --listen` and `codex exec` on Linux with an isolated
`CODEX_HOME`, a loopback Responses API as a custom provider, and nine command
hooks trusted through `[hooks.state]`. Trace receipts are in the experiment's
scenario table.

| Lifecycle event | Measured effect on the thread | Hooks delivered |
| --- | --- | --- |
| `thread/start` then first `turn/start` | Thread listed as loaded under the one server pid; shells and hooks descend from it | `SessionStart` `startup` at the first turn, not at `thread/start` |
| `thread/fork` | New `id` = new `sessionId`, `forkedFromId` = origin | `SessionStart` `fork` at its first turn; no parent field |
| `spawn_agent` from a root thread | Child listed as loaded; `parentThreadId` and `sessionId` = root; child shell claims child id in `CODEX_THREAD_ID`, root in `CODEX_SESSION_ID` | `SubagentStart`, child tool hooks, `SubagentStop` with root `session_id` and child `agent_id`; no `SessionStart` or `SessionEnd` for the child |
| Second client `thread/resume` of a loaded thread | Same ids; runtime shared | None |
| First client's socket closes mid-command | Command completes; turn completes for the other client | Ordinary tool hooks and `Stop`; no `Interrupt` or `SessionEnd` |
| `turn/interrupt` | Turn `interrupted`; the command process killed | `Interrupt` with `turn_id`; no `PostToolUse` or `Stop` |
| Last `thread/unsubscribe` | Root thread unloaded after 60,067 ms; `thread/closed` still delivered to the unsubscribed client; lock released | `SessionEnd` `other` for the root; none for an idle sub-agent thread's unload |
| `codex exec` | Own `codex` process and thread; shells and hooks under that pid | `SessionStart` `startup` … `Stop`, then `SessionEnd` `other` at its own exit; after a signal, only SIGINT publishes one ([measured at 0.160.0](#codex-exec-signals-at-01600)) |
| `codex exec resume <id>` from another directory | Same id; hook and shell cwd = the process cwd | `SessionStart` `resume` |
| Competing `exec resume` or second-server `thread/resume` of a loaded thread | Refused: exit 1 / `-32600` `already has an active writer`; `thread/read` still works | None |
| Server SIGKILL with loaded threads | Client close 1006; lock files remain; no leftover process | None |
| Replacement server `thread/resume` with `cwd` override | Stored thread reported `notLoaded` at its old cwd; resume succeeds despite the stale lock file | None at resume; `SessionStart` `resume` with the new cwd at the first turn |
| Server SIGTERM with a loaded thread | Exit 0; thread lock removed | `SessionEnd` `other` with the current cwd |

### The managed daemon and attached terminals at 0.155.1

The [handoff feasibility experiment](spikes/cleanup-session-handoff-feasibility-spike.md#scenario-results-codex)
started `codex app-server daemon start` in an isolated `CODEX_HOME`. The
command runs only the installer-managed standalone release at
`<CODEX_HOME>/packages/standalone/current`, refusing any other binary, and
reports `managedCodexVersion` and `appServerVersion`. It leaves one
`codex app-server --listen unix:// --managed-daemon` process, reparented to
pid 1, whose control socket is
`<CODEX_HOME>/app-server-control/app-server-control.sock`. That socket speaks
WebSocket over a Unix domain socket: a plain JSON line receives no answer, an
HTTP upgrade answers `101 Switching Protocols`, and `codex app-server proxy
--sock` only relays bytes, so a stdio client of the proxy must still speak
WebSocket. The daemon accepts the same JSON-RPC methods as an explicit
listener; `hooks/list` trust through `[hooks.state]` behaves as measured on
`--listen`.

Every terminal measured under that `CODEX_HOME` while the daemon ran hosted
its thread in the daemon — two attached explicitly with
`codex --remote unix://<socket>` and one launched as plain `codex` with no
remote setting in `config.toml`: the thread
appears in `thread/loaded/list`, its shells' ancestry is the daemon pid rather
than the terminal, and a second client's `thread/resume` subscribes to it.
The daemon also lists the terminals' helper threads, each `ephemeral: true`
with `historyMode` `legacy`; a listing that counts conversations filters
them. A terminal's `/exit` runs no hook and neither unloads the thread nor
releases its writer lock while another subscriber remains; the last
`thread/unsubscribe` starts the unload delay, after which `SessionEnd` `other`
fires at the thread's current cwd (60,049 ms measured). `daemon stop` ends the
remaining loaded threads with `SessionEnd` `other`, as `daemon restart` does
([measured at 0.160.0](#managed-daemon-restart-and-stop-at-01600)). A terminal launched before
the daemon starts was measured at 0.159.3
([below](#hosting-modes-and-daemon-autostart-at-01593)); `codex agents` was
not measured.

The [declared-relocation experiment](spikes/codex-declared-relocation-daemon-spike.md#scenario-results)
then measured the sequential `codex resume <id> -C <path>` route on the
daemon. When the old plain terminal has typed `/exit` and the thread is still
loaded, idle, and locked with no subscriber, a `codex resume` of it launched
98 ms later is daemon-hosted and does not reattach in the old directory: the
daemon shuts the cached runtime down, running `SessionEnd` `other` at the
**old** cwd, and cold-resumes the thread with the override, running
`SessionStart` `resume` at the new cwd 102 ms later, then the turn there,
all under the same thread id; `thread/read` reports the new cwd, the
terminal's own next turn runs there, no later `SessionEnd` arrives while the
resumed terminal lives, and its `/exit` starts the ordinary unload delay
(60,041 ms measured). This is the cold-resume branch of the loaded-thread
override rule above, reached because the exited terminal was the only
subscriber; the feasibility experiment's ignored override was of a thread
its terminal still subscribed to. A resume after the unload behaves as the
stored-thread resume: `SessionStart` `resume` at the new cwd first. Without a
daemon, the terminal's `/exit` runs `SessionEnd` at once and the resume is a
new process with the same first-hook order. No read-only notice or picker
appeared on any route. A resume launched while the old terminal is still
attached was not measured.

[#460's experiment](spikes/second-host-process-resume-spike.md) resumed a
daemon-hosted lead from a second terminal at 0.160.0 (2026-10-05) while the
lead's worker ran commands in the daemon. A plain `codex resume` attached to
the daemon: its turn's hooks came from the daemon's process, it published no
`SessionStart`, and its exit printed "Disconnected from this task. Any
running work continues." A `codex --no-daemon resume` of the thread
published nothing while it was open, through the worker's `SubagentStop` and
30 s beyond, and nothing on exit. Once the daemon had stopped, the same
command published `SessionStart` `resume` and its turn from its own process.
Neither route puts a daemon-hosted thread's events on a second Host Process
while the daemon holds it.

### Hosting modes and daemon autostart at 0.159.3

The [Codex acceptance run](agent-sessions.md#codex-hosting-modes) for
[#161](https://github.com/ned2/dashpot/issues/161) measured `codex-cli`
0.159.3 on Linux, and [#375](https://github.com/ned2/dashpot/issues/375)
reran it on 0.160.0 (2026-10-02). The run used the standalone release's
binary with an isolated `CODEX_HOME` that had no `packages/standalone` link,
a loopback Responses API as a custom provider, and Dashpot's real Codex
publisher as a trusted command hook for seven events. Since #375 the fixture
also turns the daemon's updater off (`updater.autoUpdateEnabled` false in
`<CODEX_HOME>/app-server-daemon/settings.json`), so the fixture daemon
neither contacts the network nor installs a release that could replace or
restart it mid-run. Every claim below held unchanged on 0.160.0, except the
updater-on observation, which only the 0.159.3 run measured. The
metadata-only [trace](spikes/measurements/issue-161-codex-trace.jsonl), now
from 0.160.0, records every other claim, and the runner's verifier checks
each one, timings within a tolerance. Where a claim names the 0.159.3 run,
that run's trace is retained at commit `d0a0a52`.

[#701](https://github.com/ned2/dashpot/issues/701) reran it on 0.166.0
(2026-11-03). Every claim below held there except the two marked **At
0.166.0**: the flag beside a daemon, and the autostarted daemon's command
line. The 0.166.0
[trace](spikes/measurements/issue-161-codex-0.166.0-trace.jsonl) verifies with
the runner and verifier at commit `ffaa7d0`; the 0.160.0 trace stays beside it
and verifies with the runner and verifier at commit `10b049b`. The runner
reads the daemon's whole argument list, opens the terminal it launches beside
the daemon with a screen size so its chooser can be read, and reads
`dashpot events --json` as JSON Lines; its verifier also follows two Dashpot
changes made after the 0.160.0 run: a process running inside a Worktree blocks
its Cleanup ([#476](https://github.com/ned2/dashpot/issues/476)), and the
unreported-stop wording names a stopped sub-agent
([#429](https://github.com/ned2/dashpot/issues/429)).

[#738](https://github.com/ned2/dashpot/issues/738) reran it on 0.180.0
(2026-12-27). Every claim below that the verifier checks held there as it did
on 0.166.0, the two marked **At 0.166.0** included. The updater-on
observation, the unretained #356 rerun and the `rust-v0.166.0` source facts
keep their releases. The 0.180.0
[trace](spikes/measurements/issue-161-codex-0.180.0-trace.jsonl) is the
current one. The runner now gives Dashpot's `PostToolUse` hook, which selects
only the follow-up tools, its own matcher
([#709](https://github.com/ned2/dashpot/issues/709)); no scenario calls those
tools, and none ran it. [#717](https://github.com/ned2/dashpot/issues/717) reran
it on 0.180.0 the same day, after changing the settler, and
[#753](https://github.com/ned2/dashpot/issues/753) the day after, when an ended
run began to leave its session an Ended-Run Notice. Each replaced that trace.
Every claim the verifier checks held again, except that the unloaded session's
notice is now left in its Worktree's state.

- **Autostart.** The `daemon_auto_start` feature is on by default: the
  fixture's configuration never sets it. A plain `codex` terminal with no
  daemon running installs the managed daemon from its own binary into
  `<CODEX_HOME>/packages/app-server-daemon/releases/<version>-<target>/`,
  linked as `current`. It then starts
  `codex app-server --remote-control --listen unix:// --managed-daemon` as
  its own child. **At 0.166.0** the command line adds
  `--analytics-default-enabled` before `--managed-daemon`. The 0.166.0 run
  also shows the daemon running in the autostarting terminal's directory:
  after the terminal's thread moved to another Worktree, that terminal and
  the daemon were the one obstacle to removing the first, naming no Agent
  Run. The 0.160.0 run predates Cleanup's process check, so it did not show
  where the daemon ran. The terminal's thread is daemon-hosted from the first turn:
  its hooks and shells descend from the daemon, not the terminal. When that
  terminal exits, the daemon is reparented (to pid 1 in the retained trace)
  and keeps its pid. With the updater left on, as in the 0.159.3 run (trace
  at `d0a0a52`), a companion `codex app-server daemon pid-update-loop`
  process, the daemon's updater, runs beside it and outlives `daemon stop`
  and `remote-control stop`; with it off, no such process starts.
  `app-server daemon start` and `stop` now name
  `packages/app-server-daemon/current`, where 0.155.1 required the
  standalone release.
- **Inherited environment.** The autostarted daemon keeps the environment of
  the terminal that started it, and its hooks inherit it in turn. The runner
  starts each terminal with `COLUMNS=120`. In an unretained
  [#356](https://github.com/ned2/dashpot/issues/356) rerun before the fix,
  the daemon's hooks saw `ps` cut its command line, about 200 characters in
  the fixture, at 120 columns, before `--managed-daemon`. Dashpot's probe
  now asks `ps` for unlimited width with `-ww`, and the retained trace's
  deferred unload ends depend on it.
- **Remote Control.** `codex remote-control start --json` installs and
  starts the same daemon even with no account, then exits 1 because the
  remote connection is errored. `remote-control stop` stops the daemon.
- **Standalone terminal.** A terminal launched with
  `--disable daemon_auto_start` while no daemon runs hosts its own thread:
  its hooks and shells descend from the terminal process. It keeps hosting
  that thread after a daemon starts beside it. Its `/exit` runs `SessionEnd`
  `other` at once, and a SIGKILL of it runs no hook. `codex resume <id>` in a
  new terminal publishes `SessionStart` `resume` under the same thread id
  from the new process.
- **Flag beside a daemon.** A terminal launched with
  `--disable daemon_auto_start` while a daemon runs attaches to that daemon.
  Its thread is daemon-hosted, its `/exit` runs no hook, and the thread
  unloads after the usual delay. The flag disables only starting a daemon,
  not using one. **At 0.166.0** the terminal stops before its first turn on
  a chooser whose screen names incompatible feature settings and lists "Run
  without daemon this time", "Restart with these settings" and "Cancel".
  Told to run without the daemon, the terminal hosts its own thread, as a
  standalone terminal does, and its `/exit` runs `SessionEnd` `other` at
  once. By the `rust-v0.166.0` source (`daemon_recovery.rs` and
  `daemon_startup.rs`), not measured: the flag is a feature setting the
  running daemon does not share, the chooser is titled "Background server
  has incompatible feature settings", the restart item is marked
  "(recommended)" and restarts the shared daemon with `daemon_auto_start`
  off, and Cancel is selected first.
- **Joined input.** Input typed into a terminal while its turn runs a
  command joins that turn. Its `UserPromptSubmit` carries the running turn's
  `turn_id` and fires only after the running command finishes, at the turn's
  cwd; one `Stop` ends the turn. A controller's `turn/start` on a busy
  thread likewise returns the running turn's id, even with a `cwd`
  override. The joined input's `UserPromptSubmit` and shell stay at the old
  cwd, while `thread/read` already reports the new one. The next turn's
  `UserPromptSubmit` is the first hook at the new cwd.
- **Unload and timeouts.** The unload delay after the last subscriber left
  was about 60 s (59.6 to 60.2 s in the retained trace), and `SessionEnd`
  `other` names the thread's current cwd. `codex exec` warns that it clamps the `SessionEnd` and
  `Interrupt` hook timeouts to 3 s; the daemon clamps `SessionEnd` the same
  way without a warning
  ([measured at 0.160.0](#managed-daemon-restart-and-stop-at-01600)). A
  hook's timeout is part of the definition a person approves: at 0.180.0 the
  hash covers it
  ([`hook_hash`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/hooks/src/engine/discovery.rs#L1108-L1125)),
  after that clamp.
- **Identity.** The 0.155.1 identity equalities held: hook `session_id` =
  `thread.id` = `CODEX_THREAD_ID` = `CODEX_SESSION_ID` for roots and forks. A
  sub-agent's shell claims its own thread id in `CODEX_THREAD_ID` and its
  root's in `CODEX_SESSION_ID`, and its hooks carry the root's `session_id`
  plus `agent_id`. No `codex-code-mode-host` process appeared in any hook or
  shell ancestry.
- **Sub-agents outliving their parent's turn.** Measured for
  [#355](https://github.com/ned2/dashpot/issues/355): a turn that spawned two
  sub-agents with `spawn_agent` and did not wait for them published the
  root's `UserPromptSubmit`, then the children's `SubagentStart` and the
  root's `Stop` within about 0.1 s, the `Stop` before or after a child's
  start in different runs, then each child's `UserPromptSubmit`, and each
  child's `SubagentStop` as it finished, about 7 s and 13 s after the root's
  `Stop` with holds of 6 s and 12 s. Every child event carried the root's
  `session_id`, the child's `agent_id` and the child's own `turn_id`; no
  child had a `SessionStart` or `SessionEnd`. Through Dashpot the bound run
  stayed running with no turn clock after the root's `Stop` and after the
  first child stopped, returned to waiting when the second did, and kept its
  id and Worktree; the other root threads on the daemon were unchanged.
- **Interrupting a sub-agent.** A controller's `turn/interrupt` naming a
  child's thread and turn, sent after its root's `Stop`, returned success and
  aborted the child's turn: the child's running command ran out its hold and
  the child made no further model request. Codex published no hook for it,
  neither `Interrupt` nor `SubagentStop`, then or later, in the 0.159.3 run
  (trace at `d0a0a52`) or the 0.160.0 one. The 0.160.0 run for
  [#374](https://github.com/ned2/dashpot/issues/374) spawned two children
  held 15 s and 30 s and interrupted the first. The root's next turn then
  published only its `UserPromptSubmit` and `Stop`, about 11 s before the
  working sibling's `SubagentStop`, so in the hooks the interrupted child
  and the working one looked alike: `SubagentStart`, then
  `UserPromptSubmit`, then nothing. Only a controller saw the difference:
  `thread/read` reported the interrupted child `idle` and the sibling
  `active`, and the controller that sent the interrupt received the
  child's `turn/completed` with status `interrupted`. Dashpot, which observes
  through hooks alone, therefore kept the child live: the bound run stayed
  running and the `sub-agent` Cleanup blocker stayed on an empty Worktree,
  naming the interrupted child after the sibling stopped, until the daemon
  was killed. This is the undelivered-`SubagentStop` risk
  [ADR 0016](adr/0016-hold-a-session-running-while-its-sub-agents-work.md)
  names, and the blocker and `dashpot work show` now say a listed sub-agent
  may have been interrupted, or for Codex have failed, and name the way to end
  the session. Upstream
  tracks the missing `SubagentStop` as
  [openai/codex#38142](https://github.com/openai/codex/issues/38142),
  reported on 0.147.0 for a third path not measured here: the parent model
  calling the `interrupt_agent` tool on a child. A commenter there traced
  the mechanism on Codex `main`: `SubagentStop`, like `Stop`, is dispatched
  only when a turn completes naturally, and a turn ended by interruption
  leaves through `TurnAborted` without reaching it, so any interrupt that
  aborts a child's own turn strands that child.
- **Interrupting the parent.** Interrupting the root's own turn does not
  end its children. A controller's `turn/interrupt` of a root turn waiting
  on a child (`wait_agent`), and Esc in a daemon-attached terminal at the
  same point, each published the root's `Interrupt` and no `Stop`; the
  child's command ran out its 20 s hold and the child published
  `SubagentStop` about 19 s after the interrupt. Esc in the terminal after
  the root's turn had stopped, while a child it spawned still worked,
  published nothing, and that child stopped at its hold with its own
  `SubagentStop`. Selecting a child in the terminal's agent picker and
  interrupting it there was not measured, nor was Esc in a standalone
  terminal. Both were measured later, on 0.166.0, under
  [Sub-agent interruption at 0.166.0](#sub-agent-interruption-at-01660).

Interactive conversation switches inside one terminal (`/new`, `/resume`),
Remote Control pairing with an account, and other operating systems were not
measured.

### Managed daemon restart and stop at 0.160.0

The [restart acceptance run](../scripts/experiments/codex-356/run.mjs) for
[#356](https://github.com/ned2/dashpot/issues/356) measured `codex-cli`
0.160.0 on Linux (2026-10-02, rerun on 2026-10-04 for
[#400](https://github.com/ned2/dashpot/issues/400)) with the fixture of the [#161
run](#hosting-modes-and-daemon-autostart-at-01593): an isolated `CODEX_HOME`
with the daemon's updater off, a loopback Responses API, and Dashpot's real
Codex publisher as a trusted command hook. The hook wrapper could also hold a
`SessionEnd` hook, posting a beat every 0.5 s, and start a waiter in a session
of its own, with none of the hook's streams, that watched the hook's Codex
host for 15 s. `codex app-server daemon start` ran the daemon as `codex
app-server --listen unix:// --managed-daemon`. The metadata-only
[trace](spikes/measurements/issue-356-codex-trace.jsonl) records each claim
below and the [verifier](../scripts/experiments/codex-356/verify.mjs) checks
it, timings within a tolerance. How Dashpot acts on it is [ADR
0086](adr/0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md).

- **One `SessionEnd` for three causes.** An idle unload, `daemon restart` and
  `daemon stop` each run `SessionEnd` for every thread they end, with the same
  payload keys and `reason` `other`. Nothing in the payload tells them apart.
- **The 3 s clamp.** The daemon kills a `SessionEnd` hook about 3 s after it
  begins, although the hook configuration names 30 s, on an unload as on a
  stop: a hook holding for 6 s posted its last beat at 2.73 to 2.74 s and
  never reached its end. `codex exec` warns of this clamp; the daemon applies
  it without a warning.
- **Parallel hooks.** The four threads loaded at the restart began their
  `SessionEnd` hooks within 3 ms of one another, 74 ms after `daemon restart`
  began.
- **The daemon waits for its hooks.** On the restart, whose hooks ran only the
  publisher, the old daemon exited 0.23 s after the first hook began and
  within 16 ms of the last hook's end; the replacement was already listening,
  and `daemon restart` returned after 0.57 s. On the stop, whose hooks held
  until the clamp killed them, the daemon exited 3.0 s after they began.
- **A running turn drains first.** `daemon stop` sent while one thread's turn
  waited on the model and another thread sat idle let the turn finish before
  ending either: the model was released 20.0 s after the stop began, the turn
  completed, and both threads' `SessionEnd` hooks began 0.30 s later; `daemon
  stop` returned after 23.4 s. A restart with a turn running was not measured
  here; [at 0.166.0](#managed-daemon-restart-with-a-turn-running-at-01660) it
  drains the same way.
- **A detached process outlives both.** The waiter outlived the killed hook
  and the daemon. It saw the old daemon exit 0.23 to 0.25 s after its hook
  began on the restart and 3.00 to 3.01 s after on the stop, and on an unload
  saw the daemon still running 15 s later.
- **Reload with no hook.** The replacement daemon held every thread the old
  one had loaded: its `thread/loaded/list` named all four, and neither the
  reload nor a controller's `thread/resume` of one ran a hook. That thread's
  next turn ran on the replacement, its first hook `SessionStart` with
  `source` `resume`, under the same thread id. This run resumed the thread
  first, so it cannot say which of the two caused that `SessionStart`. At
  0.180.0 [a reloaded thread publishes it without a
  resume](#the-first-turn-after-a-daemon-restart-at-01800), and by its source
  0.160.0 already queued it for every thread built from saved history. This
  section used to credit it to the resume, as
  [#380](https://github.com/ned2/dashpot/issues/380) did
  ([ADR 0255](adr/0255-tell-a-restarted-codex-session-that-its-agent-run-is-orphaned.md)).
- **A reloaded thread unloads.** The three reloaded threads no client resumed
  ran `SessionEnd` from the replacement 60.2 to 60.3 s after the old daemon
  exited, the unload delay counted from the reload.
- **Unload timing.** An idle thread's `SessionEnd` began 60.0 s after its last
  client left, as at 0.159.3.
- **Not measured.** The fixture's updater was off, so a restart the updater
  starts after installing a release was not seen; nor were a restart with a
  turn running, a `SIGTERM` of the daemon, or `remote-control stop`.

Through Dashpot's publisher and settler, `exec` and a standalone terminal's
`/exit` ended their runs at once. The unloaded thread's run ended 10.3 s after
its `SessionEnd`, once the settler had seen the daemon outlive it. The restart
left the three bound runs orphaned under the old daemon, each settler deciding
within 0.3 s; the reloaded thread's next turn was listed unbound beside its
orphaned run until `work start` bound a new run on the replacement; the
reloaded threads' later unload ended nothing of the orphans and started no
settler; and the stop left the recovered run and its idle sibling's run
orphaned under the replacement. Every hook and settler process had exited by
the end of the run.

### Managed daemon restart with a turn running at 0.166.0

The same acceptance run, extended for
[#398](https://github.com/ned2/dashpot/issues/398), measured `codex-cli`
0.166.0 on Linux (2026-11-03) with #356's fixture and the updater still off.
Its [trace](spikes/measurements/issue-398-codex-trace.jsonl) records each
claim below, the [verifier](../scripts/experiments/codex-356/verify.mjs)
checks it, and the [spike](spikes/codex-daemon-restart-busy-spike.md) has
the method and the source behind it. The run repeats every scenario of the
0.160.0 section above, whose claims all still held.

- **A restart drains as a stop does.** `daemon restart` sent while one
  thread's turn waited on the model and another thread sat idle let the
  turn finish before ending either: the model was released 20.1 s
  after the restart began, the turn's `Stop` hook ran, and both threads'
  `SessionEnd` hooks began 0.32 s after the release, from the old
  daemon, within 6 ms of each other. The old daemon exited
  0.25 s after the idle thread's hook began, and `daemon restart` returned after
  20.8 s.
- **Both runs orphaned.** Through Dashpot's publisher and settler, both
  bound runs were left orphaned under the old daemon, as
  [ADR 0086](adr/0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md)
  decides. The replacement reloaded both threads, and its own stop ended
  them without touching either orphan.
- **Updater restart, by source only.** The updater stops the daemon through
  the same graceful stop as `daemon restart`, so by the 0.166.0 source its
  restart drains and publishes `SessionEnd` the same way. It was not
  measured: no fixture runs with the updater on.

### `codex exec` signals at 0.160.0

The [#479 experiment](spikes/root-session-workers-spike.md#codex-01600)
measured `codex-cli` 0.160.0 on Linux (2026-10-05) with an isolated
`CODEX_HOME`, the daemon's updater off, a loopback Responses API, and
Dashpot's real Codex publisher as a trusted command hook. Three detached
`codex exec -C <worktree> --json` processes, each bound by `work start` to its
own Issue in its own Worktree and each holding a running command, were sent
SIGINT, SIGTERM and SIGKILL at the same moment. The metadata-only
[trace](spikes/measurements/issue-479-codex-trace.jsonl) numbers its own
receipts: receipt 482 records the hooks and exit statuses, and receipt 479
what Dashpot reported about 23 s after the signals; the
[verifier](../scripts/experiments/codex-479/verify.mjs) checks both.

| Signal | Exit status | Hooks after the signal | Through Dashpot |
| --- | --- | --- | --- |
| SIGINT | 1 | `Interrupt` 0.26 s after it, then `SessionEnd` 0.26 s later | The run ended, and its Worktree was removable |
| SIGTERM | 143 | None | The run stayed, orphaned under the gone `exec` pid; `worktree check` named it as an `agent-run` blocker, `Orphaned Agent Run on <issue> for codex pid N` |
| SIGKILL | 137 | None | As for SIGTERM |

Each process's running command ended with it. The rule is the `exec`
process's own: an `app-server --listen` sent SIGTERM publishes `SessionEnd`
for its loaded thread ([measured at 0.155.1](#measured-lifecycle-at-01551)),
and a SIGTERM to the managed daemon was not measured. Dashpot reads the
SIGTERM and SIGKILL runs as orphaned, not ended.
[Stopping `codex exec`](agent-sessions.md#stopping-codex-exec) says why, and
gives the SIGINT rule and the two recoveries: resuming the thread and
running `work start`, or `dashpot work stop --session <key>` in the run's
Worktree. The execute-issues skill's
Codex Workers are Sub-agents, not `exec` processes, and
[its harness notes](../src/dashpot/skills/dashpot-execute-issues/references/harnesses.md#codex)
say so.

### Fresh-Worker dynamic tools and delegation metadata at 0.166.0

The [#666 experiment](spikes/codex-fresh-worker-dynamic-tools-spike.md)
measured `codex-cli` 0.166.0 on Linux (2026-11-03) through `codex app-server`
over stdio, with an isolated `CODEX_HOME`, the daemon's updater off and a
loopback Responses API. Each lead thread was started with one harmless
client-defined dynamic tool. The lead spawned one multi-agent v2 Worker with
`fork_turns: "none"` and one with `fork_turns: "all"`, with
`multi_agent_v2_dynamic_tools` off and then on. The fresh Worker was then
followed up, the lead compacted, and the app-server restarted with the lead
resumed. The metadata-only
[trace](spikes/measurements/issue-666-codex-trace.jsonl) and its
[verifier](../scripts/experiments/codex-666/verify.mjs) back the measured
part of each row below. What the rows add from the `rust-v0.166.0` source,
such as the flag's stage, numeric `fork_turns`, the restore from the
rollout and older records, the spike marks as documented.

| Capability | At 0.166.0 |
| --- | --- |
| Dynamic tools, fresh Worker | Offered only with the flag on. With it off, Codex refuses the call itself, and nothing reaches the client. The flag is `UnderDevelopment` and off by default. |
| Dynamic tools, full-history Worker | Offered whatever the flag, because a fork inherits the tools its history recorded. An omitted `fork_turns` means `all`, and a numeric value also forks the full history. |
| Lead's conversation | Never reached the fresh Worker: a sentinel in the lead's prompt was missing from all of its requests. |
| Follow-up, compaction and resume | The tool survived each. A resumed thread restores its dynamic tools from its rollout without the client naming them, and cold Workers reload with them on `followup_task`. `thread/compact/start` on a v2 Worker is refused: `direct app-server input is not allowed for multi-agent v2 sub-agents`. |
| Permission boundary | The client's own code. Each call names the calling Worker's thread and turn, and a `success: false` answer reaches the Worker as a failed call. Codex asked for no approval under `on-request` and a read-only sandbox. MCP servers, connectors and apps were not measured. |
| Creation activity | `subAgentActivity` of kind `started` carries the resolved `model` and `reasoningEffort`: the requested effort, else the model's default. Other kinds carry both keys as `null`. The protocol says older records omit them. The same values appear in `thread/read`, live and after a restart, and in the lead's rollout. |
| Turn lineage | A Worker turn's parent and root turn are the lead turn that issued its spawn or follow-up. They appear in the request metadata, as `rootTurnId` on `turn/started`, and as the rollout's `turn_attribution`. Lead turns, the compaction turn included, are their own roots. Only direct Workers were measured, where parent and root are the same lead turn. |
| Hooks | Unchanged: a Worker's hooks carry the lead's thread as `session_id` and the Worker's thread as `agent_id`. No payload carries effort, lineage or dynamic tools. |

Lineage names turns, not the Agent Session or an Issue, so it does not
change either identity. The experiment recommends no Dashpot
implementation for any of the three capabilities, and lists the unknowns.

### Managed Worktrees at 0.166.0

The [#668 experiment](spikes/codex-managed-worktrees-spike.md) measured
`codex-cli` 0.166.0 on Linux (2026-11-03) with an isolated `CODEX_HOME`, a
loopback Responses API and Dashpot's real hook publisher. The metadata-only
[trace](spikes/measurements/issue-668-codex-trace.jsonl) and its
[verifier](../scripts/experiments/codex-668/verify.mjs) back the measured
part of each row. The source facts are from `rust-v0.166.0`, and the
spike marks them as documented. The `worktrees` feature flag is `Removed`
at this tag and no longer gates the tools.

| Capability | At 0.166.0 |
| --- | --- |
| Where the tools are | `create_worktree`, `get_worktree_creation_status` and `list_worktrees` are offered to the model in a terminal session on a project that is not explicitly untrusted. They are deferred behind `tool_search`, in the `codex_worktrees` namespace on a standalone terminal and `codex_tui` on the managed daemon. `codex exec`, a thread an app-server client starts, and an untrusted folder are offered none. |
| Who can call them | Only the model. The terminal serves them from its own loopback MCP server with a random bearer token, and the app-server has no worktree-creation method. |
| Creation | Asynchronous. A pending operation id comes back at once, a duplicate request while it is pending returns the same id, and status ends as `created`, `registrationFailed` or an error. |
| Result | A checkout under `CODEX_HOME/worktrees/<hex>/<repo>`, or `[desktop] git-worktree-root`. It is detached at a remote's HEAD, origin's first, or at an explicit `ref`. No Branch, no Git hooks, and nothing uncommitted, untracked or ignored copied. A second request at the same base makes another checkout. |
| Session | Stays in its source checkout, with its cwd, hooks and sandbox unchanged. Under `workspace-write` the new checkout is not writable. |
| Recovery | Operation status lives in the terminal process: after a restart or resume an old id is unknown. A failed add or populate is rolled back, but a creation killed after `git worktree add` leaves a registered, empty, unattached checkout. `registrationFailed` keeps the checkout, bound to its owner, without an attachment. |
| Provenance | A `worktree` attachment on the thread, keyed by the checkout's root path. It is readable through the documented `thread/attachment/list` and `thread/attachmentOwner/list` from any app-server on the same `CODEX_HOME`, and survives a daemon restart. The owner record `codex-thread.json` in the checkout's Git admin directory is a private file. |
| `--worktree` | `codex exec --worktree` starts the session in a new pool checkout at the source's HEAD and binds the owner record, but adds no attachment. The interactive `codex --worktree` takes the same path in the source, unmeasured. |
| Dashpot | Cleanup sees none of this. Its preview offered an attached checkout owned by a Codex thread as removable, with no blocker. |

An attachment is provenance: it is not an Issue Binding, Worker placement,
or occupancy, since the creating session never runs in the checkout. The
experiment recommends no integration for preparation and defers
provenance.

### Unload and resume at 0.166.0

The [#663 experiment](spikes/codex-unload-and-resume-spike.md) drove the
pinned `0.166.0` against a loopback fixture model, with Dashpot's real hook
publisher and an observer client on the managed daemon that never
subscribed to a thread. Measured, in the order a thread meets them:

- **Idle unload.** The daemon logged `thread <id> has no subscribers and is
  idle; shutting down` 60.0 s after each session's last terminal exited, in
  all four sessions, and closed the auxiliary ephemeral thread each user
  turn starts, which runs no hook, 60 s after it started. The code default
  of `thread_unload_delay_secs` is still 60 (documented,
  `config/src/config_toml.rs`). The task then awaits the thread's shutdown,
  which runs `SessionEnd`, and only afterwards removes the thread and sends
  `thread/closed`; unhindered, that took 0.3 s, and the writer lock
  file was gone by `thread/closed`.
- **Slow cleanup.** Since [openai/codex#51420](https://github.com/openai/codex/pull/51420)
  the shutdown has no timeout: after ten seconds the daemon logs
  `codex.app_server.thread_shutdown_slow` and keeps waiting. With the
  writer coordination lock held by another process, the unload still began
  at 60 s with `SessionEnd`, the warning came 10 s later, and until the
  shutdown finished the thread stayed in `thread/loaded/list` with its
  writer lock held and the daemon refused `thread/resume` as closing.
  Released 20 s into the cleanup, the daemon sent `thread/closed` at once
  and removed the lock file. Held longer, the lock guard gave up after the
  coordination lock's 30 s wait (documented, `lock_coordination` in
  `rollout/src/writer_lock.rs`), the daemon logged `failed to coordinate
  thread writer lock cleanup` and sent `thread/closed` 30.4 s into the
  cleanup, and the thread's lock file stayed, unlocked; the `codex exec
  resume` that followed took it and removed it. Both threads resumed
  afterwards.
- **Disconnect during a blocked required MCP startup.** A controller's
  `thread/start` with a required stdio MCP server that blocked in
  `initialize` registered no thread while it blocked. The controller
  disconnected; once the server answered, the thread started with no
  subscriber and unloaded 60.0 s later, stopping the server and removing
  the writer lock, so the listener fix of
  [openai/codex#50380](https://github.com/openai/codex/pull/50380) holds. The
  thread ran no turn, so its `SessionEnd` had no `SessionStart` before it.
- **Resume straight after the exit.** The execute-issues resume command,
  with `--sandbox workspace-write`, two `--add-dir` roots and the network
  on, ran in its own client and was refused with `already has an active
  writer` on its first attempt and every retry until `thread/closed`; the
  first retry after it resumed the thread at the `-C` directory, in that
  client, with the grants in force, and sent no prompt of its own within
  5 s.
- **Dashpot across the resume.** The daemon's `SessionEnd` defers the end
  of a bound run to a settler that ends it about 10 s later when the daemon
  is still live (ADR 0086). A resume at the same Worktree did not keep the
  run: the resumed client's `SessionStart` left it under the daemon, and
  the settler ended it 10.3 s after the `SessionEnd`. The resumed turn's
  `work show`, 1.7 s before that end, still reported the daemon's run.
  After `work relocate`
  to another Worktree, the daemon's `SessionEnd` left the run pending and
  the resumed `SessionStart` there relocated it, same Issue and
  `startedAt`, to the resuming client (ADR 0029). During a slow cleanup the
  settler ended the run while Codex still held the thread. Since
  [#717](#resume-inside-the-settlers-window-at-01800), a resume at the same
  Worktree inside those 10 s keeps the run.

### Sub-agent interruption at 0.166.0

The [#399 experiment](spikes/codex-interruption-paths-spike.md) measured
`codex-cli` 0.166.0 on Linux (2026-11-03) in terminals driven through a
private tmux server, attached to the managed daemon and with `--no-daemon`,
and through a controller's parent thread on the daemon. It used an isolated
`CODEX_HOME`, the daemon's updater off, a loopback Responses API, approval
`never` with full access, and Dashpot's real hook publisher. Each parent
bound an Issue, spawned multi-agent v2 children that each held a 20 s
command, and waited. The metadata-only
[trace](spikes/measurements/issue-399-codex-trace.jsonl) and its
[verifier](../scripts/experiments/codex-399/verify.mjs) back each row.

| Path | Outcome at 0.166.0 |
| --- | --- |
| Esc with the parent on screen, daemon-attached (control) or standalone | Esc interrupts the thread the terminal has on screen, here the parent: its `Interrupt` fired 0.3 s later and its turn aborted. The child's command ran its full hold, and the child published its own `SubagentStop` about 18 s after Esc. Dashpot's run read waiting and the `sub-agent` blocker cleared. |
| Esc on a child chosen in the agent picker, daemon-attached or standalone | `/subagents` lists `Main [default]` and each child by agent path and thread ID, and choosing a row puts that thread on screen. Esc there aborted the child's turn alone. Its command ran its full hold, and the child made no further request and published no hook, `SubagentStop` included. The parent got no `Interrupt`, and its `wait_agent` waited on until the sibling finished, after which `list_agents` reported the child `interrupted`. Dashpot kept the run running after the parent's `Stop`, with the blocker naming the child. |
| The parent model's `interrupt_agent`, daemon-hosted | Unchanged from [0.160.0](spikes/codex-worker-mechanics-spike.md#7-interruption): `{"previous_status":"running"}`, the command ran on to its end, no hook for the child, `list_agents` `interrupted`, and the blocker stayed. |
| After a stranded child | A standalone terminal's exit ended the run and cleared the blocker with its Host Process. On the daemon, the parent unloaded 60.2 s after its terminal exited and Dashpot ended the run, but the ended session kept the child listed, and the blocker stayed, naming `dashpot work forget-subagents`, until `daemon stop`. |

`SubagentStop` is dispatched only from a turn that finishes without a
follow-up, and the interrupt hooks return at once for a sub-agent, so every
path that aborts a child's own turn strands it in Dashpot's view.

### A failed sub-agent at 0.180.0

A Codex sub-agent whose turn ends on an API error publishes no `SubagentStop`
either. This was read from the `rust-v0.180.0` source, where a turn error
[reports the error and ends the turn](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/session/turn.rs#L1134-L1180)
without running the stop hooks. Dashpot has not measured it. A commenter on
[openai/codex#38142](https://github.com/openai/codex/issues/38142#issuecomment-7965733687)
reproduced it at 0.179.0, with an HTTP 400 only.

So Dashpot goes on listing a failed child as working, as it does an interrupted
one, and the same steps clear it. For Codex the `sub-agent` blocker and
`dashpot work show` therefore name one that failed beside one that was stopped
or interrupted. A `PostModelRequest` with status `failed` does not unlist it:
Codex sends that hook for each attempt and does not say whether it will retry.
[#394](https://github.com/ned2/dashpot/issues/394) tracks the missing stop.

### Codex Lead launches at 0.180.0

[#738](https://github.com/ned2/dashpot/issues/738) reran the
[Codex Lead launch qualification](spikes/codex-lead-launch-qualification-spike.md)
on `codex-cli` 0.180.0 on Linux (2026-12-27), with its fixture and further
launches added. The metadata-only
[trace](spikes/measurements/issue-678-codex-0.180.0-trace.jsonl), which
[#717](https://github.com/ned2/dashpot/issues/717) and
[#753](https://github.com/ned2/dashpot/issues/753) (2026-12-28) replaced with
reruns after changing modules it hashes, records every
row, and the runner's verifier checks each, with the source facts, by:

```bash
node scripts/experiments/codex-678/verify.mjs docs/spikes/measurements/issue-678-codex-0.180.0-trace.jsonl 0.180.0 --strict --codex-source <rust-v0.180.0 checkout>
```

"Passes" means the Lead's four checks passed, its control write was refused,
and a fresh Worker completed its cycle: gate, commit with hooks, push and Arc
Ledger file.

| Launch | At 0.180.0 |
| --- | --- |
| `codex resume <id> --sandbox workspace-write` with two `--add-dir` options, the execute-issues command through 0.166.0 | **Refused.** The client exits 1 with `Cannot confirm --add-dir in the current workspace before resuming.`, whether the daemon still holds the thread or has unloaded it. No hook runs |
| The same resume with both directories in `-c sandbox_workspace_write.writable_roots=[…]`, once nothing holds the thread | Passes. Codex records the legacy sandbox the refused command gave: both roots writable, the network on, no named profile |
| That resume, or the pinned `--profile` one below, started while the daemon still holds the thread and retried with `r` | **Loses the launch's permissions.** The client shows the thread open in another app until a retry after the unload, then runs it under its saved `:workspace`: neither directory writable, no network, though the cache variables arrive. The prompt has to be typed again. The `writable_roots` command run again after that client exited passed |
| A new session with `--sandbox workspace-write` and both `--add-dir` options | Passes |
| `--profile <name>` on a new session, or on a resume pinned with `-c 'default_permissions="<name>"'` | Passes, as on 0.166.0 |
| `--profile <name>` alone on a resume of a `:workspace` thread | Keeps `:workspace` and refuses every grant, as on 0.166.0 |

Every launch above that carried `--profile` or a `-c` option and started its
session ran in its own client, as on 0.166.0: the session's hooks ran under
that client with its terminal's environment, which also reached the Workers.

By the `rust-v0.180.0` source (`tui/src/app/startup.rs:1009-1031`), a resume
with any `--add-dir` starts only when the thread's saved workspace roots
already hold every added directory, and never beside an option that sets the
permissions, `--sandbox` included. So on a resume `--add-dir` grants nothing
new. A resume's `writable_roots` list replaces every saved root
(`tui/src/resume_permissions.rs:49-52`), and as a `-c` override it also
replaces a list in the user's configuration (source, not measured).

The `r` retry goes through the call an ordinary thread switch uses, which
passes no launch permission (`tui/src/app/input.rs:760-766`,
`tui/src/app/archived_thread.rs:87-97`,
`tui/src/app/resume_preparation.rs:1301-1308`,
`tui/src/app_server_session/rollout_history.rs:179-194`), so the server
restores the thread's saved ones. At 0.166.0 the same retry kept the launch's
grants: the [0.166.0 run](spikes/codex-lead-launch-qualification-spike.md)'s
resume command passed after one.

Both legacy launches still replace a base `default_permissions` profile, deny
rule included. `codex sandbox` probes still matched a fresh session with the
same options, and still wrote only helper binaries under
`$CODEX_HOME/tmp/arg0-linux/`. `dashpot preflight codex` relies on those two
probe results, so its qualification moved to 0.180.0
([ADR 0159](adr/0159-check-a-codex-arc-launch-profile-on-explicit-invocation.md)).
[ADR 0163](adr/0163-name-a-resumed-codex-leads-directories-as-writable-roots.md)
records the replacement command.

### Resume inside the settler's window at 0.180.0

[#717](https://github.com/ned2/dashpot/issues/717) measured what Dashpot does
with a bound Agent Run when the managed daemon unloads its thread and the
session resumes, on `codex-cli` 0.180.0 on Linux (2026-12-27). One run
compared Dashpot at commit `6c1d3c1` ("before") with the fix of
[ADR 0164](adr/0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md)
("after"), on the same isolated daemon, with a loopback fixture model and
Dashpot's real hook publisher. [#753](https://github.com/ned2/dashpot/issues/753)
reran it whole (2026-12-28) with the Ended-Run Notice of
[ADR 0176](adr/0176-tell-a-resumed-codex-session-that-its-agent-run-ended.md)
added to "after", and the figures below are that run's. The metadata-only
[trace](spikes/measurements/issue-717-codex-trace.jsonl) records every row, and
the runner's verifier checks each:

```bash
node scripts/experiments/codex-717/verify.mjs docs/spikes/measurements/issue-717-codex-trace.jsonl
```

In every row the session's only client exits first. The daemon unloaded a
thread nothing had resumed about 58 s after the runner saw that exit. The
thread's `SessionEnd` opens the settler's 10 s window (ADR 0086).

| Resume | `SessionStart` after `SessionEnd` | Host Process of the resumed session | The run |
| --- | --- | --- | --- |
| With launch options, started at once and retried with `r` until the daemon let the thread go | 7.5 s (before), 7.5 s (after) | Its own client | Before: ended, and the live session was left with no Issue. After: handed to the client |
| With launch options, started once the thread had closed | 1.1 s (before), 1.0 s (after) | Its own client | Before: ended. After: handed to the client |
| With no launch options, started once the thread had closed | 1.0 s (before), 1.0 s (after) | The daemon | Before: ended. After: kept as it was, until the next unload ended it |
| With no launch options, started at once | 0.3 s (before), 0.4 s (after) | The daemon | Before: ended. After: kept as it was, until the next unload ended it |
| With no launch options, at another Worktree without `work relocate` | 1.2 s | The daemon | After: ended; the session was told at its next turn |
| With launch options, started after the window | 14.2 s | Its own client | After: ended; the session was told at once |
| With no launch options, started after the window | 14.1 s | The daemon | After: ended; the session was told at once |
| With launch options, opened as the `SessionEnd` came, first prompt after the window | 14.4 s | Its own client | After: ended; the session was told at once |
| With launch options, and closed again inside the window | 1.1 s | Its own client | After: handed to the client, then ended by the client's own `SessionEnd`; the session was told when it was next resumed, on the daemon |
| With launch options, and the daemon stopped inside the window | 0.8 s | Its own client | After: handed to the client, and kept |
| With no launch options, and the daemon stopped inside the window | 0.7 s | The daemon | After: left as an Orphaned Agent Run |

- **Before the fix** the resumed turn's `work show`, inside the window, still
  named the Issue in all four cases. A `work show` a turn later found none.
- **A run handed over** kept its identity, `startedAt` and Issue. Its Host
  Process became the client's, and the client's exit then ended it.
- **A retried resume uses up much of the window.** `r` resumes the thread, but
  the prompt then has to be typed again, and `SessionStart` waits for it. The
  runner pressed `r` about every 3.5 s and typed the prompt 3 s after the press
  that worked. The 10 s count from the `SessionEnd`, not from the retry, so a
  person whose prompt starts later than that loses the run.
- **`SessionStart` comes with the first turn.** A client opened inside the
  window published no hook until it was given a prompt.
- **The notice reached the model.** "Told at once" means that the first model
  request of the turn carried the notice, in a `developer` message. The hook
  that gave it was `SessionStart` when a resume began the turn, and
  `UserPromptSubmit` when the session was already running. It was given once: a
  later turn's requests carried it only as part of the conversation so far. No
  session that kept its run was given one. A `PostToolUse` was not tried.
- **Told sessions that ran `work start`** held a new Agent Run on the same
  Issue, under the Host Process they had resumed in.
- **A resume with no launch options, started at once,** did not join the thread
  the daemon still held. The daemon published `SessionEnd`, reason `other`,
  0.6 s after the client started, and then `SessionStart`, source `resume`. By the `rust-v0.180.0` source
  ([`thread_processor.rs`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/app-server/src/request_processors/thread_processor.rs#L5088)),
  the daemon shuts down an idle thread with no subscribers and resumes it
  afresh when the resume's settings differ from the loaded ones. Which setting
  differed here was not measured.
- **The wait before the unload may grow.** Codex's
  [hook documentation](https://learn.chatgpt.com/docs/hooks.md), read on
  2026-12-28, says `SessionEnd` runs once a conversation has been idle, and
  open in no client, for 30 minutes. 0.180.0 published it after about 58 s.
  Neither the settler nor the notice counts that time, but the skills' "wait
  about a minute" does.

### The first turn after a daemon restart at 0.180.0

[#942](https://github.com/ned2/dashpot/issues/942) measured what a session of
the managed daemon publishes, and what its model is told, once `codex app-server
daemon restart` has replaced the daemon, on `codex-cli` 0.180.0 on Linux
(2027-01-01). The daemon was isolated, its updater was off, the model was a
loopback fixture, and the hooks ran Dashpot's real publisher with the message of
[ADR 0255](adr/0255-tell-a-restarted-codex-session-that-its-agent-run-is-orphaned.md).
The metadata-only [trace](spikes/measurements/issue-942-codex-trace.jsonl)
records every row, and the runner's verifier checks each:

```bash
node scripts/experiments/codex-942/verify.mjs docs/spikes/measurements/issue-942-codex-trace.jsonl
```

| First turn on the replacement | Hooks that began it | What its first model request carried |
| --- | --- | --- |
| `turn/start` on a reloaded thread, which no client had resumed | `SessionStart` with `source` `resume`, then `UserPromptSubmit` | The message |
| The same, with a `cwd` in another Worktree | The same | The message, naming the run's Worktree |
| `turn/start` after a client's `thread/resume` | The same: one `SessionStart` | The message |
| `turn/start` on a reloaded thread that never held an Issue | The same | Nothing from Dashpot |
| A turn waiting on the model when a 2 s `shutdownGraceSeconds` ran out, continued by Codex with no client connected | `SessionStart` with `source` `resume`, and no `UserPromptSubmit` | The message |

- **The reload publishes the `SessionStart`, not the client's resume.** The
  replacement loaded every thread with no hook, and each thread's first turn
  then began with one. The next turn published none. By the `rust-v0.180.0`
  source
  ([`session.rs`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/session/session.rs#L2369-L2405)),
  every session built from saved history queues it for its next turn.
- **A turn that is cut off publishes nothing as it ends.** The old daemon ran
  no `Stop` and no `SessionEnd` for it. The replacement then began a new turn
  on the thread.
- **The message reached the model** in a `developer` message, once. Later
  requests carried it only as part of the conversation so far.
- **`work start` recovered the run.** Run as the message names it, it reported
  that it restarted the run at the run's own Worktree, and from another
  Worktree that it switched the work there. The run was then held by the
  replacement daemon. Until then the session was listed unbound beside its
  orphaned run.
- **Not measured.** A restart by the updater, and a `SessionStart` after a
  compaction.

### Shell snapshots at 0.180.0

Codex saves the shell environment each thread starts with, so that a command
does not have to run the shell's login files again. By default it saves it to
a file, which includes any token the Host Process inherited.
[#659](https://github.com/ned2/dashpot/issues/659) measured that file on
`codex-cli` 0.180.0 on Linux with bash (2026-12-28): one isolated managed
daemon at a time, a loopback fixture model, and synthetic variables only. The
[trace](spikes/measurements/issue-659-codex-trace.jsonl) records names, modes,
counts and lengths, never a value. The runner's verifier checks each claim
below that does not cite the source; it prints the measured times and holds
them only to a range:

```bash
node scripts/experiments/codex-659/verify.mjs docs/spikes/measurements/issue-659-codex-trace.jsonl
```

**What is written.** Each thread gets
`$CODEX_HOME/shell_snapshots/<thread id>.<nonce>.sh`, 0.1 s after
`thread/start` and before any prompt. It held every synthetic variable the
daemon had inherited, whatever its name, and those `.profile` and `.bashrc`
export, with their values. What `.bashrc` exports below the usual guard that
returns from a non-interactive shell reached neither the file nor a command.
After a turn, no other file under the fixture's root held one of the values,
apart from the shell files and configuration that set them. Codex's copy of its
own release was not searched.

**Who can read it.** Codex sets no mode of its own
([`shell_snapshot.rs`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/shell_snapshot.rs#L570-L583)),
so the umask of the process that writes the file decides:

| Umask of the daemon | File | Directory, when Codex creates it | A file a command creates |
| --- | --- | --- | --- |
| `0002` | `0664` | `0775` | `0664` |
| `0022` | `0644` | `0755` | `0644` |
| `0077` | `0600` | `0700` | `0600` |

- **The daemon's umask counts, not the terminal's.** A daemon has the umask of
  the terminal that started it, by `daemon start`, `daemon restart` or opening
  Codex. A terminal under `0077` that joined a daemon started under `0002` got
  a `0664` file. `daemon restart` replaces the environment as well: the file
  of a thread it loaded again, and the file and commands of a new one, had the
  `GH_TOKEN` of the terminal that ran it. `codex exec` writes its snapshot
  itself, under its own umask.
- **A directory that exists keeps its mode**, through later daemon starts too.
  A `shell_snapshots` directory set to `0700` stayed so under a `0002` daemon.
  Its files were still `0664`, but other users cannot reach them through it,
  and commands kept the `0002` umask.
- **No mode keeps it from the agent's own commands.** A command in a
  `workspace-write` or a `read-only` sandbox read another thread's snapshot,
  including a variable its own thread's policy excluded, and could not write
  to it. A `0600` mode does not help: a `workspace-write` command read its own
  thread's `0600` snapshot, and another thread's belongs to the same user.

**When it goes.**

| Event | The file |
| --- | --- |
| The thread's last client disconnects | Removed when the daemon unloads the thread, 60 s later |
| `thread/archive` | Removed at once |
| `daemon stop`, `daemon restart` or `SIGTERM` | Removed; a restart writes new ones for the threads it loads again |
| `SIGKILL` | Left, and still there after the daemon starts again |
| Another thread writes its snapshot | Removed if the file's own thread has no rollout or a stale one, even while that thread is loaded |

The last row is the only thing that removes a file left behind. A thread that
writes a snapshot sweeps the directory of every other thread's file whose
rollout is missing, as when that thread never had a turn or was archived, or
has not changed for three days
([`cleanup_stale_snapshots`](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/shell_snapshot.rs#L1146-L1210)).
The run set rollouts' modification times back: a two-day-old one kept its
file, and a four-day-old one did not. Resuming the thread writes a second file
and leaves the first. A thread that was loaded but had no turn yet lost its
file the same way. By the source, its commands then
[run without a snapshot](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/tools/runtimes/mod.rs#L302-L304), as
login shells.

**How to avoid it.** The running daemon applied each of these edits to
`config.toml` to the next thread it started. A thread already loaded, which had
had a turn, kept its file. By the source, the sweep
[starts with writing a snapshot](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/shell_snapshot.rs#L288-L297),
and a thread with the feature off
[never writes one](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/session/session.rs#L1674-L1695).
So files left behind before `shell_snapshot = false` stay until someone deletes
them.

| Setting | The file | Commands |
| --- | --- | --- |
| `[shell_environment_policy]` `exclude` | Omits the variables named | Lose them too |
| `[shell_environment_policy]` `ignore_default_excludes = false` | Omits names containing `KEY`, `SECRET` or `TOKEN` | Lose them too, so `gh` has no `GH_TOKEN` |
| `[shell_environment_policy]` `set` | Omits the value set, which is in `config.toml` | Get the value |
| `[features]` `shell_snapshot = false` | None | Keep every inherited variable, and run the login files each time |
| `[features]` `shell_snapshot_v2 = true` | None in `shell_snapshots` | Keep every variable; 0.180.0 marks the feature [under development](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/features/src/lib.rs#L1441-L1447) |

An exclusion also dropped variables that only `.profile` or `.bashrc` exports.
That was measured with the snapshot file on: with `shell_snapshot = false` each
command runs those files, which may export them again.

`shell_snapshot_v2` hands the state to each command through a temporary file that,
[by the source](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/exec-server/src/shell_snapshot_file.rs#L1-L28),
has no name by the time anything is written to it.

What `shell_snapshot = false` costs:

- **Time.** Each command is a login shell and runs the login files. With a
  trivial `.bashrc` the median command took 0.12 s, against 0.09 s with the
  snapshot. With one that takes 0.3 s it took 0.42 s, against 0.08 s. Both
  include the fixture model's round trip.
- **Variables only `.bashrc` exports**, where `.profile` does not source it.
  The snapshot reads `.bashrc` itself, as far as a non-interactive shell gets; a
  login shell does not.
- **Not functions or aliases.** The file holds them, but a command did not have
  them, since Codex [replaces the shell that read the snapshot](https://github.com/openai/codex/blob/rust-v0.180.0/codex-rs/core/src/tools/runtimes/mod.rs#L262-L270)
  with a new one. With the setting off, both were defined in a command where
  `.profile` sources `.bashrc`, though bash expands no alias in a
  non-interactive shell.

A command the model runs with `login: false` read no login file, with the file,
without it or with `shell_snapshot_v2`, and had only the inherited variables.

zsh, macOS, and how `shell_snapshot_v2` holds and hands over the state were not
measured.

### A keyring login in the sandbox at 0.180.0

[#659](https://github.com/ned2/dashpot/issues/659) also measured what a command
of `codex exec` can reach of an unlocked GNOME Keyring on Linux (2026-12-29),
on a private session bus with synthetic logins and secrets. The
[spike document](spikes/opencode-and-keyring-credential-reach-spike.md) has the
fixture and what was not measured, other keyrings and Codex's `network_proxy`
feature included.

| Sandbox | A `gh` login in the keyring | A secret another program keeps there | A plain `hosts.yml` |
| --- | --- | --- | --- |
| `workspace-write`, network access on | Works | Read | Read |
| `workspace-write`, network access off | Not found | Not read | Read |
| `read-only` | Not found | Not read | Read |
| `danger-full-access` | Works | Read | Read |

- **Network access decides it.** A program reaches the keyring over the session
  bus, a Unix socket. With network access off, `connect` fails with `EPERM`.
  Codex [documents](https://learn.chatgpt.com/docs/agent-approvals-security)
  network access without `network_proxy` as "unrestricted direct outbound
  access", and a command that has it reads what a program outside Codex read.
- **`gh` does not say that it was refused.** `gh auth token` says "no oauth
  token found", and `gh auth status` says "The token in default is invalid" and
  suggests logging in again, though the login is sound.

```bash
node scripts/experiments/codex-659-keyring/verify.mjs docs/spikes/measurements/issue-659-codex-keyring-trace.jsonl
```

### A Worker's push with a keyring login at 0.180.0

The [#862 run](../scripts/experiments/codex-862/run.mjs) asks whether a Worker
can push over HTTPS with a `gh` login that is only in the keyring, and whether
that depends on which Codex process runs its commands (2027-01-01, Linux, `gh`
2.108.0). In each case a terminal's Lead spawns a multi-agent v2 Worker in
`workspace-write`, under `approval_policy = "never"`. The Worker runs
`gh auth status`, `gh api user`, `git ls-remote`, a first push and a
`--force-with-lease` push.

| Codex process that runs the Worker's commands | Network access on | Network access off |
| --- | --- | --- |
| The Lead's own client, launched with `--sandbox` and `-c` options | All five work | All five fail |
| The managed daemon, its sandbox set in `config.toml` | All five work | All five fail |

- **The daemon changes nothing.** It had the address of the session bus because
  the command that started it did. A daemon started without that address was
  not measured.
- **With network access off, the keyring and the remote are both out of
  reach.** `connect` to the bus fails with `EPERM`, `gh auth status` says "The
  token in default is invalid", and Git says "Failed to connect". The remote
  received no request.
- **Git got the token from `gh`**, through a credential helper in the user's
  Git configuration, of the form `gh auth setup-git` writes. `hosts.yml` named
  the account and held no token.

The login was synthetic, in a private GNOME Keyring on a private session bus,
and every `git` and `gh` refused to start with any other bus address. GitHub
and the remote were one loopback HTTPS server. It had a host name without a
port, behind a loopback proxy that let nothing else through, because `gh`
2.108.0 looks up a request's token by the host's name without its port, and so
does not find a login stored under `host:port` (source, and seen in a dry run).
So Git's words for the failed connection name that proxy, and would differ for
github.com. The own-client cases started a new session with the sandbox options
of the execute-issues skill's resume command; they did not resume one. Not
measured: GitHub itself, macOS, another keyring, a locked keyring, `gh` renewing
a login, and a Lead launched with a named permissions profile.

```bash
node scripts/experiments/codex-862/verify.mjs docs/spikes/measurements/issue-862-codex-trace.jsonl
```

### Goal turns at 0.180.0

The [#720 run](../scripts/experiments/codex-720/run.mjs) asks which hooks tell of
a turn that a thread goal starts, and what Dashpot shows of it. It ran on Linux
on 2026-12-29, on a plain app-server with an isolated configuration and a local
model server, with Dashpot's own hook publisher
([trace](spikes/measurements/issue-720-codex-0.180.0-trace.jsonl),
[verifier](../scripts/experiments/codex-720/verify.mjs)). Measured:

- **A goal turn publishes no `UserPromptSubmit`.** `PostModelRequest` runs after
  each of its model requests, and `Stop` at its end.
- **`PostModelRequest` says whose request it was.** It carries the turn's ID and
  the thread's, and for a Sub-agent also `agent_id`. Codex waits for the hook, so
  it comes before the turn's `Stop`. It can run at the same time as the
  `PostToolUse` of a call in that response: the two overlapped for
  `spawn_agent`. The follow-up tools Dashpot registers were not tried.
- **A goal turn whose request fails publishes no `Stop`.** Its last hook is a
  `PostModelRequest` with status `failed`. An interrupted one publishes
  `Interrupt` with the turn's ID.
- **Dashpot showed each goal turn as running** once its first request had
  completed, and as waiting after its end, however it ended.
- **Cost.** A hook run that changed nothing took about 30 ms, and one that began
  or ended a turn about 190 ms.

**Unknown:** the same on a managed daemon or in the terminal, and whether a goal
turn can fail with no `PostModelRequest` to say so.

```bash
node scripts/experiments/codex-720/verify.mjs docs/spikes/measurements/issue-720-codex-0.180.0-trace.jsonl
```

### Changes on `main` after `rust-v0.154.0`

As of 2026-09-13 the newest stable release was `rust-v0.154.0` (published
2026-09-09) and the newest prerelease `rust-v0.155.0-alpha.3.10`
(2026-09-11), whose notes are stubs; `rust-v0.155.1` shipped as a stable
release on 2026-09-18 and is the release the
[Codex experiment](spikes/codex-identity-lifecycle-spike.md) measured. Merged PRs
relevant to the mechanisms above: [#44349][pr-44349] adds `fork` as a
`SessionStart` source and reports supplied-history resumes as `resume`,
confirmed released by the measured `fork` source at `0.155.1`;
[#44870][pr-44870] enables `worktrees` by default and blocks worktree creation
and `/cd` when the local daemon lacks `thread/backgroundTerminals/list`;
[#44711][pr-44711] and [#44969][pr-44969] extend the read-only snapshot and
explicit retry to the command center and to tasks owned by another app
server; [#44183][pr-44183] releases the writer when a resume is cancelled
during startup; [#43848][pr-43848] preserves runtime workspace roots across
resume and retargets the old cwd root when cwd changes. No PR changes the
`codex resume` flags. The measurement also found `CODEX_SESSION_ID` exported
to shells beside `CODEX_THREAD_ID`, which the `0.154.0` reading did not
record. The other PRs were not exercised; revalidate them against the
installed release.

[identity-source]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/core/src/session/session.rs#L776-L797
[fork-test]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/app-server/tests/suite/v2/thread_fork.rs#L204-L206
[pr-43253]: https://github.com/openai/codex/pull/43253
[writer-lock]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/thread-store/src/local/writer_lock.rs
[ownership-tests]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/app-server/tests/suite/v2/thread_resume.rs#L311-L407
[read-only-startup]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/tui/src/app/startup.rs#L451-L473
[external-writer]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/tui/src/chatwidget.rs#L1749-L1796
[retry-keys]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/tui/src/app/input.rs#L236-L272
[resume-cwd]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/app-server/src/request_processors/thread_processor.rs#L3793-L3806
[session-new]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/core/src/session/session.rs#L911-L931
[hook-runtime]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/core/src/hook_runtime.rs#L124-L181
[shutdown-order]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/core/src/session/handlers.rs#L402-L486
[cd-impl]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/tui/src/app/working_directory.rs#L332-L418
[cd-idle]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/tui/src/chatwidget/working_directory.rs#L7-L40
[fork-identity]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/core/src/thread_manager.rs#L1399-L1441
[start-source]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/core/src/session/session.rs#L1616-L1622
[worktree-create]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/worktree/src/lib.rs#L61-L165
[worktree-picker]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/tui/src/chatwidget/worktree_picker.rs#L93-L133
[loaded-resume]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/app-server/src/request_processors/thread_processor.rs#L4170-L4290
[turn-cwd]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/app-server-protocol/src/protocol/v2/turn.rs#L189-L191
[unload]: https://github.com/openai/codex/blob/rust-v0.154.0/codex-rs/app-server/src/request_processors/thread_lifecycle.rs#L22-L125
[pr-44349]: https://github.com/openai/codex/pull/44349
[pr-44870]: https://github.com/openai/codex/pull/44870
[pr-44711]: https://github.com/openai/codex/pull/44711
[pr-44969]: https://github.com/openai/codex/pull/44969
[pr-44183]: https://github.com/openai/codex/pull/44183
[pr-43848]: https://github.com/openai/codex/pull/43848

## Claude Code

### Entry points

| Entry point | What it selects |
| --- | --- |
| `claude`, `claude -p <prompt>` | Interactive conversation or one-shot programmatic request |
| `claude --resume <id>`, `claude --continue` | Saved conversation or most recent conversation in this directory |
| `claude --desktop [--continue \| --resume <id>]` | The Claude desktop app on this directory or conversation (macOS and Windows x64) |
| `claude --bg <prompt>`, `claude agents` | Background dispatch or agent view |
| `claude attach <id>`, `claude respawn <id>` | Attach to a background job or replace its worker |
| `claude agents --json`, `claude daemon status` | Supported job/worker listing or supervisor diagnostics |

These are documented commands
([CLI reference](https://code.claude.com/docs/en/cli-reference)). The
[Claude Code experiment](spikes/claude-code-identity-lifecycle-spike.md) exercised
the headless, `--resume`, `--fork-session`, `--bg`, `agents --json`,
`attach`, `stop`, `respawn`, and `daemon` forms on `2.1.276`; the
[handoff feasibility experiment](spikes/cleanup-session-handoff-feasibility-spike.md)
measured the interactive terminal on `2.1.278` with a development channel
loaded and the two worktree tools
([channels and worktree tools](#channels-and-worktree-tools-at-21278)); the
[2.1.285 changes experiment](spikes/claude-code-2-1-285-changes-spike.md) measured
`--resume` of a running background session and `--desktop` on Linux
([changes after 2.1.278](#changes-after-21278)).

### Remote Control has both attachment and server modes

`claude --remote-control` and `/remote-control` expose an interactive local
conversation to web/mobile clients. Remote disconnection need not stop it;
`/resume` can switch its conversation. `claude remote-control` is server mode,
with default capacity 32. Connections go outbound through Anthropic;
execution, project files and local tools stay on the serving machine.
[Remote Control](https://code.claude.com/docs/en/remote-control)

| Server spawn setting | Directory behavior |
| --- | --- |
| `--spawn same-dir` (default) | Sessions share the launch directory |
| `--spawn worktree` | On-demand sessions get separate Worktrees; the default initial session stays in the launch directory |
| `--spawn session` | Exactly one served session |

Stopped sessions can be restored within an approximately four-hour window
under the documented conditions. Single-session recovery flags require
v2.1.200; crashed served sessions can restart on a new message since v2.1.238.
Eligibility, workspace trust, and server flags differ from ordinary interactive
startup; global flags before `remote-control` are not generally forwarded.
[Server setup and recovery](https://code.claude.com/docs/en/remote-control#resume-sessions-after-stopping-the-server)

These docs do not establish the executing worker's ancestry or remote URL ID's
mapping to hook `session_id`. Server concurrency is insufficient evidence that
all conversations execute inside that server PID. Server mode is gated on a
claude.ai login: in the isolated experiment `claude remote-control` under an
API key exited 1 with "You must be logged in to use Remote Control", so the
server topology stays unmeasured rather than inferred, and the operator's
account was not used
([experiment](spikes/claude-code-identity-lifecycle-spike.md#scenario-results)).

### The background supervisor explicitly has separate workers

Each background session has its own Claude Code process. Attached terminals
can leave without stopping it. An unattached idle worker may stop after about
an hour and later resume its retained conversation. One with a sub-agent at work
[is not idle](#background-leads-and-their-sub-agents-at-21358). Supervisor replacement with
`claude daemon stop --any --keep-workers` preserves workers; omitting
`--keep-workers` stops them. `CLAUDE_CONFIG_DIR` selects separate supervisor state.
[Supervisor contract](https://code.claude.com/docs/en/agent-view#the-supervisor-process)

`claude agents --json` distinguishes conversation `sessionId`, short job `id`,
and live `pid`; job state is separate from process activity. Private files are
not the stable interface. Workers receive credentials from the supervisor;
reattaching from a new shell does not replace that supervisor environment,
and neither does dispatching from one
([measured at 2.1.287 and 2.1.289](#background-session-environment-at-21287-and-21289)).
Running the listing
[can take the lock a login refresh uses](#what-claude-agents---json-changes-at-21358).
[Session listing and settings](https://code.claude.com/docs/en/agent-view#list-sessions-as-json)

Background sessions normally move into a Worktree before editing, with documented
exceptions including already being inside one. Removing a job can remove its
managed Worktree while preserving its transcript. Two live processes cannot
write the same transcript. Current docs also describe carrying selected
background work across worker replacement; its exact shell/subagent boundaries
need release-specific checks.
[Background ownership and recovery](https://code.claude.com/docs/en/agent-view#how-background-sessions-are-hosted)

The documented worker topology is stronger evidence than the Remote Control
page provides; it does not establish identical internals between the two modes.

#### Measured supervisor and worker lifecycle at 2.1.276

The [Claude Code experiment](spikes/claude-code-identity-lifecycle-spike.md) measured
the supervised topology on Linux with an isolated `CLAUDE_CONFIG_DIR` and a
loopback model. The first `claude --bg` starts a transient supervisor
(`daemon run --origin transient`, reparented to pid 1). Each worker is its own
process below a `bg-pty-host` process below the supervisor, and the worker's
shell commands and hooks descend from the worker. `agents --json` reports the
worker's `pid`, `sessionId`, `cwd`, `name`, `status`, and `state`; the short
job `id` is the first eight characters of `sessionId`. The shell claim
`CLAUDE_CODE_SESSION_ID` equals `sessionId`, `CLAUDE_PID` equals the worker
`pid`, and the shell's cwd and every hook `cwd` equal the listing's `cwd`.
A worker's shells carry `CLAUDE_JOB_DIR` as well; `CLAUDE_CODE_SESSION_KIND=bg`
and `CLAUDE_BG_BACKEND` sit in the worker process's own environment and reach
neither its shells nor its hooks. A worker's argv is not a session carrier,
because a worker claimed from a pre-warmed spare (`claude bg-spare …`) names
no session while a directly spawned worker carries `--session-id`. A live
job's `startedAt` is the current worker's start and moves forward when the
worker is replaced, as does the worker's `/proc` start time with its pid; a
stopped job listed with `--all` reports an earlier `startedAt` than any of its
workers had, presumably the job's own creation.

Under the native installer every supervised process — supervisor, PTY host,
and worker — runs the versioned executable, so its `comm` is `2.1.276`, while
a headless process started through the launcher symlink has `comm` `claude`.
An executable-name test written for that launcher does not recognise a
supervised worker; the interactive terminal process was not measured.

The [supervised worker process experiment](spikes/claude-code-supervised-worker-process-spike.md)
probed each process with `ps` on Linux at 2.1.285 (2026-10-01); macOS is
unmeasured. `comm` is `2.1.285` for all of them, and `args` tells them apart:

| Process | `ps` `args` |
| --- | --- |
| Supervisor | `<home>/.local/share/claude/versions/2.1.285 daemon run --origin transient --spawned-by {…}` |
| PTY host | `claude bg-pty-host --bg-pty-host <daemon>/pty/<job>.sock 200 50 -- <its worker's command>`, or `…/spare/<id>.pty.sock … -- <versioned executable> --bg-spare` for a spare |
| Worker spawned for a new session | `<versioned executable> --session-id <sessionId> <prompt> --name <name> …` |
| Worker replacing one that died | `<versioned executable> --resume <config>/projects/<project>/<sessionId>.jsonl --name <name> …` |
| Pre-warmed spare, before and after it is claimed | `claude bg-spare --bg-spare <daemon>/spare/<id>.claim.sock` |

A dispatch finding a pre-warmed spare, and `claude respawn`, run the session in
that spare, so a respawned worker's vector names no session. A worker's
process, spares included, hosted one session for its whole life. The
PTY host's vector carries its worker's flags after `--`, so only the start of
the vector identifies a worker; Dashpot's Claude Code adapter locates a
version-named process as a host only when its vector starts with one of the
three worker shapes. A worker the supervisor replaces after an abrupt exit,
measured with the `--resume` shape, therefore continues its Agent Run under
[ADR 0053](adr/0053-continue-an-orphaned-agent-run-when-its-session-resumes.md),
while `claude stop` ends it unless `claude respawn` follows
[within 30 s](#how-a-background-session-ends-at-21358). It continues at the
first hook the replacement publishes from the run's Worktree, which
[at 2.1.286 and 2.1.287](#clients-and-supervised-workers-through-dashpot-at-21286)
is not always its `SessionStart`.

| Lifecycle event | Measured effect on the worker | Hooks delivered |
| --- | --- | --- |
| Attached terminal killed | Worker keeps its pid and continues | None |
| Worker killed with SIGKILL under a live supervisor | Same `sessionId`, new `pid` and later `startedAt`, listed again about ten seconds later | `SessionStart` with `source` = `resume` from the new pid; no `SessionEnd` |
| `daemon stop --any --keep-workers` | Workers keep their pids; `agents --json` still lists them from the roster with the supervisor absent | None |
| Next `claude --bg` after that stop | A new supervisor pid adopts every surviving worker; a turn begun under the old supervisor ends under the new one from the original pid | None for the adoption; the turn's `Stop` arrives as usual |
| `claude stop <id>` | Listed as `state` = `stopped` with no pid | `SessionEnd` with `reason` = `other` from the worker pid |
| `claude respawn <id>` | Same `sessionId`, new `pid` | `SessionStart` with `source` = `resume` |
| `daemon stop --any` | Every worker terminated and listed as `stopped`; orphaned `bg-pty-host` processes can outlive the stop | `SessionEnd` with `reason` = `other` per worker |
| `EnterWorktree` in a worker | Listing `cwd`, later hook `cwd`, and shell cwd move to the managed Worktree; `sessionId`, `pid`, and `CLAUDE_PROJECT_DIR` stay | Ordinary tool hooks; no `CwdChanged` |

`SessionEnd` therefore distinguishes an explicit or supervisor-driven stop from
a crash or a supervisor replacement, neither of which ends the conversation.
It does not distinguish a stop from a SIGTERM, after which the supervisor
starts the session again
([measured at 2.1.358](#how-a-background-session-ends-at-21358)). Idle eviction of an unattached worker, documented at about an
hour, publishes no hook either: it was measured at `2.1.286` and `2.1.287`
([idle eviction](#clients-and-supervised-workers-through-dashpot-at-21286)).

#### Background session environment at 2.1.287 and 2.1.289

The [root-session Workers experiment](spikes/root-session-workers-spike.md#claude-code-21289)
for [Issue #479](https://github.com/ned2/dashpot/issues/479) measured on
Linux on 2026-10-05, at 2.1.287 and 2.1.289, where a `claude --bg` session's
environment comes from. Its fixture had an isolated configuration directory,
and so its own supervisor, a loopback model, the updater off, and every hook
sent to Dashpot's real publisher. Two headless `claude -p` sessions in the
main checkout, one under bypass and one under `dontAsk`, dispatched `--bg`
sessions into linked Worktrees from their Bash tool. The bypass session's
first three dispatches each exported their own synthetic stamps and
credential-named variables. Every measured claim below held on both
releases, and the [verifier](../scripts/experiments/claude-479/verify.mjs)
checks it against both traces. Receipt numbers are the
[2.1.287 trace's](spikes/measurements/issue-479-claude-2.1.287-trace.jsonl.gz);
the [2.1.289 trace's](spikes/measurements/issue-479-claude-2.1.289-trace.jsonl.gz)
are within a few records.

- **The supervisor's environment, not the dispatching shell's.** A `--bg`
  session does not get the environment of the shell that dispatched it. It
  gets the environment of the shell that first started the configuration
  directory's supervisor, and so does every later `--bg` session under that
  supervisor, whichever session dispatches it. The first dispatch started
  the supervisor, and its session's shell carried that dispatch's stamps
  (receipt 53). Every later session's shell carried the first dispatch's
  stamps (receipts 87, 88, 362 and 364), and the two later dispatches that
  exported stamps of their own found none of them in their sessions'
  shells (receipts 87 and 88). A session dispatched by the second `-p`
  session carried the first `-p` session's process environment, not its
  own dispatcher's (receipt 515). The session's identity variables,
  `CLAUDE_CODE_SESSION_ID` and `CLAUDE_PID` among them, are its own all the
  same.
- **Credentials.** A variable named like a token passes like any other
  (receipts 87 and 88), so a credential such as a `gh` token reaches a
  `--bg` session through the dispatching shell's environment only if that
  shell started the supervisor; otherwise it needs a `--settings` `env`
  (below). A supervisor keeps the environment it started with
  ([measured at 2.1.358](#credentials-at-21358)).
- **A `--settings` `env` is per session.** An `env` given with
  `--settings '{"env":{...}}'` reaches only its own session, in its shells
  and its hooks. One session's shell carried its own `env` (receipt 87) and
  its hooks did from its `SessionStart` on (receipt 76). A sibling given a
  different `env` carried only its own (receipt 88), and one given none
  carried none (receipt 362). After a SIGTERM to a session's process, the
  supervisor resumed the same session in a new process (receipt 610). The
  resumed process's `SessionStart` (receipt 608) and its shell (receipt 629)
  still carried its `--settings` `env`, the shell beside the supervisor's
  environment. This is the route for a per-session stamp or path. Never give
  a credential inline this way: `ps` can show the command line
  ([keep secrets off it](installation.md#keep-secrets-off-the-command-line)). By Claude
  Code's help, `--settings` also takes a file, which
  [#659 measured](#credentials-at-21358).
- **Dispatching from a session's own shell.** The bypass session's
  `cd <worktree> && claude --bg …`, into a Worktree outside its Claude Code
  project directory, left its shell at the main checkout (receipt 75), as a
  `cd` outside that directory is
  [reset](#sub-agent-hooks-and-location-at-21285). The `dontAsk` session
  was refused the same dispatch until the Worktrees were in its
  `permissions.additionalDirectories`, which an earlier run found (the
  [runner](../scripts/experiments/claude-479/run.mjs) records it, the trace
  does not); its settings also allowed `Bash(cd:*)` and `Bash(claude:*)`.
  With them, the `cd` persisted: the session's own hooks and shell moved
  to the Worktree of its last dispatch (receipts 469 and 520), and Dashpot
  warned `work-session-elsewhere`, its Agent Run recorded at the main
  checkout while the session executed in that Worktree (receipt 595). The
  two sessions differ in permission mode, added directories and allow
  rules, so the trace does not separate which made the `cd` persist. The
  subshell form, `(cd <worktree> && claude --bg …)`, keeps the `cd` out of
  the session's shell and so avoids the move; the trace has no `dontAsk`
  dispatch in that form, so this follows from the shell rather than from a
  measurement.

### Channels and worktree tools at 2.1.278

Channels are the documented route for an external event source to reach a
running session
([channels](https://code.claude.com/docs/en/channels)). The
[handoff feasibility experiment](spikes/cleanup-session-handoff-feasibility-spike.md#scenario-results-claude-code)
measured a development channel on `2.1.278`: an ordinary stdio MCP server
whose `initialize` result declares the `claude/channel` experimental
capability, loaded with `--mcp-config`, `--strict-mcp-config`, and
`--dangerously-load-development-channels server:<name>`. That flag is parsed
only for an interactive session, shows a `WARNING: Loading development
channels` confirmation at every launch, and the feature is gated by the
remotely served `tengu_harbor` flag, which an isolated fixture must seed from
its cache; without it the session logs `Channel notifications skipped:
channels feature is not currently available`. The channel process is a child
of the session pid and receives `CLAUDE_CODE_SESSION_ID`,
`CLAUDE_PROJECT_DIR`, `CLAUDE_CODE_MESSAGING_SOCKET`, and
`CLAUDE_CONFIG_DIR` in its environment, so a channel can be bound to one
session by identity. A `notifications/claude/channel` notification with
`content` and `meta` reaches the model as the next user turn, wrapped in a
`<channel>` element and preceded by `UserPromptSubmit`; one pushed during a
turn is queued and delivered after it with no `Stop` between the two turns,
the only `Stop` following the second.
The plugin-distributed form (`--channels plugin:...`), which needs no
per-launch confirmation, was not measured.

The worktree tools reach a directory from one side only. From a session
launched directly in a linked worktree, `EnterWorktree` of the main working
tree is refused (`is the main working tree, not a linked worktree`),
`EnterWorktree` of a sibling linked worktree succeeds and isolates the
session there, and `ExitWorktree` is a no-op. From a session isolated by
`EnterWorktree`, `ExitWorktree(keep)` returns to the launch directory, and
`EnterWorktree` of a linked worktree outside `<repo>/.claude/worktrees/` is
refused (measured with that directory absent). Both results hold at 2.1.286
with the directory present too, and a session resumed in a worktree it had
entered counts as isolated
([measured at 2.1.286](#worktree-tools-between-issue-worktrees-at-21286)).
Neither tool runs a dedicated hook: the tool's `PostToolUse`
carries the new cwd, the next turn's hooks and shells carry it, and
`claude agents --json` lists the interactive session (`kind` =
`interactive`) at the new cwd under the same session id and pid with no
`SessionEnd` or `SessionStart`. A `run_in_background` shell job does not
block `EnterWorktree`, and the listing reports `busy` while the job runs.
`/exit` ends an interactive session with `SessionEnd` `reason` =
`prompt_input_exit`. At 2.1.289, with a shell job running, `/exit` first asks
whether to "Exit and stop tasks", which ends the job, or "Move to background
and exit". The second forks the session into a background session under a
transient daemon, which keeps the job running and takes its completion
notice ([measured under #466](spikes/background-commands-and-cleanup-spike.md#claude-code-21289)).

### Changes after 2.1.278

The [changelog](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md) from 2.1.280 to
2.1.285 (there is no 2.1.279 entry) changes no hook, shell variable, or
listing contract described above. The
[2.1.285 changes experiment](spikes/claude-code-2-1-285-changes-spike.md) measured
the entries that touch them on Linux on 2026-09-30, on 2.1.285 and on 2.1.280
for comparison, in an isolated configuration with API-key credentials and
telemetry and non-essential traffic off:

- **Resuming a running background session.** 2.1.285's changelog says
  `/resume` and `claude --resume <id>` now open a session running under
  `--bg`, and send a prompt given with `--resume <id> "prompt"` as its next
  turn. On an idle worker, an interactive `claude --resume <id>` with no
  session-configuring flag replaces its own process with a `claude attach
  <job>` client, whose executable is named after its version. The prompt,
  given on the command line or typed into the opened session, runs as a turn
  in the worker: its hooks carry the worker's `session_id` and `CLAUDE_PID`,
  with no new `SessionStart`, and its shells descend from the worker. `/exit`
  in the opened session does not detach; the client switches to the
  `claude agents` view, a pre-warmed spare publishes `SessionStart` `startup`
  for a session of its own, and by the time the client has closed,
  `SessionEnd` `other` has been published for the spare's session and, from
  the client, for a session id that never started, never for the worker's.
  The worker stays running and idle. With `--model` alone, or with
  `--dangerously-skip-permissions` and `--model`, the resume is
  refused instead and exits 1 without a hook: "That session is running in the
  background (`<id>`). Run `claude attach <id>` to open it, or `claude stop
  <id>` first to resume it here." By the executable's source, the session
  opens only for a client given no session-configuring option, a list that
  also names `--permission-mode`, `--settings`, `--setting-sources`,
  `--agent`, `--mcp-config`, and `--add-dir`, only while the agents view is
  enabled, only when the client is not itself a background session, and only
  while a `tengu_resume_open_live_bg` gate, on by default, allows it. 2.1.280
  refuses every form with other wording. `claude -p --resume <id>` is refused
  the same way and, on both versions, publishes `SessionEnd` with `reason` =
  `other` for the running session's `session_id` from the refused process's
  own `CLAUDE_PID` while the worker runs on. Before Dashpot located
  supervised workers, that `SessionEnd` ended the worker's Agent Run
  ([implications](spikes/claude-code-2-1-285-changes-spike.md#implications-for-dashpot));
  a run started from a located worker records its process and survives it.
  `claude --bg --resume <id>` starts a copy under a new `session_id` with
  `SessionStart` `source` = `fork`. After `claude stop <id>`,
  an interactive `--resume` continues the conversation in the terminal's own
  `claude` process with `source` = `resume`.
- **`claude --desktop`** is new in 2.1.285. On Linux it exits 1 without
  launching anything or starting a session: with redirected output because it
  "can't run non-interactively", and on a terminal, with or without
  `--resume`, because it "isn't available on this platform. It works on macOS
  and Windows (x64)". At 2.1.358 the refusal says instead to run it "on
  macOS, Windows, or in a terminal on a Linux desktop"; that Linux path, and
  the desktop app's host process, are unmeasured.
- **Sub-agents in auto mode.** In auto mode a sub-agent is offered a
  `SubagentHandback` tool that delivers its report; under
  `--dangerously-skip-permissions` it is not. A sub-agent that hands back
  produces one `SubagentStart` and one `SubagentStop`. 2.1.285 ends the
  sub-agent at the handback and gives the parent one notification turn, where
  2.1.280 took one more sub-agent model turn and gave the parent two
  notification turns, each a `UserPromptSubmit` and a `Stop`. On both
  versions a sub-agent that ends without handing back is re-prompted three
  times, and each attempt publishes another `SubagentStop` for the same
  `agent_id` with `stop_hook_active` = true: four `SubagentStop` for one
  `SubagentStart`. In `claude -p` the
  parent's first `Stop` fires while the sub-agent still works, and its report
  arrives as a new `UserPromptSubmit` turn before `SessionEnd`, foreground or
  `run_in_background` alike.
- **After an interactive turn** nothing fired in the ten seconds after `Stop`,
  whether or not the session read the cached prompt-suggestion flag, under
  bypass and in auto mode. A `SubagentStop` without a `SubagentStart` seen
  after `Stop` in a live 2.1.285 session was not reproduced. Without a served
  classifier an
  interactive auto-mode session stalls at its first tool call, presumably
  waiting for the server-side classifier, unless
  `CLAUDE_CODE_AUTO_MODE_SERVER=0` selects the local one; `claude -p` did not
  stall. At 2.1.358, in a run whose trace is not retained, `claude -p` exited 1
  with `auto_mode_unchecked` instead unless that variable was set, and said the
  variable stops working on 16 February 2027.
- **Workspace trust for `--bg`** (2.1.281). A non-interactive `claude --bg` in
  an untrusted directory exits 1 with "Workspace not trusted. Run `claude` in
  `<dir>` once and accept the trust prompt, then retry." and starts no session
  or hook, with or without `--dangerously-skip-permissions`; 2.1.280 started it
  and ran its hooks. Trust is recorded per directory; a subdirectory of a
  trusted main working tree and a sibling linked Worktree of it inherit its
  trust. The interactive trust prompt was not measured.
- **`--setting-sources`** (2.1.281). A `claude -p` session and a `claude --bg`
  worker started with `--setting-sources project,local` run no user-scope hook
  on either version. The fix forwards the restriction to sessions spawned from
  such a session — teammates, `/bg`, `claude agents`, and `--worktree --tmux`
  — which were not measured. At 2.1.358 a `--bg` worker given both that
  restriction and `--dangerously-skip-permissions` is refused, because the
  bypass's acceptance is a user setting; without the bypass it runs, still
  with no user-scope hook
  ([rerun](spikes/claude-code-2-1-285-changes-spike.md#on-21358)).

A supervised worker's executable is still named after its version (`2.1.285`)
while a process started through the launcher is named `claude`, as measured at
[2.1.276](#measured-supervisor-and-worker-lifecycle-at-21276), where the
argument vectors that distinguish a worker are listed. Auto mode became
the default permission mode of interactive sessions in 2.1.284 and, on
third-party providers or with telemetry off, of `claude -p` in 2.1.285,
according to the changelog; no measured sub-agent ran without a mode flag, so
that the handback and its re-prompts apply to sessions that set no mode is
inferred, not measured.

### Sub-agent hooks and location at 2.1.285

The [sub-agent location experiment](../scripts/experiments/claude-279/run.mjs)
for [Issue #279](https://github.com/ned2/dashpot/issues/279) ran on Linux on
2026-10-01 against 2.1.285. It used headless `claude -p` under
`--dangerously-skip-permissions`, an isolated configuration, and a loopback
Messages API. It subscribed a metadata-only publisher to every lifecycle and
tool event and to `CwdChanged`. The fixture is a Repository with a `nested`
directory and a sibling linked Worktree. The
[verifier](../scripts/experiments/claude-279/verify.mjs) checks the claims
below against the retained
[trace](spikes/measurements/issue-279-claude-trace.jsonl). The runner has
since been re-pinned for [2.1.358](#sub-agent-placement-and-parentage-at-21358),
so take the one at commit `0e59e32` to reproduce this run:

```bash
node scripts/experiments/claude-279/verify.mjs docs/spikes/measurements/issue-279-claude-trace.jsonl
```

- **Payload fields.** `SubagentStart` carries `session_id`,
  `transcript_path`, `cwd`, `prompt_id`, `agent_id`, `agent_type` and
  `hook_event_name`. `SubagentStop` adds `permission_mode`, `effort`,
  `stop_hook_active`, `agent_transcript_path`, `last_assistant_message`,
  `background_tasks` and `session_crons`. In both, `session_id` and
  `transcript_path` are the parent's. A sub-agent's `PreToolUse` and
  `PostToolUse` carry its `agent_id` and `agent_type` beside the parent's
  `session_id`. No sub-agent event names a worktree, a parent agent, or the
  sub-agent's shell directory.
- **`cwd` is the session's, not the sub-agent's.** The `cwd` on
  `SubagentStart`, on the sub-agent's tool hooks, and on `SubagentStop` is
  the parent's current directory, and the sub-agent's shell starts there.
  That is the launch directory; a directory the parent reached with a
  persisting `cd`; or the Worktree it entered with `EnterWorktree`. A
  `run_in_background` sub-agent is no different. The exception is an Agent
  tool call with `isolation: "worktree"`: its sub-agent runs, and its hooks
  report, `<repo>/.claude/worktrees/agent-<agent_id>`, which was removed
  when the unchanged sub-agent stopped.
- **A sub-agent's change of directory reaches no hook.** A sub-agent's
  `cd <Worktree> && <command>` runs the command in that Worktree, but its
  `PreToolUse` and `PostToolUse` still report the parent's `cwd`. A
  standalone `cd` in a sub-agent does not persist to its next Bash call and
  fires no `CwdChanged`. Only the command text records the move, and file
  tools take absolute paths anywhere, so no hook field says where a
  sub-agent works.
- **`CwdChanged` belongs to the main conversation.** A persisting `cd` inside
  the project fired it with `old_cwd` and `new_cwd`, and later hooks carried
  the new `cwd`. A `cd` outside the project was reset ("Shell cwd was reset
  to …"). It still fired `CwdChanged` with `new_cwd` naming the target,
  while its own `cwd` and every later hook stayed at the launch directory,
  and no `CwdChanged` reported the reset.

Dashpot acts on this in
[ADR 0066](adr/0066-block-worktree-removal-while-a-sub-agent-is-working.md).

### Sub-agent placement and parentage at 2.1.358

**Can Claude Code say which Worktree a sub-agent works in, so that Cleanup
could block only that one? No.** Its hooks say where a sub-agent started and
which files its file tools name. That can show that a sub-agent has touched a
Worktree. Nothing measured can show that it is not working in another, which
is what a narrower block would need. Who started a sub-agent can be learned,
from a metadata file Claude Code writes, but not from `SubagentStart`.

[#474](https://github.com/ned2/dashpot/issues/474) re-pinned the
[experiment above](../scripts/experiments/claude-279/run.mjs) on Linux on
2026-12-28, with an isolated configuration and a loopback Messages API. Unless
a finding says otherwise, it was measured in headless `claude -p` under
`--dangerously-skip-permissions`. "Every mode" adds headless auto mode, an
interactive terminal with and without auto mode, and `--bg`. The
[verifier](../scripts/experiments/claude-279/verify.mjs) checks every finding
marked measured against the retained, gzipped
[trace](spikes/measurements/issue-279-claude-2.1.358-trace.jsonl.gz), whose
uncompressed SHA-256 is
`7e1ffd9f1b600f389150cd52cc022e40f17d42ab7122cbf3cc1fd3caa96703ab`:

```bash
TMPDIR=<private directory> setsid -f node scripts/experiments/claude-279/run.mjs ~/.local/share/claude/versions/2.1.358
node scripts/experiments/claude-279/verify.mjs <printed trace path>
node scripts/experiments/claude-279/verify.mjs docs/spikes/measurements/issue-279-claude-2.1.358-trace.jsonl.gz
```

**Placement**

- **Hook `cwd` is where the sub-agent started** (measured, every mode).
  `SubagentStart`, the sub-agent's tool hooks and `SubagentStop` all carry
  that one directory. A `cd <Worktree> && <command>` runs in that Worktree
  while its `PreToolUse` and `PostToolUse` still carry the start directory. In
  a headless session, a standalone `cd` did not last to the next call and
  fired no `CwdChanged`.
- **File tools name the file** (measured). The hooks of a sub-agent's `Read`,
  `Write` and `Edit` carry its `agent_id` and an absolute
  `tool_input.file_path`, beside the unchanged `cwd`. This is trustworthy
  evidence that the sub-agent touched that Worktree, and no evidence about
  any other. A Bash call has only its command text.
- **The Agent tool offers no `cwd`** (measured, every mode, to a main session
  and to a sub-agent). Headless sessions offer `description`, `prompt`,
  `subagent_type`, `model`, `effort`, `run_in_background` and `isolation`;
  interactive and `--bg` sessions offer the same without `run_in_background`.
  A `cwd` passed anyway raises no error, is missing from the call's own hooks,
  and changes nothing.
- **`isolation: "worktree"` names a worktree but does not confine the
  sub-agent to it** (measured). Its hooks carry its own
  `<repo>/.claude/worktrees/agent-<agent_id>`, yet it ran a command in a
  sibling Worktree and wrote a file there. The documented checks guard
  the main checkout, with stated gaps, and not other Worktrees
  ([source](https://code.claude.com/docs/en/worktrees#how-claude-code-enforces-isolation)).
- **`EnterWorktree` moved no sub-agent** (measured). Four asked for a worktree
  under `.claude/worktrees/`: one at the main checkout, one isolated in its
  own worktree, and two whose parent had entered the sibling Worktree or
  another managed one. All were refused. The first two also asked for the
  sibling and were refused that.
- **A main session that enters another Worktree strands a running sub-agent**
  (measured). The sub-agent's hooks keep its start directory, and its
  next Bash command there, at the main checkout, is refused because the
  session now counts as isolated in the new Worktree.
- **A shell does not know whose it is** (measured). A main session's, a
  sub-agent's and a nested sub-agent's Bash environments hold the same variables
  with the same values, and each shell is a child of the one session process.
  The reason
  [ADR 0112](adr/0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md)
  gives against a sub-agent declaring its own location still holds.
- **The transcript's modification time follows messages, not work**
  (measured). It did not move during an eight-second command.

**Parentage**

- **No hook payload has a parent field** (measured, every mode).
  `SubagentStart` has the same keys as at 2.1.285.
- **`agent-<agent_id>.meta.json` names the parent** (measured, every mode).
  The file is in `subagents/` below the transcript's path without its
  `.jsonl`. For a nested sub-agent, `parentAgentId` is the `agent_id` of the
  one that started it and `spawnDepth` is 2. A main session's own sub-agent has
  depth 1 and no `parentAgentId`.
- **It is written after the first `SubagentStart` hooks return** (measured).
  No first start hook found it, including two that waited three seconds for
  it. Every later hook that names the sub-agent did.
- **Its parent, depth and `toolUseId` do not change** (measured) across a
  resumption in the same process or a new one, an interim `SubagentStop` or a
  `TaskStop`. A nested sub-agent kept its parent when that parent resumed it and
  when the main session did, though in the second case the
  `x-claude-code-parent-agent-id` header of its API requests was gone.
  When the main session enters another
  Worktree, the session's transcript directory changes, and the file is found
  there too.
- **`finished` does not mean done** (measured). It is set after a
  `SubagentStop`, including one that leaves the sub-agent's background command
  running, and removed on resumption. `TaskStop` fires no `SubagentStop` and
  leaves the file as it was.
- **The Agent call's `PostToolUse` names both** (measured, every mode): the
  parent in `agent_id`, absent for the main session, and the child in
  `tool_response.agentId`. For a background launch it fires at once; for a
  foreground one, only when the child has stopped.
- **The file is not a published interface** (documented). The docs mention it
  only for finding a sub-agent's ID by name
  ([source](https://code.claude.com/docs/en/sub-agents)). A parent is
  documented elsewhere: `parent_agent_id` in OpenTelemetry
  ([source](https://code.claude.com/docs/en/monitoring-usage)) and on the
  messages the Agent SDK reads from a stored session
  ([source](https://code.claude.com/docs/en/agent-sdk/typescript)). Neither
  was measured.

**Unknown:** agent teams, forks, workflow agents and sub-agents a mod spawns;
whether `EnterWorktree` moves a sub-agent of a session launched inside a
managed worktree rather than moved there; other operating systems; and
whether the file keeps its shape in a later release.

**Recommendation**, for the maintainer to decide:

- **Keep ADR 0066's block over the whole Repository.** Start placement is
  supportable from the `cwd` of `SubagentStart`, if it is only ever called
  where the sub-agent started. Following `file_path` would add evidence that
  can block a Worktree and never clear one, as the `process` blocker of
  [ADR 0104](adr/0104-block-worktree-removal-while-a-process-runs-inside-it.md)
  already does, at the cost of a hook on every tool call.
  [ADR 0213](adr/0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md)
  has since let a person past the block for a Finished Worktree.
- **What would have to change.** Claude Code would have to both start a
  sub-agent in a named Worktree and keep it there, shell commands included.
  Only then could amending ADR 0066, and with it what ADR 0112 lets a person
  override, be justified. A `cwd` on the Agent tool would give the first half
  alone.
- **Parentage for [#477](https://github.com/ned2/dashpot/issues/477) is
  supportable from the metadata file**, read at a hook after the first
  `SubagentStart` or on observation, not at that start. Treat a missing or
  unreadable file as an unknown parent, never as no parent. Read
  `parentAgentId` and `spawnDepth` alone: `description` is task text.
  [ADR 0209](adr/0209-count-a-workers-own-sub-agents-as-its-issues-activity.md)
  has since taken it up so, and decided that the file is within the observation
  scope for which
  [ADR 0161](adr/0161-observe-a-codex-sub-agents-follow-up-turn-from-the-call-that-starts-it.md)
  and
  [ADR 0188](adr/0188-leave-a-claude-code-sub-agent-unlisted-while-it-waits-on-its-own-background-work.md)
  rejected reading a transcript: like one, it is unpublished and can change in
  any release, but in these runs `description` was its only text from the
  conversation.
- **No new upstream request is warranted.** Three that would help were open on
  2026-12-28: a parent on `SubagentStart`
  ([anthropics/claude-code#100198](https://github.com/anthropics/claude-code/issues/100198)),
  a `cwd` on the Agent tool
  ([#12748](https://github.com/anthropics/claude-code/issues/12748)) and an
  agent ID in the shell
  ([#108524](https://github.com/anthropics/claude-code/issues/108524)). None
  asks for the directory a sub-agent's Bash command ran in, which no hook
  field recorded here reports. Dashpot would gain little from it: like `file_path`, it could
  add a block and never clear one, and the `process` blocker already sees that
  directory while the command runs. Codex needs no request for a parent, which
  its `thread/read` [reports](#measured-lifecycle-at-01551).

### Clients and supervised workers through Dashpot at 2.1.286

The [Claude Code acceptance runner](../scripts/experiments/claude-162/run.mjs)
for [Issue #162](https://github.com/ned2/dashpot/issues/162) ran on Linux on
2026-10-01 against 2.1.286, [#388](https://github.com/ned2/dashpot/issues/388)
reran it on 2.1.287 (2026-10-02),
[#701](https://github.com/ned2/dashpot/issues/701) on 2.1.317 (2026-11-03),
and [#737](https://github.com/ned2/dashpot/issues/737) on 2.1.358
(2026-12-27). Every claim below held unchanged on each. Every hook's payload
key set matched 2.1.286's up to 2.1.317; at 2.1.358 `PostToolUse`, `Stop` and
`SubagentStop` also carry `model`, which Dashpot's hook record keeps and
nothing reads, and `context_window`, which it ignores, and no hook lost a key.
The 2.1.286 traces are retained at commit `77075e6`, and the 2.1.287 and
2.1.317 traces beside the 2.1.358 ones; the 2.1.317 ones verify with the
verifier at commit `6c1d3c1`. At 2.1.317 and 2.1.358 `EnterWorktree` and
`ExitWorktree` are deferred tools: a session has only their names until a
`ToolSearch` `select:` query loads them, so the fixture model loads each
before its first call; the verifier does not check the deferral itself. Since
2.1.326 a background session that loses the LLM gateway its shell exported
stops before any model request, so for #737 the fixture's settings name its
loopback gateway in their `env` block too. The runner drove headless
`claude -p` clients, one stream-json turn per user message, and `claude --bg`
supervised workers, whose later turns it typed through `claude attach` on a
pseudo-terminal. All of them ran under `--dangerously-skip-permissions` with
an isolated `CLAUDE_CONFIG_DIR`, the autoupdater off (`DISABLE_AUTOUPDATER=1`,
which the trace's environment records), and a loopback Messages API. The hooks
were subscribed exactly as `dashpot integrate claude-code` subscribes them,
through a wrapper that hands each payload to Dashpot's real publisher, and the
model's Bash calls ran the real `dashpot work` commands. The fixture is a
Local Issue Markdown Project with a sibling linked Worktree and a nested one
inside the main checkout. The
[verifier](../scripts/experiments/claude-162/verify.mjs) checks the claims
below against the retained
[trace](spikes/measurements/issue-162-claude-2.1.358-trace.jsonl), now from
2.1.358, which records the SHA-256 of the runner and of the Dashpot session
modules it exercised. The runner refuses to start inside a Claude Code
session, so launch it from a plain shell or with `setsid -f`; it creates its
own `claude` launcher symlink from the executable it is given. `TMPDIR` must
name a private directory, because the runner scrubs that directory's path from
the trace. It refuses to start without one, with a shared one such as `/tmp`,
or with one whose path is under five characters:

```bash
TMPDIR=<private dir> node scripts/experiments/claude-162/run.mjs ~/.local/share/claude/versions/2.1.358
TMPDIR=<private dir> SPIKE_IDLE_MINUTES=80 node scripts/experiments/claude-162/run.mjs ~/.local/share/claude/versions/2.1.358
node scripts/experiments/claude-162/verify.mjs <acceptance trace> [<idle trace>]
node scripts/experiments/claude-162/verify.mjs docs/spikes/measurements/issue-162-claude-2.1.358-trace.jsonl \
  docs/spikes/measurements/issue-162-claude-2.1.358-idle-trace.jsonl
```

- **Worktree tools.** A client's `EnterWorktree` with `path` and its
  `ExitWorktree` with `action: keep` each fired one `PostToolUse` whose `cwd`
  was the Worktree reached, from the same `CLAUDE_PID`. A bound client's run
  moved with it both ways, keeping its Issue Binding and `startedAt`, and
  `work show` run from the entered Worktree reported it there. An unbound
  client's moves bound nothing.
- **`ExitWorktree` with `remove`.** On a Worktree entered by `path` the tool
  failed with "This session is not the owner of the worktree" and fired no
  `PostToolUse`; the Worktree stayed. `EnterWorktree` with `name` created
  `<repo>/.claude/worktrees/<name>`, and `ExitWorktree(remove)` deleted it
  with the run its Work Store held; the `PostToolUse` arrived at the original
  checkout afterwards and `work show` reported no active Issue work.
- **Persistent shell `cd`.** After a client's Bash `cd` into the nested
  Worktree, its `Stop` reported that Worktree. The run stayed at the main
  checkout and observation reported `work-session-elsewhere`; `work start`
  from the nested Worktree reported `switched from issue-2 at <main> to
  issue-2 at <nested>`. Killed with SIGKILL, the client left that run
  orphaned. In another client in the same state, `EnterWorktree` with the
  nested Worktree's path failed with "Cannot enter worktree: <nested> is the
  current working directory" and fired no `PostToolUse`.
- **Sub-agent outliving its parent's turn.** A background sub-agent kept the
  session running after the parent's `Stop`, and its `SubagentStop` returned
  it to waiting.
- **`SessionEnd`.** Closing a client's input published `SessionEnd`, which
  ended its run and removed every record of the session in the Repository.
- **Two workers under one supervisor.** Each was its own process, held its own
  run, and only the worker that called `EnterWorktree` had its run carried.
- **Abrupt exit under a live supervisor.** A worker that had entered the
  sibling Worktree was killed with SIGKILL and replaced by
  `<versioned executable> --resume <transcript>` for the same session, whose
  process `cwd` and listing `cwd` were the sibling. The replacement's
  `SessionStart` (`source` = `resume`) hook ran in, and reported as `cwd`,
  the directory the worker was first dispatched from, so it continued
  nothing: the run stayed orphaned at the sibling. The next attached turn's
  `UserPromptSubmit` arrived at the sibling and continued it under
  [ADR 0053](adr/0053-continue-an-orphaned-agent-run-when-its-session-resumes.md).
  The other worker's run was untouched throughout.
- **Replacement stopped before its first turn.** Killed again and replaced,
  then stopped with `claude stop`, the replacement's only hook at the sibling
  was its `SessionEnd`, from a process the run did not record. It ends the
  run under
  [ADR 0075](adr/0075-end-an-orphaned-run-at-its-replacements-session-end.md).
- **Abrupt exit with no supervisor.** After `daemon stop --any
  --keep-workers`, a worker killed with SIGKILL was not replaced, published
  nothing, and was listed with `state` = `failed` and no pid; its run was
  orphaned. `claude respawn` started a supervisor and ran the session in a
  claimed spare (`claude bg-spare`), whose `SessionStart` (`resume`) arrived
  at the Worktree holding the run and continued it with its `startedAt`.
- **Supervisor replacement.** `daemon stop --any --keep-workers` followed by a
  new dispatch left every worker's pid, process and run unchanged, and fired
  no hook for them.
- **Stop and respawn.** `claude stop` published `SessionEnd` (`other`), and
  the worker's run ended 30 s later; `claude respawn` after that published
  `SessionStart` (`resume`) and found no run. Until
  [ADR 0187](adr/0187-settle-a-background-claude-code-sessions-end-by-whether-it-starts-again.md)
  the run ended at once.
- **Idle eviction.** A separate run left a bound worker idle with no client
  attached; its supervisor retired it about 61 minutes after its last `Stop`
  (between the polls at 60 and 61 minutes, on 2.1.286, 2.1.287, 2.1.317 and
  2.1.358),
  as in two earlier exploratory runs on 2.1.286. Retirement published no hook,
  not even `SessionEnd`: the job was listed with `state` = `done` and no pid,
  and the run was orphaned. `claude attach` respawned the worker as a new
  process whose `SessionStart` (`resume`) at the Worktree holding the run
  continued it with its `startedAt`. The retained
  [idle trace](spikes/measurements/issue-162-claude-2.1.358-idle-trace.jsonl),
  now from 2.1.358, is verified with the acceptance trace; the 2.1.287 and
  2.1.317 ones are kept beside it.

### Worktree tools between Issue Worktrees at 2.1.286

The [worktree-tool experiment](../scripts/experiments/claude-327/run.mjs) for
[Issue #327](https://github.com/ned2/dashpot/issues/327) ran on Linux on
2026-10-02 against 2.1.286. It reused the
[#162 acceptance runner's](#clients-and-supervised-workers-through-dashpot-at-21286)
arrangement: headless `claude -p` clients under
`--dangerously-skip-permissions`, an isolated configuration, a loopback
Messages API, and hooks handed to Dashpot's real publisher, with the
sessions' shells running the real `dashpot work` commands. The Issue
Worktrees were linked Worktrees in a pool beside the main checkout, where
Dashpot's default Worktree Root puts them. Like that runner, it refuses to
start inside a Claude Code session, so launch it from a plain shell or with
`setsid -f`. The [verifier](../scripts/experiments/claude-327/verify.mjs) checks the claims
below against the retained
[trace](spikes/measurements/issue-327-claude-2.1.286-trace.jsonl). The same run
behaved identically on 2.1.283, the release the Issue observed
([trace](spikes/measurements/issue-327-claude-2.1.283-trace.jsonl)), and on
2.1.287 ([trace](spikes/measurements/issue-327-claude-2.1.287-trace.jsonl)),
each verified with its version as the second argument:

```bash
node scripts/experiments/claude-327/run.mjs ~/.local/share/claude/versions/2.1.286
node scripts/experiments/claude-327/verify.mjs \
  docs/spikes/measurements/issue-327-claude-2.1.286-trace.jsonl
node scripts/experiments/claude-327/verify.mjs \
  docs/spikes/measurements/issue-327-claude-2.1.283-trace.jsonl 2.1.283
```

- **From the main checkout.** `EnterWorktree` with `path` entered an Issue
  Worktree. After `work stop`, `ExitWorktree(keep)` returned the session to
  the main checkout. `EnterWorktree` then entered a second Issue Worktree,
  and after another return entered the first one again. Each call fired one
  `PostToolUse` whose `cwd` was the directory reached. `work show` and
  `work start` ran there, a bound run moved with each call, and no Worktree
  was removed.
- **A direct switch.** From an entered Issue Worktree, `EnterWorktree` to
  another one was refused, fired no hook, and left the session and its run
  where they were. With `<repo>/.claude/worktrees/` absent the refusal read
  "Cannot enter worktree: `<repo>`/.claude/worktrees does not exist, so
  `<target>` cannot be a worktree managed by Claude Code." With it present,
  it read "Cannot enter worktree: `<target>` is not under
  `<repo>`/.claude/worktrees. Switching from this session is limited to
  worktrees managed by Claude Code (created under .claude/worktrees/ of this
  repository).", and a direct switch to a linked worktree under that
  directory was accepted. The tool's own description states the rule: the
  first entry from the launch directory needs only a path in
  `git worktree list`, while a session already in a worktree may switch only
  to one under `.claude/worktrees/`.
- **Launched in a linked Worktree.** A fresh session started in a linked
  Worktree entered a sibling, with `.claude/worktrees/` absent or present,
  carrying its run. It was refused the main checkout ("is the main working
  tree, not a linked worktree"). Its `ExitWorktree(keep)` returned it to the
  Worktree it was launched in, from where it entered the other sibling. Its
  Bash `cd` to the main checkout was answered "Shell cwd was reset to
  `<launch Worktree>`".
- **Resumed in an entered Worktree.** A session that entered an Issue
  Worktree and ended there was resumed with `claude -p --resume <id>` from
  that Worktree, as the Sessions pane's copied resume command does. It kept
  its `session_id`, and its `SessionStart` reported `source` = `resume` at
  the Worktree. A direct switch to another Issue Worktree was refused with
  the "is not under" wording above, and a Bash `cd` to the main checkout was
  reset. Its `ExitWorktree(keep)` still returned it to the main checkout it
  had entered from, after which `EnterWorktree` succeeded. By the
  executable's source, the transcript records the worktree session and a
  resume restores it, which makes the resumed session count as already in a
  worktree.

This explains the refusal that
[Issue #327](https://github.com/ned2/dashpot/issues/327) observed on 2.1.283
in an interactive session launched in a linked Worktree. A fresh launch there
is accepted, so that session was most likely already in a restored worktree
session. That cause is inferred, not reproduced from the Issue's session.
Dashpot's Worktrees sit outside `.claude/worktrees/`, so a session moves
between them only through `ExitWorktree(keep)` and a new `EnterWorktree`
([ADR 0085](adr/0085-return-a-claude-code-session-before-entering-another-issue-worktree.md)).
By the executable's source, `EnterWorktree` outside `.claude/worktrees/`
asks the person for permission in a mode that does not bypass permissions.
This run measured neither that prompt nor interactive terminals. The
[#531 run](#permission-prompts-through-dashpot-at-21358) measured both at
2.1.358: a terminal session asks before it enters a linked Worktree, and moves
once the prompt is allowed. Nor did it measure background sessions, whose
`EnterWorktree` the
[acceptance run](#clients-and-supervised-workers-through-dashpot-at-21286)
covers.

### Turns cut short at 2.1.358

The [#736 experiment](spikes/claude-code-cut-short-turns-spike.md) measured
how a turn ends without a `Stop`, through Dashpot's real publisher:

- **An interrupt** publishes `Interrupt`, with `source`, `reason` and `via`,
  whether it is an SDK client's request or Esc in a terminal. One that comes
  while the prompt's `UserPromptSubmit` hooks run publishes nothing, and
  those still running do not complete.
- **An API error** publishes `StopFailure`, with `error`.
- **Neither hook is waited for**, as a `Stop` hook is. The next prompt's
  `UserPromptSubmit` hook can run beside it and finish first. Each payload's
  `prompt_id` says which turn it belongs to. The
  [#787 experiment](spikes/claude-code-late-hooks-spike.md) held one back for
  7 s of its 10 s limit: meanwhile the session ran two more turns, entered
  another Worktree, or was cleared, and the payload still named the old turn's
  `prompt_id` and `cwd`.
- **A prompt queued in a terminal** publishes `UserPromptSubmit` when it is
  queued, under the working turn's `prompt_id`. If that turn takes it in, the
  `prompt_id` stays the same. If the turn ends first, however it ends, the
  queued prompt runs under a new `prompt_id` and publishes no hook until its
  `Stop` ([#879 measured more of this](#queued-prompts-at-21358)).
- **A background sub-agent** works on after its session's API error or a
  terminal's Esc. An SDK client's interrupt kills it with no `SubagentStop`.
  An API error of its own publishes `StopFailure` with its `agent_id`, and no
  `SubagentStop`. Its events name the `prompt_id` of the turn that started or
  resumed it, or of a later turn that sent it a message while it worked.
- **An unknown event.** `Interrupt` was added in 2.1.335. 2.1.317 ignores a
  subscription to it alone, with a Settings Warning at each interactive start
  and a warning on stderr when headless.

### How a background session ends at 2.1.358

The [Claude Code acceptance runner](../scripts/experiments/claude-162/run.mjs),
started with `SPIKE_SESSION_ENDS=1` for
[Issue #530](https://github.com/ned2/dashpot/issues/530), ended bound `--bg`
sessions in each way below and followed their hooks and runs through Dashpot's
real publisher. Its verifier checks this section against the
[trace](spikes/measurements/issue-530-claude-2.1.358-trace.jsonl.gz):

```bash
TMPDIR=<private dir> SPIKE_SESSION_ENDS=1 node scripts/experiments/claude-162/run.mjs ~/.local/share/claude/versions/2.1.358
node scripts/experiments/claude-162/verify.mjs docs/spikes/measurements/issue-530-claude-2.1.358-trace.jsonl.gz
```

| How the worker ends | `SessionEnd` | Session started again |
| --- | --- | --- |
| SIGTERM: idle, during a turn, or with a client attached | `other` | Yes |
| Its PTY host killed with SIGKILL, measured on a claimed spare | `other` | Yes |
| SIGKILL, SIGABRT or SIGSEGV | None | Yes |
| SIGTERM with no supervisor running | `other` | No |
| `claude stop` or `claude daemon stop --any` | `other` | No, until `claude respawn` |
| `/stop` typed in an attached client | `prompt_input_exit` | No |
| `/clear` typed in an attached client | `clear` | No: the same process goes on with a new session |
| `/exit` typed in an attached client | None: it only detaches | The worker never ended |
| Idle eviction ([measured above](#clients-and-supervised-workers-through-dashpot-at-21286)) | None | At the next `claude attach` |

- **The delay.** The returning session's `SessionStart`, with `source`
  `resume`, came 10.6 to 11.5 s after its `SessionEnd`, with up to nine workers
  ending at once. Earlier runs, not retained, reached 14.5 s. A killed worker,
  which publishes no end, came back 11.9 to 12.3 s after the signal.
- **Repeated ends.** The delay did not grow over five terminations of a worker
  that ran for some seconds between them. A worker terminated each time as
  soon as it was up came back three times and not a fourth: the supervisor's
  log settles it as crashed, with `exit 143 within 5s of spawn ×3`.
- **Where it returns.** A worker that had entered another Worktree published
  its `SessionEnd` there, and its `SessionStart` from the directory it was
  dispatched from.
- **Which process is a worker.** Every worker's parent was a PTY host,
  `claude bg-pty-host --bg-pty-host …`. No other session's was: not a
  terminal's, a `-p` client's, a versioned executable's run directly with
  `--session-id` or `--resume`, or a `claude -p` started from a worker's
  shell. Such a nested client inherits `CLAUDE_JOB_DIR`, and a versioned
  executable's arguments have a replacement worker's shape, so neither tells
  a worker apart. A worker whose PTY host was killed had another parent by
  the time its hook ran, so Dashpot knows a claimed spare by its own arguments.
  A replacement in that position is taken for a person's client, and its run
  ends at once; that is inferred, not measured.
- **Through Dashpot.** The run of every session that came back kept its Issue
  Binding, and its `startedAt` wherever a later turn read it, also where
  `claude respawn` followed `claude stop` after 3 s. The run of every other
  worker that published a `SessionEnd` ended 30 s after it, and a client's
  ended at once
  ([ADR 0187](adr/0187-settle-a-background-claude-code-sessions-end-by-whether-it-starts-again.md)).

### Several clients on one background session at 2.1.358

The [Claude Code acceptance runner](../scripts/experiments/claude-162/run.mjs),
started with `SPIKE_ATTACH_CLIENTS=1` for
[Issue #702](https://github.com/ned2/dashpot/issues/702) on Linux on
2027-01-01, attached `claude attach` clients to one `--bg` session bound to an
Issue, each on a terminal of its own, and typed into them. Hooks went through
Dashpot's real publisher, under an isolated configuration and a loopback
Messages API. Each step ran once. The verifier checks this section against the
[trace](spikes/measurements/issue-702-claude-2.1.358-trace.jsonl.gz):

```bash
TMPDIR=<private dir> SPIKE_ATTACH_CLIENTS=1 setsid -f node scripts/experiments/claude-162/run.mjs ~/.local/share/claude/versions/2.1.358
node scripts/experiments/claude-162/verify.mjs docs/spikes/measurements/issue-702-claude-2.1.358-trace.jsonl.gz
```

**Several clients are several windows on one session.** From its start to
`claude stop` the session kept one `session_id`, one process, one Agent Run and
one row in Dashpot.

- **Two at once.** Attaching a second client did not detach the first. A turn
  typed in either ran in the session's process, and both terminals showed its
  answer.
- **A prompt from one while the other's turn runs** is queued as it is in one
  terminal: it published its `UserPromptSubmit` within 5 s, while the turn's
  command still ran, and that turn took it in, with one `Stop` for both.
- **Leaving.** `/exit` in one client, and a SIGKILL of another's terminal,
  left the session and any other client as they were. A client attached later
  ran a turn as the first had. No client's process published a hook while it
  was attached.
- **`/exit` opens the `claude agents` view** in that terminal, in the client's
  own process. A pre-warmed spare then published `SessionStart` `startup` for a
  session of its own. As the terminal closed, `SessionEnd` `other` came from
  the spare and, for a session id that never started, from the view's process.
  The session's only client did this just as one of two did, so the number of
  clients is not the cause, and `claude --resume` of a running session
  [does it too](#changes-after-21278).
- **What Dashpot showed of that.** While the view was open, the spare's session
  had a row of its own, waiting and with no Agent Run. The bound session's row
  did not change.
- **`claude stop`** closed the attached client and ended the run once the
  settler's 30 s window was over, as
  [for one with no client](#how-a-background-session-ends-at-21358).
- **`CLAUDE_CODE_SESSION_ATTENDED`** was `0` in every hook of the session,
  whether or not a client was attached, so it does not say that one is.

**Not measured:** more than two clients at once; clients on terminals of
different sizes; a permission prompt answered in one of two; and a session
moved to another Worktree with two attached.

### Background Leads and their sub-agents at 2.1.358

[Issue #937](https://github.com/ned2/dashpot/issues/937) asked whether a
`claude --bg` session keeps working for its sub-agents once its own turn is
over. The [Claude Code acceptance runner](../scripts/experiments/claude-162/run.mjs),
started with `SPIKE_BACKGROUND_LEAD_MINUTES=75` on Linux on 2026-12-31, ran
sessions that each did what a Lead of the execute-issues skill does: bind an
Issue, start a background sub-agent, assign it to another Issue and end the
turn. Hooks and commands went through Dashpot's real publisher, under an
isolated configuration, a loopback Messages API and
`--dangerously-skip-permissions`. Each session had one sub-agent, and each case
ran once. The verifier checks this section against the
[trace](spikes/measurements/issue-937-claude-2.1.358-trace.jsonl.gz), whose
SHA-256 is, uncompressed,
`4ab87590768a0adec7bc0dd3d6334d0ab70e72c585bc00d5ff564f69eaca140f`:

```bash
TMPDIR=<private dir> SPIKE_BACKGROUND_LEAD_MINUTES=75 setsid -f node scripts/experiments/claude-162/run.mjs ~/.local/share/claude/versions/2.1.358
node scripts/experiments/claude-162/verify.mjs docs/spikes/measurements/issue-937-claude-2.1.358-trace.jsonl.gz
```

A sub-agent that works keeps its session's process, and so does a command a
sub-agent left running. No client was attached to any session while it was
measured, and the laptop did not sleep.

- **An idle session went after an hour.** A bound session with nothing to do
  was retired 61 minutes after its `Stop`, under the same supervisor and at the
  same time as the sessions below went on. The supervisor's log says
  `bg retire <job>: idle-prompt, idle 61m`.
- **A sub-agent that ran 75 commands of a minute each,** one after another,
  worked for over 75 minutes after its session's turn ended. The session kept
  its process throughout. The sub-agent's end woke it: a `UserPromptSubmit`
  and a turn of its own followed within 5 s, with a notice that the task was
  `completed`.
- **A sub-agent whose one command ran 75 minutes** did not wait for it in the
  foreground. Claude Code moved the command to the background after 180 s,
  though the runner gives each call a `timeout` of ten minutes. The sub-agent then
  stopped, which woke its session with a notice that the task was `completed`
  while its command still ran, as
  [measured before](#sub-agents-waiting-on-their-own-background-work-at-21358).
  With no turn of either running, the session kept its process for over 70
  minutes more. The command's end started the same sub-agent again, and that
  one's end woke the session a second time.
- **What Dashpot showed.** Every poll, 30 s apart, showed both sessions' runs,
  never orphaned. The first sub-agent was listed as working and its session as
  running until it stopped. The second session read waiting once the
  command was in the background, and its sub-agent was not listed
  ([ADR 0188](adr/0188-leave-a-claude-code-sub-agent-unlisted-while-it-waits-on-its-own-background-work.md)).
- **When the session's process ends.** Two more sessions had their process sent
  SIGKILL and SIGTERM while a sub-agent ran a command. Their supervisor started
  each again in a new process about 11 s later. That process started the
  same sub-agent again, under the same `agent_id` and with no prompt, and the
  sub-agent went on to finish its work, which woke the session.
- **It does not get the result of the command it was running.** It gets an error
  that says the call was interrupted and its outcome is unknown, or, after
  SIGTERM, that the command was killed. After SIGTERM the command was gone. After SIGKILL
  it ran on to its end, beside the next one the sub-agent started.
- **What Dashpot showed of that.** Until the session was back, its run was
  orphaned and the sub-agent was not listed. From then on the run went on under
  the new process, still bound, and the sub-agent was listed with its Worker
  Assignment.

[Issue #989](https://github.com/ned2/dashpot/issues/989) made five of the
verifier's checks stricter and repeated the run on 2027-01-01. Both that
[trace](spikes/measurements/issue-989-claude-2.1.358-trace.jsonl.gz) and the
first one pass them.

Low memory can end such a long command early. This was seen once, on
2027-01-01, in an earlier attempt at that repeat whose trace was not kept, so
the verifier does not check it: Claude Code stopped the background command of
an idle background session because the system was critically low on memory. The
session kept its process and its Agent Run, and was woken as it is when such a
command ends by itself.

**Not measured:** a real model, which must decide for itself what to do about
an interrupted command; a machine that sleeps, or one so short of memory that
the session itself is stopped, both of which the
[supervisor contract](https://code.claude.com/docs/en/agent-view#the-supervisor-process)
describes; a process that ends while its sub-agent waits on
a background command; a supervisor that ends or is updated while sub-agents
work; a permission prompt; a client that attaches and leaves while a sub-agent
works; and more than one sub-agent to a session. Stopping a `--bg` session
with `claude stop` or `claude rm` stops its sub-agents, as
[measured at 2.1.287 and 2.1.358](spikes/claude-code-worker-mechanics-spike.md#7-interruption-and-session-end-or-delete).

### How a headless client exits at 2.1.358

[Issue #518](https://github.com/ned2/dashpot/issues/518) ran `claude -p`
clients to their exit in a disposable Dashpot Project, their hooks going to
Dashpot's real publisher through a
[wrapper](../scripts/experiments/claude-518/hook.mjs). Each hook left a mark as
its shell started and a record as it finished, so a hook the exit killed is
told from one never invoked. A
[verifier](../scripts/experiments/claude-518/verify.mjs) checks this section
against the [trace](spikes/measurements/issue-518-claude-trace.jsonl). Run it
outside every Claude Code session, which it refuses to start below, with
`TMPDIR` naming a private directory. It takes about 15 minutes:

```bash
TMPDIR=<private dir> setsid -f node scripts/experiments/claude-518/run.mjs \
  <2.1.358 binary> 2.1.358
node scripts/experiments/claude-518/verify.mjs docs/spikes/measurements/issue-518-claude-trace.jsonl
```

| How the client ends | Exit status | `SessionEnd` |
| --- | --- | --- |
| Its turn ends, with nothing left running | 0 | `other` |
| Its turn leaves a background command running | 0, once the command has ended and one more turn has run | `other` |
| An API error ends its turn | 1 | `other` |
| It reaches its wait ceiling with a background sub-agent still working | 0 | `other` |
| SIGINT while a command of its turn runs | 0 | `other` |
| SIGTERM while a command of its turn runs | 143 | `other` |
| SIGKILL, during its turn or while it waits for a background command | None | None |

- **Output modes.** The first three rows held with plain, `json` and
  `stream-json` output, and with `stream-json` input as an SDK client sends
  it: 10 runs each of the first two rows with plain and with `stream-json`
  output, 3 of every other combination. The remaining rows were measured 3
  times or more each with plain and `stream-json` output.
- **The hook is waited for.** Every `SessionEnd` hook finished before the
  client exited, one that took 3 s included.
- **The wait ceiling** is `CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS`, 10 minutes by
  default and 2 s for the clients with a background sub-agent in this run. It
  does not cut short the wait for a background
  command of the main conversation
  ([documented](https://code.claude.com/docs/en/headless#background-tasks-at-exit)).
- **2.1.289 differed** in one case. Its client exited about 5 s after a turn
  that left a background command running, with status 0 and no `SessionEnd`
  ([#466's trace](spikes/measurements/issue-466-claude-trace.jsonl), #166 and
  #167). A headless client of that release with nothing running published one
  ([#448's trace](spikes/measurements/issue-448-claude-trace.jsonl), #202,
  #356 and #419). The
  [changelog](https://code.claude.com/docs/en/changelog) has `claude -p` wait
  for a background command from 2.1.292, and fixes `SessionEnd` hooks
  "sometimes not running when you exit while a background command is still
  running" in 2.1.300. Neither release was run.
- **What a killed client leaves running.** The command it was running, in its
  turn or in the background, outlived it every time and blocked the Worktree's
  Cleanup with a `process` obstacle. The runner then ended the command, so the
  next point says what the session alone leaves.
- **What a killed client leaves in Dashpot.** An unbound session's record stays
  as its last event wrote it until observation removes it, and blocks nothing.
  A bound session's Agent Run is orphaned and blocks its Worktree. Both ways
  out that [Agent sessions](agent-sessions.md#headless-claude--p-exits) gives
  were measured. A session resumed and killed again kept the same run,
  orphaned under the new Host Process.

### Where a language server runs at 2.1.358

The [Claude Code acceptance runner](../scripts/experiments/claude-162/run.mjs),
started with `SPIKE_LANGUAGE_SERVER=1` for
[Issue #697](https://github.com/ned2/dashpot/issues/697) on Linux on
2027-01-01, asked what becomes of a session's language server when the session
leaves a Worktree, and when it ends. Two terminal sessions each entered a
sibling Worktree, wrote a file there, left with `ExitWorktree(keep)` and wrote
one in the main checkout. The first then ended by `/exit`, the second with its
terminal. The server is a
[stub](../scripts/experiments/claude-162/language-server.mjs) that a minimal
plugin, given with `--plugin-dir`, names for a made-up file extension. It
answers and logs what it is sent, so the run shows what Claude Code does, and
not how a real language server reacts. The verifier checks this section against
the [trace](spikes/measurements/issue-697-claude-2.1.358-trace.jsonl):

```bash
TMPDIR=<private dir> SPIKE_LANGUAGE_SERVER=1 setsid -f node scripts/experiments/claude-162/run.mjs ~/.local/share/claude/versions/2.1.358
node scripts/experiments/claude-162/verify.mjs docs/spikes/measurements/issue-697-claude-2.1.358-trace.jsonl
```

- **Start.** `EnterWorktree` started no server. The first `Write` of a file the
  plugin serves did, as a child of the session's process, with the Worktree as
  its working directory.
- **Leaving.** `ExitWorktree(keep)` neither moved nor stopped it. The same
  process stayed in the Worktree and was sent the file written in the main
  checkout as well. Meanwhile `dashpot worktree check` refused the Worktree
  with a `process` blocker that named the server and its session.
- **The session's end.** After `/exit`, and after a SIGKILL of the terminal,
  the server was gone 1 s after the session's process was, and the blocker with
  it. Claude Code had sent the server a `shutdown` request and then SIGTERM.

An earlier probe, on 2.1.316 with basedpyright, was
[reported on #695](https://github.com/ned2/dashpot/issues/695#issuecomment-6592970121)
and its trace was not kept. In headless sessions it saw the same after an `Edit`
or an `LSP` call, and none started by a `Read`. The server was gone within 1 s
of a normal exit, SIGTERM, SIGKILL and SIGHUP.

**Not measured:** a real language server on this release; one that ignores both
the request and the signal; and a sub-agent's server.

### Sub-agents waiting on their own background work at 2.1.358

The [#472 experiment](../scripts/experiments/claude-472/run.mjs) ran on Linux
on 2026-12-28 against 2.1.358, with an isolated configuration and a loopback
Messages API. An interactive session dispatched background sub-agents that
each ended a turn with work of their own still running, under
`--dangerously-skip-permissions` and in auto mode. Every event Dashpot
subscribes went to its real publisher, and other documented events were
recorded beside them, save `WorktreeCreate`, `WorktreeRemove`, `FileChanged`
and `PreSkillShellCommand`. The
[verifier](../scripts/experiments/claude-472/verify.mjs) checks the claims
below against the retained
[trace](spikes/measurements/issue-472-claude-trace.jsonl). To reproduce,
outside every harness session:

```bash
TMPDIR=<private dir> setsid -f node scripts/experiments/claude-472/run.mjs ~/.local/share/claude/versions/2.1.358 2.1.358
node scripts/experiments/claude-472/verify.mjs <printed trace path>
node scripts/experiments/claude-472/verify.mjs docs/spikes/measurements/issue-472-claude-trace.jsonl
```

- **The stop is the one a finished sub-agent publishes.** The `SubagentStop`
  of a sub-agent waiting on a `run_in_background` command, a command its
  timeout moved to the background, a `Monitor` or a nested sub-agent has the
  fields a final one has, with `stop_hook_active` false.
- **`background_tasks` covers the session**, as the
  [hooks reference](https://code.claude.com/docs/en/hooks) says. Each stop
  lists every running task of the session, the stopping sub-agent among them,
  with `id`, `type`, `status`, `description`, and `command` or `agent_type`.
  No entry names who started it: a sub-agent's final stop listed the main
  session's command and another sub-agent's.
- **The resumption publishes `SubagentStart` again**, under the same
  `agent_id`, and a second `SubagentStop` follows. So it does when the
  command is killed, and when the sub-agent had already called
  `SubagentHandback`.
- **No hook reports a background command's end.** The next event, save those
  of a turn the main session was already in, is the resumption's
  `SubagentStart`. A nested sub-agent's end is its own
  `SubagentStop`.
- **`TaskStop` on a waiting sub-agent** ends its command and publishes
  neither `SubagentStop` nor `SubagentStart`. The session's next `Stop` lists
  no task.
- **The launching call names both.** The `PostToolUse` of the call that
  started the task carries the sub-agent's `agent_id`, and the task's id as
  `tool_response.backgroundTaskId` for `Bash`, `taskId` for `Monitor`, and
  `agentId` for `Agent`.
- **A `PostToolUse` hook's `if` does not take the parameter rule.** The
  permissions reference documents `Bash(run_in_background:true)` for deny and
  ask rules, and the hooks reference gives `if` permission rule syntax. A
  hook with that `if` ran for no call, while one with `Bash(*)` ran for every
  Bash call.
- **The notice the main session gets** has status `completed` for a waiting
  sub-agent as for a finished one.
- **What Dashpot shows meanwhile.** The waiting sub-agent is not listed. With
  its command running in the main checkout, no Worktree is blocked; with it
  running in a linked Worktree, that one is, by the `process` blocker alone.
  A sub-agent it waits on is listed, and holds the `sub-agent` blocker.
  [ADR 0188](adr/0188-leave-a-claude-code-sub-agent-unlisted-while-it-waits-on-its-own-background-work.md)
  says why this stays so.

### Permission prompts at 2.1.358

The [#531 experiment](../scripts/experiments/claude-531/run.mjs) ran on Linux
on 2026-12-29 against 2.1.358, with an isolated configuration and a loopback
Messages API. It asks whether the modification time of the transcript that a
hook names in `transcript_path` can show that a permission prompt has been
answered. **It cannot**: the file is also written while a prompt is open, and
approving a sub-agent's prompt may not write it.

Each of 18 scenarios ran once, in a session of its own: an interactive
terminal, or a `--bg` session answered through `claude attach`. Each left its
prompt open for at least 70 s while the runner read every transcript's
modification time ten times a second. The hooks were the events Dashpot
subscribes, save `PostToolUse` for `ExitWorktree`, with `PermissionRequest`
and `Notification`. The [verifier](../scripts/experiments/claude-531/verify.mjs)
checks the claims marked measured against the retained
[trace](spikes/measurements/issue-531-claude-trace.jsonl). Those marked seen
are in the trace, and no check covers them. To reproduce, outside every
harness session, in about 15 minutes:

```bash
TMPDIR=<private dir> setsid -f node scripts/experiments/claude-531/run.mjs ~/.local/share/claude/versions/2.1.358 2.1.358
node scripts/experiments/claude-531/verify.mjs <printed trace path>
node scripts/experiments/claude-531/verify.mjs docs/spikes/measurements/issue-531-claude-trace.jsonl
```

**When the session's transcript is written**

| While the prompt is open | Written before the answer | Written by the answer |
| --- | --- | --- |
| Nothing else of the session is at work: terminal, `--bg` and auto mode | No, from 1 s after the ask (measured) | Within 1 s, for Yes, No and Esc (measured) |
| A background sub-agent works | **Yes**, in a terminal and in a `--bg` session (measured), about 8 s in (seen) | Within 1 s (seen) |
| A background sub-agent or a background command ends | **Yes**, with a queued notice (measured) | Within 1 s (seen) |
| The prompt is a sub-agent's, and another sub-agent ends | **Yes**, with a whole turn of the main session (measured) | **No**: only as the sub-agent then ended, 0.2 s later (seen) |
| The prompt is a sub-agent's, raised after an earlier command of its own | No, from 1 s after the ask (seen) | **No**: not until the sub-agent had ended, 8 s later (measured) |
| The prompt is a sub-agent's, for its first command | No, from 1 s after the ask (seen) | Within 1 s, for Yes, with a `file-history-snapshot`, and for No, with a `declined-call`, both before the sub-agent ended (seen) |

- **The write beside a working sub-agent** held nothing but
  `file-history-snapshot` (measured). It was one line, written as the
  sub-agent's first command ended (seen). Its later commands wrote only its
  own file (seen).
- **A sub-agent's own transcript**, `subagents/agent-<agent_id>.jsonl`, was
  written within 1 s of the answer to its prompt (measured in the fifth row's
  scenario). From 1 s after the ask it was not written while the prompt was
  open, in the four scenarios where a sub-agent asked (seen).
- **The settings hooks tried here do not mark the answer either.** With a
  prompt open, a sub-agent that ended published `SubagentStop`, and in the
  fourth row's scenario the main session's `UserPromptSubmit` and `Stop`
  followed (measured).
- **Attaching** to a `--bg` session at a prompt did not write the transcript
  (measured).

**What the hooks say**

- **`PermissionRequest` can start before the call's own message is written**
  (seen). In eight scenarios the message was written up to 40 ms after the
  hook started: in six to the session's transcript, and in two to the
  sub-agent's own. The last line of any kind written to a session's transcript
  in the second after the hook came at 58 ms (seen).
- **`Notification` of type `permission_prompt` followed it by 5 to 8 s**
  (measured).
- **One auto-mode prompt published `Notification` and no `PermissionRequest`**
  (measured). Claude Code first showed a notice that its safety check could
  not get through the fixture's gateway, then asked about the call once the
  runner had chosen to stay in auto mode. That text was read on the terminal
  and is not in the trace. The time of this ask is its `Notification`'s, since
  nothing recorded when the prompt appeared.
- **The notice before it** waits on a person too: `claude agents` listed the
  session's `waitingFor` as `dialog open`, and no `PermissionRequest` came
  (seen). The runner dismissed it within 2 s, so whether it publishes
  `Notification` is unknown.
- **Whose prompt it is.** A sub-agent's `PermissionRequest` carries its
  `agent_id`, and the main session's `transcript_path`. Its `Notification`
  has no `agent_id` (measured).
- **Calls made in one message.** A call that needed approval, made beside a
  command, raised its prompt only when the command had ended (measured).

**What `claude agents --json` says.** It listed every session with `status`
`waiting` and `waitingFor` `permission prompt`, 20 s into the prompt and just
before the answer, a sub-agent's prompt included (measured). About 12 s after
the answer none was still listed so (seen).

What running the listing costs and changes was
[measured afterwards](#what-claude-agents---json-changes-at-21358), and so was
a third way to learn of an answer, neither file nor listing: a mod's
[`session.state` event](#what-a-mods-sessionstate-event-says-at-21358), which
also covers two prompts at once.

**Unknown:** how soon after an answer the listing changes; an approval of
another session's message; a prompt after auto mode's safety check has blocked
a call; what the transcript shows with two prompts at once; a nested
sub-agent; what a `PreToolUse` or `PostToolUse` hook on every tool would show; a
real model; other operating systems and releases.

### What `claude agents --json` changes at 2.1.358

The [#531 listing run](../scripts/experiments/claude-531-listing/run.mjs) asks
whether a program can run `claude agents --json` again and again without
changing anything. **It cannot be relied on to**: with an expired login, the
command can take the lock Claude Code uses to refresh that login. Even the
quieter form tried here did, once in 50 runs of one setup. Dashpot therefore
doesn't run it. The [next section](#what-a-mods-sessionstate-event-says-at-21358)
measures another way to learn the same state.

The run was on Linux on 2026-12-29, with no session open and only made-up
logins. It was cut off from the network, with local stand-ins for DNS and for
Claude Code's servers. They were set up to answer a login refresh, but none was
sent, so that was not exercised. `strace` recorded the file, network and
process calls of the traced runs. The command ran in two forms: **plain**, with
`DISABLE_AUTOUPDATER=1`, and **guarded**, with
`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` as well. The
[verifier](../scripts/experiments/claude-531-listing/verify.mjs) checks every
claim marked measured against the retained
[trace](spikes/measurements/issue-531-claude-listing-trace.jsonl), which is the
run that decided the question. It followed a few trials by hand that were not
kept, and has not been repeated. It ran the runner's parts `configurations` and
`cost`. To check the trace:

```bash
node scripts/experiments/claude-531-listing/verify.mjs docs/spikes/measurements/issue-531-claude-listing-trace.jsonl
```

**Whether a run took the login refresh lock** (measured)

| Login | Plain, two sets of 20 runs | Guarded |
| --- | --- | --- |
| Expired | 17 and 16 | 0 of 100 |
| Expired, in a configuration that names a key helper, a status line command, hooks and an MCP server | Not run | **1 of 50** |
| Two minutes from its expiry | 9 and 16 | 0 of 100 |
| Valid, or none | 0 | 0 of 100 each |

The lock is `.oauth_refresh.lock`, a directory in the configuration directory.
These are the traced runs. Tracing roughly doubled a run's time (seen), so the
rates may not be those of an untraced run. Another 100 guarded runs with
each login, not traced and without the second row's configuration, changed no
file (measured), but could not show a lock taken and then removed.

- **What else the runs share** (measured). With an expired login or one near
  its expiry, a run also tried to create the configuration directory, which
  already existed. Every traced plain run did, and so did 100 of 100, 99 of 100
  and 49 of 50 guarded ones. No traced run did when signed out or with a valid
  login, where `.claude.json` existed. In each of two signed-out sets that
  began without that file, one run did, so the call is not peculiar to a
  refresh.
- **What that suggests.** The variable did not rule the lock out (measured).
  That it only makes the lock rarer, because the command starts towards a
  refresh and usually exits first, is a reading. The trace counts calls and
  does not keep their order, and the setup that took the lock was not run in
  the plain form.
- **What never happened** (measured). Neither form sent a refresh request or
  changed a login file. Whether a refresh cut short could cost a person their
  sign-in is unknown.
- **What plain runs left.** With an expired login or one near its expiry, each
  set of plain runs left a `.oauth_refresh.lock.owner` file (measured). Some
  also took a second lock beside the configuration directory, named after it
  with `.lock` added (measured). No traced guarded run with such a login did
  (measured).

**What the documentation says.** The
[environment variables page](https://code.claude.com/docs/en/env-vars#variables),
read on 2026-12-29, says the variable is there "to disable nonessential network
traffic: auto-updates, telemetry, error reporting" and more. Its entry does not
mention refreshing a login.

**Other effects of the guarded command**

- **It creates `.claude.json`, and a backup, where there is none** (measured).
  Naming the default directory in `CLAUDE_CONFIG_DIR` has the same effect: the
  default `.claude.json` lies in the home, beside `~/.claude`, but the command
  then makes one inside the directory (measured). To list the default directory's
  sessions, leave the variable unset, which wrote nothing (measured).
- **It looked up `api.anthropic.com`** with a valid login, though only when
  not traced: 196 lookups and 2 connections in 100 runs (measured). Every traced
  plain run looked it up (measured), and nearly all sent `HEAD /api/hello` (seen).
- **It started no program, hook or supervisor** (measured), not even the
  programs the configuration in the table's second row names.
- **Cut short, it left nothing.** `SIGKILL` stopped 89 runs part way and
  `SIGTERM` 67, with an expired login. No file or process was left (measured).
  These runs were not traced, and none is known to have held the lock when it
  was stopped, so what a kill at that moment leaves is unknown.
- **Cost, signed out:** a median over 40 runs of 62 ms, 64 ms of CPU time and
  100 MB of memory, and 193 ms over 6 runs with the program not yet in memory
  (measured).
- **Signed out, it answers `[]` and exits 0**, as with any login and no session
  (measured).

**Unknown:** everything about the command with a session open, since the
measurement stopped at the lock. That covers its cost with many sessions, how
soon the listing follows a prompt or its answer, whether it disturbs either,
and what it says of a crashed session or of one under another configuration
directory. The runner holds parts for these that were never run. Also unknown:
what it answers offline, since local stand-ins answered here; which of the four
things that configuration names mattered, if any; a login kept in the macOS
keychain; and other releases.

### What a mod's `session.state` event says at 2.1.358

A mod is a plugin with a JavaScript module that Claude Code runs inside its own
process. Its `session.state` event says whether the session is `busy`, `idle`
or `waiting` on the person, and on what. The
[#531 mod run](../scripts/experiments/claude-531-mod/run.mjs) asks whether that
can show a permission prompt opening and being answered. **It can**, wherever
the mod loads: no prompt was hidden or missed by a mod that only wrote the
state down, and the state changed within 75 ms of the answer, long before the
end of a command that takes seconds. It says that the session waits, not which
prompt or whose. Dashpot ships such a mod, which
[a later run](#permission-prompts-through-dashpot-at-21358) measures.

The run was on Linux on 2026-12-29, with an isolated configuration, made-up
logins, a loopback model, and no network but local stand-ins. The updater,
telemetry and other nonessential traffic were turned off. The mod wrote each
state, with the time, to a file. The runner recorded when each prompt's
`PermissionRequest` hook ran, when it typed the answer, and when the approved
command began and ended. The
[verifier](../scripts/experiments/claude-531-mod/verify.mjs) checks the claims
marked measured against the retained
[trace](spikes/measurements/issue-531-claude-mod-trace.jsonl.gz), whose
uncompressed SHA-256 is
`547e2219818f026bf774c6d5548b4d5dba7fe0b5e22392fcd138cd21709c3dfb`. Six
programs that the machine's own shell start-up ran, the same with and without
the mod, were taken out of its lists of started programs. Claims marked seen
are in the trace, and no check covers them; those marked documented were only
read. "The declarations" are the TypeScript ones Claude Code writes beside a
mod. Each scenario ran once unless a count is given. The runner's header says
how to launch it, which takes about an hour. To check the trace:

```bash
node scripts/experiments/claude-531-mod/verify.mjs docs/spikes/measurements/issue-531-claude-mod-trace.jsonl.gz
```

**Prompts and answers**

| Prompts, in terminal sessions | What the mod heard (measured) |
| --- | --- |
| 10 of the main session's, allowed | `waiting`, `permission prompt` until the answer, then `busy` after 7 to 13 ms, a median of 9 |
| 50 of the main session's, denied | The same, then `idle` after 11 to 24 ms, a median of 14 |
| 50 of the main session's, left with Esc | The same, then `idle` after 60 to 75 ms, a median of 62 |
| 50 of the main session's, beside a background sub-agent at work | `waiting` until each answer, then `busy` within 26 ms, as in the next two rows |
| 50 of a foreground sub-agent's | The same |
| 150 of a background sub-agent's: 50 each with the main session idle, with it at work, and beside another sub-agent at work | The same |
| Two open at once, from the main session and a sub-agent or from two sub-agents: 200 prompts | `waiting` throughout: 190 answers given while another prompt was open caused no gap |
| Two calls made in one message, 50 times | One prompt after the other, with `busy` between them for 27 to 60 ms, a median of 29 |
| 50 answered as fast as the runner was set to: 304 to 347 ms after the hook ran, and about 2.1 s after it for each session's first, which ignored an earlier key | `waiting` before each answer |
| 50 allowed by a `PermissionRequest` hook, without the person | `waiting` each time, for a median of 73 ms |

- **An allowed prompt is told apart from its command's end** (measured). The
  ten allowed commands ran for 6 s; the state went to `busy` over 5.5 s before
  each ended.
- **`waiting` wins over `busy`** between a session and its own sub-agents
  (measured). The declarations say that of several conversations open in one
  process, busy wins, then waiting (documented). How one process comes to
  hold several conversations was not found, so whether a prompt can be hidden
  that way is unknown.
- **Nothing says whose prompt it is.** The event has no prompt, tool or agent
  identity (documented). `PermissionRequest` names the sub-agent, but nothing
  says which of two open prompts an answer went to.
- **A short wait is not always a person's.** A main session's prompt that a
  hook allows reads as `waiting` too, as the last row shows. A sub-agent's was
  not tried.
- **When it starts.** `waiting` came before the `PermissionRequest` hook of the
  main session's prompts ran, and 44 to 115 ms after a sub-agent's (measured).
- **The state settled.** None of the 90 sessions whose prompts were all
  answered was last heard as `waiting`, the faulty mods and the ended sessions
  below left aside (measured).

**Other waits.** `AskUserQuestion` gave `input needed`; asking to leave plan
mode with no plan file written gave `permission prompt`, like a tool; `/model`,
`/config` and `/help` gave `dialog open` (measured). The declarations also name
`goal proposal`, `sandbox request` and `worker request` (measured), which were
not raised.

**How a session ends** (measured)

| With a prompt open | What the mod heard |
| --- | --- |
| `SIGTERM`, 5 sessions | `idle`, then `session.end` |
| `SIGHUP`, 5 sessions | `session.end`, with no change of state first |
| `SIGKILL`, 5 sessions | Nothing: `waiting` stayed the last state |
| Resumed after a `SIGKILL` | `session.start`, `idle`, with the same session id |

`/clear` gave `session.end`, then states under a new session id with no
`session.start`; `/exit` gave `session.end` (measured, with no prompt open).

**A mod that loads during a prompt.** This was tried with mods loaded by
`--plugin-dir`, not with an update to an installed one. When a mod's file
changed during the main session's prompt, the new code loaded only after the
turn, so the old code heard the answer, and a mod that was new heard nothing of
the prompt. During a background sub-agent's prompt with the main session idle,
it loaded at once and heard `waiting` again. Each case ran once (measured).

**Where it loads**

- **It heard prompts** in a terminal, in a `--bg` session answered through
  `claude attach`, in a session that answers over stdio as the Agent SDK does,
  and on 2.1.353, the oldest release retained here (measured, one prompt each).
  Mods are [on by
  default](https://code.claude.com/docs/en/plugins/mods/overview#turn-mods-on-or-off)
  from 2.1.287 in a terminal, but Anthropic can turn installed ones [off
  remotely](https://code.claude.com/docs/en/plugins/mods/troubleshoot) (both
  documented). In plain `claude -p`, where nobody can be asked, it heard only
  its start, `busy`, `idle` and the end (measured).
- **It heard nothing** with `--safe-mode`, though prompts still appeared, or in
  an untrusted directory until the person had trusted it (measured).
- **Installing it.** `claude plugin install`, run without a terminal, asked
  nothing, and did not say that the plugin holds a mod. `/plugin install`
  inside a session warned that plugins can run code on the computer, also
  without naming the mod, and the mod was at work at once (measured). The
  screen after it said `1 mod active` with the plugin's name (seen).
- **An organization can refuse it.** In managed settings, each of
  `disableAllHooks`, `allowManagedHooksOnly`, an empty
  `strictKnownMarketplaces` and the built-in guard's `allowManagedModsOnly`
  stopped a mod already installed (measured). The managed settings file was in
  a private copy of `/etc`.
- **What it needs.** `claude plugin validate` lists the events a mod hooks,
  the calls it makes and the environment variables it reads (measured). It
  lists them for the author; no person was asked to grant them (seen).

**What watching costs and risks**

- **Little delay was found.** Over 50 prompts with the mod and 50 without, in
  alternating sessions, the median time from the model's call to the prompt's
  hook was 34 and 33 ms, and from the key to the command's start 24 and 23 ms
  (measured). The time to the drawn prompt was not measured closely: the runner
  looked for it only once the hook had reported, and found it a median of 75 ms
  after the call in both, and near 570 ms for each session's first (seen). The
  first command of each session did start later with the mod: 52 ms after the
  key against 25, a median over 5 sessions each (measured). Those sessions used
  about 106 and 91 MB of memory (seen).
- **A faulty mod stopped nothing.** With one that throws, hangs, blocks its
  thread, or calls a slow or missing helper, all 11 prompts and commands of
  each session went on, and no line naming the mod was drawn (measured). The
  mod was an installed one.
- **A faulty mod can go quiet.** One that hung was skipped after 40 s and heard
  none of its 11 prompts; one that blocked its thread was unloaded, and heard
  nothing after (measured). The last state such a mod had handed on would then
  stand, which is a reading: neither had handed on a prompt.
- **A slow one misses prompts.** Events come one at a time, and changes that
  come meanwhile fold into the latest. A hook that waited 3 s for its helper
  missed all 11 prompts, though it did hear the final `idle` (measured).
- **The login was left alone.** In 6 traced sessions with a valid login,
  neither those with the mod nor those without wrote to the login file or took
  the refresh lock. In 6 with an expired login, each refreshed it once, with
  the same writes. All made the same requests, connections and lookups as
  their fellows without the mod (measured). With 3 sessions of each kind, a
  rare event would not show. The sessions with the mod ran Claude Code's own
  `rg` two more times (seen).

**Handing the state on.** Medians over 66 states, each awaited (measured):

| Call | Time | Five sent at once, not awaited |
| --- | --- | --- |
| `$.fs.write`, replacing a file | 1.8 ms | **Overtook**: in 55 of 66 bursts an older state was left in the file |
| `$.process.run` of `tee` | 4.9 ms | **Overtook**: 20 times among 330 sent |
| `$.process.run` of `python3`, importing only `json` | 18.9 ms | Not run |
| `$.process.send` to a `tee` kept open | 0.3 ms | Kept their order, 330 sent |

Awaited, none of those sent through a process overtook another, and with
`$.fs.write` the file held the last state at the end (measured). So a mod that
hands the state on should await a quick call, or send to one open process.

**Unknown:** `goal proposal`, `sandbox request` and `worker request`; the
approval of a written plan; an answer sooner than about 300 ms after the hook
ran; a sub-agent's prompt that a hook allows; prompts of an agent team; prompts
in auto mode; several conversations in one process; a nested sub-agent; an
update to an installed mod; the Desktop app; a real network; a crash of the
hooks worker by another mod; other operating systems; and releases other than
these two.

### Permission prompts through Dashpot at 2.1.358

The [#531 asking run](../scripts/experiments/claude-531-asking/run.mjs) installs
Dashpot's hooks and its managed mod with `dashpot integrate claude-code`, and
asks what Dashpot shows of a permission prompt. **With the mod loaded, it showed
every prompt a person had to answer as `asking`, and stopped within half a
second of the answer.**

The run was on Linux on 2026-12-29, with an isolated configuration, made-up
logins and a local model server, and read the sessions with `dashpot --json`
([trace](spikes/measurements/issue-531-claude-asking-trace.jsonl),
[verifier](../scripts/experiments/claude-531-asking/verify.mjs)). All of this
was measured, unless marked as seen:

- **Loading.** Claude Code loaded the mod from `skills/dashpot-mod/` in the
  configuration directory as `dashpot-mod@skills-dir`, with no question asked,
  both where `CLAUDE_CONFIG_DIR` names the directory and in the default one.
- **An answer.** Allowed, the session read `running` while the approved command
  still ran. Denied, or left with Esc, it read `waiting`. The ask was kept
  1.2 to 1.5 s after the prompt's hook ran, a second of which the mod waits on
  purpose, and dropped 0.3 to 0.4 s after the key. In an earlier run, on a
  machine busy with other work, one took 2 s to drop (seen).
- **Sub-agents.** A background sub-agent's prompt read `asking` with the main
  turn over, and past the `Stop` of a main turn that ended meanwhile. With the
  main session's prompt and a sub-agent's open at once, answering one left the
  session `asking`.
- **What costs nothing.** Three prompts that a `PermissionRequest` hook allowed,
  and a turn with none, ran the publisher for no ask.
- **Moving.** After a shell `cd` the session read `asking` where it was. The
  prompt that asks to enter a linked Worktree read `asking`, as did one after
  it there, and the answer did not take the session back. The answer to the
  first and the `PostToolUse` that says the session moved were recorded
  42 ms apart, so which comes first is not certain.
- **An end with a prompt open.** Killed with SIGKILL, the session was no longer
  listed as live, and read `waiting` once resumed. SIGTERM ended it.
- **A `--bg` session** answered through `claude attach` read as a terminal's
  does.
- **Without the mod.** Turned off with `claude plugin disable`, or with its
  publisher gone, the prompt read `running`, and was answered and ran its
  command as usual. `dashpot integrate claude-code --status` named the cause of
  each.

**Unknown:** the same through Dashpot in the Desktop app, an IDE extension, an
agent team or auto mode; on a loaded machine, where the publisher takes longer;
on other operating systems; and on another release.

### Goal continuations at 2.1.358

The [#720 run](../scripts/experiments/claude-720/run.mjs) asks what tells of a
turn that goes on because its `/goal` is not met, and what Dashpot shows of it.
It ran on Linux on 2026-12-29, with an isolated configuration, no login, a local
model server, and Dashpot's hooks and managed mod
([trace](spikes/measurements/issue-720-claude-2.1.358-trace.jsonl),
[verifier](../scripts/experiments/claude-720/verify.mjs)). Measured:

- **A continuation publishes no `UserPromptSubmit`.** The turn's `Stop` hooks
  finish, the model is asked again in the same turn, and the next `Stop` carries
  the same `prompt_id` and `stop_hook_active: true`.
- **A mod sees it.** `turn.step` runs again with the turn's ID, after a step that
  asked for no tool. The report Dashpot's mod makes there runs beside the model's
  request and does not hold it up.
- **Dashpot showed the continuation as running**, and as waiting once it stopped.
- **One cut short ended too.** `StopFailure` ran for an API error, and `Interrupt`
  for Esc in a terminal during a command. The session then read waiting. Esc as
  the first request reached the model came before any report of the continuation
  was recorded, so the session read waiting throughout. A report stored after
  the `Interrupt`, which `TurnCutShort` is there to undo, was not seen.
- **A prompt queued in the terminal is another case.** Sent during a turn that
  calls no tool, it runs `UserPromptSubmit` while that turn still works, then
  runs as a turn of its own once that one stops. That turn announces nothing and
  read waiting, until the mod reported it too
  ([#879](#queued-prompts-at-21358)).

**Unknown:** the same in a `--bg` session, the Desktop app, an IDE extension or
an agent team.

```bash
node scripts/experiments/claude-720/verify.mjs docs/spikes/measurements/issue-720-claude-2.1.358-trace.jsonl
```

### Queued prompts at 2.1.358

The [#879 run](../scripts/experiments/claude-879/run.mjs) asks what a mod hears
of a prompt queued in the terminal, and what Dashpot shows of the turn it
starts. It ran on Linux on 2026-12-30, with an isolated configuration, no login, a
local model server, Dashpot's hooks and managed mod, and a second mod that only
listens ([trace](spikes/measurements/issue-879-claude-2.1.358-trace.jsonl),
[verifier](../scripts/experiments/claude-879/verify.mjs)). Measured:

- **A mod hears the settings' hook events**, as `classic.Stop` and the like, before
  the settings' own hooks run and again once they are done. Measured for
  `SessionStart`, `UserPromptSubmit`, `Stop`, `Interrupt` and `StopFailure`;
  Claude Code's documentation says it of every one.
- **Taken in.** Two prompts typed while the turn's command ran went into that
  turn's next request. Nothing further was published until its `Stop`, the mod
  reported nothing, and the session read running throughout.
- **Not taken in.** A prompt typed during the turn's last answer ran once the turn
  was over, as a turn of its own with a new `prompt_id` and turn ID. Two typed
  then ran together, as one turn. A turn that a goal kept going did not take a
  prompt in when it went on: the prompt ran after the goal was met.
- **Dashpot showed that turn as running**, from the mod's one report of it, and as
  waiting once it was over.
- **Cut short.** Esc during its command published `Interrupt`, and an API error
  `StopFailure`; the session then read waiting. Esc as its first request reached
  the model also stopped the helper that was reporting the turn.
- **Behind a turn cut short.** After Esc or an API error, the queued prompt's turn
  sent its first request while the `Interrupt` or `StopFailure` hooks of the turn
  before still ran. After a `Stop`, it waited for them. Behind a queued
  prompt's own turn that Esc ended, the next one started once the mod had reported
  that end, 0.3 s after it.
- **What costs no report.** A background command's end, which wakes the session,
  runs `UserPromptSubmit` as that turn begins. `/compact` and `/btw` ask the
  model without a turn or a step that a mod hears.

**Unknown:** the same in a `--bg` session, the Desktop app or an IDE extension,
and whether a release older than 2.1.353 loads a mod that hooks `classic.*`.
2.1.353 accepted Dashpot's in `claude plugin validate` (seen, not verified).

```bash
node scripts/experiments/claude-879/verify.mjs docs/spikes/measurements/issue-879-claude-2.1.358-trace.jsonl
```

### Refusing a sub-agent's command at 2.1.358

The [#944 run](../scripts/experiments/claude-944/run.mjs) asks whether a
`PreToolUse` hook can refuse a sub-agent's `dashpot work` commands and leave the
main session its own. It ran on Linux on 2026-12-31 under `claude -p`, with an
isolated configuration, no login, a local model server and Dashpot's hooks
([trace](spikes/measurements/issue-944-claude-2.1.358-trace.jsonl),
[verifier](../scripts/experiments/claude-944/verify.mjs)). Measured:

- **Whose call it is.** The input of a sub-agent's `Bash` call has its
  `agent_id`, and so has that of a sub-agent it started. The main session's has
  none. One started with `--agent` has an `agent_type` and no `agent_id`.
- **What a handler's `if` matches.** `Bash(*dashpot work *)` ran the hook for all
  18 ways tried of writing `dashpot work stop`: behind `uv run`, `env`, a path or
  `python -m`, in a list, a pipeline, a subshell, a substitution, a condition or
  `bash -c`, and through a variable. `Bash(dashpot work *)`,
  `Bash(uv run dashpot work *)` and `Bash(* dashpot work *)` each missed some.
- **What else it runs for.** A mention in a quoted string, and also `echo
  $(date)`, backticks, a loop using its variable and a function definition. A
  plain command, pipeline or list, `echo $HOME` and a here-document did not run
  it, even one whose text names the command. The hooks reference says that a
  pattern naming more than the command runs the hook anyway on `$()`, backticks
  or `$VAR`, so `echo $HOME` differs from it.
- **What the hook is given.** A `cd` to the directory the session is already in
  is gone from the start of the command in its input.
- **A refusal.** `permissionDecision: "deny"` with status 0 kept the whole call
  from running. The model got an error result that reads `PreToolUse:Bash hook
  error:` and then the reason.
- **Through Dashpot.** All six changing commands were refused to a sub-agent,
  and `stop` to the one below it and to one in the background. A commit message
  that quotes the command was not. The session's Issue work went on until the
  main session's own `stop`. `work show` ran for all of them.
- **A hook that fails.** One that exited 1, printed no JSON or outlived its
  timeout let the command run, and the sub-agent's `work stop` ended the
  session's Issue work.
- **Cost.** Dashpot's hook took about 29 ms (the median of 40 runs), of which
  Python's own start is 16 ms.

**Unknown:** an in-process teammate's call, the interactive terminal and a
`--bg` session. The hooks reference calls the `if` filter best-effort.
[Source: hooks reference](https://code.claude.com/docs/en/hooks).

```bash
node scripts/experiments/claude-944/verify.mjs docs/spikes/measurements/issue-944-claude-2.1.358-trace.jsonl
```

### Resuming away from an orphaned run at 2.1.358

The [#1014 run](../scripts/experiments/claude-1014/run.mjs) asks what a session
is told when its process is gone and it is resumed at another Worktree than its
Agent Run's. It ran on Linux on 2027-01-02 with an isolated configuration, no
login, a local model server and Dashpot's real hooks
([trace](spikes/measurements/issue-1014-claude-trace.jsonl),
[verifier](../scripts/experiments/claude-1014/verify.mjs)). Measured:

- **Resumed at another Worktree.** The `SessionStart` hook said nothing, and the
  first prompt's `UserPromptSubmit` hook gave the message as
  `additionalContext`. The turn's first model request carried it. The next
  prompt's hook said nothing, and its request held the first message alone.
- **Killed and resumed once more.** The first prompt was told again. The
  `dashpot work start` that the message names then moved the run to the Worktree
  the session was in, and the next prompt was told nothing.
- **No Issue work.** A session that held none was killed and resumed in the same
  way, and was told nothing.
- **A replaced `--bg` session.** Its process was killed while it was in a
  Worktree it had entered. The replacement's `SessionStart` named the directory
  the session was dispatched from, with source `resume`. The next prompt, typed
  through `claude attach`, came from the Worktree it had entered. Dashpot
  continued the run there and said so, and never said that it was orphaned.

**Unknown:** the interactive terminal, and a `--bg` session resumed at another
Worktree by a person. An earlier attempt at this run, whose trace was not kept,
stopped because `claude agents --json` listed the new `--bg` session before it
gave the session a `pid`.

```bash
node scripts/experiments/claude-1014/verify.mjs docs/spikes/measurements/issue-1014-claude-trace.jsonl
```

### Waiting on a background command at 2.1.358

The [#517 run](../scripts/experiments/claude-517/run.mjs) asks which session a
`run_in_background` Bash command belongs to as its session changes, and what
Dashpot shows of the wait. It ran on Linux on 2026-12-29 in an interactive
terminal, with an isolated configuration, no login, a local model server, and
every event Dashpot subscribes going to its real publisher
([trace](spikes/measurements/issue-517-claude-trace.jsonl),
[verifier](../scripts/experiments/claude-517/verify.mjs)). Measured:

- **The `Stop` of a turn lists each command it left running**, with `type`
  `shell`, `status` `running` and its command line. The events Dashpot
  subscribes that are no stop, such as `SessionStart`, `UserPromptSubmit` and
  `Interrupt`, list no tasks.
- **A `/clear` leaves the commands running, and hands them to the next session.**
  Its `SessionStart` says nothing of them. Its first `Stop` lists them, and the
  end of each wakes it.
- **So does "Move to background and exit".** The fork's `SessionStart` comes
  from another Host Process, within a second of the first session's `SessionEnd`,
  and has no field that names that session. Across runs, either came first (seen,
  not verified).
- **A `/compact` changes nothing.** The same session waits, and is woken.
- **An interrupted turn leaves an earlier command running**, and that command's
  end still wakes the session.
- **A command killed from outside wakes the session**, whose `Stop` then lists
  none. One the person stops in `/tasks` does not: no notice and no `Stop` came
  within 40 s, and the next prompt's `Stop` listed none. Nor did the
  `SubagentStop` that a `/compact` publishes for its helper.
- **Dashpot showed each of these as
  [ADR 0227](adr/0227-say-in-activity-that-a-waiting-session-waits-on-its-background-command.md)
  says**, the last with its count left standing until that stop.

**Unknown:** the same in a `--bg` session, the Desktop app, an IDE extension or
an agent team, and for a command stopped with the `TaskStop` tool.

```bash
TMPDIR=<private dir> setsid -f node scripts/experiments/claude-517/run.mjs ~/.local/share/claude/versions/2.1.358 2.1.358
node scripts/experiments/claude-517/verify.mjs docs/spikes/measurements/issue-517-claude-trace.jsonl
```

### The Agent SDK normally owns a CLI subprocess

Python's `ClaudeSDKClient` keeps one conversation across successive
`client.query()` calls. The SDK session guide distinguishes this from passing
an explicit saved ID to `resume`; `continue` selects the latest conversation in
the current directory. A fork receives a new ID and independent history.
TypeScript's documented session-management API differs from Python's client
object. [Source: SDK sessions](https://code.claude.com/docs/en/agent-sdk/sessions).

The Python default transport starts the CLI as a child process, with piped
stdin/stdout and the configured `cwd`. Its cleanup is designed to terminate
and reap that child. This is lifecycle ownership, not merely a browser leaving
a shared server. Custom transports can replace the default and are outside
this conclusion. [Source: subprocess transport](https://github.com/anthropics/claude-agent-sdk-python/blob/main/src/claude_agent_sdk/_internal/transport/subprocess_cli.py).

`ClaudeSDKClient` creates that transport on connection, keeps it across query
calls, and disconnects on context-manager exit. Its `query(session_id=...)`
parameter is forwarded in input messages, but that implementation alone does
not prove independent conversations can be multiplexed over one CLI worker.
The documented same-conversation contract is the safe baseline pending an
experiment. [Source: Python client](https://github.com/anthropics/claude-agent-sdk-python/blob/main/src/claude_agent_sdk/client.py).

Standalone `query()` creates its own default transport and closes the query
in a `finally` block. Thus multiple independently created SDK calls need not
mean multiple conversations inside one executing process; default calls own
separate transport instances. [Source: internal query lifecycle](https://github.com/anthropics/claude-agent-sdk-python/blob/main/src/claude_agent_sdk/_internal/client.py).

### Hooks and delegated work need their own identity mapping

Hook inputs include current `session_id` and `cwd`; subagent calls additionally
expose `agent_id`. `SubagentStop` distinguishes the main transcript from the
child transcript. `SessionStart` covers startup, resume, clear, compaction, and
fork. `SessionEnd` reasons include `/clear` and switching conversations with
interactive `/resume`, so it is not synonymous with process exit. `Stop`
describes the end of a response, not necessarily the whole session. The hooks
also include `CwdChanged` with old/new locations. `SessionEnd` hooks share a
budget of 1.5 s, which rises to the longest `timeout` a hook in the settings
files names, up to 60 s; `CLAUDE_CODE_SESSIONEND_HOOKS_TIMEOUT_MS` overrides it.
A `PostToolUse` hook gets at most 10 s, whatever its `timeout`, once `Ctrl+Enter`
has interrupted the turn, and `Esc` cancels it at once.
[Source: hooks reference](https://code.claude.com/docs/en/hooks).

The reviewed hook reference does not document Dashpot's shell variables
`CLAUDE_CODE_SESSION_ID` and `CLAUDE_PID`. The
[Claude Code experiment](spikes/claude-code-identity-lifecycle-spike.md#scenario-results)
measured them at `2.1.276` in the headless and background modes: hook
`session_id`, the shell's `CLAUDE_CODE_SESSION_ID`, and the headless result's
`session_id` agree, and `CLAUDE_PID` is the pid of the process running the
conversation, which is the worker for a background session. `--resume` keeps
the session ID in a new process and reports `SessionStart.source` = `resume`;
`--fork-session` mints a new ID, reports `source` = `fork`, and names no
parent in the payload. A headless process publishes `SessionEnd` with
`reason` = `other` at exit. A subagent started by the Agent tool runs in the
parent's process with the parent's `session_id` and `CLAUDE_PID`; only
`agent_id` and `agent_type` on `SubagentStart`, its tool hooks, and
`SubagentStop` distinguish it, and `CLAUDE_CODE_CHILD_SESSION=1` is present in
every measured shell, so it is not a subagent marker. Do not treat a child's
`agent_id` as interchangeable with its parent's `session_id`. The interactive
terminal, Remote Control, and SDK values are not measured; `CwdChanged` did not
fire for a background worker's `EnterWorktree`. A sub-agent's hooks carry
the directory it started in, normally its parent's, not where it works
([sub-agent hooks and location](#sub-agent-hooks-and-location-at-21285), and
[placement and parentage at 2.1.358](#sub-agent-placement-and-parentage-at-21358)).

Ordinary subagents have separate contexts and can run alongside the main
conversation. Their transcripts can be resumed through the containing session.
Conversation-fork subagents and independent background-session forks are
distinct features; the meaning of `/fork` depends on agent-view configuration.
Worktree isolation is also available to subagents.
[Source: subagents](https://code.claude.com/docs/en/sub-agents). In 2.1.289, with a
fresh configuration, `/fork` publishes no `SessionEnd`. It starts the copy
as a background session under a transient daemon, which publishes
`SessionStart` `fork` with a new id from its own process and begins no turn.
A background Sub-agent of the forking session stays with that session
([measured under #488](spikes/idle-session-start-and-fork-spike.md#claude-code-21289)).

Agent teams are another case: teammates are described as separate Claude Code
sessions. The default display mode is in-process, with split panes as an
alternative. In-process teammates are not restored by `/resume`, and their
background work cannot outlive the lead process. This makes teams a useful
concurrency test, without assuming their shell/hook ID mapping from the display
mode's name. [Source: agent teams](https://code.claude.com/docs/en/agent-teams).

### Cloud sessions are a separate execution location

Claude Code on the web runs in cloud infrastructure and can execute tasks in
parallel sessions. `--remote` starts cloud work; `--teleport` brings its branch
and conversation into a local terminal. That terminal receives its own copy:
subsequent local work is not mirrored back to the cloud conversation. This
differs from Remote Control attachment. The reviewed page does not establish
the resulting local-to-cloud native-ID relationship.
[Source: web sessions and teleport](https://code.claude.com/docs/en/claude-code-on-the-web).

### Credentials at 2.1.358

The [credential reach experiment](spikes/claude-code-credential-reach-spike.md)
for [#659](https://github.com/ned2/dashpot/issues/659) measured on Linux
(2026-12-29), with synthetic values, which commands get a credential, and which
command lines and files hold one that was inherited or given with `--settings`.
Its [verifier](../scripts/experiments/claude-659/verify.mjs) checks the claims
below against the
[trace](spikes/measurements/issue-659-claude-2.1.358-trace.jsonl.gz), except
two that the trace only shows: the dispatching command's own argument, and that
`claude daemon stop --any` ends the sessions.

**What reaches a command in a linked Worktree.** A sub-agent's commands got
the same as its session's, in `-p`, in a terminal and under `--bg`:

| Source | Terminal session and `-p` | `--bg` session, its respawns included |
| --- | --- | --- |
| The launching terminal's environment | Reaches it | Does not, unless that terminal started the supervisor |
| `env` in the main checkout's `.claude/settings.local.json` | Reaches it | Reaches it |
| What a `SessionStart` hook writes to `CLAUDE_ENV_FILE` | Reaches it, and is written again on a resume (measured with `-p`) | Reaches it, and is written again for a respawn |
| `env` given with `--settings`, as JSON or as a file | Reaches it (measured with `-p`) | Reaches it, and its respawns |

- A linked Worktree's own `settings.local.json` applied beside the main
  checkout's. For a variable that both set, the main checkout's value won. It
  was measured with `-p`.
- `CLAUDE_ENV_FILE` is set for the `SessionStart` and `CwdChanged` hooks, of
  those the run subscribed, and never for a command.
- `gh` found its own stored login from every kind of session, or the one an
  inherited `GH_CONFIG_DIR` names. A sub-agent's was measured with
  `GH_CONFIG_DIR` only. A `GH_TOKEN` overrode both. The login was a plain
  `hosts.yml`; a keyring was not measured.

**Moving.** `EnterWorktree` and `ExitWorktree` fired no `CwdChanged` in `-p`, a
terminal or a `--bg` session, while a `cd` did. So a hook that loads
credentials on `CwdChanged` does not run for a move made with those tools. The
session kept the variables it had, and took none from the `settings.local.json`
of the Worktree it entered.

**When a supervisor takes a new environment.** Only by being replaced. It kept
the environment of the terminal whose dispatch started it, and a dispatch from
another terminal got that one. The next supervisor took the environment of the
terminal whose dispatch started it, in each of three cases:

- after `claude daemon stop --any`, here with `--keep-workers`;
- after the supervisor was killed;
- after it left by itself, seconds after the last session was stopped. The run
  had no client connected then.

A worker kept across the change kept its old environment. When it was killed,
its replacement took the new supervisor's.

**Command lines.** Whether a `--bg` session's `--settings` argument is on a
command line depends on how its process started:

| How the worker started | `--settings` on the worker's and its PTY host's command lines |
| --- | --- |
| Claimed a spare: an ordinary dispatch, the first included, or `claude respawn` (its PTY host was not recorded) | No |
| Spawned by a dispatch that found no live spare | Yes |
| Started by the supervisor in place of a worker that was killed, whichever way that one had started | Yes |

The `claude --bg` command that dispatches the session has the argument on its
own command line too, while it runs. Given as JSON, the value is in that
argument; given as a file, only its path is. Dashpot's hook record held the
value in exactly the cases where the Host Process's command line did, a `-p`
launch included. That record is `.dashpot/state/sessions/<session>.json` in the
Worktree, mode `0600`, and it was gone once the supervisor had stopped.
Dashpot's Event Log never held it. The record has since kept none of the
arguments
([ADR 0239](adr/0239-keep-only-whether-a-host-process-is-the-managed-daemon-of-its-command-line.md)).

**Files.** At the 13 points where the run looked, no file held a value that a
process only inherited. A shell snapshot exported `PATH` alone. Claude Code
copied an inline `--settings` value of a `--bg` session into two files, both
mode `0600`. It copied nothing from a settings file:

| File in the configuration directory | Holds the value until |
| --- | --- |
| `daemon/roster.json` | `claude daemon stop --any`, which also ends the sessions. Not measured with `--keep-workers`, or after the supervisor is killed |
| `jobs/<job>/state.json` | `claude rm`, or the retention sweep. `claude stop` and the supervisor's stop leave it |

The sweep ran about ten minutes into a terminal session, once the marker of an
earlier sweep, `.last-cleanup`, had been removed. It removed a stopped job whose
times were set 31 days back, and kept one set 29 days back, in line with the
default
[`cleanupPeriodDays`](https://code.claude.com/docs/en/settings-reference#cleanupperioddays)
of 30.

## OpenCode

### Backend and clients

OpenCode v2 serves every session from a server process and connects clients
to it. As `opencode --help` lists them at 2.0.22:

| Entry point | Startup and ownership |
| --- | --- |
| `opencode [<directory>]` | TUI. It connects to the shared service, starting one if none runs, and works in `<directory>` |
| `opencode run [<message>]` | One non-interactive turn against the shared service |
| `--session <id>`, `--continue` | Continue a session, in either client; `--session` creates the session if it does not exist |
| `--standalone` | Either client with a private `opencode serve --stdio --port 0` of its own instead of the service |
| `--server <url>` | Either client against another server; unmeasured ([#379](https://github.com/ned2/dashpot/issues/379)) |
| `opencode service start` / `stop` | The shared service, `opencode serve --service`, one per user, registered in `$XDG_STATE_HOME/opencode/service.json` with its loopback port and a Basic-auth password |
| `opencode session delete <id>`, `opencode reload` | Requests to the shared service |
| `opencode serve`, `opencode acp`, `opencode pair` | The API and web server, the Agent Client Protocol server, and browser or app pairing; unmeasured |

OpenCode 1.x's `opencode attach <url>` and `opencode run --attach <url>` are
gone. The v2 API serves `POST /api/session`, `/api/session/:id/prompt`,
`/api/session/:id/move`, `/api/experimental/session/:id/wait`, and SSE at
`/api/event`; a request names its location with `x-opencode-directory`.
[Server architecture](https://opencode.ai/docs/server/)
[CLI entry points](https://opencode.ai/docs/cli/)

The [#393 experiments](spikes/opencode-v2-spike.md) measured the shared
service's process shape, plugin instances, shell identity, Sub-agents, moves,
`--standalone` and idle eviction at 2.0.22, and the
[plugin protocol experiment](spikes/opencode-v2-plugin-protocol-spike.md) the
plugin API Dashpot's plugin uses; what the acceptance run adds is
[below](#the-shared-service-through-dashpot-at-2022). The rest of this
section, down to that subsection, is the earlier experiment on 1.18.30, the
v1 release Dashpot now refuses.

The 1.18.30 experiment ran `opencode serve --hostname 127.0.0.1 --port 0`
with independent local HTTP/SSE clients and attached CLI requests. Two native
conversations ran real shell tools concurrently under the same backend PID.
[Measured configuration](spikes/opencode-identity-lifecycle-spike.md#tested-configuration-and-evidence-boundary)

### SDK and editor transports

In `@opencode-ai/sdk`, `createOpencode()` starts both a server and client;
`createOpencodeClient({baseUrl})` connects without starting a backend.
The owning result exposes `server.close()`. Inline `config` augments normal
configuration rather than making the process isolated by itself.
[SDK startup and client-only mode](https://opencode.ai/docs/sdk/)

The `1.18.30` SDK source launches `opencode serve`, inherits the launching
process environment, and injects inline configuration through
`OPENCODE_CONFIG_CONTENT`. Its close/abort path stops that spawned process.
A client-only connection has no corresponding ownership of an existing server.
[Released SDK server launcher](https://github.com/anomalyco/opencode/blob/v1.18.30/packages/sdk/js/src/server.ts)

That client's `directory` option is request-routing context, encoded in
`x-opencode-directory` and rewritten as a query parameter on GET/HEAD requests.
It is not conversation identity or proof that any local process changed cwd.
[Released SDK client](https://github.com/anomalyco/opencode/blob/v1.18.30/packages/sdk/js/src/client.ts)

Editors can instead launch `opencode acp` as an ACP subprocess using JSON-RPC
over stdio. This is a separate protocol entry point from HTTP/SSE attachment;
ACP identity and exit behavior were not exercised by the HTTP experiment.
[ACP integration](https://opencode.ai/docs/acp/)

### Configuration and connection ownership

`serve` defaults to loopback; remote listeners need a deliberate hostname.
`OPENCODE_SERVER_PASSWORD` enables HTTP Basic authentication, with
`OPENCODE_SERVER_USERNAME` overriding the default username. Browser CORS
allowlists are separate from authentication.
[Listener configuration](https://opencode.ai/docs/server/)

Runtime config combines user, project, custom-file, inline, and managed layers.
`OPENCODE_CONFIG` is a file override; `OPENCODE_CONFIG_DIR` changes the additional
configuration directory. They are not substitutes for isolating all configuration
and state roots. TUI preferences use `tui.json` separately from `opencode.json`.
[Configuration discovery](https://opencode.ai/docs/config/)

That is v1's documentation. In v2 `OPENCODE_CONFIG_DIR` replaces the global
configuration directory. Run on 2.7.0 in isolated configuration, a service and a
terminal started with an absolute path loaded their plugins, agents, skills and
`opencode.json` from it and none from `~/.config/opencode`. Skills in
`~/.claude` and `~/.agents` were still found. Each process follows its own
environment, so a service and a terminal can use different directories. The
service resolves a relative path from the home directory and a terminal from its
own, and the server loads no plugin from one. An empty value counts as unset for
the service, while a terminal fails to start.
[ADR 0250](adr/0250-install-opencodes-integration-where-opencode-config-dir-points.md)

Plugin discovery includes project `.opencode/plugins/`, the effective global
plugin directory (documented as `~/.config/opencode/plugins/`), and configured
packages. Plugins execute with the server's project context and SDK client;
putting a plugin only on a remote terminal's machine does not install it into
the serving backend. The latter is an architectural inference from this context
and client/server separation.
[Plugin discovery](https://opencode.ai/docs/plugins/)

Skills can also come from project/global `.claude/skills` and `.agents/skills`
locations as well as OpenCode's own directories. Configuration isolation must
account for these shared discovery paths.
[Skill discovery](https://opencode.ai/docs/skills/)

### Identity, location and delegated work

This and the next subsection record the 1.18.30 experiment.

In the tested legacy plugin path, `shell.env` supplies `sessionID` and a tool
`callID` for the model-driven Bash command. That native ID selects the executing
conversation, including a delegated child. The experimental plugin injected its
own identity claim; this was not evidence of a built-in shell environment
variable contract. A PTY invocation reached the same environment hook without a
session ID and received no injected identity.
[Measured identity cases](spikes/opencode-identity-lifecycle-spike.md#scenario-results)

Fetched native session metadata, plugin instance directory and Worktree context
agreed on the conversation's directory even when a Bash command requested a
different `workdir`. A command's cwd therefore did not change the conversation's
native location. The SSE connection was directory-scoped rather than an
identity authority for one conversation.
[Measured location cases](spikes/opencode-identity-lifecycle-spike.md#scenario-results)

A native task created a distinct child ID with `parentID` pointing to the parent.
A fork also received a new ID but had no `parentID` in the measured release;
its provenance came from the explicit fork operation. Background children could
remain busy after their parent became idle, with later completion notification
making the parent busy again. Background behavior required the experiment's
explicit feature flag.
[Measured delegation](spikes/opencode-identity-lifecycle-spike.md#scenario-results)

### Lifecycle and observation

| Boundary | Measured outcome in OpenCode 1.18.30 |
| --- | --- |
| Close/reopen SSE | No conversation deletion or plugin disposal; conversation continued |
| Exit attached CLI during a command | Backend command completed; a new CLI continued the same conversation |
| Busy, retry, idle | Independent activity per native ID; retry did not end the conversation |
| Interrupt | Current command aborted; a later prompt reused the native ID |
| Instance/plugin disposal | A subsequent request loaded a new plugin generation at the same backend PID |
| Remove plugin | Backend and conversation remained usable; experimental identity publication disappeared |
| Delete a conversation | `session.deleted` for that conversation; other conversations and backend survived |
| Signal backend exit and restart | Native conversation resumed under a new backend PID; final plugin disposal was not observed for SIGTERM or SIGKILL |

These are measured outcomes, with trace positions and exclusions in the
[scenario results](spikes/opencode-identity-lifecycle-spike.md#scenario-results).

Native `session.status` distinguishes busy, retry and idle. Idle can be reported
more than once and does not establish conversation deletion. The pinned plugin
dispatcher awaits trigger hooks but does not await event-callback promises;
the experiment's ordered publication and stale-generation rejection came from
its own bridge, not an upstream delivery guarantee.
[Source: release plugin dispatcher](https://github.com/anomalyco/opencode/blob/v1.18.30/packages/opencode/src/plugin/index.ts)

The separate V2 shell implementation had an environment-augmentation TODO in
this release. No V2, remote backend, or installed Dashpot helper compatibility
was established. The retained runner isolates home/XDG/configuration, uses a
loopback model fixture, and records metadata only; its reproduction steps and
exact flags remain in the
[experiment](spikes/opencode-identity-lifecycle-spike.md#reproduce).

### The shared service through Dashpot at 2.0.22

The OpenCode acceptance run, first written for 1.18.30 by
[#163](https://github.com/ned2/dashpot/issues/163) and re-pinned by
[#407](https://github.com/ned2/dashpot/issues/407), drove OpenCode 2.0.22 on
Linux through Dashpot's installed plugin and helper, in isolated
configuration with a loopback model, beside a 2.0.21 and a 1.18.30 binary;
its [trace](spikes/measurements/issue-163-opencode-trace.jsonl) is metadata
only. What it adds to the #393 experiments:

| Boundary | Measured outcome in OpenCode 2.0.22 |
| --- | --- |
| `opencode <directory> --prompt <text>` from another directory | The TUI starts the shared service as its child, which listens on the registered loopback port only, and creates the session in `<directory>`; the model's commands run there |
| A model's shell | `OPENCODE_SESSION_ID` and `OPENCODE=1`, set after every plugin hook, so the plugin's `create.before` hook can clear an inherited pair and OpenCode sets its own |
| A user's shell, as the TUI's `!` runs one through the API | The plugin's hook runs, but OpenCode sets neither variable |
| A terminal the server opens | No plugin hook runs: it inherits the server's environment, and with it whatever the client that started the service inherited |
| Quit the TUI, or `opencode run` exits | The service and every session in it keep running |
| `opencode <directory> --session <id>` from another directory | The session resumes where it was; its commands run there |
| `subagent` with `background: true` | Runs without a flag; the parent's execution ends before the child's first command starts, and the child's end starts the parent again |
| A move requested while the session works | Answered at once, and applied when the execution ends |
| A plugin file edit, or `opencode reload` | Every instance is set up again; a reload cleans every one up first, and sets them up before the last cleanup's one-second wait ends, so it marks no session |
| `opencode session delete <id>` from another location | Deletes the session in the service, which publishes `session.deleted` |
| A TUI of another release, older or newer | It stops the running service and starts its own, which serves the same sessions |
| `opencode service stop`, or SIGKILL to the service | The service exits without a session event; a stop removes its registration, a kill leaves it |
| `--standalone` TUI or `run` | A private `opencode serve --stdio --port 0`, the client's child, which exits with it |
| The npm package | The service is `opencode.exe`, from the package's own directory |

A missing helper costs a turn nothing measurable. A stalled one is cut off at
the plugin's 3 s deadline, and a shell waits no longer than that for it.
Dashpot's reading of each outcome is in
[OpenCode hosting modes](agent-sessions.md#opencode-hosting-modes).

**At 2.2.5.** [#701](https://github.com/ned2/dashpot/issues/701) reran the
acceptance run on OpenCode 2.2.5, with 2.2.4 as the older 2.x release and
1.18.30 as the 1.x release, and every boundary above held; its
[trace](spikes/measurements/issue-163-opencode-2.2.5-trace.jsonl) is
retained beside the 2.0.22 one. The runner now copies each binary into the
fixture rather than linking it, and records who started the run. Two of the
verifier's claims follow Dashpot changes made after the 2.0.22 run, not
OpenCode changes: a session moved outside every Observation Target leaves
its run where it was, its state unknown, with no `work-session-elsewhere`
Diagnostic ([ADR 0134](adr/0134-place-a-session-by-its-freshest-current-hook-record.md));
and a `--standalone` TUI running inside a Worktree is itself a `process`
obstacle to its removal ([#476](https://github.com/ned2/dashpot/issues/476)).
The [self-move acceptance run](spikes/opencode-v2-self-relocation-acceptance.md)
also passed on 2.2.5, every one of its claims holding; its
[trace](spikes/measurements/issue-423-opencode-2.2.5-trace.jsonl) is
retained beside the 2.0.22 one. Its runner required 2.2.5 from then on and leaves
`.dashpot-manifest.json`, which `integrate` writes into each skill copy since
[#436](https://github.com/ned2/dashpot/issues/436), out of its check that
the installed skill matches this checkout's.

**At 2.6.7.** [#759](https://github.com/ned2/dashpot/issues/759) reran both
runs on OpenCode 2.6.7, the acceptance run with 2.6.6 as the older 2.x release
and 1.18.30 as the 1.x release; the
[acceptance trace](spikes/measurements/issue-163-opencode-2.6.7-trace.jsonl)
and the
[self-move trace](spikes/measurements/issue-423-opencode-2.6.7-trace.jsonl)
are retained beside the earlier ones. Two changes since 2.2.5 broke Dashpot and
are repaired: the first two rows. The release each change arrived in is from
OpenCode's release notes; the outcomes were measured at 2.6.7.

| Boundary | Measured outcome in OpenCode 2.6.7 |
| --- | --- |
| The session move in Code Mode | `tools.opencode.session.move`, renamed from `tools.opencode.session_move` in 2.4.0; the old name is an unknown tool. The permission action `*session_move` still matches it |
| A plugin's lookup of a deleted session | Fails with `SessionNotFoundError`, where before 2.6.0 it failed with `Session.NotFoundError`; the plugin reads both, and recovers a deletion it missed |
| `subagent` without `background` | Runs in the background, as every Sub-agent has since 2.3.0 |
| A model's shell | A descendant of an `opencode-pty` daemon rather than a direct child of the server. The daemon starts as the server's child and outlives a server another release's TUI replaces |
| Moving a session that has Sub-agents | Its Sub-agents at the same location move too, since 2.4.2, each with its own `session.moved` just before the root's; at 2.2.5 only the root moved |
| A session creating another | `opencode.session.create`, on by default since 2.6.0, is offered unless the agent's permissions deny `*session_create` |
| A Sub-agent launching its own | Allowed since 2.6.0, two deep: a worker's Sub-agent starts, and has no `subagent` tool itself. It runs under its own agent's permissions, not its parent's ([ADR 0186](adr/0186-let-an-opencode-worker-launch-only-its-own-agent.md)) |
| A Sub-agent going idle | Its parent is sent `<background-result kind="subagent" …>` each time, with `state="running"` while background work the Sub-agent started goes on, then `state="completed"` |
| A Code Mode tool's failure | Reads `Error: ` and the message, then where the program stopped |

**At 2.7.0.** [#935](https://github.com/ned2/dashpot/issues/935) reran both
runs on OpenCode 2.7.0, the acceptance run with 2.6.7 as the older 2.x release
and 1.18.30 as the 1.x release; the
[acceptance trace](spikes/measurements/issue-163-opencode-2.7.0-trace.jsonl.gz)
(SHA-256
`bb3083aaf722ec00db61b40c46cd3131e4e384076c3d5da97756bd8a03f8d088` uncompressed)
and the
[self-move trace](spikes/measurements/issue-423-opencode-2.7.0-trace.jsonl)
are retained beside the earlier ones. Dashpot's plugin and helper needed no
change. The acceptance run gained commands of five minutes under an idle timeout
of one minute (`experimental.location_idle_timeout`), and the self-move run a
worker's requests to OpenCode's API. The outcomes were measured at 2.7.0; those
said to be the same at 2.6.7 were measured there too, by trials whose traces are
not retained:

| Boundary | Measured outcome in OpenCode 2.7.0 |
| --- | --- |
| A location idle for its timeout | Unloaded. Not while a command runs in one of its sessions: a foreground command, one that moved to the background, a background command, and a worker's background command all finish. The same at 2.6.7. A background command that runs in another directory than its session's finishes too |
| `shell` with `timeout: 0` | Moves to the background after 2 minutes, the default `timeout`. The same at 2.6.7 |
| `shell` with `persistent: true` | Runs on in the background, and holds back no Sub-agent's result: its parent is sent one at once, and another when the command ends |
| A Sub-agent that ends its turn while its own background work runs | Its parent is sent nothing until the work has ended and the Sub-agent has finished the turns it woke for, then one `<background-result kind="subagent" … state="completed">` with the final text of each of those turns. At 2.6.7 it was sent one with `state="running"` first |
| `fetch("opencode:///api/…")` in a Code Mode script | Reaches part of OpenCode's HTTP API, creating a session among it, and by a trial whose trace is not retained, switching a session's agent. An agent whose permissions deny `opencode_api` is answered `Permission denied: opencode_api`; a `fetch` of a web address is a separate action, `webfetch` ([ADR 0247](adr/0247-deny-an-opencode-worker-scripted-requests-to-opencodes-api.md)) |
| A session rule whose effect is `ask` for `*session_move` | OpenCode asks the person before a move made through `execute`, and one they decline fails with `Permission.DeclinedError` and leaves the session where it was. At 2.0.22, 2.2.5 and 2.6.7 nothing was asked |

### A service restart with turns running at 2.6.7

The [#526](https://github.com/ned2/dashpot/issues/526) run stopped the shared
service of OpenCode 2.6.7 on Linux while root sessions were in different
states, with `opencode service stop` and with SIGKILL, and started it again
with `opencode service start`. It used isolated configuration, a loopback
model, a probe plugin, and Dashpot's installed plugin and helper, as they were
before [ADR 0218](adr/0218-catch-up-on-the-turns-opencode-is-running-when-the-plugin-loads.md)
and after it. Its
[trace](spikes/measurements/issue-526-opencode-trace.jsonl) is metadata only.
The [#479 run](spikes/root-session-workers-spike.md#opencode-2022) had measured
the same resumption on 2.0.22.

| Session when the service went | What the next service does |
| --- | --- |
| A tool running | Resumes the turn at once, with that tool reported as interrupted and the message "The server restarted while you were working. Continue from where you left off without repeating completed work." |
| Waiting on a permission ask | Resumes the turn the same way. The ask is gone: its tool reads "Permission request cancelled because the location shut down." after a stop, and as interrupted after a kill |
| A Sub-agent running, and its parent's own turn too | Resumes each separately |
| Interrupted, or idle | Nothing |

What a plugin can learn of the resumed turns:

- **It receives no start.** Each resumed turn began before the first plugin
  instance at its location was set up. Its end is received.
- **The sessions' records tell.** `ctx.session.list` gives each session's
  `time.busy`, equal to the `created` time of its latest
  `session.execution.started`, and `time.idle`, its latest end. The first was
  checked on a turn whose start a plugin received. For each resumed turn
  `busy` was later than `idle`; for every other session it was not.
- **`ctx.session.wait` tells what this server runs.** 250 ms after it was called
  at set-up, it was pending for each session still running, and had answered
  for every other.
- **No `ctx.session` method lists the running sessions.** The service lists
  them over HTTP, at `GET /api/session/active`.

Before ADR 0218, a resumed session read unknown under the service that had
exited, and its `dashpot work start` was refused as stale until a fresh
prompt. After it, the session read running and the same command exited 0.

### Telling a session that its run is orphaned at 2.7.0

The [#1014 run](../scripts/experiments/opencode-1014/run.mjs) asks which model
request first carries a message that Dashpot's plugin adds to a session whose
server is gone. It killed the shared service while two turns each held a shell
and three sessions were idle, and then started it twice more. It ran on Linux on
2027-01-02 with an isolated configuration, a local model server and Dashpot
installed outside every Worktree
([trace](spikes/measurements/issue-1014-opencode-trace.jsonl),
[verifier](../scripts/experiments/opencode-1014/verify.mjs)). Measured:

- **A prompt to an idle session.** The message, a `user` message just before the
  prompt, was in the turn's first request. That was the turn's only request.
- **A turn the new service resumed by itself.** Its first request lacked the
  message. The request after its first tool call carried it, and the
  `dashpot work start` it names took the work up again in that turn.
- **A resumed turn with no tool call.** It ended after one request without the
  message, and no request was added. The session's next prompt was told.
- **A queued prompt.** It reached the model alone, in one request, and the
  plugin asked nothing. The next prompt, steered, was told.
- **Once on each server.** Later prompts on the same server carried the first
  message alone. A third server told a session that was still orphaned again.
- **Sessions that need none.** The plugin asked about none of the six sessions on
  the server it began on. It asked about the one that held no Issue, once
  another server took it up, and told it nothing.

How long a prompt took to reach the model, in ms:

| Prompt | Asked about | Not asked about |
| --- | --- | --- |
| The first turn in its Worktree on that server | 412, 811 | 541, 280, 256, 281, 367 |
| Any other | 178, 185, 192 | 22, 24, 18, 31, 22, 23, 22, 27 |

So the question added about 160 ms on this machine. The first turn in a Worktree
took longer either way. The plugin's look at a session that it then does not ask
about is unlikely to be the reason: a session's first prompt in a Worktree that
already had a turn took 22 ms. But the trace does not time that look. A plugin
instance registered with Dashpot's helper within 0.7 s of each such first
prompt, so OpenCode was loading the Worktree's plugins about then. The trace
does not say how much of the time that took.

**By the source, not measured:** OpenCode commits an undo at the next prompt and
deletes what came after it, the message included, so the plugin asks nothing
then.

**Unknown:** two servers with one database, and an imported session.

```bash
node scripts/experiments/opencode-1014/verify.mjs docs/spikes/measurements/issue-1014-opencode-trace.jsonl
```

### Permission asks at 2.6.7

The [#527](https://github.com/ned2/dashpot/issues/527) run had OpenCode 2.6.7
on Linux ask before `read` and `glob`, and answered, or did not answer, over
the shared service's HTTP API. It used isolated configuration, a loopback
model, a probe plugin, and Dashpot's installed plugin and helper with
[ADR 0219](adr/0219-show-an-opencode-session-waiting-on-a-permission-ask-as-asking.md).
Its [trace](spikes/measurements/issue-527-opencode-trace.jsonl) is metadata
only.

An ask publishes `permission.asked`, with its `id`, and an answer
`permission.replied`, with that id as `requestID` and a `reply` of `once`,
`always` or `reject`. Every plugin instance of the server receives both.
Neither has a durable sequence. `ctx.permission.list({ sessionID })` gives a
session's open asks, from the instance at the ask's location.

| What happens to an open ask | What is published | The turn |
| --- | --- | --- |
| Answered `once` | `permission.replied` | Goes on |
| Answered `always` | `permission.replied` for it, and for the session's other open asks the new rule allows | Goes on |
| Answered `reject` | `permission.replied` for it alone, then `session.execution.interrupted` | Ends, and the session's other asks with it |
| The session is interrupted | `session.execution.interrupted` | Ends |
| The session is deleted | `session.execution.interrupted`, then `session.deleted` | Ends |
| A prompt is sent | Nothing | Waits on, with the ask open |
| `opencode reload` | `permission.replied` with `reject`, if an instance is left to hear it | Goes on, its tool told "Permission request cancelled because the location shut down." |
| `opencode service stop` | The same | [Resumed](#a-service-restart-with-turns-running-at-267) by the next service, with no ask open |
| The service is killed | Nothing | Resumed the same way |

- **A Sub-agent's ask is its own.** It stayed open, and the Sub-agent active,
  after its root's turn succeeded and after it was interrupted.
- **A tool's ask has a `source`,** naming the message and the call. One a
  client opened with `POST /api/session/<id>/permission` had none, and waited in
  an idle session with no turn running.
- **A cancellation can go unheard.** A reload and a stop take the plugin
  instances down as they cancel the asks. In the recorded stop, the probe
  plugin heard one of the two cancellations, and Dashpot's plugin both. In an
  earlier trial, which is not kept, one from a reload reached no instance.
- **A question is a form.** The `question` tool published `form.created`, then
  `form.replied` or `form.cancelled`, and no permission event.

### Which session a terminal displays at 2.6.7

The [#775](https://github.com/ned2/dashpot/issues/775) run drove OpenCode 2.6.7
clients on Linux in a private tmux server, with isolated configuration and a
loopback model. Dashpot's own installer put its plugins in the fixture, and
Dashpot's own code pressed `Enter` on every session at each step
([ADR 0220](adr/0220-find-an-opencode-sessions-pane-by-a-record-its-terminal-client-keeps.md)).
Its [trace](spikes/measurements/issue-775-opencode-trace.jsonl) has what each
screen showed, each record and each answer.

- **A terminal plugin is `plugins/<name>/tui.js`.** A client that was running
  when the file was installed loaded it, and a client unloaded it when the file
  was removed, neither with a restart or `opencode reload`. The service, which
  reads the same `plugins/` directory, listed no plugin of that name and no
  failure.
- **It runs in the client's process,** which is the one in the foreground of
  the terminal, for the shared service and `--standalone` alike.
- **Its cleanup runs** on an exit, SIGTERM and a closed pane, and not on
  SIGKILL.
- **A `--standalone` client's server stays its child after a switch.** The
  private server that ran the first session had no terminal, and still was the
  client's child once the client showed another session.
- **A child session's view names its root** through the plugin's session data.

| The terminal | `Enter` on the session it had shown |
| --- | --- |
| Goes to the home screen or another session | Refused |
| Is suspended with `Ctrl+Z` | Refused, at once and later; found again after `fg` |
| Is killed | Refused, at once and later; the next client to start clears the record |
| Has a record whose pid is another client's | Refused by the start time |
| Switches while its record cannot be written | Refused: the record is removed |
| Switches while its record can be neither written nor removed | Refused by the record's age |

Reproduce it from outside any harness session. The runner prints its fixture
root and takes about four minutes:

```bash
setsid -f sh -c 'node scripts/experiments/opencode-775/run.mjs ~/.opencode/bin/opencode "$PWD/.venv/bin/python" > opencode-775.log 2>&1'
node scripts/experiments/opencode-775/verify.mjs docs/spikes/measurements/issue-775-opencode-trace.jsonl
```

### Credentials at 2.6.7

The [#659](https://github.com/ned2/dashpot/issues/659) run drove an isolated
shared service of OpenCode 2.6.7 on Linux with a loopback model. The service,
`opencode run` and a TUI each had synthetic variables of their own. The
[spike document](spikes/opencode-and-keyring-credential-reach-spike.md) has the
fixture and what was not measured, and its
[trace](spikes/measurements/issue-659-opencode-trace.jsonl) records names,
lengths and modes, never a value.

- **A session's commands get its last client's environment, whole.** The TUI's
  replaced what `opencode run` had sent, and the reverse, and a variable the
  new client lacked was gone. After a service restart they get the new
  service's until a client continues the session, as does a session used only
  through the HTTP API.
- **A child session's commands get the service's environment**, whatever the
  parent's client has. A child made while a TUI shows its parent does too.
- **A TUI that shows a child gives it the TUI's environment**, which stays
  after the TUI exits. The parent keeps its own meanwhile.
- **A global plugin's `shell` `create.before` hook** can set a variable for
  every command, a child's too.
- **A stored `gh` login at the default place** works in a session and a child.
  One in a `GH_CONFIG_DIR` that only the client has works in the session, and
  the child finds none, or uses the login at the default place if there is one.
- **No file of the fixture held an inherited variable's value**, or the
  plugin's: not while the service ran, after a stop or a SIGKILL, or with it
  logging at `DEBUG`. The search was for the plain bytes.
- **What a command prints is kept**, in `opencode.db` (`0600`) and in
  `shell/<project>/sh_<id>.out` (`0664` under umask `0002`, in a `0700`
  directory), both in OpenCode's data directory. After the session was deleted
  and the service stopped, the `.out` file was still there, and the printed
  value's bytes were still in the database file, though its row was gone. By the
  [source](https://github.com/anomalyco/opencode/blob/v2.6.7/packages/core/src/shell.ts#L54),
  a sweep removes `.out` files older than seven days; that was not measured.

```bash
node scripts/experiments/opencode-659/verify.mjs docs/spikes/measurements/issue-659-opencode-trace.jsonl
```

### An inherited identity below an orphaned shell daemon at 2.6.7

The [#865](https://github.com/ned2/dashpot/issues/865) run asked whether a
shell OpenCode runs can carry another harness's session identity once the
server above its `opencode-pty` daemon is gone. It drove an isolated shared
service of OpenCode 2.6.7 on Linux, with 2.6.6 as the other release, and a
loopback model. No Codex ran: a process named `codex` stood in for a live
session, published by Dashpot's own hook, and its shells had `CODEX_THREAD_ID`
and `CODEX_SESSION_ID` with a synthetic thread id. In every shell the run then
tried `dashpot work start` twice, with the Dashpot from before #865 and with
the changed one. Its [trace](spikes/measurements/issue-865-opencode-trace.jsonl)
records whose session or process each identity variable names, not its value.

- **A shell inherits the identity.** On a service started from Codex's shell,
  the model's shell and a `!` shell carried both variables, whether the prompt
  came from a TUI, `opencode run` or the API.
- **The client is enough.** On a service that had neither variable,
  `opencode run` from Codex's shell gave them to its session's shell.
- **The daemon outlives a server that another release's TUI replaces.** It had
  no OpenCode process above it from then on, and still ran every shell of the
  replacement, and of the 2.6.7 server that replaced that one. An OpenCode
  terminal ran directly below the replacement.
- **A command survives the replacement.** A model's command and a `!` command
  that were running when the server was replaced both ran to their end.
- **A SIGKILL of the server ended the daemon it had started,** and the model's
  command running there. It also ended an orphaned daemon the server had taken
  over. `opencode service stop`, with no command running, ended both kinds too.
- **`opencode run` starts no service.** Where none ran, it had a private
  `serve --stdio` server as its child, which was gone with its daemon once the
  client exited.

| `dashpot work start` in a shell with Codex's identity | Before #865 | Since |
| --- | --- | --- |
| Below the daemon of a running server | Refused | Refused |
| Below an orphaned daemon | Started for the Codex session | Refused |

With Dashpot's plugin, `CODEX_THREAD_ID` was blank in both kinds of shell.
`CODEX_SESSION_ID` still named the Codex session, but Dashpot takes no claim
from it alone.
OpenCode's own claim started its session's work below an orphaned daemon too,
and a `!` shell there was refused as one the user started.

Reproduce it from outside any harness session, with a checkout of the revision
to compare and both releases' binaries. It takes about two minutes:

```bash
setsid -f sh -c 'node scripts/experiments/opencode-865/run.mjs ~/.opencode/bin/opencode <OpenCode 2.6.6 binary> <revision> > opencode-865.log 2>&1'
node scripts/experiments/opencode-865/verify.mjs docs/spikes/measurements/issue-865-opencode-trace.jsonl
```

## Identity and lifecycle verification checklist

This is a reference coverage checklist, not a Dashpot implementation plan.
Record answers here as primary contracts or isolated measurements become
available, preserving release and mode boundaries.

| Question | Codex | Claude Code | OpenCode |
| --- | --- | --- | --- |
| Does one selected host PID distinguish conversations? | No for app-server, measured at `0.155.1`: one `codex` process hosted two root threads, a fork, and a sub-agent thread, with every shell and hook below it; yes for `codex exec`, which is one process per thread; at `0.159.3` and `0.160.0` a plain terminal's thread is hosted by the managed daemon, and a terminal launched with `--disable daemon_auto_start` while no daemon runs is one process per thread | Yes for the measured modes at `2.1.276`: one process per headless conversation and per background worker, with a subagent inside its parent's process; Remote Control server mode unmeasured | No, measured at `2.0.22`: the shared service hosts every session of every location; a `--standalone` client's private server hosts that client's |
| Does client disconnect stop execution? | Measured at `0.155.1`: a departing client's command ran to completion with its ordinary tool hooks and `Stop` and no `Interrupt` or `SessionEnd`, and the last unsubscription unloaded the thread with `SessionEnd` after 60,067 ms (sixty seconds by code default at `0.154.0`); the embedded TUI's shutdown on exit is source reading | Measured: a killed `attach` terminal leaves the worker running with no hook; Remote attachment and SDK transport exit unmeasured | No for the shared service, measured at `2.0.22`: a TUI's quit and `opencode run`'s exit leave its sessions running; a `--standalone` client's exit stops its private server |
| Does process restart erase history? | Measured at `0.155.1`: after SIGKILL of the server a replacement server resumed the stored thread at another cwd under the same id, with `SessionStart` `resume` at the first turn and no `SessionEnd` for the kill; the stale lock file did not block it | Measured: a killed or respawned worker and a replaced supervisor keep the session ID; `SessionStart` reports `resume` for the new worker pid | No, measured at `2.0.22`: a service of another release, or one restarted after a stop or a kill, serves the same session ids |
| Are hook/command IDs fully mapped? | Measured at `0.155.1` for app-server and `exec`: root and fork hook `session_id` = `thread.id` = `thread.sessionId` = shell `CODEX_THREAD_ID` = shell `CODEX_SESSION_ID`; a sub-agent's shell claims its own id in `CODEX_THREAD_ID` and the root in `CODEX_SESSION_ID`, and its hooks carry the root `session_id` plus `agent_id`; hook processes carry no thread variable; Code Mode remote host unmeasured | Measured for headless and background: hook `session_id` = shell `CLAUDE_CODE_SESSION_ID` = listing `sessionId`; job `id` is its first eight characters; `CLAUDE_PID` = worker pid; a subagent reuses both and adds `agent_id`; remote URL ID unmeasured | Measured at `2.0.22`: a model's shell carries its own session's `OPENCODE_SESSION_ID` with `OPENCODE=1`, a child's included; a user's shell and a terminal carry neither of their own; event ids are per event, and `durable.seq` orders each session's |
| Is native parentage equivalent to fork origin? | No, measured at `0.155.1`: `thread/read` reports `forkedFromId` and `SessionStart` reports `source` = `fork`, but the payload has no parent field (`startup` for a fork at `0.154.0` by source reading); a sub-agent's `parentThreadId` is delegation, not fork origin | No at `2.1.276`: `SessionStart` reports `source` = `fork` without a parent field; the explicit `--resume` argument is the recorded origin | No, measured at `2.0.22`: a fork publishes `session.forked`, whose `parentID` names its source, and the forked session itself has no `parentID`; a Sub-agent's `parentID` is delegation |

Remaining reference gaps include worker process ancestry and remote URL
identity in
Claude Remote Control, whose server mode needs a claude.ai login;
plugin-distributed Claude channels; resuming a Claude background session
while its worker is mid-turn, and how a person detaches from one opened by
`--resume`; the Claude desktop app's host; `--setting-sources` forwarding to
sessions spawned from a restricted one; the source of a `SubagentStop` with no
`SubagentStart` seen after `Stop` in a live Claude session;
Codex
`/cd`, managed `/worktree`, Remote Control pairing, a terminal started before
the daemon, and
remote-execution hook identity mapping; OpenCode ACP, `opencode web`, the
desktop app and `--server <url>` clients; and the precise configuration/hook
mapping across remote execution hosts. Do not turn a documented ability to
subscribe into a guarantee of concurrent mutation safety for one conversation.

## Maintaining this reference

Update this document when a release changes the hosting or identity contract.
Keep command/version caveats next to the affected mechanism and distinguish
current docs from pinned code and measured behavior. Preserve reproducible
experiment records as evidence, and link them here rather than duplicating
traces. Keep proposed Dashpot policies and implementation sequencing in design
documents. A new measurement adds its section beside the mechanism it
measures and one entry at the end of its harness's list in
[Scope and evidence](#scope-and-evidence); it edits no other entry there,
and narrows that harness's Limits only for what it now measures. The initial
Codex workflow section was copied from
`docs/codex-app-server-workflows-research.md` in the operator's main checkout;
the OpenCode configuration section also incorporates the earlier
`docs/opencode-harness-support-research.md` from that checkout. Its static
lifecycle unknowns are superseded here where the retained experiment supplies
evidence. The main checkout has not been modified.

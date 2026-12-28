---
status: research
date: 2026-12-28
---

# Which terminal shows a session on a shared server

The spike for [Issue #770](https://github.com/ned2/dashpot/issues/770). `Enter`
on a session ([#769](https://github.com/ned2/dashpot/issues/769)) finds its tmux
pane through the terminal of its Host Process. A session on Codex's managed
daemon or OpenCode's shared service has a Host Process with no terminal, which
serves many sessions, so `Enter` refuses it. This spike looks for evidence of
which client terminal displays such a session now, at **codex-cli 0.180.0**,
**OpenCode 2.6.7** and **tmux 3.8a**.

The rule it applies is the Issue's: a wrong pane is worse than none, so
evidence that can name the wrong one is rejected, or used only with a check
that turns the wrong answer into a refusal.

Nothing in `src/` changed. The recommendations below stand as the spike made
them; [Decisions](#decisions) records what the operator then chose.

Each answer is marked:

- **measured**: a retained trace shows it, and its verifier checks it;
- **source**: read from the pinned release's source,
  [`rust-v0.180.0`](https://github.com/openai/codex/tree/rust-v0.180.0) under
  `codex-rs/` or [`v2.6.7`](https://github.com/anomalyco/opencode/tree/v2.6.7)
  under `packages/`;
- **inference**: concluded from those, not observed.

## Recommendation

| Harness | Evidence for `Enter` to use | Who installs it | What `Enter` says without it |
| --- | --- | --- | --- |
| OpenCode, shared service | A record a Dashpot TUI plugin writes from inside each client: its pid, start time and the session on its screen | `dashpot integrate opencode`, beside the server plugin it already installs | "No OpenCode terminal reports showing this session. If one does, run `dashpot integrate opencode`" |
| OpenCode, `--standalone` | The terminal of the private server's parent, which is the client. No plugin is needed | Nobody | Not applicable |
| Codex, managed daemon | The thread id in the terminal title, with the checks below | The person, in their own `config.toml`. Dashpot documents the line and does not write it | "No Codex terminal names this session in its title. Add `thread-id` to the end of `tui.terminal_title` in Codex's `config.toml`, and restart that terminal" |

OpenCode's evidence held in every situation measured. Codex's needs the checks:
even with a live client in the foreground, the title named a wrong pane in two
situations, both after an earlier client there was killed. With the checks it named none, at the cost of refusing some
conversations it could have shown.

## Decisions

The operator agreed these on 2026-12-28. Each implementation records its own
ADR.

- **OpenCode comes first**, for the shared service and `--standalone` alike, as
  recommended ([#775](https://github.com/ned2/dashpot/issues/775)).
- **Codex is a separate opt-in**, with the title setting and every check
  ([#776](https://github.com/ned2/dashpot/issues/776)). A terminal whose agents
  overview covers the conversation is accepted.
- **When several terminals show one session**, `Enter` picks the one already in
  the dashboard's tmux session, and otherwise stays put and names them all. The
  prototype always stays put.

## Codex

### Candidates

| Candidate | One terminal | Two, different conversations | Two, same conversation | Switches conversation | Closed | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| Title with the default items | No id | No id | No id | No id | No id | Rejected: holds a conversation's name, not its id |
| Title ending in `thread-id` | Right | Right | Both panes | Follows `/new`, `/resume` and the agents overview | Cleared by `/exit`; **left behind** by a killed client | Rejected on its own |
| The same, with the checks | Right | Right | Refused, both named | Right after `/new`; refused after `/resume` to an older conversation | Refused | **Recommended** |
| The client's arguments | None on a plain `codex` | None | Right for `codex resume <id>` | **Stale**: still the first id | Gone with the process | Rejected |
| The client's open files | No id | No id | No id | No id | Gone | Rejected: the daemon holds the conversations' files |
| The client's text log | No id | No id | No id | No id | Outlives the client | Rejected |
| The log database | Daemon rows only | Daemon rows only | Daemon rows only | Daemon rows only | Not applicable | Rejected: no row carries a client's pid |
| The client's socket to the daemon | One connection | One each | One each | Unchanged | Gone | Rejected: says that a client is attached, not to what |
| The app-server protocol | No client | No client | No client | No client | No client | Rejected: `thread/loaded/list`, `thread/read` and `server/diagnostics` name no client |
| `TMUX_PANE` in a hook | The daemon's | The daemon's | The daemon's | The daemon's | The daemon's | Rejected by the Issue: the environment of whichever terminal started the daemon |

All rows but the last are measured. By source, the rest of the generated
protocol schema has no method that reports a thread's clients either:
`remoteControl/client/list` covers Remote Control devices only, and a client's
`clientInfo` is a name and a version.

### The title

With this in `config.toml`, the title ends with the id of the thread on screen:

```toml
[tui]
terminal_title = ["activity", "thread-name", "project-name", "thread-id"]
```

The first three are Codex's defaults, which the setting replaces.

- **The id is cut** to 29 characters and `...` (measured). That keeps the
  UUIDv7's 48-bit creation time and 46 random bits, so two threads sharing it is
  not a practical risk (inference).
- **It appears before the first prompt**, once the client has started its
  thread, and stays while the model works and while Codex waits for an
  approval (measured).
- **Starting it.** A client reads the setting when it starts. The daemon needs
  no restart, and a client already running keeps its old title (measured).
- **A name cannot imitate it.** A conversation renamed to another's cut id put
  that text in the middle of its title. Only the last ` | ` part counts, so the
  setting must put `thread-id` last (measured).
- **A client that exits clears its title.** One ended by SIGKILL or SIGTERM
  leaves it on the pane (measured).

### Where the title alone goes wrong

| Situation | What the pane shows | What the title says |
| --- | --- | --- |
| A client is killed and `codex resume` opens its picker in the same terminal | The picker | The killed client's conversation, until one is picked |
| A client is killed and the next one there has `terminal_title = []` | A new conversation | The killed client's conversation, for as long as it runs |
| A client is killed or suspended | The shell | The client's conversation |
| The agents overview is open | The overview, from which Esc goes back | The conversation it was opened from |

The prototype's checks, all needed:

1. The title's last part is the cut id, on exactly one pane.
2. A Codex client is in the foreground of that pane's terminal. This refuses
   the third row.
3. That client must have written the title itself. A UUIDv7 holds its creation
   time, so a thread younger than the client cannot have been left there before
   the client started. Otherwise the client's arguments must name the thread,
   as `codex resume <id>` does. This refuses the first two rows.

What they cost: a conversation older than its client is refused when the person
reached it by `/resume`, the picker, `codex resume --last` or the overview,
because the evidence is then the same as a leftover's. The message can say so.

What they leave: the overview. The pane is then the right terminal but not the
right view. The prototype accepts it. Two more cases were not run: a client
killed within about two seconds of its thread's creation and replaced at once,
which `ps`'s whole-second start time cannot separate, and
`codex resume <id>` in a killed client's terminal with the title turned off,
followed by a switch.

### What upstream support would change this

Any one of these would remove the third check and its refusals: a client that
clears or sets the title as it starts; a method listing a thread's subscribed
connections with each client's pid; or a client pid title item.

## OpenCode

### Candidates

| Candidate | One terminal | Two, different sessions | Two, same session | Switches session | Closed | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| A TUI plugin's record of its client's route | Right | Right | Refused, both named | Follows `/new`, the session list and the home screen | Removed on exit, SIGTERM and a closed pane; a killed client's names no live process | **Recommended** |
| The plugin API's tab list | Right | **Both sessions in both** | Both sessions in both | Every session opened | Keeps closed clients' tabs | Rejected: the strip is shared by every terminal |
| Title `OC \| <session title>` | A title | **Same title twice** | Same title | Follows | Cleared on exit; left by a killed client | Rejected: titles are not unique |
| The client's arguments | Right for `--session <id>` | Right | Right | **Stale** | Gone | Rejected |
| The client's connections to the service | Many | Many | Many | Many | Gone | Rejected: say that a client is attached, not to what |
| The service's API | No client | No client | No client | No client | No client | Rejected: of 174 routes, none lists a session's clients |

All are measured, the API by the answers to four session routes and the route
names in the service's own OpenAPI document. By source,
`/api/session/{id}/view` records that a session was viewed, without saying by
whom.

### The plugin

A TUI plugin runs in the client's own process, and `ui.router.current()` is
that client's route. The prototype writes
`{pid, startedAt, sessionID, rootID}` to a file per client when the route
changes, checking every 250 ms, and removes it when the client closes. The
reader takes a record only while `ps` shows that pid with that start time, in
the foreground of a pane's terminal.

- **A running client loads it.** With the plugin added to
  `<config>/plugins/<name>/tui.js` while a client and the service ran, the same
  client published within eight seconds (measured).
- **A killed client's record is ignored**, as is a record whose pid now belongs
  to another process (measured).
- **A child session's view** publishes the child and its root, so the root's
  Agent Session is found while the person looks at a Sub-agent (measured).
- **"One client can have several conversations open"**, the Issue's question:
  only the one on screen counts. The tab strip cannot say more, since OpenCode
  keeps it in one file for all terminals; a `--standalone` client's session
  appeared in a shared-service client's tabs too (measured). This matters to
  [#473](https://github.com/ned2/dashpot/issues/473): a tab is not evidence
  that a client is open.

An implementation should publish to Dashpot's state directory, record the PID
namespace as hook records do, and clear dead clients' records. `integrate`
would own a second file: the server plugin is a single `dashpot.js`, and a TUI
plugin is discovered only in a directory (source, `tui/src/plugin/discovery.ts`).

### A `--standalone` client's private server

Its private server, `opencode serve --stdio --port 0`, has **no terminal**
(measured). It is a direct child of the client, whose terminal is the pane's.
#769 treats such a server as serving one client and reads its own terminal, so
by its code `Enter` answers that the Host Process has no terminal (inference;
the dashboard was not run). Reading the parent's terminal, after checking that
the parent is an OpenCode client, would fix that without a plugin.

## Two terminals on one session

Both panes show the session, so neither is wrong, but the prototype stays put
and names both, as #769 does for two panes on one terminal. Choosing one, such
as a pane already in the dashboard's tmux session, would also satisfy the rule,
and is what the operator [chose](#decisions).

## Prototype

[`locate.py`](../../scripts/experiments/session-terminal-770/locate.py) goes
from a conversation's id to its client, terminal and pane, and with `--client`
switches that tmux client there.
[`presence/tui.js`](../../scripts/experiments/session-terminal-770/presence/tui.js)
is the OpenCode plugin. Both are marked as prototypes, and nothing in Dashpot
imports them. In both runs a tmux client attached to a private server was
switched from a stand-in dashboard to three conversations' panes in turn, each
the right one (measured).

## Not measured

- macOS. The checks use `ps` columns macOS also has, but no run was made there.
- A Codex sub-agent's view, `/side` and voice mode. By source the title item is
  the displayed thread's id, so a root whose sub-agent is on screen would be
  refused.
- Codex installed by npm, whose client runs under a Node launcher.
- A nested tmux, a terminal over SSH, and tmux with `allow-set-title` off. By
  design a pane whose foreground process is not the client is refused.
- Codex against a real login or model, and `codex --remote` to another host.
- OpenCode's `--server <url>` and the desktop app.
- The plugin beside other TUI plugins, and across an OpenCode upgrade.

## Reproduce

The runs need Node 24 with `node:sqlite`, Python 3.13, tmux, `script`, `ss` and
the pinned binaries. Run each detached, from outside any harness, so that its
refusal check passes:

```bash
setsid -f sh -c 'node scripts/experiments/codex-770/run.mjs ~/.codex/packages/standalone/releases/0.180.0-x86_64-unknown-linux-musl/bin/codex > codex.log 2>&1'
setsid -f sh -c 'node scripts/experiments/opencode-770/run.mjs ~/.opencode/bin/opencode > opencode.log 2>&1'
node scripts/experiments/codex-770/verify.mjs /var/tmp/dashpot-codex-770-SUFFIX/trace.jsonl
node scripts/experiments/opencode-770/verify.mjs /var/tmp/dashpot-opencode-770-SUFFIX/trace.jsonl
```

Each prints its fixture root and takes two to three minutes. Every harness
process runs in a pane of a tmux server whose socket is inside the fixture,
with its own home, configuration and state directories, a loopback model, the
updaters off and no credentials.

| Evidence | Value |
| --- | --- |
| Codex | `codex-cli 0.180.0`, the musl standalone release, SHA-256 `046cfe6da4cb02263537141873d63f8a7b457062aabc4a47d99a08c37ccec51b` |
| OpenCode | `opencode v2.6.7`, SHA-256 `e92f7128630d206bd32ae5a8e9adfed106b1c97082ffdc591e742ae6a396d34f` |
| Codex trace | [`issue-770-codex-trace.jsonl`](measurements/issue-770-codex-trace.jsonl), 42 records, SHA-256 `71acffc112d0fdef2bac1da3f2c5e69996f750a0e887555cbea39631360cce92` |
| OpenCode trace | [`issue-770-opencode-trace.jsonl`](measurements/issue-770-opencode-trace.jsonl), 27 records, SHA-256 `b244a695770887c2ce60c7ce47e991a5989c73205120164fe916fa55b700f8c6` |

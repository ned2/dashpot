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

Nothing in `src/` changed. The first version of this document recommended the
Codex title with an age check, and a `--standalone` server's parent terminal.
An independent review found that both can name a wrong pane. They were measured
again, and the recommendations below are the corrected ones.
[Decisions](#decisions) says which of the operator's choices, made from the
first version, that reopened.

Each answer is marked:

- **measured**: a retained trace shows it, and its verifier checks it. A table
  cell is measured unless it or the text below the table says otherwise;
- **source**: read from the pinned release's source,
  [`rust-v0.180.0`](https://github.com/openai/codex/tree/rust-v0.180.0) under
  `codex-rs/` or [`v2.6.7`](https://github.com/anomalyco/opencode/tree/v2.6.7)
  under `packages/`;
- **inference**: concluded from those, not observed.

## Recommendation

| Harness | Evidence for `Enter` to use | Who installs it | What `Enter` says without it |
| --- | --- | --- | --- |
| OpenCode, shared service | A record a Dashpot TUI plugin keeps from inside each client: its pid, start time and the session on its screen | `dashpot integrate opencode`, beside the server plugin it already installs | "No OpenCode terminal reports showing this session. If one does, run `dashpot integrate opencode`" |
| OpenCode, `--standalone` | The same record. The private server's parent is rejected | The same | The same |
| Codex, managed daemon | **None for now: leave it unsupported.** The title can name a wrong pane, and no check found in the title, the processes or the daemon closes that | Nobody | What #769 says today: the session's server serves several clients |

**OpenCode.** The record named no wrong pane at any step of the run, on the
shared service or `--standalone`. It trails the screen by up to 250 ms, or by
up to two seconds when a write fails, so an `Enter` within that time of a switch
could still go to the terminal just switched away from (inference).

**Codex.** The title, even with every check the first version recommended,
named a wrong pane after this sequence: stop a client with Ctrl-Z, start a
second one in the same terminal, have it killed, and bring the first back. By
the Issue's rule that rejects it. One thing closed it as it was run here,
[a tmux hook](#a-tmux-hook-that-records-the-writer) that records which client
wrote each title, but the person would have to add it to their tmux
configuration as well as the title setting to Codex's. If Codex is wanted
before upstream support, that is the route measured here that comes closest to
the rule. It does not meet it: the [agents overview](#what-the-hook-leaves) is
one exception, and [#776's spike](codex-status-line-terminal-spike.md#the-hooks-race)
has since measured it naming a wrong pane when a client is killed just as its
title changes.

## Decisions

The operator agreed these on 2026-12-28, from the first version. Each
implementation records its own ADR.

- **OpenCode comes first**, for the shared service and `--standalone` alike
  ([#775](https://github.com/ned2/dashpot/issues/775)). This stands, with the
  plugin's record for both. Dashpot has since shipped it
  ([ADR 0220](../adr/0220-find-an-opencode-sessions-pane-by-a-record-its-terminal-client-keeps.md)).
- **Codex is a separate opt-in**, with the title setting and the age check, and
  a terminal whose agents overview covers the conversation is accepted. **This
  is open again**, since those checks can name a wrong pane:
  [#776](https://github.com/ned2/dashpot/issues/776) asks the operator whether
  to leave Codex unsupported or to require the tmux hook too.
- **When several terminals show one session**, `Enter` picks the one already in
  the dashboard's tmux session, and otherwise stays put and names them all. The
  prototype always stays put.

## Codex

### Candidates

| Candidate | One terminal | Two, different conversations | Two, same conversation | Switches conversation | Closed | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| Title with the default items | No id | No id | No id | No id | No id | Rejected: holds a conversation's name, not its id |
| Title ending in `thread-id` | Right | Right | Both panes | Follows `/new`, `/resume` and the agents overview | Cleared by `/exit`; **left behind** by a killed client | Rejected on its own |
| The same, checked by age | Right | Right | Refused, both named | Right after `/new`; refused after `/resume` to an older conversation | Refused, but **wrong** when a stopped client comes back after a second one is killed | Rejected |
| The same, checked by a tmux hook | Right | Right | Refused, both named | Right, older conversations too, but for [one resumed after a kill](#what-the-hook-leaves) | Refused, there too | Closest to the rule, but for the agents overview and a [race measured since](codex-status-line-terminal-spike.md#the-hooks-race); needs two settings |
| The client's arguments | None on a plain `codex` | None | Right for `codex resume <id>` | **Stale**: still the first id | Gone with the process | Rejected. `codex fork <id>` names a conversation it does not show (source) |
| The client's open files | No id | No id | No id | No id | Gone | Rejected: the daemon holds the conversations' files |
| The client's text log | No id | No id | No id | No id | Outlives the client | Rejected |
| The log database | No client's rows | No client's rows | No client's rows | No client's rows | No client's rows | Rejected: no row carries a client's pid |
| The client's socket to the daemon | One connection | One each | One each | Unchanged | Gone | Rejected: says that a client is attached, not to what |
| The app-server protocol | No client | No client | No client | No client | No client | Rejected: `thread/loaded/list`, `thread/read` and `server/diagnostics` name no client |
| `TMUX_PANE` in a hook | The daemon's | The daemon's | The daemon's | The daemon's | The daemon's | Rejected by the Issue: the environment of whichever terminal started the daemon |

The last row is the Issue's own finding, not measured here. The protocol was
asked at every step of the run. By source, the rest of the generated protocol
schema has no method that reports a thread's clients either:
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
  no restart, and a client already running keeps its old title when only the
  file changes (measured).
- **A name cannot imitate it.** A conversation renamed to another's cut id put
  that text in the middle of its title. Only the last ` | ` part counts, so the
  setting must put `thread-id` last (measured).
- **`/title` turns it on without a restart.** `/title activity thread-name
  project-name thread-id` typed in a running client changed that client's title
  at once (measured). Typed like that it lasts for that client only (source,
  `tui/src/chatwidget/status_surface_commands.rs`); the picker a bare `/title`
  opens saves its choice (source, `tui/src/app/event_dispatch.rs`).
- **A client that exits clears its title.** One ended by SIGKILL or SIGTERM
  leaves it on the pane (measured).
- **A client does not repeat itself.** It remembers the last title it wrote and
  writes only a different one, and coming back from Ctrl-Z does not reset that
  (source, `tui/src/chatwidget/status_surfaces.rs`, `tui/src/tui/job_control.rs`).
  So a client brought back in front leaves another's title in place until its
  own next changes.

### Where the title alone goes wrong

| Situation | What the pane shows | What the title says |
| --- | --- | --- |
| A client is killed and `codex resume` opens its picker in the same terminal | The picker | The killed client's conversation, until one is picked |
| A client is killed and the next one there has `terminal_title = []` | A new conversation | The killed client's conversation, until something else writes a title: not the new client's prompts, nor its exit |
| A client is stopped, a second one starts a conversation there and is stopped or killed, and `fg` brings the first back | The first client's conversation | The second one's: still so 20 seconds later, until the first was prompted again |
| A client is killed or suspended | The shell | The client's conversation |
| The agents overview is open | The overview, from which Esc goes back | The conversation it was opened from |

### Why the age check is not enough

The first version of this document recommended these checks:

1. The title's last part is the cut id, on exactly one pane.
2. A Codex client is in the foreground of that pane's terminal.
3. No *earlier* client can have left the title. A UUIDv7 holds its creation
   time, so a thread younger than the client was not named there before the
   client started. Otherwise the client's arguments must be
   `codex resume <id>`.

They refuse the picker, the empty title and the shell. They also refuse a
conversation older than its client that the person reached by the picker
(measured), or by `/resume`, `codex resume --last` or the overview (inference:
the same rule applies).

They fail on the third row above, because a *later* client can have left the
title too, and its thread is younger than both clients:

- **The second client is only stopped.** Refusing a terminal with two Codex
  clients closes this. It also refuses the second client while that is in front
  and right (in the trace, not checked by its verifier).
- **The second client was killed.** The title named the first client's pane for
  the killed one's conversation (measured). This spike found nothing left on
  the machine that tells this from a right answer: one Codex client is on the
  terminal, in front, and older than the thread in its title. The daemon does
  not help: it still listed the killed client's conversation as loaded 20
  seconds later (measured), and does not say who is subscribed to it.

The checks have two smaller holes of the same kind, not run: a client killed
within about two seconds of creating its thread and replaced at once, since
`ps` gives whole seconds, and a `codex resume <id>` client brought back to a
title that names `<id>` after it has switched away.

### A tmux hook that records the writer

tmux runs `pane-title-changed` when a program changes a title.
[`title-writer.sh`](../../scripts/experiments/session-terminal-770/title-writer.sh)
sets a hook that records, in a pane option, the id the title now ends with and
the pid and start time of the terminal's foreground process. The reader then
asks for one thing in place of the age check: that the client in front is the
process that wrote this id.

It refused every leftover in the table above but the overview, including the
killed second client, and it found the older conversation opened from the picker
that the age check refuses (measured). A title written before the hook was set,
or a recording that failed, names no writer and so no pane.

It costs a second setting, in the person's `tmux.conf`, which changes their tmux
server and runs a short shell command each time the id in a title changes. The
hook reads the foreground process just after the title is written, so a client
replaced within those milliseconds would be recorded as the writer (inference
here, and [measured since](codex-status-line-terminal-spike.md#the-hooks-race)).
A title is untrusted text, so the hook passes one to the shell only when it is
made of hexadecimal digits, `-` and a final `...`.

#### What the hook leaves

**A right pane refused.** When a client is killed and `codex resume <id>`
reopens the same conversation in that terminal, the title's end does not change,
so the hook records no new writer and the pane is refused until it does. This
was seen with stand-in processes on a private tmux server, not with Codex, which
might write another title first as it starts.

**The agents overview.** The client in front did write the title, but its screen
shows the overview, not the conversation; it is the right terminal and not the
right view. By source the title is not refreshed while any other view has the
focus, so voice mode, for one, may do the same.

### What upstream support would change this

Either of these would make Codex supportable without the hook: a method listing
a thread's subscribed connections with each client's pid, or a title item
holding the client's own pid. A client that wrote its title, or cleared it when
it has none, each time it starts and each time it returns to the foreground
would close the measured cases too.

By source, Codex already reports its pid and the thread it shows to some
terminals, since 0.176.0: an `OSC 7577` sequence that lets a terminal offer to
resume the conversation (`tui/src/app/terminal_resume.rs`). It sends it only to a
terminal it is directly in, on the same machine, that passed it a token. Inside
tmux it sends nothing (`tui/src/terminal_capabilities.rs`).

### The status line

This spike did not consider Codex's status line, which can show the whole thread
id and which other tools read from tmux. The
[status line spike](codex-status-line-terminal-spike.md) for
[#776](https://github.com/ned2/dashpot/issues/776) measures it, and also runs
the hook's race.

## OpenCode

### Candidates

| Candidate | One terminal | Two, different sessions | Two, same session | Switches session | Closed | Verdict |
| --- | --- | --- | --- | --- | --- | --- |
| A TUI plugin's record of its client's route | Right | Right | Refused, both named | Follows `/new`, the session list and the home screen | Removed on exit, SIGTERM and a closed pane; a killed client's names no live process | **Recommended** |
| The plugin API's tab list | Right | **Both sessions in both** | Both sessions in both | Every session opened | Keeps closed clients' tabs | Rejected: the strip is shared by every terminal |
| A `--standalone` server's parent | Right | Right | Not run | **Wrong**: still the client, whatever it shows | None: the server ends with its client | Rejected |
| Title `OC \| <session title>` | A title | **Same title twice** | Same title | Follows | Cleared on exit and SIGTERM; left by a killed client | Rejected: titles are not unique |
| The client's arguments | Right for `--session <id>` | Right | Right | **Stale** | Gone | Rejected |
| The client's connections to the service | Many | Many | Many | Many | Gone | Rejected: say that a client is attached, not to what |
| The service's API | No client | No client | No client | No client | No client | Rejected: of 174 routes, none lists a session's clients |

The API was measured by the answers to four session routes at every step, and
by the route names in the service's own OpenAPI document. By source,
`/api/session/{id}/view` records that a session was viewed, without saying by
whom.

### The plugin

A TUI plugin runs in the client's own process, and `ui.router.current()` is
that client's route. The prototype looks at the route every 250 ms. When it has
changed, it writes `{pid, startedAt, sessionID, rootID}` to a file per client;
when it has not, it touches the file. It removes the file when the client
closes. The reader takes a record only when it was touched in the last two
seconds, and `ps` shows that pid with that start time in the foreground of a
pane's terminal.

- **A running client loads it.** With the plugin added to
  `<config>/plugins/<name>/tui.js` while a client and the service ran, the same
  client published within eight seconds (measured).
- **A killed client's record is ignored**, as is a record whose pid now belongs
  to another process (measured).
- **A stopped client brought back is right.** After the sequence that breaks
  Codex's title, the first client's own record named its session (measured).
- **A failed write cannot leave a wrong record.** When a changed route could
  not be written, the plugin removed the old record. When the directory was
  unwritable, so that removing failed too, the old record stayed and still named
  a live client in front, and only its age refused it. Both recovered once
  writing worked (measured).
- **A child session's view** publishes the child and its root, so the root's
  Agent Session is found while the person looks at a Sub-agent (measured).
- **"One client can have several conversations open"**, the Issue's question:
  only the one on screen counts. The tab strip cannot say more, since OpenCode
  keeps it in one file for all terminals; a `--standalone` client's session
  appeared in a shared-service client's tabs too (measured). This matters to
  [#473](https://github.com/ned2/dashpot/issues/473): a tab is not evidence
  that a client is open.

An implementation must:

- treat a record as good only while it is fresh, and refresh it only after the
  current route has been written. Removing a record on failure narrows the
  window but is not enough, since the removal can fail as well;
- refuse a record dated in the future, which a clock set back would otherwise
  keep fresh. The prototype does not;
- never let a failure reach the client: an exception in the plugin's timer is
  thrown inside OpenCode;
- publish to Dashpot's state directory, record the PID namespace as hook records
  do, and clear dead clients' records.

A client that is too busy to refresh its record in time is refused, which is the
safe side. `integrate`
would own a second file: the server plugin is a single `dashpot.js`, and a TUI
plugin is discovered only in a directory (source, `tui/src/plugin/discovery.ts`).

### A `--standalone` client's private server

Its private server, `opencode serve --stdio --port 0`, has **no terminal**
(measured). #769 treats such a server as serving one client and reads its own
terminal, so by its code `Enter` answers that the Host Process has no terminal
(inference; the dashboard was not run).

The server is a direct child of the client, whose terminal is the pane's, so the
parent looks like the missing link. It is not evidence of what is on screen:

| Situation | The server's parent | The plugin's record |
| --- | --- | --- |
| One client; two clients | Right | Right |
| The client goes to the home screen | **Wrong**: still its pane | None |
| The client starts another session | **Wrong**: its pane, for the session it left | None for the session left; its pane for the new one |
| The client exits or is killed | None: the server ends too | None |

All are measured. The same private server was still the client's child after
the switch, so serving one client does not mean serving one session. The record should serve `--standalone`
too, and until the plugin exists the answer there should stay a refusal.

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
is the OpenCode plugin, and
[`title-writer.sh`](../../scripts/experiments/session-terminal-770/title-writer.sh)
sets the tmux hook. All are marked as prototypes, and nothing in Dashpot uses
them. For Codex `locate.py` applies the age check by default, `--writer` applies
the hook's record and `--trust-title` neither, so that a run compares them. It
tells a client from Codex's other commands by the first word that is not an
option; `ps` does not show quoting, so a prompt that begins with a command's
name, such as `codex "review this"`, is refused (by design; not run). In both runs a tmux client attached to a private server was
switched from a stand-in dashboard to three conversations' panes in turn, each
the right one (measured).

## Not measured

- macOS. The checks use `ps` columns macOS also has, but no run was made there.
- A shell that sets its own title at each prompt. It would replace a leftover
  (inference), but Dashpot could not know that a person's shell does.
- A Codex sub-agent's view, `/side` and voice mode. By source the title item is
  the displayed thread's id, so a root whose sub-agent is on screen would be
  refused.
- Codex installed by npm, whose client runs under a Node launcher.
- A nested tmux, a terminal over SSH, and tmux with `allow-set-title` off. By
  design a pane whose foreground process is not the client is refused.
- Codex against a real login or model, and `codex --remote` to another host.
- OpenCode's `--server <url>` and the desktop app.
- How the plugin's four touches a second or the tmux hook weigh on a slow or
  networked file system, or on a busy tmux server.
- The plugin beside other TUI plugins, and across an OpenCode upgrade.

## Reproduce

The runs need Node with `node:sqlite` (the retained ones used v26.14.0), Python 3.13, tmux, `script`, `ss` and
the pinned binaries. Run each detached, from outside any harness, so that its
refusal check passes:

```bash
setsid -f sh -c 'node scripts/experiments/codex-770/run.mjs ~/.codex/packages/standalone/releases/0.180.0-x86_64-unknown-linux-musl/bin/codex > codex.log 2>&1'
setsid -f sh -c 'node scripts/experiments/opencode-770/run.mjs ~/.opencode/bin/opencode > opencode.log 2>&1'
node scripts/experiments/codex-770/verify.mjs /var/tmp/dashpot-codex-770-SUFFIX/trace.jsonl
node scripts/experiments/opencode-770/verify.mjs /var/tmp/dashpot-opencode-770-SUFFIX/trace.jsonl
```

Each prints its fixture root and takes three to seven minutes. Every harness
process runs in a pane of a tmux server whose socket is inside the fixture,
with its own home, configuration and state directories, a loopback model, the
updaters off and no credentials.

| Evidence | Value |
| --- | --- |
| Codex | `codex-cli 0.180.0`, the musl standalone release, SHA-256 `046cfe6da4cb02263537141873d63f8a7b457062aabc4a47d99a08c37ccec51b` |
| OpenCode | `opencode v2.6.7`, SHA-256 `e92f7128630d206bd32ae5a8e9adfed106b1c97082ffdc591e742ae6a396d34f` |
| Codex trace | [`issue-770-codex-trace.jsonl`](measurements/issue-770-codex-trace.jsonl), 69 records, SHA-256 `3f4335595abe3a7dcd56f38a2dbed182cbeedd33cfafb97f9bee89905eb57a82` |
| OpenCode trace | [`issue-770-opencode-trace.jsonl`](measurements/issue-770-opencode-trace.jsonl), 39 records, SHA-256 `d6563b3030b59372b49803e3a2660e7d0ef3f8b00c89e742cf87a90b15c05c5c` |

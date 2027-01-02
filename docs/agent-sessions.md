---
status: living
date: 2027-01-02
---

# Agent sessions

How Dashpot observes a coding-agent session, and how a session declares
the Issue it is working on. Agents working in this repository should read
[AGENTS.md](../AGENTS.md) first: it states the lifecycle rules that apply
here, and this document explains the commands behind them.

## Agent session observation

Installing Dashpot provides the no-stdout `dashpot-codex-hook` and
`dashpot-claude-code-hook` publishers, and the `dashpot-opencode-hook`
helper that OpenCode's managed plugin runs, which prints the one-line
acknowledgment the plugin reads
([OpenCode hosting modes](#opencode-hosting-modes)). Nothing is installed
into a harness automatically; register the lifecycle hooks once per user with:

```bash
dashpot integrate codex                 # hooks plus the bundled skills in ~/.agents/skills/
dashpot integrate claude-code           # hooks plus the bundled skills in ~/.claude/skills/
dashpot integrate opencode              # the managed plugins, the dashpot-worker agent and skills in OpenCode's config
dashpot integrate --installed           # refresh every harness already integrated
dashpot integrate <harness> --status    # diagnose hooks, skills, records, identity
dashpot integrate <harness> --remove    # remove Dashpot's hooks and managed skills
```

Installation performs a surgical merge of the harness's user-level hook file:
existing hooks and unrelated settings are preserved, the registered command is
the absolute path of this environment's publisher (so hook and observer
versions stay in lock-step), and rerunning `integrate` is idempotent and
repairs stale paths. Because that path must outlive the Issue work it
observes, run `integrate` from the Repository's main working tree or an
installed tool environment: a publisher inside a linked Worktree's `.venv`
disappears with the Worktree, so `integrate` refuses to bind one and
`--status` warns about an existing binding while the file still exists.
The same command installs every agent skill Dashpot bundles, among them the
model-invoked `dashpot-issue-work` skill and the user-invoked
`dashpot-execute-issues` skill, from that installed version. Each
copy is Dashpot's to manage only while its `SKILL.md` carries that skill's own
marker. Removal deletes only the Dashpot handlers, Dashpot's record of their
events, and the files of each managed skill; a different skill at the same path is reported and left
untouched, and installation is refused while one is there. If Codex hooks are also
defined inline in `~/.codex/config.toml`, Dashpot leaves that file alone and
points out that Codex merges both layers.
[`examples/codex-hooks.json`](../examples/codex-hooks.json) shows the equivalent
manual Codex configuration.

The hooks report session lifecycle: which agent sessions are alive at a
worktree and whether they are running or waiting. One of Claude Code's also
[refuses a command](#a-claude-code-sub-agents-work-commands). Codex registers
`SessionStart`, `UserPromptSubmit`, `Stop`, `Interrupt`, `SubagentStart`,
`SubagentStop`, `PostModelRequest`, and `SessionEnd`, plus `PostToolUse`
matched to its `collaborationfollowup_task` and `multi_agent_v1send_input` tools alone, so
a sub-agent's follow-up turn, which publishes no `SubagentStart`, is listed
from the accepted call that starts it — one hook invocation per follow-up
([ADR 0161](adr/0161-observe-a-codex-sub-agents-follow-up-turn-from-the-call-that-starts-it.md));
Claude Code the same set but for `PostModelRequest`, and
`StopFailure`, plus `PostToolUse` matched to its `EnterWorktree` and
`ExitWorktree` tools alone, so a session that moves to another Worktree, or
back, is placed there as soon as it arrives — one hook invocation per
relocation, never per tool call
([ADR 0009](adr/0009-hold-one-agent-run-per-session-across-worktrees.md)),
and `PreToolUse` matched to `Bash` calls that name `dashpot work`, which
records nothing.
Claude Code publishes `Interrupt` or `StopFailure`, not `Stop`, for a turn
that an interrupt or an API error ends
([ADR 0162](adr/0162-end-a-claude-code-turn-cut-short-only-when-it-is-the-one-running.md)).
It does not wait for that hook, so the event can arrive after the session has
gone on to another turn, conversation or Worktree, or has resumed the
sub-agent that failed. An event Dashpot can tell is late changes nothing
([ADR 0192](adr/0192-ignore-a-cut-short-turns-end-once-its-session-has-moved-on.md)).
A Codex turn that a goal starts publishes no `UserPromptSubmit`, so
`PostModelRequest`, which Codex runs after each of its requests to the model,
tells Dashpot that the turn is at work. A run that changes nothing exits
within some tens of milliseconds and is not in the Event Log
([ADR 0226](adr/0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md)).
A session whose main turn has stopped stays running while a sub-agent it
delegated to is still working, since sub-agents share the session's Agent Run
([ADR 0016](adr/0016-hold-a-session-running-while-its-sub-agents-work.md)).
A hook event carrying `agent_id` is a sub-agent's, not its session's: it is
recorded with the parent's freshest record and that record's location, and
it never places, binds, ends or moves the parent
([ADR 0067](adr/0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)).
An installation made before Codex sub-agents were subscribed reports
`SubagentStart` and `SubagentStop` missing until `dashpot integrate codex`
runs again, and one made before Claude Code's `Interrupt` and `StopFailure`
were subscribed reports those missing until `dashpot integrate claude-code`
does. One made before the `PreToolUse` hook refuses no command until that
runs again. One made before `PostModelRequest` was subscribed shows a goal turn as
waiting until `dashpot integrate codex` runs again and the new hook is
[approved](installation.md#approve-codexs-hooks).
A session that has not
declared an Issue is not listed as Work; it is listed in the Sessions pane
with `no active Issue work` until it opts in with `dashpot work start`. Codex
and Claude Code sessions are observed side by side with distinct identities,
and both may work on the same Issue as separate Agent Runs. One user-level
installation per harness covers every configured repository, including linked
worktrees: each
observation is routed to the checkout the session runs in, landing in that
worktree's ignored `.dashpot/state/sessions/`. Sessions outside any
Dashpot-configured checkout fall back to the platform's normal
application-state location; set `DASHPOT_STATE_DIR` to override that fallback.
A record keeps none of a Host Process's arguments, only whether the process is
the managed Codex daemon
([ADR 0239](adr/0239-keep-only-whether-a-host-process-is-the-managed-daemon-of-its-command-line.md)).
[Never put a secret there](installation.md#keep-secrets-off-the-command-line)
all the same: `ps` shows it.

### Agent Sessions and Worktree Cleanup

Cleanup refuses to remove a Worktree where an Agent Session's freshest
current hook record places it
([ADR 0019](adr/0019-remove-branches-and-worktrees-on-explicit-confirmation.md)).
A record is current while its session is live there or its liveness is
unknown, and no fresher ended or gone record supersedes it, as one does
unless the two name different Host Processes, or it names none and the other
names one
([ADR 0225](adr/0225-keep-a-sub-agent-whose-host-process-is-recorded-unreadably-listed-as-unknown.md)). The dashboard, Cleanup, the
`work` commands and claim validation all place a session by that one record,
and of two stamped alike by the first read
([ADR 0134](adr/0134-place-a-session-by-its-freshest-current-hook-record.md)).
This check is separate from the Agent Run, so it holds after `work stop`, and
an idle (`waiting`) session blocks as a running one does. The `agent-session`
blocker in `dashpot worktree check`, the Cleanup preview, and the refusal of
`dashpot worktree remove` names the session, says it is live here or that
its liveness is unknown, and gives its harness's way out of the Worktree:

| Harness | Move the session out | Or end it |
| --- | --- | --- |
| Claude Code | A session `EnterWorktree` brought here runs `ExitWorktree` with `action: keep`, which still works after the session is resumed here. One whose shell came by `cd` changes back to the checkout it started in; its next hook then places it there, leaving any Agent Run behind ([ADR 0074](adr/0074-carry-a-claude-code-run-only-on-its-worktree-tools.md)). A session started in this Worktree has neither: `ExitWorktree` is a no-op there and a `cd` out of its project is reset, so it is ended, or moved by `EnterWorktree` to a sibling linked Worktree ([measured at 2.1.286](agent-harness-server-client-reference.md#worktree-tools-between-issue-worktrees-at-21286)) | End the session |
| Codex | Once its client exits, `codex resume <id> -C <worktree>` resumes it elsewhere; a session holding an Agent Run first declares the move with `dashpot work relocate <worktree>` ([ADR 0029](adr/0029-preserve-agent-runs-through-declared-codex-relocation.md)). The model cannot move its own session; `-C` moves the session and `/cd` forks it, but neither moves the client process, so a client whose terminal started inside the Worktree holds the [`process` blocker](#processes-inside-a-worktree) until it exits ([departure spike](spikes/codex-root-session-departure-spike.md)) | End its client. A daemon-hosted thread stays loaded, and keeps the Worktree, until the daemon unloads it about 60 s after its last client leaves ([Codex hosting modes](#codex-hosting-modes)) |
| OpenCode | Move it to another location in OpenCode; within the Repository a bound Agent Run moves with it ([ADR 0090](adr/0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md#moves)) | Delete it with `opencode session delete <id>`, or stop the OpenCode server it runs in, with `opencode service stop` or by quitting its `--standalone` client, which orphans every Agent Run on that server; quitting a client of the shared service leaves it running ([OpenCode hosting modes](#opencode-hosting-modes)) |

When the liveness is unknown because the Host Process could not be observed,
the blocker says how to verify it and names
`env LC_ALL=C TZ=UTC ps -p <pid> -o lstart=,args=` as the command that does:
Dashpot records a start time as `ps` renders it in the C locale and UTC, so
the command prints it the same way. An OpenCode session whose server is
observed and runs, but has no live Dashpot plugin instance, is told so
instead, with no command.
Inside a sandbox's process namespace (`isolated-namespace`) Dashpot cannot
see host processes, so checking again from a shell outside any sandbox
settles it, and a gone process then no longer blocks. When the probe itself
failed, the blocker gives its reason with the pid and the recorded start
time in UTC, which tells the session's process from a later one at the
same pid. A
record that names no Host Process cannot be verified, and blocks until its
session publishes its end; a session that already ended without one is
resumed and ended again. The
[`sub-agent` blocker](#sub-agents-and-worktree-cleanup) ends with the same
harness wording for ending its session.

Cleanup never moves or ends a session itself; moving it as part of a confirmed
removal is [#148](https://github.com/ned2/dashpot/issues/148). Each harness's
way out is one entry in `SESSION_EXITS` in
`src/dashpot/sessions/session_exits.py`, beside its resume command. A
harness without an entry is told to move the session out with its harness's
own tool or end it, and is offered no resume command.

### A store that cannot be listed

Cleanup reads the Work Store of the Worktree and the hook store of each
Worktree of its Repository, with the machine's global one. A store that does
not exist, or is empty, holds no record. One that exists and whose records
cannot be listed or reached, as when its permissions were changed, may hold
any, so Cleanup refuses the removal
([ADR 0282](adr/0282-refuse-a-worktree-removal-while-a-store-it-reads-cannot-be-listed.md)):

| Blocker | The store | What it holds back |
| --- | --- | --- |
| `work-store` | The Worktree's own Work Store, or a record in it that cannot be read | That Worktree |
| `hook-store` | The hook store of any Worktree of the Repository | Every linked Worktree of the Repository |
| `hook-store` | The global hook store | Every linked Worktree on the machine |

The blocker names the store and the reason. To repair it, give your user read,
write and search permission on the directory (`chmod u+rwx <store>`), and
search permission on each directory above it. If something other than a
directory stands there, move it away. Nothing lifts the blocker meanwhile, the
[Sub-agent Override](#the-sub-agent-override) included.

The dashboard goes on showing what it can read, with the Diagnostic
`work-store-unlistable` or `agent-session-store-unlistable`. `dashpot work
show` names the store too. A `work` command that changes a run is refused
while a Work Store it reads for that run cannot be listed. An unlistable hook
store refuses one only where no record elsewhere shows that the session runs,
and a hook moves no Agent Run to another Worktree meanwhile. An unlistable Work Store hides the Worker Assignments in
it, so the offer to remove another Worktree says that a
[warning of a Worker](#an-assigned-worker-that-is-not-listed) may be missing.

### Sub-agents and Worktree Cleanup

Cleanup refuses to remove a Worktree when an Agent Session is there, when
an Agent Run is recorded there, or when its Work Store cannot be read
([ADR 0019](adr/0019-remove-branches-and-worktrees-on-explicit-confirmation.md)).
A sub-agent is none of these. A Claude Code sub-agent's hooks carry its
parent session's identity and the parent's `cwd`, even when its shell has run
`cd` into an Issue Worktree
([measured on 2.1.285](agent-harness-server-client-reference.md#sub-agent-hooks-and-location-at-21285)),
and a Codex sub-agent thread's carry its root thread's identity; Dashpot
records either at its parent's location, and neither holds an Agent Run of
its own. Dashpot knows a session's sub-agents are live but cannot tell which
Worktree any of them works in.

While any live Agent Session in the Repository has a sub-agent
working, removal of every Worktree of that Repository is blocked
([ADR 0066](adr/0066-block-worktree-removal-while-a-sub-agent-is-working.md)).
A session whose liveness is unknown counts as live here. The session is in
the Repository when a hook record places it at one of the Repository's
Worktrees; a session that moved between Worktrees has a record in each, and
its sub-agents are those any of them holds. The `sub-agent` blocker appears
in `dashpot worktree check`, the Cleanup preview, and
`dashpot worktree remove`, and again on confirmation. For a person, a
[Finished Worktree](#a-finished-worktree) is offered with a warning instead. It
[explains itself by its session](#what-a-sub-agent-blocker-says), says that
Dashpot cannot tell where a sub-agent works, and says to wait for it to
finish. It also says that a sub-agent stays listed until its harness reports
that it stopped, which one that was stopped or interrupted may never do, so if none
is still working, there is a way out, which depends on the process that runs it
([below](#what-a-sub-agent-blocker-says)). For Codex it names one that failed
too. A Codex child interrupted through its own thread reports no stop
([#374](https://github.com/ned2/dashpot/issues/374)), nor does one that an API
error ends, which was read from Codex's source and not measured
([#394](https://github.com/ned2/dashpot/issues/394)). Neither does a Claude
Code sub-agent that its session stops with `TaskStop`, or that a headless
SDK interrupt kills ([#419](https://github.com/ned2/dashpot/issues/419)).
One that fails and is resumed within the same turn can be missing while it
works, when the hook reporting its failure is slow
([ADR 0192](adr/0192-ignore-a-cut-short-turns-end-once-its-session-has-moved-on.md)).
A Claude Code sub-agent that ends its turn to wait on background work of its
own reports a stop too, so it is not listed until it resumes
([ADR 0188](adr/0188-leave-a-claude-code-sub-agent-unlisted-while-it-waits-on-its-own-background-work.md)). The blocker
says so. Meanwhile only a command it left running inside a Worktree blocks
that Worktree, as a [`process`](#processes-inside-a-worktree).
The blocker clears when the last sub-agent's `SubagentStop` arrives, or the
`StopFailure` a Claude Code sub-agent publishes when an API error ends it
([ADR 0162](adr/0162-end-a-claude-code-turn-cut-short-only-when-it-is-the-one-running.md)), or when
the session's process is gone, save a
sub-agent another, live Host Process runs (below). A sub-agent
dispatched before its session entered another Worktree is listed both in
the record left behind and in the record the session moved to, and holds
the block while it works. Its `SubagentStop` removes it from both: the
stop also reaches each live record of the same session and Host Process in
the Repository's stores, and changes only that record's list, so the
record left behind never places the session there again
([ADR 0102](adr/0102-clear-a-stopped-sub-agent-from-the-records-a-moved-session-left-behind.md)).
A record left in another Repository's store is out of the stop's reach:
once the session has left the Repository, the record it left there holds
the block until that Worktree records the session's end or the session's
process exits. An OpenCode root moved to another Project is the exception.
The record it leaves names where it went, so it blocks nothing in the
Project it left, and the move takes along the sub-agents its own Host
Process runs: it begins the root's record in the new Project's store
listing them, and the record left behind stops listing them. They block
the Project the root is in now until their stop, which reaches them there
([ADR 0109](adr/0109-move-an-opencode-roots-working-sub-agents-with-it-to-another-project.md)).
A session at the Worktree itself is reported as that Worktree's
`agent-session` occupant instead.

A session's end does not clear its sub-agents
([ADR 0095](adr/0095-keep-an-ended-sessions-sub-agents-listed-until-they-stop.md)).
A `SessionEnd` while the session lists live sub-agents ends the session and
its Agent Run as before, but keeps an ended hook record listing those
sub-agents, and that record holds the block while the session's process is
live or its liveness unknown. Each `SubagentStop` from that process removes
its agent, and the record goes with the last one, or at the next observation
where it names no process
([ADR 0230](adr/0230-keep-a-sub-agent-of-another-live-host-process-through-its-sessions-move-end-and-supersession.md)); any other event of a
sub-agent neither revives the session nor lists it as waiting. A
`SessionStart` of the session on the same process, at the same Worktree,
carries the list into the new incarnation; at another Worktree the kept
record stays, and each `SubagentStop` still reaches it. An event of the
session from another process replaces the kept record, keeping only the
sub-agents of a process still running (below).
A `SessionStart` of a live session from the process its record names carries
the list the same way
([ADR 0097](adr/0097-carry-a-live-sessions-sub-agents-through-its-own-session-start.md)):
Claude Code and Codex publish one when they compact a session, and its
sub-agents keep working across it. One that names no process starts with
no sub-agents, save those whose Host Process the record names apart from the
session's own, or names unreadably (below).

A sub-agent belongs to the Host Process that runs it, and stays listed while
that process lives, whichever process the session's own events come from
([ADR 0107](adr/0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md)).
OpenCode's `--standalone` client can resume a root whose child the shared
service runs, and the client's private server then publishes the root's
events. An event of the session from another process keeps each sub-agent
the record lists: one the event's own process runs as the record's own, and
one another process runs, tagged with that process in the record's
`subagentProcesses`, unless the publisher found that process gone.
So a `SessionStart` from another process starts with the sub-agents of a
process still running, and with none of a process that is gone, such as the
one a `claude --resume` replaced. The tagged sub-agent holds the session
running and the `sub-agent` blocker as any listed one does, until its
`SubagentStop`, which its own process publishes and which also clears it from
the session's other records that list it under that process. When that
process exits without a stop, the sub-agent stops counting at once: the
session reads waiting unless its own turn runs, and the blocker goes. A
record whose own process is gone while it still lists such a sub-agent is
kept, with no Agent Run or Sessions pane row of its own, until that
sub-agent's process is gone too, and holds the blocker meanwhile, reading
`its process gone`. An ended record that keeps one reads
`ended by one process, unknown whether another still runs it`. Where a fresher or older
record says that another Host Process may still run the session, the blocker and
`dashpot work show` describe the session there instead. The same
sub-agent stays listed when its session moves onto the record that lists it,
when it ends with a `SessionEnd` that names no process, and when that record is
superseded by a fresher ended or gone one
([ADR 0230](adr/0230-keep-a-sub-agent-of-another-live-host-process-through-its-sessions-move-end-and-supersession.md)).
A superseded record lists nothing else, and neither it nor the record that
superseded it shows a session: observation keeps both until the sub-agent
stops, is forgotten or its process is gone, then prunes both. A Codex terminal
does not take a daemon-hosted thread on this way: a plain `codex resume` attaches to the daemon, whose process
publishes its hooks, and `codex --no-daemon resume` of a thread the daemon
holds publishes nothing while it is open
([#460 spike](spikes/second-host-process-resume-spike.md)).

A compaction's `SessionStart` also keeps the session's turn state
([ADR 0100](adr/0100-keep-a-compacted-sessions-turn-state.md)). Every other
`SessionStart` begins no turn and records the session waiting, so only the
sub-agents it lists hold it running
([ADR 0106](adr/0106-record-a-session-waiting-after-a-session-start-that-begins-no-turn.md)).
A Claude Code Conversation Switch moves the list to the session that runs
its sub-agents
([ADR 0101](adr/0101-move-a-conversation-switchs-sub-agents-to-the-session-that-runs-them.md)).
`/clear`, `/resume` (with an id or through the picker) and `/branch` end the
session with `reason` `clear` or `resume`, then start another session id in
the same process with `source` `clear`, `resume` or `fork`. A working
sub-agent goes on under the new id, and its `SubagentStop` names it. That
`SessionStart` takes over the sub-agents of every ended record of the same
harness and process that ended with a switch `reason`. The new record lists
them first, then the ended record stops listing them, and goes once it lists
none. A Codex `/clear` follows no `SessionEnd`, and a thread a daemon unloads
ends with `reason` `other`, so neither moves a listing. Each `SubagentStop`
also removes its agent from every ended record of its process, whichever
session the record belongs to, so a stop that arrives before the switch's
`SessionStart` still clears it. A `SubagentStop` or `StopFailure` that names the
old session and is stored just after that `SessionStart` does not, so the
sub-agent can stay listed on the session that follows. That session then reads
`running`, and its `sub-agent` blocker holds off Cleanup across the Repository,
until the Host Process exits or a person runs
`dashpot work forget-subagents SESSION_ID --agent AGENT_ID` with the new
session's id. It has not been seen in a real session
([ADR 0192](adr/0192-ignore-a-cut-short-turns-end-once-its-session-has-moved-on.md)).
`/fork` is no switch: it ends no session and
starts its copy in another Host Process, a background session, while a
working sub-agent stays with the session that started it and stops there. Another live session's records are never
changed this way; the stopping session's own records left behind are
(above).
Here the blocker says the session *ended with* its sub-agents listed, and
names the way out for one that was stopped, was interrupted or ended with its
session, or under Codex failed, and may never report: once none is still
working, run `dashpot work forget-subagents SESSION_ID` from a Worktree of the
Repository. That management command drops only the named session's ended
records that list sub-agents, each only if no hook changed it meanwhile, and
touches no live session, Agent Run or Work Store record; `--harness` chooses
between two harnesses' ended sessions that share the id. When it cannot
remove a record, it refuses on one line that names the record, the
sub-agents it had already forgotten and those it had not; run it again once
the cause is fixed.
`dashpot integrate <harness> --status` reports such a record as stale,
naming the sub-agents that keep it and the process it waits for, or the
command that forgets one whose process cannot be read. An ended or gone record
can also be kept because it supersedes an older record of the session that still
lists a sub-agent
([ADR 0230](adr/0230-keep-a-sub-agent-of-another-live-host-process-through-its-sessions-move-end-and-supersession.md)).
The report then says so, and names that sub-agent. Any other ended record is
reported as pruned on the next observation. Where a store or record that could
say which it is was not read, the report says that this is unknown, as it does
for a session of another Repository in the store outside configured Projects.

With `--agent`, the same command forgets only the sub-agents a person names,
and the session need not have ended
([ADR 0207](adr/0207-let-a-person-forget-named-sub-agents-of-any-session.md)):

```bash
dashpot work forget-subagents SESSION_ID --agent AGENT_ID --agent AGENT_ID
```

It is the way out for a sub-agent of a live session that was stopped or
interrupted, or a Codex one that failed, and never reported it, while the
session and its other sub-agents work on. Only a person runs it, having checked
that each one no longer works:
Dashpot cannot tell, and an agent never runs it on its own sub-agents or its
siblings. The blocker's JSON lists the IDs. The command works whether the
session's Host Process is live, unknown or gone, and takes the IDs out of
every record of the session that lists them, those it left at other Worktrees
included. A session that read running only because of them then reads waiting.
Its Agent Run, Issue Binding and Worker Assignments stay as they are. An ID
the session does not list changes nothing and is not refused. A later
`SubagentStart` lists a forgotten sub-agent again, and so does a follow-up
call that starts a Codex sub-agent's next turn.

A forgotten Claude Code Worker that is still assigned no longer blocks, but an
offer to remove its declared Worktree
[warns of it](#an-assigned-worker-that-is-not-listed) until its Lead runs
`work unassign`; the command says so.

#### What a `sub-agent` blocker says

There is one blocker for each session, and it tells the person refused whose
sub-agents hold the Worktree
([#478](https://github.com/ned2/dashpot/issues/478)). On a terminal:

```text
sub-agent: Claude Code session 6f0c… at /repo (live, bound to example/project#470) has 4 sub-agents listed as working:
  - a Worker assigned to example/project#472 and 2 of its sub-agents, declared Worktree: /repo.worktrees/472
  - 1 sub-agent assigned to no Issue
```

- **The session** is named by harness, ID and location, with its Issue
  Binding and whether it is live, of unknown liveness, or gone while another
  Host Process still runs its sub-agent. An ended session is said to have
  *ended with* its sub-agents. While a current record says that some Host
  Process may still run the session, it is described there, as live or of
  unknown liveness, however recently another process left it or published its
  end. A hook store keeps one record of a session, so a second process in the
  same Worktree replaces what was known of the first. Where the second one's
  ended record keeps a sub-agent for the first, or for a process that cannot be
  read, the session reads
  `ended by one process, unknown whether another still runs it`. Where the
  second one is gone without an end, it still reads as gone, and where the first
  ran no sub-agent, as ended.
- **Each listed Worker its Lead assigned** has a line with its assigned
  Issue and its declared Worktree, which is what the
  [Worker Assignment](#worker-assignments) states and never where Dashpot
  saw the Worker. One declared in the Worktree being removed comes first and
  reads `this one`. The line counts the listed sub-agents that descend from
  the Worker
  ([ADR 0209](adr/0209-count-a-workers-own-sub-agents-as-its-issues-activity.md)),
  each under the nearest assigned Worker above it. When the Worker is not
  itself listed, as while it waits on its reviewer, the line reads
  `1 sub-agent of a Worker assigned to example/project#472 that is not itself
  listed`. An assigned Worker with neither itself nor a descendant listed
  blocks nothing and is not shown. An offered removal
  [warns of any Worker not itself listed](#an-assigned-worker-that-is-not-listed),
  with or without such a line.
- **The other listed sub-agents** are counted as assigned to no Issue. An
  assignment ends with its Lead's Agent Run, so once an ended session's run is
  settled its sub-agents are all counted here.
- **Those of unknown parentage** are counted apart beside a Worker, which may
  have started them. Only Claude Code reports what started a sub-agent, so
  every unassigned one of a Codex or OpenCode Lead reads so, and a Claude Code
  one does until its session's next hook event.

A sub-agent's parent only explains the block. Every listed sub-agent blocks
the same, whatever started it.

When some Agent Run may be the session's without Dashpot being able to tell,
a binding it did not find reads as unknown, and a sub-agent without an
assignment as one whose assignment Dashpot could not confirm. That is so
when a Work Store record of the Repository cannot be read, when a run that
names no session was recorded under no Host Process or the session's own,
and when the session's runs at two Worktrees name different Issues.

After the groups come the caveat, the way out, and a pointer to the Sub-agent
Override (below) where the preview does not itself offer it. For a Claude Code
session the way out opens by saying that a sub-agent waiting on background
work of its own is not listed until it resumes. The Cleanup dialog leaves that
sentence to its Details.

The way out follows from the Host Process that runs each listed sub-agent, in
whichever of the session's records lists it, and `dashpot work show` gives the
same one
([ADR 0229](adr/0229-name-a-listed-sub-agents-way-out-by-the-host-process-that-runs-it.md)):

- **The session's own process runs them all**, and it is not the managed Codex
  daemon: end the session.
- **Its end would leave one listed**: end the session, then, once it has ended,
  run `dashpot work forget-subagents`. That is so where the managed daemon
  runs one, whether or not it hosts the session, since it goes on running;
  where another process runs one, which may outlive the session; and where the
  process recorded for one cannot be read, since no process's exit clears it.
  An OpenCode session's end may leave no ended record, so there the command
  alone is named.
- **The session's process is gone**: the exit of the other process that may
  run them, with the command too where that process is the managed daemon.
  Where a process cannot be read, no exit is promised for what it runs, and
  the command is named.
- **The session has ended**: the command. Where the process that runs one of
  them may still run the session, the text says that Dashpot cannot tell,
  instead of calling the session ended, and names the same command.

The command carries `--agent` for each listed sub-agent where some record that
lists one is not an ended record and is not known to become one, since the
plain form reads no other.

The agent IDs are left to the JSON and to the Cleanup dialog's Details. In
the JSON the blocker carries `sessionId`, `harness` and `agents`, and a
`listing` that is `null` on every other blocker:

| Key of `listing` | Value |
| --- | --- |
| `worktree` | The session's own location |
| `liveness` | `live`, `unknown`, `gone` or `ended` |
| `issueId`, `issueReferenceHint` | The session's Issue Binding, or `null` |
| `workers` | Each assigned Worker's `workerId`, `issueId`, `issueReferenceHint` and `declaredWorktree`, whether it is `listed` itself, and as `subAgents` the listed sub-agents under it |
| `unknownParentage` | The listed sub-agents that are no Worker and whose parentage is unknown |
| `runKnown` | `false` when some Agent Run may be the session's without Dashpot being able to tell |
| `managedDaemon` | `true` when the managed Codex daemon is known to host the session, so its end alone does not end the listing |
| `hosts` | Each kind of process that runs a listed sub-agent: `session`, `other-process`, `managed-daemon` (where it does not host the session) or `unreadable` |
| `forgetByName` | `true` when only `work forget-subagents --agent` is sure to reach every record that lists one |
| `mayRunElsewhere` | `true` when one Host Process ended the session, so `liveness` is `ended`, and the one that runs a listed sub-agent may still run it |

The listing explains and does not gate: what blocks is the listed
sub-agents alone, assigned or not, so a new or changed assignment does not
make a preview stale. An assignment to the Worktree itself does keep it from
being [finished](#a-finished-worktree).

#### An assigned Worker that is not listed

A Claude Code Worker waiting on background work of its own is not listed as
working, so it blocks nothing. When its Lead's
[Worker Assignment](#worker-assignments) names the Worktree being removed, the
offer to remove it says so
([ADR 0206](adr/0206-warn-of-an-assigned-worker-not-listed-as-working-beside-the-worktree-it-was-sent-to.md)):

```text
A Worker assigned to example/project#472 was declared to work in this Worktree, and is not listed as working. It may have finished, or may be waiting on background work of its own. Check with its Lead, Claude Code session 6f0c… at /repo, before removing the Worktree.
```

It is a warning, not a blocker, though such an assignment keeps the Worktree
from being [finished](#a-finished-worktree) while any sub-agent is listed. Dashpot cannot tell a waiting Worker from a
finished one, so it shows for both until the Lead runs `work unassign` or its
Agent Run ends. The assignment is what the Lead declared, so the warning
clears no other Worktree, and one that appears or goes after the preview does
not make the preview stale.

It shows in the Cleanup preview, the dashboard's Cleanup dialog,
`dashpot worktree check`, and a dry run or refusal of
`dashpot worktree remove`, wherever the Worktree is offered for removal,
through a Sub-agent Override too. The text report of a `worktree remove` that
succeeds does not mention it, so run one of the others first. While another
blocker holds the Worktree, only the JSON says it. Two Workers of one Lead on
the same Issue give one warning in the text and two entries in the JSON.

It covers Claude Code Workers alone, and not those of an Orphaned Agent Run. In
the JSON of the preview, of `worktree check`, and of the preview a
`worktree remove` report carries, `unlistedWorkers` holds each one's
`workerId`, `issueId` and `issueReferenceHint`, and its Lead's `harness`,
`sessionId` and `leadWorktree`.

The assignment is in the Work Store of the Worktree the Lead works in. When
another Worktree's Work Store, or a record in it, cannot be read, the same
places say that a warning may be missing, and name it:

```text
Cannot list the Work Store at /repo/.dashpot/state/work: Permission denied. A Worker Assignment recorded there may name this Worktree, so a warning of a Worker may be missing here. Check with any Lead at /repo before removing the Worktree.
```

This blocks nothing and makes no preview stale either. In the JSON
`unreadAssignments` has one entry for each such store or record: its
`worktree`, and a `detail` with what could not be read and why. The Work Store
of the Worktree being removed is not among them, since it
[blocks the removal](#a-store-that-cannot-be-listed).

#### A Finished Worktree

A person may remove a Worktree whose work has landed while sub-agents are
listed: they are a warning there, not a blocker
([ADR 0213](adr/0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md)).
The Cleanup preview, the dashboard's Cleanup dialog, `dashpot worktree check`
and `dashpot worktree remove` say what shows it is finished, then name the
listed sub-agents:

```text
Finished: Pull Request #12 merged its Branch at 1a2b3c4 into main (https://github.com/example/project/pull/12).
warning: Claude Code session 6f0c… at /repo (live, bound to example/project#470) has 1 sub-agent listed as working:
  - 1 sub-agent assigned to no Issue
```

The dashboard's `X` key lists every Worktree of a Project that meets the same
conditions, whether or not sub-agents are listed, and removes the ones left
ticked after one confirmation
([Remove finished Worktrees together](../README.md#remove-finished-worktrees-together)).

Every condition must be known to hold. The JSON names each one that does not:

| `condition` | What must hold |
| --- | --- |
| `branch` | A Branch is checked out, at the commit that Branch names |
| `pull-request` | The Branch's own Pull Request, not a fork's, merged into the Integration Branch with the Branch's tip as its head commit |
| `integrated` | Git finds the Branch's work on the Integration Branch |
| `unobstructed` | No other blocker holds the Worktree |
| `processes-checked` | The [processes inside it](#processes-inside-a-worktree) were all checked |
| `unassigned` | No [Worker Assignment](#worker-assignments) names the Worktree, whether or not its Worker is listed, or names a path that is no longer a Worktree of this Repository, which may have been moved here |
| `assignments-read` | Every Agent Run record that could assign a Worker there could be read |
| `sessions-read` | Every hook record that could place an Agent Session there could be read in full |

GitHub is asked for the Pull Request only when sub-agents are listed, or for
the `X` list, and every other condition but `integrated` holds. When it is unreachable, signed out,
[rate limited](github-rate-limits.md) or has no such Pull Request, the block
stays, and the message gives the reason. When the Pull Request merged but Git
does not find the work, the block stays too, and the message goes by the commit
the merge put on the Integration Branch. If that commit is missing here, fetch
and check again. If it is there, the work landed and is not there now, as after
a revert, and a fetch does not help. In a Local Markdown Project the block stays
unless the Project [names the GitHub repository of its Pull
Requests](../README.md#pull-requests-of-a-local-markdown-project).

GitHub is asked again on confirmation, once and before the first step. Every
other condition is checked again before each step up to the Worktree's removal,
and one that no longer holds refuses that step. The listed sub-agents
themselves are only a warning: one that starts or stops after the preview
changes nothing, unless it is assigned to this Worktree, runs a process in it
or changes a file in it that Git does not ignore, which fails a condition. An
ignored path the preview did not list refuses the step too. The report names the
sub-agents listed when the Worktree was removed.

Only a person gets this. For an agent the block stands as before, and GitHub
is not asked. A command counts as an agent's when a harness, or the
`opencode-pty` daemon OpenCode runs its shells under, is among the processes
that started it, when a variable a harness gives its shells is set, or when
Dashpot cannot tell. This is a safeguard and not a security boundary.
The message names which. A dashboard started from an agent's shell counts as an
agent's too, as does one in a tmux server that inherited such a variable. So
does a command you type yourself with OpenCode's `!`, even once the server that
started the daemon has been replaced. Use a shell of your own for either.

Dashpot still cannot tell where a listed sub-agent works. One sent to the
Worktree that has done nothing there yet, or is between commands and has
changed only ignored files, would lose its checkout and those files. Nothing
uncommitted and no commit would be lost. `dashpot worktree remove` prints the
warning before its first step but does not stop to ask: use `--dry-run` to read
it first and then decide. While sub-agents are listed, the remove command
`dashpot worktree check` gives a person is that one rather than Git's, which
would check nothing again: in its text for a removable Worktree, and in the
JSON's `removeCommands` for any.

In the JSON, `subAgentWarnings` holds what the `sub-agent` blockers would,
without their way out; `finished` holds the `unmet` conditions, each with its
`condition` and `reason`, the `pullRequest`, whether its `landing` commit is
`missing` from the Integration Branch or `present` where Git does not find the
work, and whether it is `finished`, and is `null` when it was not assessed;
`personDoubt` says why the command may be an agent's, or is `null`. The report
of a removal has `subAgentWarnings` of its own, for the sub-agents listed at
its last check.

#### The Sub-agent Override

A person who knows that none of the listed sub-agents works in a Worktree
that is not [finished](#a-finished-worktree) may remove it despite them, with a Sub-agent Override
([ADR 0112](adr/0112-let-a-person-remove-a-worktree-despite-the-sub-agents-a-preview-lists.md)).
When `sub-agent` blockers are all that hold the Worktree and the
[processes inside it](#processes-inside-a-worktree) were all checked, the
text preview prints the exact
`--despite-subagents SESSION_ID:AGENT_ID,AGENT_ID` value for
`dashpot worktree remove`, and the dashboard's Cleanup dialog offers an
unticked toggle naming each session and its count. The override is for
exactly that set: confirmation compares the listed sub-agents again and
refuses a different set as a changed preview, and before each step up to
the Worktree's removal its occupants and processes are inspected again, so
a sub-agent that started, a process inside the Worktree, or a scan that fell
short refuses. It lifts no other blocker. A performed override is recorded
as `cleanup.subagents_acknowledged`, one event per session, naming the
acknowledged agent IDs and the Worktree's outcome. The override is the
person's assertion, which is why the bundled skills forbid an agent from
passing it.

A Codex session's sub-agents block the same way: the 0.159.3 trace of
[#373](https://github.com/ned2/dashpot/pull/373) (`d0a0a52`) and its 0.160.0
rerun show the blocker naming live Codex children. A Codex child whose own
turn is interrupted publishes no hook, so it keeps the block up until the
Host Process that runs it exits, or until a person runs
`dashpot work forget-subagents`, which needs `--agent` while the session is
live. One whose turn an API error ends keeps it up the same way
([read from source](agent-harness-server-client-reference.md#a-failed-sub-agent-at-01800)).
The interruption was measured on 0.160.0 for a controller's interrupt of the
child's turn and for the parent model's `interrupt_agent` tool
([#420](spikes/codex-worker-mechanics-spike.md#7-interruption)), which upstream
reports too ([openai/codex#38142](https://github.com/openai/codex/issues/38142)),
and on 0.166.0 for `interrupt_agent` and for Esc on a child selected in the
terminal's agent picker, whether the terminal is attached to the daemon or
standalone ([#399](https://github.com/ned2/dashpot/issues/399)). Nothing Dashpot receives tells that child from one
still working: measured on 0.160.0
([#374](https://github.com/ned2/dashpot/issues/374)), the parent's next
prompt and `Stop` arrived while a sibling still worked, so neither ends a
child, and Dashpot does not time one out. Interrupting the parent strands
no child: Esc in a daemon-attached terminal, or a controller's interrupt of
the parent's own turn, publishes the parent's `Interrupt` while each child
works on to its own `SubagentStop`, and Esc after the parent's turn has
stopped publishes nothing and leaves its children working. Esc interrupts
the thread the terminal has on screen: with the parent's own thread there,
it is the parent's interrupt, in a standalone terminal as in a
daemon-attached one; with a child chosen in the agent picker
(`/subagents`), it aborts that child's turn alone and strands the child,
while the parent's `wait_agent` waits on for its other children
([measured on 0.166.0](agent-harness-server-client-reference.md#sub-agent-interruption-at-01660)).
`dashpot work show` lists under each Agent Run the
sub-agents its session still lists as working, with the same way out. A
Codex installation that predates the `SubagentStart` and `SubagentStop`
subscription reports no sub-agents until `dashpot integrate codex` runs
again, and one that predates the matched `PostToolUse` reports no
follow-up turn.

The Repository's Worktrees are every Worktree Git registers for it, wherever
it lives on disk, Worktrees under a Worktree Root such as the sibling
`dashpot.worktrees/` included; their
hook stores and the machine-global store are read. A session placed outside
them is not counted, so a sub-agent of a session at a checkout of another
Repository, or of one launched outside every configured checkout, can be
working in a Worktree that Cleanup offers to remove. That gap is accepted
([#357](https://github.com/ned2/dashpot/issues/357)): widening the scope
would block Cleanup across other Repositories or the whole machine for one
sub-agent, and
Cleanup already refuses a dirty Worktree, so the exposure is mainly an
interrupted task in a clean one. A Cleanup preview that would remove a
Worktree, in the dashboard and in `dashpot worktree remove --dry-run`, and
`dashpot worktree check` when it reports a Worktree removable, say so:
"Sub-agents of Agent Sessions outside this Repository, and Claude Code
sub-agents waiting on background work of their own, are not checked." Where a
Lead assigned such a Worker to that Worktree, they also
[name it](#an-assigned-worker-that-is-not-listed).

#### A main checkout Dashpot does not know

In a Repository made with `git init --separate-git-dir`, Git does not record
where the main checkout is. The sub-agents and Worker Assignments recorded
there can be read only when Dashpot is told the place. Where it is not, every
linked Worktree has a `checkout-unknown` blocker, whether or not a sub-agent is
listed. Nothing lifts it, the
[Sub-agent Override](#the-sub-agent-override) included, and no Worktree of that
Repository is [finished](#a-finished-worktree)
([ADR 0235](adr/0235-refuse-a-worktree-removal-while-the-main-checkout-is-unknown.md)).

To have the removal assessed as in any Repository, do one of these:

- Run the Cleanup from the main checkout: `dashpot worktree remove PATH` there,
  or a dashboard started there.
- List the main checkout as a
  [Repository Anchor](../README.md#usage), such as in `workspaces.json`.

While the checkout is unknown, the JSON of `dashpot worktree check` gives
Dashpot's remove command, not Git's, which would check nothing.

A deinitialised submodule reads the same way, until
`git submodule update --init` gives it a checkout again.

### Processes inside a Worktree

The `process` blocker is the one occupancy blocker that does not come from
a hook. Cleanup refuses to remove a linked Worktree while any process the
person can see has its working directory inside it: a sub-agent's command
while it runs, a background command that outlived its session, a person's
shell, a dev server, or an editor's terminal
([ADR 0104](adr/0104-block-worktree-removal-while-a-process-runs-inside-it.md)).
It is checked each time the Worktree is assessed, in
`dashpot worktree check`, the Cleanup preview, `dashpot worktree remove`, and
again on confirmation. Nothing is retained between checks. The blocker names
each process by pid, command and working directory, up to five, then counts
the rest. It gives `ps -ww -o pid=,args= -p <pids>` to show them, and says
to end them or move them out of the Worktree.

A process that is a live Agent Session's Host Process, or descends from
one, is named with that session, traced through its parents wherever they
work ([ADR 0160](adr/0160-name-the-agent-session-a-process-inside-a-worktree-descends-from.md)).
A session can leave behind a process it started: Claude Code's language
server, started in the directory the session was in when it first edited a
file the LSP plugin serves, stays in a Worktree the session left with
`ExitWorktree` until the session ends
([measured at 2.1.358 with a stub server](agent-harness-server-client-reference.md#where-a-language-server-runs-at-21358)). For a
descendant whose Host Process is not itself inside the Worktree, the blocker
adds that ending the process leaves its session running. It says that this
frees the Worktree only when nothing else is inside. Only a session whose Host
Process the probe found live is named, so a reused pid names nothing.

The check is positive only. Finding no process clears no other blocker, so
a sub-agent between commands still holds the
[`sub-agent` blocker](#sub-agents-and-worktree-cleanup). Open files do not
count, only working directories. Another user's processes are not read,
and neither is a process Linux will not let its owner inspect, such as
`ssh-agent`. The Dashpot process that inspects, and the Git and `ps` probes
it starts, are not occupants. The shell it was started from is, so run
`dashpot worktree remove` from outside the Worktree.

Linux is read through `/proc`, and macOS through `lsof`. A scan that could
not cover every visible process is stated rather than read as empty. That
happens on a host with neither `/proc` nor a working `lsof`, when `lsof` fails
or times out, or inside a sandbox's PID namespace, where the host's processes
are hidden. Beneath a removable Worktree, the preview, the `worktree check`
report, and a performed `worktree remove` then add, for example, "Processes
running inside this Worktree were not all checked: Dashpot runs inside a
sandbox's process namespace and cannot see the processes outside it; check
again from a shell outside the sandbox." Their JSON carries the same
sentence as `uncheckedProcesses`, `null` when the scan was complete. A scan
that falls short only when a Cleanup is confirmed refuses it as changed, so
the revised preview states the gap first. A sandboxed scan still blocks on
the processes it does see.

### Background commands

A Background Command is a command a harness leaves running after the turn
that started it ends:

- a Claude Code `run_in_background` Bash command;
- a Codex background terminal, which `exec_command` leaves running;
- an OpenCode shell command run with `background: true`.

It is no Agent Session and no Sub-agent, and no hook places it. Cleanup sees
it through the [`process` blocker](#processes-inside-a-worktree), which
names it in the Worktree it works in by pid and command. It stays named
there for as long as it runs: while its session waits, and after the session
moves to another Worktree, `/clear`s, exits to the background, or is
deleted. The blocker never names the session
that started it
([ADR 0113](adr/0113-name-a-background-command-by-its-process-and-show-it-on-a-waiting-claude-code-session.md)).
The Worktree becomes removable once the command ends, whether it finishes,
the person ends it, or the harness ends it with its host. Measured at Claude
Code 2.1.289, Codex 0.160.0 and OpenCode 2.0.22
([experiment](spikes/background-commands-and-cleanup-spike.md)):

- **Claude Code.** The command outlives its turn, and the turn's `Stop`
  lists it as a running `shell` in `background_tasks`. Its end wakes the
  session with a task notification.
  - **`EnterWorktree`.** The session moves and leaves the command working in
    the old Worktree, which then holds only the `process` blocker. The
    notification reaches the session where it moved.
  - **`/clear`.** The command goes on, and the next session takes its
    notification.
  - **`/exit`.** It asks what to do with the running work. "Exit and stop
    tasks" ends the command. "Move to background and exit" ends the session
    and forks it into a background Host Process, whose session holds the
    Worktree beside the command.
  - **`claude -p`.** At 2.1.289 it exited about 5 s after its turn and ended
    the command. At 2.1.358 it waits for the command to end, which wakes it
    for one more turn, and then exits
    ([measured](agent-harness-server-client-reference.md#how-a-headless-client-exits-at-21358)).
- **Codex.** The background terminal outlives its turn. Its end starts no
  turn, and no hook Dashpot subscribes to reports it.
  - **`/cd`.** The session stays where it is while a background terminal
    runs. Codex lists an active background terminal among `/cd`'s
    preconditions.
  - **`/clear`.** The terminal goes on.
  - **`/exit`.** It ends the terminal.
  - **A terminal attached to the managed daemon.** The daemon runs the
    command, which outlives the terminal's exit until the daemon unloads the
    thread about a minute later.
  - **`codex exec`.** It ends the command when it exits.
- **OpenCode.** The command outlives its execution, and its end wakes the
  session. When the session moves or is deleted while the command runs, the
  command stays in its Worktree, which then holds only the `process`
  blocker. [OpenCode hosting modes](#opencode-hosting-modes) gives the rest.

A waiting session with a running Background Command reads as waiting. For
Claude Code, `ACTIVITY` then says that the session waits on it:
`waiting on command 5m`, or `waiting on 2 commands 5m`, in place of `idle 5m`.
The session carries on by itself when one ends, so it may not need you. A
command that never ends, such as a development server, keeps the note.

The number comes from the session's latest `Stop`, and lasts until its next turn
begins or something else happens in the session. `dashpot --json` gives it as the
Agent Run's `backgroundCommands`, `null` when there is none. Dashpot stores no
command line. Three cases show less or more than the truth
([ADR 0227](adr/0227-say-in-activity-that-a-waiting-session-waits-on-its-background-command.md),
[measured at 2.1.358](agent-harness-server-client-reference.md#waiting-on-a-background-command-at-21358)):

- After a `/clear`, or in the session that "Move to background and exit"
  starts, the note is missing until that session's first turn ends.
- After an interrupt or an API error, or once a sub-agent starts between turns,
  it is missing until the next turn ends.
- After you stop the command yourself in `/tasks`, it stays until the next turn
  or `/compact`, because Claude Code reports nothing.

Codex and OpenCode report no such command, so their sessions read `idle`. In
Codex that is accurate, since a command's end starts no turn there.

### Codex hosting modes

The last verified Codex release is `codex-cli` **0.180.0** on Linux, the one the
[Codex acceptance run](../README.md#harness-acceptance-runs) last passed on;
its trace is
[`issue-161-codex-0.180.0-trace.jsonl`](spikes/measurements/issue-161-codex-0.180.0-trace.jsonl).
A newer release is expected to work, and a break on one is a bug to report; an
older one may work, and is not checked
([ADR 0245](adr/0245-expect-newer-harness-releases-to-work.md)). The
[harness reference](agent-harness-server-client-reference.md#hosting-modes-and-daemon-autostart-at-01593)
holds the upstream detail. A Codex thread is one Agent Session wherever it
runs. What changes between modes is its Host Process, the process whose pid
and start time Dashpot records and checks for liveness:

| How the thread runs | Host Process | Graceful end |
| --- | --- | --- |
| Plain `codex` terminal, the default | The managed daemon, which the first plain terminal starts | Not at `/exit`: `SessionEnd` about 60 s after the thread's last client leaves. A `codex app-server daemon stop` or `restart` publishes `SessionEnd` too, but leaves the run orphaned |
| `codex --remote`, or a controller on the daemon | The daemon | As above |
| A controller on `codex app-server --listen` | That app-server | `SessionEnd` about 60 s after the thread's last client leaves, or when the server exits |
| `codex --no-daemon`, or `codex --disable daemon_auto_start` launched while no daemon runs | The terminal itself | `SessionEnd` at `/exit` |
| `codex exec` | The `exec` process | `SessionEnd` when it exits on its own or on SIGINT; none after SIGTERM or SIGKILL, which leave its run orphaned ([stopping `codex exec`](#stopping-codex-exec)) |

Codex starts the managed daemon automatically (`daemon_auto_start` is on by
default; measured at 0.166.0 and 0.180.0), so a plain terminal's thread, its
hooks and its shells all belong to the daemon, which outlives the terminal and
serves every thread started that way.

To run a standalone terminal, launch it with `--no-daemon`. Such a terminal
hosted its own thread and sub-agents, and its exit ended the session at once
(measured at 0.166.0 with no daemon running,
[#399](https://github.com/ned2/dashpot/issues/399)). Codex describes the flag
as "Run without the shared background server, even if it is already running"
(documented, `codex --help` at 0.180.0); a new `--no-daemon` session beside a
running daemon was not measured. Do not use the flag to resume a thread the
daemon still holds: `codex --no-daemon resume` publishes nothing while it is
open there (measured at 0.160.0, [ADR
0107](adr/0107-keep-a-sub-agent-listed-while-the-host-process-that-runs-it-lives.md)).

A terminal launched with `--disable daemon_auto_start` while a daemon runs
stops before its first turn on a Codex chooser that names incompatible
feature settings; told to run without the daemon, it hosts its own thread,
and its `/exit` runs `SessionEnd` at once (measured at 0.166.0,
[#701](https://github.com/ned2/dashpot/issues/701), and at 0.180.0,
[#738](https://github.com/ned2/dashpot/issues/738)).

The daemon has no terminal and does not say which terminals show a thread, so
Dashpot cannot tell which one does. A
[spike](spikes/shared-server-session-terminal-spike.md#codex) at 0.180.0 found
that the terminal title can name the thread, but also a thread that terminal no
longer shows. Codex's [status line](spikes/codex-status-line-terminal-spike.md)
can show the thread's id too, but says nothing while Codex waits for an
approval, depends on the layout of Codex's screen, and can hold the previous
client's id until the next one draws. Nothing uses either
([#776](https://github.com/ned2/dashpot/issues/776)).

In the dashboard, a Codex session's state means:

- **Running or waiting.** Its Host Process is live, and the state is that of
  its current turn. A session at an approval prompt reads running: no reliable
  signal of the answer is in use yet
  ([ADR 0219](adr/0219-show-an-opencode-session-waiting-on-a-permission-ask-as-asking.md)).
  Input typed during a turn joins that turn and its `UserPromptSubmit` arrives
  when Codex takes it, so the session stays running until the joined input's
  turn stops. A turn a goal starts reads running from its first model response
  until its `Stop`, its interrupt or a failed model request, and waiting before
  that response. A turn that a `Stop` hook of the person's own sends on still
  reads waiting
  ([ADR 0226](adr/0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md),
  [measured at 0.180.0](agent-harness-server-client-reference.md#goal-turns-at-01800)).
  A thread's `SessionStart`
  arrives with its first turn, just before that turn's prompt, so the
  thread reads waiting only until the prompt
  ([ADR 0106](adr/0106-record-a-session-waiting-after-a-session-start-that-begins-no-turn.md)).
  A sub-agent the turn spawned
  holds the session running after the turn's `Stop` until its own
  `SubagentStop`, and its prompt does not restart the turn clock. A
  sub-agent's follow-up turn publishes its `SubagentStop` but no
  `SubagentStart`, so the accepted `followup_task` or `send_input` call that
  names it by thread ID lists it instead, until that `SubagentStop`; one
  addressed by path, such as `/root/worker_a`, is not listed
  ([ADR 0161](adr/0161-observe-a-codex-sub-agents-follow-up-turn-from-the-call-that-starts-it.md)).
  Codex
  publishes no hook when a sub-agent's own turn is interrupted, by a
  controller, by the parent model's `interrupt_agent`, or by Esc with the
  sub-agent chosen in the terminal's agent picker. Nor does it publish a
  `SubagentStop` when an API error ends that turn, by its source at 0.180.0; that
  was [read, not measured](agent-harness-server-client-reference.md#a-failed-sub-agent-at-01800)
  ([#394](https://github.com/ned2/dashpot/issues/394)). A sub-agent that ends in
  one of these ways holds the session running until the thread unloads,
  its Host Process is gone, or a person forgets it. It blocks Cleanup across
  the Repository for longer: until its Host Process is gone, or until a
  person runs `dashpot work forget-subagents`, naming it with `--agent` while
  the session is live. The session's end is not enough, so a daemon-hosted
  thread's unload ends the run but leaves the block. `dashpot work show` and
  the `sub-agent` blocker say that one may never report its stop. For a live
  session they name the session's end as the way out and, where
  another process than its own, the managed daemon, or one that cannot be read
  runs the sub-agent, the command to run after that end
  ([#374](https://github.com/ned2/dashpot/issues/374),
  [#399](https://github.com/ned2/dashpot/issues/399),
  [#716](https://github.com/ned2/dashpot/issues/716),
  [#829](https://github.com/ned2/dashpot/issues/829)). Interrupting the
  parent's turn, by Esc with its own thread on screen in a daemon-attached
  or standalone terminal, or through a controller, leaves its children
  working to their own `SubagentStop`.
- **Unloaded.** A daemon-hosted thread whose last terminal or client has
  left stays listed as waiting, at its Worktree and with its run, until the
  daemon unloads it about 60 s later. Its `SessionEnd` then removes the
  session from every Worktree of the Repository, and its run ends about 10 s
  later, once Dashpot has seen the daemon keep running
  ([ADR 0086](adr/0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md)).
  Until the unload the thread still occupies its Worktree for Cleanup. A
  thread that starts again at its run's Worktree within those 10 s keeps the
  run ([ADR 0164](adr/0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md)).
  On the same daemon the run stays as it was. A resume with launch options,
  such as the execute-issues resume command, runs in its own client, and
  Dashpot hands the run to that client's process with its Issue and
  `startedAt`. "Starts again" means the resumed session's `SessionStart`,
  which Codex publishes with its first turn and not when the client opens.
  A thread whose first turn comes later, about 70 s after the last client
  left, is a new incarnation of the same session with no run, as is one
  resumed at another Worktree without `work relocate`
  ([measured at 0.180.0](agent-harness-server-client-reference.md#resume-inside-the-settlers-window-at-01800)).
  A resume with no launch options opened before the unload makes the daemon end
  the thread at once, so its 10 s start when that client opens.
  However it was resumed, a session whose run has ended is told so at the
  start of its next turn. The hook names the Issue and has the agent run
  `dashpot work start` if it is still working on it
  ([ADR 0176](adr/0176-tell-a-resumed-codex-session-that-its-agent-run-ended.md)).
  A session whose own client's exit ended its run is told the same. A session
  resumed at another Worktree inside the 10 s begins its first turn before the
  run ends, so it is told only at its second. Dashpot says so once, and starts
  nothing itself ([agent-facing skill](#agent-facing-issue-work-skill)). A resume with
  launch options is refused while the daemon holds the thread. At 0.180.0
  pressing `r` to retry resumes the thread without the launch's permissions, so the
  skills have the user run the command again instead
  ([Codex Lead launches at 0.180.0](agent-harness-server-client-reference.md#codex-lead-launches-at-01800)).
  `SessionEnd` marks the start of the unload: a shutdown slowed by
  writer-lock contention kept the thread loaded, and a resume refused, for
  up to about 30 s more, after Dashpot had ended the run; one slowed by
  another cause has no bound in the source
  ([measured at 0.166.0](agent-harness-server-client-reference.md#unload-and-resume-at-01660)).
- **Gone.** The Host Process was killed or crashed, and no hook says so, or
  the managed daemon was stopped or restarted. A `codex exec` sent SIGTERM
  or SIGKILL is gone this way ([stopping `codex exec`](#stopping-codex-exec)).
  A bound run is listed as an
  [Orphaned Agent Run](domain-language.md) (`◌`) under the gone process
  (`codex pid N`), and an unbound session leaves the Sessions pane. A killed
  daemon orphans every bound run it hosted at once. So does
  `codex app-server daemon stop` or `restart`: the daemon publishes
  `SessionEnd` for every thread it holds, as an unload does, but exits within
  a few seconds of it, so Dashpot leaves each bound run orphaned under the
  stopped daemon rather than ending it (ADR 0086). A stop with a turn
  running first lets the turn finish, and ends no thread, busy or idle,
  until it has; so does a restart, as
  [measured at 0.166.0](spikes/codex-daemon-restart-busy-spike.md). A
  restart reloads every thread it held
  into the replacement daemon, with no hook: a reloaded thread's next turn
  runs there and is listed unbound beside its orphaned run, and a reloaded
  thread no client holds unloads about 60 s later, leaving the orphan as it
  was ([measured at 0.160.0](agent-harness-server-client-reference.md#managed-daemon-restart-and-stop-at-01600)).
  A turn still running after `shutdownGraceSeconds` is cut off, and the
  replacement continues it by itself. Either turn begins with a `SessionStart`,
  where Dashpot's hook tells the agent that its run is orphaned and which
  `dashpot work start` recovers it
  ([ADR 0255](adr/0255-tell-a-restarted-codex-session-that-its-agent-run-is-orphaned.md),
  [measured at 0.180.0](agent-harness-server-client-reference.md#the-first-turn-after-a-daemon-restart-at-01800)).
- **Unknown.** Dashpot cannot observe the Host Process, so liveness is
  unconfirmed (`○`). Unknown never ends, carries or continues a run.

To recover an orphaned Codex run, resume the conversation in the Worktree
the run is in (the Sessions pane's `y` copies `codex resume <id> -C <worktree>`) and run
`dashpot work start <issue>` from the resumed session. After a restart the
conversation is already loaded in the replacement daemon, so its next turn
can run `work start` without a resume. At every `SessionStart` while the run
is known to be orphaned, a hook asks the agent to run it, unless another session
that may still be running holds a run at the same Worktree or a Work Store
record cannot be read. Until `work start`
runs, the session is listed unbound beside its orphaned run. `work start` reports that
it restarted the run, and binds a new run, with a new `startedAt`, to the new
Host Process. To abandon the run instead, run
`dashpot work stop --session <key>`. Dashpot never continues an orphaned
Codex run on its own, in any mode
([ADR 0072](adr/0072-keep-every-codex-host-process-non-exclusive.md)).

A controller's `turn/start` with a `cwd` override in another Worktree of the
Repository carries a bound run there at the next turn's `UserPromptSubmit`,
keeping its id, `startedAt` and Issue Binding (Live Relocation,
[ADR 0067](adr/0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)).
An override sent while a turn runs joins that turn in the old directory, so
the run moves only when the following turn starts at the new one.

Not supported, because they were not measured at the last verified release:
switching conversations inside one terminal (`/new`, `/resume`, `/cd`) and
Codex-managed `/worktree`; Remote Control paired with an account; the Code
Mode remote host; the stdio transport; and every operating system other than
Linux.

#### Stopping `codex exec`

Stop a `codex exec` session with SIGINT: `kill -INT <pid>` for a detached
one, as measured, or Ctrl-C in its terminal, which sends the same signal.
SIGINT publishes `Interrupt` and then `SessionEnd`, and the session's Agent
Run ends. SIGTERM and SIGKILL publish nothing. The `exec` process exits, and the command it was running with it,
but its bound run stays, an Orphaned Agent Run under the gone process. Cleanup
then refuses to remove its Worktree, and the `agent-run` blocker names the run
(`Orphaned Agent Run on <issue> for codex pid N`)
([measured at 0.160.0](agent-harness-server-client-reference.md#codex-exec-signals-at-01600)).

The rule is the `exec` process's own. A `codex app-server --listen` sent
SIGTERM does publish `SessionEnd` for the thread it holds
([measured at 0.155.1](agent-harness-server-client-reference.md#measured-lifecycle-at-01551)),
and a stopped or restarted managed daemon publishes `SessionEnd` but leaves
its runs orphaned, as above.

Dashpot does not end the run of an `exec` sent SIGTERM or SIGKILL on its own.
With no `SessionEnd`, it cannot tell an `exec` killed for good from one about
to be continued with `codex exec resume`, and a gone Host Process is not
evidence that work ended
([ADR 0067](adr/0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)).
[ADR 0086](adr/0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md)
orphans the runs of a stopped or restarted managed daemon, rather than ending
them, for the same reason. Reading the run as ended would discard a run a
person can still recover. Recover it in one of two ways:

- Resume the thread in the run's Worktree, and run `dashpot work start
  <issue>` with the run's Issue from the resumed session, as for any orphaned
  Codex run [above](#codex-hosting-modes). `codex exec -C <worktree> resume
  <id> <prompt>` resumes it headless. Restate its sandbox flags before
  `resume`, since a bare `exec resume` runs at the configured default.
- To abandon it instead, run `dashpot work stop --session <key>` in the
  run's Worktree, as Cleanup's `agent-run` blocker names it.

A Lead's Codex Workers in the `dashpot-execute-issues` skill are Sub-agents
of the Lead's thread, not `exec` processes, so this rule does not reach them;
[its Codex notes](../src/dashpot/skills/dashpot-execute-issues/references/harnesses.md#codex)
say how to stop one.

### Claude Code hosting modes

The last verified Claude Code release is **2.1.358** on Linux, the one the
[Claude Code acceptance run](../README.md#harness-acceptance-runs) last passed
on; its trace is
[`issue-162-claude-2.1.358-trace.jsonl`](spikes/measurements/issue-162-claude-2.1.358-trace.jsonl).
A newer release is expected to work, and a break on one is a bug to report; an
older one may work, and is not checked
([ADR 0245](adr/0245-expect-newer-harness-releases-to-work.md)). The
[harness reference](agent-harness-server-client-reference.md#clients-and-supervised-workers-through-dashpot-at-21286)
holds the measured detail. The acceptance run drives headless clients and
supervised workers; the interactive terminal runs the same `claude` process
and hooks, measured at 2.1.278 and 2.1.285. Every Claude Code session runs in
a process of its own, which is its Host Process; its sub-agents share it:

| How the session runs | Host Process | Graceful end |
| --- | --- | --- |
| Interactive `claude` terminal | The `claude` process | `SessionEnd` when it exits |
| Headless `claude -p`, with plain, `json` or `stream-json` output | The `claude` process | `SessionEnd`, with reason `other`, when it exits on its own; with plain or `stream-json` output, also on SIGINT or SIGTERM, and none after SIGKILL ([headless exits](#headless-claude--p-exits)) |
| Background session, `claude --bg`, with no `claude attach` client, one or several | The process the supervisor runs for the session, never a client's: a versioned executable with `--session-id` or `--resume`, or a claimed `claude bg-spare` | `SessionEnd` at `claude stop` or `claude daemon stop`, and at a SIGTERM, after which the supervisor starts the session again; none when a client goes, or when the supervisor retires an idle session |

In the dashboard, a Claude Code session's state means:

- **Asking.** A permission prompt of the session's, or of one of its
  sub-agents', waits for a person, and has since the time `ACTIVITY` shows. The
  managed mod `dashpot integrate claude-code` installs reports it from inside
  the session, a second or two after the prompt opens and usually within a
  second of the answer. It says that a prompt is open, not whose, so several read as one
  until none is open. If the mod goes quiet with a prompt open, the ask ends
  with the session's turn, or, while sub-agents are listed, once the last of
  them stops and no turn runs. Where no mod reports, a session at a prompt
  reads running: on Claude Code before 2.1.287, in a session started before the
  mod was installed, with `--safe-mode`, in a directory not trusted, or where
  you or your organization turned the mod off. A question the agent asks, and a
  prompt for network access from the sandbox, are not shown
  ([ADR 0223](adr/0223-show-a-claude-code-session-at-a-permission-prompt-as-asking-by-a-mod.md),
  [measured at 2.1.358](agent-harness-server-client-reference.md#permission-prompts-through-dashpot-at-21358)).
- **Running or waiting.** Its Host Process is live, and the state is that of
  its current turn; a sub-agent still working holds it running after the
  main turn stops. A Claude Code turn that
  is interrupted, or that an API error ends, stops as any other does, and so does such a sub-agent
  ([ADR 0162](adr/0162-end-a-claude-code-turn-cut-short-only-when-it-is-the-one-running.md)).
  A turn that goes on after its `Stop`, as one does while its `/goal` is not
  met, reads running again until it next stops. So does a turn that a prompt
  queued in the terminal starts once the one before it is over. The managed mod
  reports both, so they read waiting wherever a permission prompt would read
  running for want of the mod
  ([ADR 0226](adr/0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md),
  [ADR 0231](adr/0231-report-only-a-claude-code-turn-its-hooks-did-not-announce.md),
  measured at 2.1.358 for
  [a goal](agent-harness-server-client-reference.md#goal-continuations-at-21358)
  and [a queued prompt](agent-harness-server-client-reference.md#queued-prompts-at-21358)).
  A session waiting on a command it left running says so in `ACTIVITY`
  ([Background commands](#background-commands)).
  A session can still read wrong in Claude Code. An interrupt that comes while a
  `UserPromptSubmit` hook of the person's own still runs publishes nothing, and
  can read running until a later turn ends
  ([measured at 2.1.358](spikes/claude-code-cut-short-turns-spike.md)). A prompt
  queued behind a turn cut short reads waiting until that turn's hooks are
  done, or throughout if one short answer is over before they are.
  Claude Code publishes no `SubagentStop` for a sub-agent
  its session stops with `TaskStop`, or for one a headless SDK interrupt
  kills, so a sub-agent stopped either way holds the session running until
  the session ends, its Host Process is gone, or a person forgets it. It
  blocks Cleanup across the Repository for longer: a session that ends keeps it
  listed while its Host Process lives, so its end alone does not clear the
  block. That goes when the Host Process is gone, or when a person runs
  `dashpot work forget-subagents`, with `--agent` while the session that
  lists it is live. After `/clear`, `/resume` or `/branch` that is the
  session switched to
  ([ADR 0095](adr/0095-keep-an-ended-sessions-sub-agents-listed-until-they-stop.md)).
  `dashpot work show` and the `sub-agent` blocker say that one may never
  report its stop; for a live session whose own process runs it they name the
  session's end as the way out, not the command
  ([#419](https://github.com/ned2/dashpot/issues/419)). Esc in an
  interactive terminal strands no sub-agent: it works on to its own
  `SubagentStop`. A compaction keeps the state: `/compact` publishes no
  prompt and no `Stop`, so a waiting session stays waiting, and automatic
  compaction runs inside a turn, which reads running until its `Stop`
  ([ADR 0100](adr/0100-keep-a-compacted-sessions-turn-state.md)). A session
  that is opened, resumed, started headless or `/clear`ed reads waiting
  until its first prompt, unless a sub-agent it lists is working, and the
  copy `/fork` starts in the background reads waiting until someone prompts
  it
  ([ADR 0106](adr/0106-record-a-session-waiting-after-a-session-start-that-begins-no-turn.md)).
- **Moved.** `EnterWorktree`, and `ExitWorktree` with `action: keep`, move
  the session and carry a bound run with it, keeping its id, `startedAt` and
  Issue Binding. A Bash `cd` into another Worktree only places the session
  there, and the run left behind is reported as `work-session-elsewhere`
  until `work start` there switches it or the shell returns
  ([ADR 0074](adr/0074-carry-a-claude-code-run-only-on-its-worktree-tools.md)).
  `EnterWorktree` enters an Issue Worktree only when the session is not
  inside a Worktree it entered. Such a session, resumed there or not, is
  refused a direct switch to another one, so it returns with
  `ExitWorktree(keep)` to the directory it entered from and enters the next
  ([ADR 0085](adr/0085-return-a-claude-code-session-before-entering-another-issue-worktree.md)).
- **Gone.** The Host Process was killed or crashed: no hook says so, and a
  bound run is listed as an [Orphaned Agent Run](domain-language.md) (`◌`).
  A worker killed under a live supervisor is replaced within about 15 s by a
  new process for the same session. A worker killed while no supervisor runs
  is listed `failed` until `claude respawn`. A worker left idle with no
  client attached is retired by its supervisor about an hour after its last
  turn, also without a hook, and is listed `done` until `claude attach`
  respawns it. One whose sub-agent, or a command a sub-agent left running, still
  works is not idle and is kept. If the process is killed while a sub-agent
  works, its replacement starts that sub-agent again
  ([measured at 2.1.358](agent-harness-server-client-reference.md#background-leads-and-their-sub-agents-at-21358)). A terminal session resumes with
  `claude --resume <id>`; the Sessions pane's `y` copies
  `cd <worktree> && claude --resume <id>`.
- **Unknown.** Dashpot cannot observe the Host Process, so liveness is
  unconfirmed (`○`). Unknown never ends, carries or continues a run.

An orphaned Claude Code run continues by itself
([ADR 0053](adr/0053-continue-an-orphaned-agent-run-when-its-session-resumes.md))
at the first hook its session's new Host Process publishes from the
Worktree holding the run, and the hook tells the agent so. A replacement
worker's `SessionStart` reports the directory the worker was first
dispatched from, so a worker that had entered another Worktree continues its
run only at its next turn there; stopped before that turn, its `SessionEnd`
ends the run
([ADR 0075](adr/0075-end-an-orphaned-run-at-its-replacements-session-end.md)).
Replacing the supervisor with `claude daemon stop --keep-workers` changes
nothing: workers keep their processes and runs.

A session resumed at another Worktree than its orphaned run's does not continue
the run. At its first prompt after the resume, Dashpot's hook tells the agent
that the process that ran it is gone, which Issue the run was on, and which
`dashpot work start` takes the work up again in the Worktree the session is in.
It says so once each time the session is resumed, and binds nothing itself. It
says nothing where the run may still be held, where another session works at the
run's Worktree, or to a background session whose run is about to continue
([ADR 0265](adr/0265-tell-opencode-and-claude-code-sessions-that-their-agent-run-is-orphaned.md),
[measured at 2.1.358](agent-harness-server-client-reference.md#resuming-away-from-an-orphaned-run-at-21358)).

A supervised worker's `SessionEnd` does not say whether its session is over:
one sent SIGTERM publishes the same end as one stopped with `claude stop`, and
its supervisor starts the session again within about 15 s. So its run ends only
when the session has not started again for 30 s
([ADR 0187](adr/0187-settle-a-background-claude-code-sessions-end-by-whether-it-starts-again.md)).
Until then the run stays listed, orphaned if the worker has exited, and
blocks Cleanup of its Worktree. After `claude stop`, `/stop`, `/clear` in an
attached client, or `claude daemon stop`, expect to wait that long. A
`claude respawn` inside the 30 s keeps the run, and a later one starts
unbound. `/exit` in an attached client only detaches it. An interactive or
headless client's run ends at its `SessionEnd`, as before.

Several `claude attach` clients on one background session show the same
session. It keeps its process, its run and one row in Dashpot whichever client
a prompt is typed in, and when one leaves or its terminal is killed. A client's
`/exit` leaves that terminal in the `claude agents` view, for which Claude Code
starts a spare session, even when it was the only client. Dashpot lists the
spare too, waiting and with no Issue, until the view closes
([measured at 2.1.358](agent-harness-server-client-reference.md#several-clients-on-one-background-session-at-21358)).

`ExitWorktree(remove)` of a Worktree that `EnterWorktree` created by `name`
is not supported for Issue work: it deletes the Worktree and the run in it.
Not supported, because they were not measured at the last verified release:
Remote Control, whose server needs a claude.ai login the isolated runs do not
have; the Agent SDK, agent teams, cloud and web sessions and the desktop app;
and every operating system other than Linux, including macOS's supervised
process shapes.

Dashpot still records the hooks a session publishes in a mode that is not
supported, but nothing vouches for what they mean. Recovery is the same in every
mode:
`dashpot work show` from inside the session says which run it holds and
where; `work-session-elsewhere` is answered by `dashpot work start` where the
session now is; and a run whose session is not coming back is ended with
`dashpot work stop --session <key>`. A new release becomes the last
verified one by passing the acceptance run.

#### Headless `claude -p` exits

At 2.1.358 a `claude -p` client publishes `SessionEnd` before it exits, in
every output mode, and waits for the hook
([measured](agent-harness-server-client-reference.md#how-a-headless-client-exits-at-21358)).
That holds after a turn that succeeds or fails. It also holds after a SIGINT or
SIGTERM while a command of a turn runs, measured with plain and `stream-json`
output. The end removes the session's record and ends its Agent Run, so a
bound session that exits without `work stop` leaves nothing behind.

Two exits publish no `SessionEnd`:

- **SIGKILL**, measured at 2.1.358 with plain and `stream-json` output. The
  client gets no chance to run a hook, so a crash or another release should
  leave the same, though neither was measured.
- **At 2.1.289, an exit with a Background Command still running.** That
  release exited about 5 s after the turn and ended the command
  ([#466's spike](spikes/background-commands-and-cleanup-spike.md)). A client
  of that release with nothing left running did publish `SessionEnd`. 2.1.358
  waits for the command, takes
  one more turn, and then publishes it.

What such an exit leaves:

- **After SIGKILL, the command it was running** goes on, and blocks Cleanup of
  the Worktree through a [`process` blocker](#processes-inside-a-worktree)
  until it ends. Clearing the Agent Run does not end it.
- **An unbound session's record** still says `running` or `waiting`. No
  command counts it once the Host Process is gone, and the next observation
  removes it.
- **A bound session's run** becomes an
  [Orphaned Agent Run](domain-language.md) (`◌`), which blocks Cleanup of its
  Worktree. To clear it, do one of these:
  - Resume the session in the same Worktree with
    `claude -p --resume <id> <prompt>`. It continues the run
    ([ADR 0053](adr/0053-continue-an-orphaned-agent-run-when-its-session-resumes.md)),
    which ends when that client exits, or earlier if the session runs
    `dashpot work stop`. A resumed client that is killed too leaves the run
    orphaned again.
  - Abandon it with the `dashpot work stop --session <key>` command that
    Cleanup's `agent-run` blocker gives.

### OpenCode hosting modes

Dashpot observes OpenCode v2 only, as
[ADR 0090](adr/0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md)
decides. The last verified OpenCode release is **2.7.0** on Linux, the one the
[OpenCode acceptance run](../README.md#harness-acceptance-runs) last passed
on; its trace is
[`issue-163-opencode-2.7.0-trace.jsonl.gz`](spikes/measurements/issue-163-opencode-2.7.0-trace.jsonl.gz).
A newer 2.x release is expected to work, and a break on one is a bug to report;
an older 2.x one may work, and is not checked
([ADR 0245](adr/0245-expect-newer-harness-releases-to-work.md)). A later major
release is warned about and not observed. OpenCode 1.x is refused: `integrate`
will not install while it is on PATH, and a 1.x server loads the plugin's v1
entry, which publishes nothing and makes an agent's `dashpot work start` say
that OpenCode v1 is refused
([what each release reads as](installation.md#observe-agent-sessions)). The
acceptance run drives the shared service with the TUI, `opencode run` and
the API, `--standalone` clients, the npm package's layout, background
Sub-agents, forks, moves, plugin edits, repairs and
reloads, deletion, the service replaced, stopped and killed, and commands that
outlast OpenCode's idle timeout. The measured
detail is in the [OpenCode v2 experiment](spikes/opencode-v2-spike.md) and
the [plugin protocol experiment](spikes/opencode-v2-plugin-protocol-spike.md).
Background shell commands, `opencode run` under a person's default
permissions, and retried and failed executions are measured on 2.0.22 by the
[background, permissions and failures experiment](spikes/opencode-v2-background-permissions-spike.md).

OpenCode has no command hooks. `dashpot integrate opencode` instead writes a
managed plugin, `plugins/dashpot.js`, to OpenCode's global configuration
directory, bound to this environment's `dashpot-opencode-hook` helper, and
the bundled skills to that directory's `skills/`
([ADR 0079](adr/0079-install-opencode-as-one-managed-plugin-and-keep-it-unsupported-until-acceptance.md)).
Beside it goes a terminal plugin, `plugins/dashpot-tui/tui.js`, which
publishes nothing about a session's state and is
[described below](#opencode-hosting-modes).
It also writes the managed `dashpot-worker` agent to `agent/dashpot-worker.md`
there: the agent the `dashpot-execute-issues` skill launches each worker
Sub-agent as, whose permissions deny `*session_move` and let it launch no
agent but `dashpot-worker`, create no session, make no request to OpenCode's API
from a script (`opencode_api`, since 2.7.0), and ask no questions. A worker, or an agent it
starts, can otherwise move its lead's session, and Dashpot would relocate the lead's Agent Run with
it. The deny guards against a worker's mistake, not a determined process,
which can still move a session through OpenCode's HTTP API
([ADR 0093](adr/0093-install-an-opencode-worker-agent-that-cannot-move-sessions.md),
[ADR 0186](adr/0186-let-an-opencode-worker-launch-only-its-own-agent.md),
[ADR 0241](adr/0241-deny-an-opencode-worker-questions-and-report-other-definitions-of-its-agent.md),
[ADR 0247](adr/0247-deny-an-opencode-worker-scripted-requests-to-opencodes-api.md)).
The server's plugin is thin: it reports OpenCode's own session events, in each
session's own order, to the helper, once per event under a 3 s deadline, and
every decision is the helper's.

An OpenCode server, the process named `opencode` (`opencode.exe` from the
npm package, `opencode-cli` when OpenCode Desktop started it), is the Host
Process of every session it serves, and is never exclusive to one. It sets up
one plugin instance, a Publisher Generation, per location it serves; every
instance sees every event of the server, and the instances share one registry
that publishes each event once:

| How the session runs | Host Process | How it ends |
| --- | --- | --- |
| The TUI or `opencode run`, against the shared service | `opencode serve --service`, one per user, which the first client starts; a client is never a Host Process | A client's exit ends nothing. `opencode service stop` stops the service, which publishes nothing about its sessions; they read gone. A TUI of another release, older or newer, replaces the service, and the new service serves the same sessions |
| A `--standalone` TUI or `run` | The client's private `opencode serve --stdio` | Quitting the client stops its server; its sessions read gone |

No server says which terminals show a session, and a `--standalone` client's
private server has no terminal of its own. Its parent, the client, does, but
may by then show another session. So Dashpot's terminal plugin, which
`dashpot integrate opencode` installs, runs inside each client and keeps a
record of the session on its screen. `Enter` in the Sessions pane finds an
OpenCode session's tmux pane by that record alone
([what it needs](installation.md#show-a-sessions-tmux-pane),
[ADR 0220](adr/0220-find-an-opencode-sessions-pane-by-a-record-its-terminal-client-keeps.md)).
The record says nothing about the session's state, and no session is listed
for it.

OpenCode has other clients, and which sessions Dashpot observes depends on the
server a client uses. This table is read from OpenCode's source at 2.7.0 and
Dashpot's own. No run has measured any of these clients:

| Client | Its server | In Dashpot |
| --- | --- | --- |
| OpenCode Desktop on Linux | The shared service. At launch, a stable Desktop joins a service of its own release, and otherwise [replaces the running one or starts one](https://github.com/anomalyco/opencode/blob/v2.7.0/packages/desktop/apps/desktop/src/workspace/servers/sidecar/mod.rs#L697), from its bundled [`opencode-cli`](https://github.com/anomalyco/opencode/blob/v2.7.0/packages/desktop/apps/desktop/src/workspace/servers/sidecar/cli.rs#L170-L172). Quitting Desktop leaves the service running, unless its setting for that is off | Observed, as is a terminal that joins that service. Desktop's window is no terminal for `Enter` to show |
| A browser or phone, through [`opencode pair`](https://github.com/anomalyco/opencode/blob/v2.7.0/packages/cli/src/commands/handlers/pair.ts) | The shared service | Observed, with no terminal for `Enter` to show |
| The [VS Code extension](https://github.com/anomalyco/opencode/blob/v2.7.0/sdks/vscode/src/extension.ts) | The shared service: it runs `opencode` in an editor terminal | Observed as any TUI is |
| An editor that runs [`opencode acp`](https://github.com/anomalyco/opencode/blob/v2.7.0/packages/cli/src/commands/handlers/acp.ts) | A private `opencode serve --stdio`, which ends with the editor's connection | Observed as `standalone`, so it neither moves itself nor leads Workers, and with no terminal for `Enter` to show |
| A client given `--server <url>` of an `opencode serve` on this machine | That server | Observed as `unknown`, so it neither moves itself nor leads Workers |
| A client of a server on another machine | That server | Not observed here. Only a Dashpot running on that machine could observe it |

Observed does not mean supported: the list of what is not supported, at the end
of this section, gives each reason.

In the dashboard, an OpenCode session's state means:

- **Asking.** A tool of the session's, or of one of its Sub-agents', waits for
  a person to answer a permission ask, and has since the time `ACTIVITY`
  shows. Several asks read as one, until none is open. An ask ends when it is
  answered. One that gets no answer ends when the execution that made it does,
  as when the session is interrupted: the root's own turn for the root's ask,
  and the Sub-agent's for a Sub-agent's, which can outlast the root's turn. A
  service restart or `opencode reload` cancels every ask, and the state follows
  the turn that goes on without it. Two things that wait for a person are not
  shown: the `question` tool, whose session reads running, and an ask that a
  client opened over HTTP rather than a tool
  ([ADR 0219](adr/0219-show-an-opencode-session-waiting-on-a-permission-ask-as-asking.md),
  [measured at 2.6.7](agent-harness-server-client-reference.md#permission-asks-at-267)).
- **Running or waiting.** Its server is live, and the state is that of its
  current execution: started reads running, and succeeded, failed or
  interrupted reads waiting. An execution stays running while OpenCode
  retries a provider error. A child session, one with a `parentID`, is a
  Sub-agent of its root and holds it running, a background child past its
  root's execution included; a fork is a root of its own, and inherits no
  run. A root that is created or forked reads waiting until its first
  execution starts
  ([ADR 0106](adr/0106-record-a-session-waiting-after-a-session-start-that-begins-no-turn.md)).
  A restarted service resumes the turns its stop or crash cut off, before it
  loads the plugin. The plugin catches up on them as it loads, so each such
  root then reads running on the new server. One whose permission ask the
  restart cancelled is among them: its turn goes on without that tool. A
  resumed Sub-agent is not listed again until it starts another turn
  ([ADR 0218](adr/0218-catch-up-on-the-turns-opencode-is-running-when-the-plugin-loads.md),
  [measured at 2.6.7](agent-harness-server-client-reference.md#a-service-restart-with-turns-running-at-267)).
  A turn that ended in the gap of a reload, a root's or a Sub-agent's, is over
  here too once the plugin has loaded again. Where OpenCode does not say clearly
  that it ended, it goes on reading running until that session next finishes a
  turn, a later reload finds it over, or the server exits
  ([ADR 0251](adr/0251-publish-the-end-of-an-opencode-turn-that-no-plugin-instance-received.md)).
- **Unknown.** When the server's last plugin instance is cleaned up and none
  is set up again within a second, as when the plugin is removed, its running
  sessions, and those holding Sub-agents, read unknown while the server runs,
  until their next event, or until the plugin is loaded again, which catches
  up on a root's turn; the session and its Issue work are unchanged.
  A session moved in that time is shown where it was until its next event or
  that catch-up, and where it went after it, never at both
  ([ADR 0244](adr/0244-publish-the-move-of-an-opencode-session-that-no-plugin-instance-received.md)).
  Cleanup names that server. `opencode reload` cleans every instance up
  before setting any up again, but at 2.0.22 sets them up within that
  second, so a reload changes no session's state but that of one asking,
  whose asks it cancels, and of one whose turn ends meanwhile. As for every
  harness, unknown also means Dashpot cannot observe the server at all.
- **Gone.** The server exited. A bound run is listed as an
  [Orphaned Agent Run](domain-language.md) (`◌`) under the gone server
  ([ADR 0080](adr/0080-keep-a-retired-opencode-generations-backend-on-its-sessions.md)),
  even while another server has resumed its session.
- **Deleted.** `opencode session delete <id>`, or the server's API, ends the
  session and its run. A deletion that reached no live instance is
  recovered when an instance is next set up at the session's location.

A session moves when OpenCode moves it: by the model's move tool or the API.
By the source, the TUI changing directory moves its session too; that is
documented, not measured, and the Issue-work skill moves a session with the
model's own tool instead. Within the Repository its
hook record and a bound run move with it, as a Live Relocation, and since
OpenCode 2.4.2 so do its Sub-agents at the same location. A move
requested while the session works takes effect when its execution ends. A
move to another Repository, or outside every Project, leaves the run where
it was, its state unknown and with no `work-session-elsewhere` Diagnostic: a
session placed outside every Observation Target is not observed at an older
record's Worktree
([ADR 0134](adr/0134-place-a-session-by-its-freshest-current-hook-record.md);
measured at 2.6.7, [#759](https://github.com/ned2/dashpot/issues/759)). A move to another Project
begins the session's record there at once, and takes along the sub-agents
its server runs that are still working
([ADR 0109](adr/0109-move-an-opencode-roots-working-sub-agents-with-it-to-another-project.md)).
Resuming a session from another directory, with
`opencode <directory> --session <id>`, does not move it: it still runs,
and keeps its run, where it was.

**Self-move and leading Workers: shared service only.** Issue work is
supported in both modes, and `work start` and every other `work` command
behave alike in each. Two skill flows were measured on the shared service
alone, so the bundled skills keep them there
([ADR 0108](adr/0108-keep-opencode-self-move-and-leading-workers-on-the-shared-service.md)):

- **A session moving itself** into an Issue Worktree and back
  ([ADR 0094](adr/0094-let-a-root-opencode-session-move-itself-for-issue-work.md)).
  Its acceptance run did not measure a `--standalone` session. The
  `dashpot-issue-work` skill hands off instead, as after a failed move; the
  plain `opencode <worktree> --prompt …` it gives starts the new session on
  the shared service.
- **A Lead's Workers**, with `dashpot-execute-issues`. A Worker reports with
  `opencode run --session <lead>`, a client of the shared service, so for a
  `--standalone` Lead the shared service would run the Lead's session while
  the private server, which shares its session database, serves it too: two
  Host Processes serving one session, as the source reads, unmeasured. A
  report through OpenCode's HTTP API would use the shared service's
  password, so it cannot reach a private server either. The skill stops
  before launching any Worker and asks the person to start the Lead with a
  plain `opencode`.

Each skill reads the mode from `dashpot integrate opencode --status`. Beside
a confirmed Agent Session Identity, its `OpenCode Host Process mode` line
names the process `DASHPOT_OPENCODE_PID` names as `shared-service`
(`opencode serve --service`), `standalone` (`opencode serve --stdio`), or
`unknown`: a process that cannot be observed or has exited, or any other
command line, such as an `opencode serve` started for `--server <url>`. The
skills treat `unknown` as not the shared service. When the Issue-work skill
binds a `--standalone` session, it says once that quitting that client stops
its server and orphans the run. A measurement of either flow on a
`--standalone` session ([#467](https://github.com/ned2/dashpot/issues/467),
or [#455](https://github.com/ned2/dashpot/issues/455) for the servers it
adds) can lift its restriction.

When another server takes up a session whose run is orphaned, Dashpot's plugin
tells the session's agent so, with the `dashpot work start` that recovers the
run
([ADR 0265](adr/0265-tell-opencode-and-claude-code-sessions-that-their-agent-run-is-orphaned.md),
[measured at 2.7.0](agent-harness-server-client-reference.md#telling-a-session-that-its-run-is-orphaned-at-270)).
An idle session is told with its next prompt, unless that prompt is queued or
follows an undo: it is then told at its next tool call or prompt. A turn the new
server resumed by itself is told after its first tool call, or, if it makes
none, with the next prompt. The message appears in the conversation as
`Dashpot: Agent Run orphaned`, says that it is not from the user, starts no turn
and adds no model request. It is added once on each server, by the same rules as
for the other harnesses. To find out, the plugin runs Dashpot's helper once for
each session the server takes up, and that one prompt or tool call waits for it.
This added about 0.2 s where it was measured, and adds 2 s at most. After 2 s the
prompt goes on, and the session is not told on that server. A session that began
on the server is not asked about.

To recover an orphaned run, have its session run `dashpot work start <issue>`
on a running server: it reports that it restarted the run, and binds a new
run to the new server. A turn that a restarted service resumed can run it at
once, with no fresh prompt. A session that was idle at the restart needs a
prompt first: open it with `opencode <worktree> --session <id>`. The run stays
orphaned until then, whatever state its session reads. To abandon the run
instead, run
`dashpot work stop --session <key>` in the run's Worktree, as Cleanup's
`agent-run` blocker names it.

A shell command has an Agent Session Identity only when OpenCode ran it for
a model: OpenCode then sets `OPENCODE_SESSION_ID` and `OPENCODE=1` after the
plugin's `create.before` hook, which deletes both from every shell, blanks
every inherited claim, and sets `DASHPOT_OPENCODE_PID` to its server's pid.
A child session's command is refused as `delegated-session`, and a deleted
session's claim is refused. A command run with the TUI's `!` and a terminal
opened in OpenCode carry no claim, and a refused `work` command says which
one it is. A model's command on a server that has not loaded the plugin
carries OpenCode's variables without the pid, as a terminal that inherited
them does, and its refusal names both causes. It still does under a daemon
whose server has been replaced: the `opencode-pty daemon` process outlives the
server that started it, the replacement's shells can run under it too, and
Dashpot recognises it. `dashpot integrate opencode --status` gives the same
reasons as a refused command. Each shell waits at most 3 s
for the server's publications already admitted, so a session's first command
finds its record; a missing or stalled helper delays a command by no more
than that.

**The hour's limit.** OpenCode unloads a location after an hour without
activity there, but not while a session there has a command running, in the
foreground or the background, so a validation gate longer than an hour
finishes. This is so since 2.1.2 by
[source](https://github.com/anomalyco/opencode/blob/v2.6.7/packages/core/src/location-activity.ts#L109-L112),
and measured with commands of five minutes and the hour set to one minute, at
2.7.0 and by a trial whose trace is not retained at 2.6.7
([outcomes](agent-harness-server-client-reference.md#the-shared-service-through-dashpot-at-2022)).
Before 2.1.2 OpenCode interrupts such a session and kills its foreground
command at about the hour
([measured at 2.0.22](spikes/opencode-v2-spike.md#idle-eviction)).

**Background commands.** A model's shell command run with `background:
true` outlives the execution that started it, and Dashpot observes the
session, not the command: the session reads waiting while the command
runs, and the command's end wakes it with a new execution. Neither the
dashboard nor `dashpot work show` lists the command. Cleanup names it
through the [`process` blocker](#background-commands): a session that moves
out of its Worktree, or is deleted, while its command runs leaves the
Worktree held by the command alone. OpenCode lists a running command with
`GET /api/shell` at the location it started in, named by the
`x-opencode-directory` header, which still names the command's session
after that session is deleted.
Interrupting the session leaves the command running; stopping the service,
or quitting a `--standalone` client, kills it, as measured at 2.0.22. By
OpenCode's release notes, a command survives a server handoff
since 2.3.0, which is not measured.

**`opencode run` and permission asks.** OpenCode's default rules allow a
path outside the session's location, and ask before a file tool reads a
`.env` file, by the source of 2.7.0; before 2.0.25 they asked for both. A
person's own rules can ask for more. `opencode run` never waits for a person
to answer an ask: without `--auto` it rejects every ask in its session, and
by the source in the session's Sub-agents, and the turn goes on without the
action; with `--auto` it approves each ask no rule denies. So a Lead turn
that a Worker's `opencode run --session <lead>` report starts has its asks
rejected, as measured without a TUI attached to the Lead, and while the
report runs, by the source, so do the Lead's Workers. An ask no client
answers keeps the session asking until it is answered; a TUI shows it to the
person.

Not supported, each for its reason:

- **`--server <url>`, local or remote, ACP (`opencode acp`), and the web
  and editor clients.** Not measured, though the table above says which are
  observed. [#455](https://github.com/ned2/dashpot/issues/455) tracks
  supporting them, and waits until someone opens an Issue about using ACP,
  `--server` or a remote server with Dashpot. `opencode web` is a v1 entry
  point.
- **OpenCode Desktop.** Not measured: Dashpot accepts the `opencode-cli` it
  starts as a Host Process, by the source, and has not been run with Desktop
  itself.
- **The SDK's own embedded server.** No user need, and whether it loads the
  plugin, and which process is its Host Process, is unknown.
- **Workspaces**, a location with a `workspaceID`. No user need.
- **Two Host Processes serving one session at once.** A Worker's
  `opencode run --session` report to a `--standalone` Lead would make the
  shared service run the Lead's session beside its private server, by the
  source; leading Workers is restricted to the shared service, as above, so
  that no supported arrangement causes it, and #455 revisits it for the
  servers it adds.
- **Every operating system other than Linux.** No test environment, as for
  Codex and Claude Code.
An OpenCode started with `--pure` or `OPENCODE_PURE` loads no plugin and
publishes nothing.

### Agent-facing Issue-work skill

Codex, Claude Code and OpenCode consume the same bundled Agent Skills
payload. The short main workflow reads the repository's instructions, checks
that the installed Dashpot version matches the skill, resolves one fresh Issue, confirms
the Agent Session's Worktree, establishes and verifies its Issue Binding,
follows the repository workflow, and stops the Agent Run only after delivery
and CI are complete. Dispatch and refusal recovery are separate references so
an ordinary in-place opt-in does not load Worktree and harness detail.

`work start` resolves the Issue before it writes anything, so a new Issue
Binding fails early when the session cannot reach the Issue Source. `work
show` reads only local state, so a session that keeps its Agent Run, after a
move or a resume, reruns `issue show` before it continues. On a credentials
failure ([Credentials in a linked Worktree](installation.md#credentials-in-a-linked-worktree))
the skill has the agent stop and tell the person, and never switch to or
borrow credentials it was not given. Any arrangement the person set up, or
mechanism the repository's agent instructions name, still applies.

Once the run has stopped, the skill takes the session out of its Issue
Worktree, which a live or idle session keeps from
[Cleanup](#agent-sessions-and-worktree-cleanup). A Claude Code session that
entered with `EnterWorktree` returns with `ExitWorktree(keep)`, and enters
the same Worktree again for follow-up changes
([ADR 0085](adr/0085-return-a-claude-code-session-before-entering-another-issue-worktree.md)).
A root OpenCode session on the shared service moves itself to the
Repository's main Worktree
([ADR 0094](adr/0094-let-a-root-opencode-session-move-itself-for-issue-work.md)).
A Claude Code session started in the Worktree can leave it only for another
Worktree, and a Codex session cannot leave it itself, so for those, and for
an OpenCode move that fails or that a session off the shared service does
not make, the skill tells the person what still holds the
Worktree and how it is released, as the Cleanup blocker's way out does.

When work needs another Worktree, the skill delegates path, Branch, base,
collision, and rollback policy to `issue show` and `worktree create`. Claude
Code relocates the running session with `EnterWorktree`. A session already
inside an entered Worktree first returns with `ExitWorktree(keep)`, after
finishing the current Issue when the move is to another one. When
`EnterWorktree` still refuses, the skill hands the work to a fresh Claude Code
session started in the Worktree with one quoted `cd <worktree> && claude`
command, which does not promise working `gh` credentials there
([#274](https://github.com/ned2/dashpot/issues/274)). A root OpenCode
session on the shared service moves itself with OpenCode's
session-move tool (`opencode.session.move`, or `opencode.session_move` before
2.4.0), on the authority of the person's request to work on the Issue in that
Worktree (ADR 0094). It moves only once every Sub-agent and background
command it started has ended, calls the tool alone in its step, and runs no `work`
command and none of the Issue's work in the Worktree until the next step's
`pwd` and `integrate opencode --status` confirm it arrived: the move takes effect when the step ends, and the tool
reports it before then. A bound run moves with it as a Live Relocation, so
`work show` there retains it; an unbound session runs `work start`. A refused
or unconfirmed move, like a session whose `--status` reports any other
Host Process mode
([ADR 0108](adr/0108-keep-opencode-self-move-and-leading-workers-on-the-shared-service.md)),
falls back to a new OpenCode session started in the
Worktree with `opencode <worktree> --prompt`, after a session that arrived
without Dashpot's record of it has moved back
([acceptance](spikes/opencode-v2-self-relocation-acceptance.md)). Codex prefers a
sequential resume of the same Agent Session with `codex resume <session-id> -C
<path>`: the old client releases the thread by exiting, and the resumed turn
must publish fresh lifecycle evidence. Codex itself keeps a competing client
read-only until the owner exits, and that client publishes no hooks
([thread ownership](agent-harness-server-client-reference.md#thread-ownership-and-competing-resume)).
An active run first declares its exact target with `work
relocate <path>`; the resumed hook moves that same run only after the old client
is no longer live, and `work show` verifies the preserved binding. An unbound
session still runs `work start` after arrival. Codex versions that cannot
perform that resume use a disclosed fresh-session fallback, which creates a
new Agent Session and cannot preserve the old run. A person may instead run
`/cd <path>` in the live Codex client to keep the model's context: Codex forks
the conversation into a new thread there, so Dashpot observes a new Agent
Session with its own hook `session_id`, which declares its own Issue work
with `work start` after the old session ends its run with `work stop`
([working-directory change](agent-harness-server-client-reference.md#working-directory-change-and-worktree-commands)).
At 0.166.0 the fork's `SessionStart` reports `source` `fork`, and the old
session stays live where it was until Codex unloads it about a minute later.
No model tool moves a Codex session, so only a person, or an external
controller ([#148](https://github.com/ned2/dashpot/issues/148)), moves one
([departure spike](spikes/codex-root-session-departure-spike.md)).
A shell tool's `cd` remains
repository preparation rather than session relocation.

Each refresh checks that a session's recorded process is still the one that
published the record. A graceful `SessionEnd` removes the session's record and
ends the session's Agent Run in the Work Store, wherever in the Repository's
worktrees it is recorded
([ADR 0015](adr/0015-reconcile-the-agent-run-at-session-end.md)). There are
three exceptions, two of them for Codex. In the declared resume of
[ADR 0029](adr/0029-preserve-agent-runs-through-declared-codex-relocation.md),
`SessionEnd` preserves the pending run before removing the old client's hook
record. A managed daemon's `SessionEnd` leaves the run to a settler, which
ends it about 10 s later unless the daemon was stopped or restarted
([ADR 0086](adr/0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md))
or the session has started again at the run's Worktree
([ADR 0164](adr/0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md)).
A Claude Code supervised worker's `SessionEnd` also leaves the run to a
settler, which ends it 30 s later unless the session has started again
([ADR 0187](adr/0187-settle-a-background-claude-code-sessions-end-by-whether-it-starts-again.md)).
A Codex run that a `SessionEnd` ends, at once or through its settler, leaves its
session an [Ended-Run Notice](domain-language.md), which the session's next turn
is told
([ADR 0176](adr/0176-tell-a-resumed-codex-session-that-its-agent-run-ended.md)).
A `SessionEnd` is refused
only when the session's record is newer, or names a different Host Process from
the one the end names. A refused end changes nothing: the record, the session's
Agent Run and its records in other stores stay as they were, no settler starts,
and the hook's outcome says `unchanged`. The one exception is a replaced Claude
Code worker's end, which still ends the orphaned run it continues when the
process the record names is gone
([ADR 0075](adr/0075-end-an-orphaned-run-at-its-replacements-session-end.md)).
Where only one of the two names a process, as when a
hook's ancestry probe failed, the end is accepted as that process's
([ADR 0132](adr/0132-refuse-a-session-end-only-on-another-named-host-process.md),
[ADR 0205](adr/0205-let-a-refused-session-end-change-nothing-and-an-accepted-one-speak-for-its-process-in-every-store.md)).
A session that was killed, or whose `SessionEnd` hook never ran, is dropped
quietly and its stale record and lock file are cleaned up, unless it leaves
an Orphaned Agent Run behind, which keeps the record for when it was last seen
(see below). When the
process cannot be observed at all (for example from another PID namespace,
below) the session is shown with `unknown` state rather than assumed to have
exited. `dashpot integrate <harness> --status` classifies every session
record as live, unknown, stale, or unreadable and lists the stale ones, which
is where to look when lifecycle events seem not to be delivered.

Every hook record carries the harness's own Agent Session Identity (its hook
`session_id`) beside the host process the hook observed from outside any
sandbox. Observation joins a Work Store record to its hook record by that
harness-scoped native identity, with compatible process evidence. Missing named
evidence produces unknown activity; another conversation on the same backend
cannot supply its state. Legacy unnamed runs remain unresolved and do not
consume a named hook observation.
Liveness and orphan detection still follow the host process: a session's
hooks always run on the host, so its record names the harness process even
when the session's own commands cannot see it.

A recorded Host Process is judged in the PID namespace it was recorded in
([ADR 0131](adr/0131-judge-session-liveness-in-the-recorded-pid-namespace.md)).
Wherever Linux names one (`/proc/self/ns/pid`), the hook record's
`sessionProcess` and the Work Store record's carry it as `pidNamespace`
beside the PID and start time. Dashpot probes a recorded process only from
that namespace: one recorded in another, such as a session in a
devcontainer observed from the host or the reverse, has `unknown` liveness
for the reason `isolated-namespace`, so its hook record is not pruned and
its Agent Run is not orphaned; one recorded in Dashpot's own namespace is
probed even inside a container, so a harness running in the same container
is live or gone as anywhere else, and a command there finds it in its
ancestry. A record that names no namespace, written before Dashpot kept one
or on a host without `/proc` such as macOS, keeps the earlier rule: inside a
sandbox's or container's PID namespace its process is unknown, and elsewhere
it is probed. When a hook could name no Host Process, the session's unknown
liveness is reported with the reason the hook recorded, such as
`isolated-namespace`.

A record is untrusted input, so a malformed one never stops observation of
the others. A hook record whose `cwd` holds a NUL, or whose version,
`sessionId`, harness or state is malformed, is reported unreadable
(`agent-session-record-unreadable`); one whose `sessionProcess` or
`repositoryRoot` is malformed, such as a PID outside 1 to 2³¹−1 or a path
holding a NUL, is read without that field and reported degraded
(`agent-session-record-degraded`). A malformed `subagentProcesses` entry is
reported the same way, and leaves that one Sub-agent's Host Process unknown,
so it stays listed rather than being judged by the session's own process. The
session's next hook event writes the entry back as `null`, which reads the same:
no event claims or drops that Sub-agent, and no process's exit unlists it. It
goes at its own stop, whichever process publishes it, or when a person runs
`dashpot work forget-subagents`
([ADR 0225](adr/0225-keep-a-sub-agent-whose-host-process-is-recorded-unreadably-listed-as-unknown.md)).
The same holds for each Sub-agent that has no entry of its own in a record whose
`sessionProcess` is malformed, though not in one whose `sessionProcess` is
`null` or absent, which names no process
([ADR 0234](adr/0234-read-a-sub-agent-as-unknown-where-its-records-own-host-process-is-unreadable.md)).
It holds for every Sub-agent of a record whose `subagentProcesses` is there but
is not an object, `null` included, since which of them it tagged is lost
([ADR 0262](adr/0262-read-every-sub-agent-as-unknown-where-its-records-host-process-tags-are-unreadable.md)). A
malformed `subagentParents` entry leaves that one Sub-agent's parent unknown,
and is read again at the session's next hook event. A record without a harness is a Codex one, as before. A Work Store record
naming such a PID is reported unreadable, as any malformed Work Store record
is.

## Issue work opt-in

The installed `dashpot-issue-work` skill is the agent-facing workflow for these
commands. An Agent Session declares which Issue it is working on from inside
the session, at the Worktree where the work happens:

```bash
dashpot work start 123         # a bare Issue Number
dashpot work start '#123'      # the same Issue, # quoted for the shell
dashpot work start owner/repository#123   # or a full Issue Reference
dashpot work show              # list active Issue work at this worktree
dashpot work relocate ../target-worktree  # preserve this Codex run across resume
dashpot work relocate .        # cancel a pending move after resuming here
dashpot work stop              # end this session's run; the session stays alive
dashpot work stop --session KEY  # end the orphaned run of a session that is gone
dashpot work forget-subagents SESSION_ID  # forget an ended session's sub-agents
dashpot work forget-subagents SESSION_ID --agent ID  # or one, of a live session too
dashpot work assign 124 --worker ID --worktree ../w124  # a Lead assigns a Worker
dashpot work unassign ID       # end that Worker Assignment
```

A bare number and its `#`-prefixed form resolve to the same Issue; Local
Issue Markdown Projects also accept the Issue's slug.

`dashpot work start` resolves the Reference against the Project configured at
that worktree, requires it to identify exactly one currently observed Issue,
and atomically records the resulting durable Issue Identity in the Project-local
Work Store (`.dashpot/state/work/`). Running `start` again switches the session
to a new Issue. A session holds one active run across the linked Worktrees of
its Git Repository
([ADR 0009](adr/0009-hold-one-agent-run-per-session-across-worktrees.md)),
and its own hooks say where it is: the freshest current hook record for the
session
([ADR 0134](adr/0134-place-a-session-by-its-freshest-current-hook-record.md))
across the stores of every Worktree `git worktree list` reports (for a
submodule, its checkout rather than the Git directory Git lists), plus the
global store. When that record places the session at the Worktree where
`start` runs, a run it still holds at another Worktree is a move the hooks
did not carry (a Claude Code shell `cd` into a nested Worktree, for
instance): `start` ends it and reports
`switched from <ref> at <old Worktree> to <ref> at <new Worktree>`. When it
places the session elsewhere, the command is running where the session is
not — a tool call that changed directory, or a sub-agent's shell — and
`start` refuses, names that Worktree, and writes nothing. `stop` ends the
session's run wherever in the Repository it is recorded. A session with no
hook record anywhere is refused, and nothing is written: Issue work needs the
harness hooks installed and a hook record that confirms the session
([How the session is identified](#how-the-session-is-identified)), and the
refusal names the `dashpot integrate <harness> --status` check to run. Runs
recorded by an older Dashpot, or across independent clones, keep the
`work-session-conflict` warning. Once recorded, the binding survives
repository renames, Issue Reference edits, Local Issue moves, and transfers
between configured Projects.
The ordinary TUI continues to show current References; raw identities remain in
headless output and diagnostics.

Run inside an Agent Session, `dashpot work show` ends with that session's
recent outcomes from the [Event Log](installation.md#read-the-event-log):
its hook and `work` command outcomes, Agent Session and Agent Run changes,
and failures, at most 20 from the last 7 days, oldest first. They are read
from every Worktree of the Repository and the machine-local fallback, one
day at a time and only as far back as needed. A session with no such
events, or a command no supported session encloses, adds nothing, and the
Issue work lines above them are unchanged. `dashpot events --session ID`
reads the rest.

Under an Agent Run whose session has sub-agents listed as working, in any
Worktree of the Repository, `dashpot work show` adds an indented line naming
them. They hold the run running until the harness reports each one stopped,
which one that was stopped or interrupted, or for Codex failed, may never do: a
Codex child interrupted through its own thread
([#374](https://github.com/ned2/dashpot/issues/374)) or, by Codex's source,
failed by an API error ([#394](https://github.com/ned2/dashpot/issues/394)), or
a Claude Code sub-agent its session stops with `TaskStop`, or one a headless SDK interrupt
kills ([#419](https://github.com/ned2/dashpot/issues/419)). So the line names the
harness's way to end the session if none is still working, as the
[`sub-agent` blocker](#sub-agents-and-worktree-cleanup) does.

### One Pull Request, several Issues

A session that rolls several Issues into one Pull Request binds one of them,
the primary Issue, and keeps that Issue Binding until the work is finished
([ADR 0254](adr/0254-bind-one-issue-when-one-pull-request-closes-several.md)).
The Pull Request names every Issue it closes, gives each GitHub Issue its own
closing line (`Closes #124`), and says in its body which were rolled in.

A rolled-in Issue shows no Agent Run of its own in Dashpot, and that is
expected: the Issues pane and its Issue view show no activity from this work.
In a GitHub Project its Issue view does list the Pull Request, as a Linked Pull
Request, once that is open. Running `dashpot work start` on a rolled-in Issue
does not add it: it switches the session's run to that Issue.

The same holds for a Worker whose Lead gives it several Issues for one Pull
Request. The Lead assigns it to the primary Issue alone
([Worker Assignments](#worker-assignments)), and the others never read
`running` for it.

### Worker Assignments

A Lead running the bundled `dashpot-execute-issues` skill holds one Agent Run
bound to its Arc, while its Workers implement other Issues in their own Issue
Worktrees. A Worker shares its Lead's Agent Session, so it can hold no Agent
Run of its own. Instead the Lead declares a Worker Assignment for each Worker
it launches, from its own shell
([ADR 0096](adr/0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md)):

```bash
dashpot work assign 124 --worker <agent-id> --worktree ../repo-124
dashpot work unassign <agent-id>
```

`assign` confirms the Lead's session and its one active Agent Run, which must
not still be recorded under an earlier, gone Host Process, and resolves the
Issue as `start` does. A Claude Code Lead's next hook event continues such a
run; a Codex or OpenCode Lead recovers it with `work start`, which ends its
assignments, and assigns each Worker again. It requires the Worker's identity, as the
harness's launch returned it, to be a Sub-agent the Lead's own hook records
list as working, by the rule the Issues pane applies below. It also requires
the Worktree to be one of the Repository's. Anything else is refused with
nothing written. A refusal that names no listed Sub-agent can also mean the
harness has not yet published the Worker's start, so retry once it has; a
Worker that already finished cannot be assigned. The identity is:

- **Claude Code:** the `agentId` the Agent tool returns.
- **Codex multi-agent v1:** the `agent_id` that `spawn_agent` returns.
- **Codex multi-agent v2:** `spawn_agent` returns only a task name, so the
  Worker reports its shell's `CODEX_THREAD_ID` and the Lead assigns that.
- **OpenCode:** the `sessionID` the `subagent` tool returns.

The assignment is held on the Lead's run and changes nothing else about it:
not its Issue Binding, run identity, Observation Location, relocation state or
`startedAt`. A Worker has one at a time: assigning it to another Issue or
Worktree replaces the one it had, and the command says `reassigned`.
A relocation or an Orphaned Agent Run's continuation carries it.
`work stop`, any `work start` (one on the run's own Issue restarts the run),
and the run's end at `SessionEnd` end it, and `stop` and `start` name the
assignments they ended. `work show` lists each assignment under its run, and
whether the Lead's records list the Worker as working, list it with unknown
liveness, or do not list it, as the Issues pane would report it, with how many
listed sub-agents descend from it. One below two nested Workers is counted for
both, as both their Issues count it. An asking Worker's line says since when it
has asked. A Claude
Code Worker that is not listed may be waiting on background work of its own,
and the line says so. The session's other sub-agents are counted after the
Workers, those of unknown parentage apart. In
`dashpot --json`, each Agent Run carries its assignments as
`workers`, each with its observed `state`, or `null` when nothing reports the
Worker or a sub-agent of its own; `askedAt`, when the oldest ask that holds it
`asking` was opened, or `null` in any other state; `listed`, whether the Worker
itself is listed; and `descendants`, how many listed sub-agents descend from it.

The Issues pane counts an assigned Worker toward its own Issue's `◈` cell,
never toward its Lead's Issue, and only while the Lead's hook records report
the Worker or a sub-agent that descends from it, at any depth
([ADR 0209](adr/0209-count-a-workers-own-sub-agents-as-its-issues-activity.md)):

- **`running`** while the Lead's freshest current hook record lists
  either, and that record's Host Process is the run's own and is live.
- **`asking`** in place of `running` while a permission ask open in that
  record names either
  ([ADR 0249](adr/0249-show-a-worker-that-its-harness-names-as-asking-as-asking.md)).
  Only an OpenCode ask names who asks.
- **`unknown`** while that record's Host Process cannot be observed, or while
  an ended record that
  [kept its Sub-agents](#sub-agents-and-worktree-cleanup) lists either,
  whichever Host Process wrote it.
- **Nothing** otherwise, including once the stops of the Worker and of all
  that descend from it are reported, while its Lead's run is orphaned, or when
  only another Host Process's record lists them. An assignment alone never
  lights an Issue.

The Sessions pane lists each assigned Worker under its Lead for as long as its
assignment lasts, whatever the Worker is doing
([ADR 0252](adr/0252-list-each-assigned-worker-under-its-lead-in-the-sessions-pane.md)).
Its `◈` cell shows the same state as above, and `ACTIVITY` reads `asking 3m`,
`working`, `unknown`, or `not listed` where nothing reports it. Under Claude Code
and Codex a working Worker reads `working, asks ?`, since no ask would name it.

The Issues pane's existing precedence combines assigned Workers with any directly
bound runs. When one Worker on an Issue finishes, any other contributor keeps
the cell lit. No harness reports a Worker's turn state, so a Worker is never
`waiting`.

What each harness reports bounds what either pane can claim:

- **Who asks for permission.** Claude Code reports a prompt without saying
  whose it is, so its Lead reads `asking` and every Worker still reads
  `running`. Under Codex both read `running`. An OpenCode ask from a Worker's
  own sub-agent, such as its reviewer, shows on the Lead alone, since the
  sub-agent's parent is unknown.
- **A stop that is never reported.** A Claude Code Worker stopped with
  `TaskStop` and a Codex child that was interrupted or failed publish no stop
  (for a failed one, [by Codex's source](agent-harness-server-client-reference.md#a-failed-sub-agent-at-01800)),
  so each still reads `running` until the Lead runs `work unassign` or its run ends.
- **A Codex Lead the daemon unloads.** Its run ends, and its assignments with
  it, while its Workers may still work, unless the Lead starts again at its
  run's Worktree within about 10 s of the unload
  ([ADR 0164](adr/0164-keep-the-run-of-a-codex-session-resumed-inside-the-settlers-window.md)).
  A Lead that starts again later is told that its run and its assignments
  ended, and to make them again
  ([ADR 0176](adr/0176-tell-a-resumed-codex-session-that-its-agent-run-ended.md)).
  One whose daemon restarted is told that its run is orphaned, and to make the
  assignments again after `work start`
  ([ADR 0255](adr/0255-tell-a-restarted-codex-session-that-its-agent-run-is-orphaned.md)),
  as is an OpenCode Lead on a new server, and a Claude Code one resumed away
  from its run's Worktree
  ([ADR 0265](adr/0265-tell-opencode-and-claude-code-sessions-that-their-agent-run-is-orphaned.md)).
- **A followed-up Codex Worker** reads as working only when its Lead
  addressed the follow-up by the Worker's thread ID: a follow-up turn
  publishes no start, and one addressed by path is not observed
  ([ADR 0161](adr/0161-observe-a-codex-sub-agents-follow-up-turn-from-the-call-that-starts-it.md)).
- **An OpenCode Worker between executions** reads as not working.
- **What started a sub-agent.** Only Claude Code reports it, in a metadata
  file the hook publisher reads two fields of, never its task text. Under
  Codex and OpenCode, and wherever that file cannot be read, the parent is
  unknown, and the Worker's Issue is active only while the Worker is listed.
- **A Claude Code Worker waiting on a background command or a monitor**, such
  as a CI watch, reads as not working until it resumes, since Claude Code
  reports a stop when the wait begins. One waiting on a sub-agent of its own,
  such as a reviewer, reads as working while that one is listed
  ([ADR 0188](adr/0188-leave-a-claude-code-sub-agent-unlisted-while-it-waits-on-its-own-background-work.md)).

An assignment is attribution only. The Worktree it names is a declaration,
not evidence that the Worker is there. It proves neither that the Worker has
drained nor that it handed back, and gives no authority to move anything.
Cleanup still blocks on every live Sub-agent, assigned or not.

`dashpot work relocate PATH` is the explicit first phase of preserving an
active Codex Agent Run through a sequential resume. It accepts only the live
session's one recorded run, a confirmed Codex Agent Session Identity, fresh
hook evidence at the current Worktree, and an exact linked Worktree target. It
adds a Relocation Intent without changing the Issue Binding, run identity, or
`startedAt`. The old client's `SessionEnd` then retains the pending record. A
hook at the intended target completes the second phase only when no hook record
places a live or unobservable client with that identity elsewhere, in any of
the Repository's hook stores or the global one; completion
moves the same Work Store record, adopts the resumed process, working directory,
and Branch, and clears the intent. A crash between the move's two writes
leaves the run at both Worktrees, and the next target hook, from any process,
finishes the move. For a hook from a session with no intent naming its
Worktree, completion locks no hook store. When the session's freshest current
record places it at neither its origin nor the intended target, the pending run
emits `work-relocation-mismatched`; otherwise concurrent locations emit
`work-relocation-concurrent`. Either case, a missing hook, or unreadable state
leaves the intent unchanged and cannot make `work start` reassign it. A
proven-gone old process permits recovery when `SessionEnd` was lost. `work
relocate .` cancels after the same session resumes at its origin, while `work
stop --session KEY` explicitly ends an abandoned pending run. Claude Code
continues to move its live process with `EnterWorktree` and `ExitWorktree`
instead.

A live session that moves without ending is a Live Relocation
([ADR 0067](adr/0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)).
For Codex, a session-scoped `UserPromptSubmit` at another Worktree of the
Repository, from the Host Process the run records, carries its run there with
its session key, run identity, `startedAt` and Issue Binding, adopting the new
working directory and Branch; the hook reports it as `relocated`. It carries
only when that hook record is the session's freshest, the record it follows
is from the same Host Process and not ended, no `SessionStart` began a new
incarnation at the target since, no other run of the session is there, and
any Relocation Intent names exactly that target, which the carry completes.
Every other event, a sub-agent's included, carries nothing, and an unbound
session stays unbound. Claude Code's designated events are the `PostToolUse`
of `EnterWorktree`, and of `ExitWorktree` with `action: keep`, so a bound
session that enters a Worktree or returns from one takes its run along under
the same conditions; its shell `cd`, which moves the `cwd` of its later
hooks, carries nothing
([ADR 0074](adr/0074-carry-a-claude-code-run-only-on-its-worktree-tools.md)). A run left
at one Worktree while its session's freshest current record places it at
another is reported as `work-session-elsewhere`, naming both; run
`dashpot work start` there or `dashpot work stop`. A `SessionEnd` also
removes the session's older records elsewhere in the Repository, so a record a
move left behind does not read live after the session ends while a shared Codex
process keeps running. It removes those naming the Host Process the end was
accepted as, and those naming none, whose working sub-agents stay listed. It
keeps one that names another Host Process, and, when neither the end nor its own
store's record names a process, one that names any or lists a sub-agent
([ADR 0205](adr/0205-let-a-refused-session-end-change-nothing-and-an-accepted-one-speak-for-its-process-in-every-store.md)).

### How the session is identified

`dashpot work start`, `work relocate`, and `work stop` identify the enclosing
Agent Session through one harness-neutral seam with a
[Harness Adapter](domain-language.md) per supported harness
(`src/dashpot/sessions/harnesses.py`). Both visible and sandboxed commands require a
native identity claim confirmed by its freshest current hook record of the
same harness across the Repository's reachable hook stores; a session with
none is over, and the claim is refused. Visible host ancestry corroborates
the harness and full PID/start-time pair; a sandbox helper never stands in for the host.
Below an `opencode-pty` daemon whose server is gone there is no host left to
compare, but the daemon still says that the shell is OpenCode's, so any other
harness's claim is refused there
([measured at 2.6.7](agent-harness-server-client-reference.md#an-inherited-identity-below-an-orphaned-shell-daemon-at-267)).
Another harness's process above such a daemon only adopted it, as a container's
first process does, so it is not compared either.
A Claude Code host is a process named `claude`, or a worker of Claude Code's
background supervisor: that is named after its version, like the supervisor
and PTY hosts beside it, so it is located only when its argument vector starts
with a measured worker shape
([experiment](spikes/claude-code-supervised-worker-process-spike.md#implications-for-dashpot)).
Claude Code's claimed host PID must also agree when present. Process evidence
alone cannot authorize starting, switching, stopping, or relocating Issue work,
even if only one session hook is currently visible.

A Codex command's claim comes from two variables Codex's shell tool exports:
`CODEX_THREAD_ID`, the thread the command runs in, and `CODEX_SESSION_ID`,
the root thread of its Agent Session, which is the `session_id` every hook
of the session publishes. A root's or a fork's shell carries one thread in
both. A Sub-agent's shell carries its own thread beside its root's, no hook
publishes that thread as a session, and the session's `SubagentStart` pairs
the root's `session_id` with it as `agent_id`. The
[worker mechanics trace](spikes/codex-worker-mechanics-spike.md#5-shared-agent-session)
measured this at 0.160.0 for every lead and worker shell, v1 and v2 workers
alike. So the claim names the root, and the root's hook record confirms it
like any other claim. Neither variable is user-documented: the 0.160.0
source describes `CODEX_SESSION_ID` as the shared root-session identity,
and only the TypeScript SDK's README shows `CODEX_THREAD_ID`. A shell
without a readable `CODEX_THREAD_ID` makes no claim, and one without a
readable `CODEX_SESSION_ID`, as before 0.155.1, claims its thread alone.

A command a Codex Sub-agent runs therefore resolves to its root Agent
Session: from the Sub-agent's shell, `dashpot work show` lists that
session's recent events, and `dashpot integrate codex --status` reports the
root's identity. `work start`, `relocate`, `stop`, `assign` and `unassign`
refuse it as `delegated-session`, naming the Sub-agent and its session,
because a Sub-agent's work belongs to its session's Agent Run
([ADR 0067](adr/0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)),
as an OpenCode child session's command is refused.

#### A Claude Code sub-agent's `work` commands

A Claude Code Sub-agent's shell carries its session's own identity, so the
command cannot tell whose it is. Claude Code's `PreToolUse` hook can, and
Dashpot's refuses a Sub-agent's `work start`, `stop`, `relocate`, `assign`,
`unassign` and `forget-subagents` before they run
([ADR 0253](adr/0253-refuse-a-claude-code-sub-agents-issue-work-commands-in-a-hook.md)).
The Sub-agent is told that they belong to the main session, and nothing else in
the same Bash call runs. `work show` still works, and so does every command of
the main session, one started with `--agent` included.

This is a safety net, so a Sub-agent is still told to leave these commands
alone. A hook that fails lets the command run, as it does one it cannot read
from the text, such as `bash -c 'dashpot work stop'`. Claude Code starts the
hook only for a Bash call that names `dashpot work`, and for some others, such
as one with `$(…)`. It adds some tens of milliseconds to those and
nothing to the others.

New Agent Runs use a deterministic harness-prefixed SHA-256 digest of the native
session ID as their storage key. Full stored identity remains authoritative:
a conflicting or unreadable destination is refused. Existing process-keyed
records carrying native IDs remain selectable without passive renaming;
observation and continuing relocation preserve their run identity, `startedAt`,
Issue Binding, and Relocation Intent. Explicit `work start` retains the selected
storage key and keeps its documented new-run/switch semantics.

An unnamed legacy record cannot prove ownership, even when its process differs
from the current runtime: a resumed conversation can change processes. Any such
record of the same harness in a linked Worktree blocks implicit adoption or new
work beside it. Inspect `dashpot work show` at that Worktree. Once its recorded
process is proved gone, use `dashpot work stop --session KEY` there to end exactly
that run, then declare fresh work from the intended named session. A live or
unobservable recorded process refuses external stop; for a legacy record with
neither native identity nor process evidence, the explicit key is the supported
recovery selection. Never reconstruct its Issue Binding from a Branch, Worktree,
or conversation history. These intentional legacy restrictions are documented in
[ADR 0038](adr/0038-isolate-native-agent-session-identities.md).

A missing, unreadable, ended, gone, cross-harness, or PID-mismatched hook
record refuses the opt-in with a message naming the record and the
`dashpot integrate <harness> --status` check to run, and writes nothing. When
the environment names live sessions of both harnesses — a Codex session
started from inside a Claude Code shell inherits both — the opt-in is refused
as ambiguous until `DASHPOT_AGENT_SESSION=<harness>:<session id>` states which
session the command belongs to; that explicit claim is validated like any
other. `dashpot integrate <harness> --status` reports the identity the
current environment claims for that harness and whether its hook record here
confirms or rejects it, which is the first thing to check when a sandboxed
`work start` is refused. The report also compares the claim with the enclosing
harness, as `work start` does. An identity that a shell of OpenCode inherited
from Codex is therefore reported as rejected, below a running server and below
an orphaned `opencode-pty` daemon alike. Where neither a harness process nor
its shell daemon can be seen, as from a sandbox, the hook record alone confirms
the claim. The report confirms only the identity `work` goes by. When
the environment names live sessions of two harnesses, it reports each as
ambiguous and names both. When `DASHPOT_AGENT_SESSION` names another harness's
session, it reports the harness's own identity as overridden and names the
session that `work` goes by instead. An identity whose hook record does not
confirm it is rejected, and makes no other identity ambiguous.

The Work Store is the sole authority for Issue association. Collection
correlates each recorded run with the hook's lifecycle observations by Agent
Session Identity (see
[Agent session observation](#agent-session-observation)); a hook record
that carries a global Issue binding (the retired
`DASHPOT_ISSUE_ID`/`DASHPOT_ISSUE_REF` environment convention) is rejected with
a diagnostic pointing at `dashpot work start`, never silently combined. When a
session is gone but its Work Store record remains, that record is an Orphaned
Agent Run: it stays listed with `orphaned` set, `state` unknown,
`lastActivityAt` when the session was last seen, and `hostRestarted` when the
host has booted since its process started. Resuming the same conversation at
the same Worktree continues it, keeping its Issue Binding, when its harness
runs one session per host process (Claude Code; not Codex) and the recorded
process is proven gone; the hook then tells the resumed agent so
([ADR 0053](adr/0053-continue-an-orphaned-agent-run-when-its-session-resumes.md)). The Sessions pane's `y`
copies the resume command, and `dashpot work stop --session <key>` ends a run
that will not be resumed. Dashpot never reassigns Issue work. It ends a run on its own only when the harness delivers
its session's graceful `SessionEnd`, except that a declared Codex relocation
retains the run until verified resume or explicit stop. Ending evidence must
match the recorded runtime, and conditional deletion rechecks the complete run
under its record lock so delayed evidence cannot clear replacement work. A killed session
without a valid target continuation still leaves visible work for a person to
end.

---
status: amended
date: 2026-12-28
amended-by: 0209-count-a-workers-own-sub-agents-as-its-issues-activity.md, 0213-let-a-person-remove-a-finished-worktree-while-sub-agents-are-listed.md
---

# Leave a Claude Code Sub-agent unlisted while it waits on its own background work

Amended by [ADR 0209](0209-count-a-workers-own-sub-agents-as-its-issues-activity.md):
while a Worker waits on a Sub-agent it started, that Sub-agent's listing keeps
the Worker's Issue active. The Worker itself stays unlisted.

Dashpot lists a Sub-agent as working from its `SubagentStart` until its
`SubagentStop`
([ADR 0016](0016-hold-a-session-running-while-its-sub-agents-work.md)). A
Claude Code sub-agent can end its turn while a background command, a monitor
or a sub-agent of its own still runs. Claude Code publishes `SubagentStop`
then, and resumes the sub-agent when that work ends. In between, Dashpot does
not list it ([#472](https://github.com/ned2/dashpot/issues/472)), so:

- it does not hold its session running;
- Cleanup's `sub-agent` blocker does not cover it
  ([ADR 0066](0066-block-worktree-removal-while-a-sub-agent-is-working.md));
- an Issue it is assigned to as a Worker does not read `running`
  ([ADR 0096](0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md)).

The question was whether a hook tells such a stop from a final one. It was
measured on Claude Code 2.1.358 through Dashpot's real publisher
([reference](../agent-harness-server-client-reference.md#sub-agents-waiting-on-their-own-background-work-at-21358),
[trace](../spikes/measurements/issue-472-claude-trace.jsonl)):

- **The stop does not say.** A waiting sub-agent's `SubagentStop` has the
  fields a final one has, with `stop_hook_active` false in both. None of them
  is named for a wait. The trace keeps the names of all of them, but not
  every value: those it leaves out include the last message, the effort, the
  session's crons and the transcript's path.
- **`background_tasks` is the session's, and names no owner.** Claude Code
  [documents](https://code.claude.com/docs/en/hooks) that scope. Every stop
  lists each running task of the session, the stopping sub-agent included. A
  sub-agent's final stop listed the Lead's command and a waiting sibling's.
- **The resumption is a second `SubagentStart`** under the same `agent_id`,
  followed by a second `SubagentStop`.
- **Nothing reports a command's end.** A nested sub-agent's end is its own
  `SubagentStop`.
- **A wait can end with no hook of the sub-agent's.** `TaskStop` on a waiting
  sub-agent ends its command and publishes neither boundary.
- **The owner is named once, by the call that starts the task.** Its
  `PostToolUse` carries the sub-agent's `agent_id` and the task's id.
- **No `if` tried selects only those Bash calls.** A hook's `if` takes
  permission rule syntax, which documents `Bash(run_in_background:true)` for
  deny and ask rules. A `PostToolUse` hook with it fired for none of them,
  while one with `Bash(*)` fired for every Bash call.

## Decision

A waiting Claude Code sub-agent stays unlisted. Its `SubagentStop` ends its
listing and its next `SubagentStart` begins another, as they do now. Dashpot
says so where a person would otherwise rely on the list:

- the `sub-agent` blocker, and `dashpot work show` of a session's listed
  sub-agents and of an assigned Worker that is not listed, say that a Claude
  Code sub-agent waiting on background work of its own is not listed until it
  resumes. The dashboard's Cleanup dialog says so in its Details, where it
  holds the rest of the blocker's text;
- a Cleanup preview that offers to remove a Worktree, and
  `dashpot worktree check` when it reports one removable, say that such
  sub-agents are not checked. Usually no blocker shows there, so this is where
  the gap matters most;
- the bundled `dashpot-execute-issues` skill lists it under
  [Known Dashpot gaps](../../src/dashpot/skills/dashpot-execute-issues/SKILL.md#known-dashpot-gaps).

## Considered options

- **Keep a sub-agent listed when its stop reports any other running task.**
  Rejected: a finished sub-agent's stop reports its siblings' and its
  session's tasks too. It would stay listed, and block the Cleanup of every
  Worktree of the Repository, for as long as work that is not its own runs,
  which has no bound when the Lead runs a server.
- **Infer the owner from the stops before it.** A task that the Lead's last
  `Stop` did not list, with no prompt since and one sub-agent live since,
  should be that sub-agent's. Replayed over the trace by the reviewer of this
  change (the replay is not retained), that rule gave no wrong answer, and
  none for the nested wait.
  Rejected: with several Workers live, the case this matters for, it usually
  has no answer, so a waiting Worker would be listed only some of the time.
  It also assumes the session starts no task without a prompt, which was not
  measured.
- **Subscribe `PostToolUse` for every Bash call, and keep each background
  task's owner.** This is exact: a stop is a wait when it lists a task the
  stopping sub-agent started, and any later stop that no longer lists the
  task ends the wait, after `TaskStop` too. Rejected on the cost
  [ADR 0006](0006-observe-agent-activity-at-turn-boundaries.md) measured for
  a publisher run at a tool call, here at every Bash call, which
  [ADR 0161](0161-observe-a-codex-sub-agents-follow-up-turn-from-the-call-that-starts-it.md)
  declined again for every tool. It would also hand the publisher the output
  of every command. Neither a small filter in front of the publisher nor an
  `async` hook, which could land after the stop, was tried; this is the
  option to cost first if the gap proves too expensive. A sub-agent that
  left a server running would stay listed until the server ended, as Claude
  Code would still resume it then.
- **Subscribe only the matchers `Agent` and `Monitor`.** Each fires once per
  launch and names both ids, so waits on those two would be exact. Not taken
  here: it leaves out the background command, the usual wait. While a nested
  sub-agent works it is listed itself and holds the blocker, so what is lost
  is the waiting Worker's Issue activity, which
  [#477](https://github.com/ned2/dashpot/issues/477) owns.
- **Read the owner from the sub-agent's transcript.** `SubagentStop` names
  the file, which in these runs recorded each task's id (the retained trace
  does not show it). Rejected on the observation scope
  ADR 0161 set: a transcript is the harness's private record of the
  conversation, in a format that can change in any release.
- **Read the notice the Lead gets.** Claude Code tells the Lead, in a prompt,
  that the sub-agent waits on its own background work. Rejected: its status
  is `completed`, as for a finished sub-agent, and the rest is English prose.
- **List it for a fixed time after its stop.** Rejected: ADR 0016 declined to
  time a sub-agent on a clock.

## Consequences

- Between its two listings a waiting sub-agent blocks nothing. A command
  that runs inside a Worktree still blocks that Worktree as a `process`
  ([ADR 0104](0104-block-worktree-removal-while-a-process-runs-inside-it.md)),
  but one that runs elsewhere, such as a CI watch in the main checkout, does
  not. Cleanup still refuses a dirty Worktree.
- A sub-agent that hands its report back while its command runs waits in the
  same way, and resumes when the command ends.
- The decision is worth revisiting if Claude Code marks such a stop, names a
  background task's owner in `background_tasks`, or makes a hook's `if` honour
  `Bash(run_in_background:true)`. The last would still miss a command that its
  timeout moves to the background, since that call never asked to run there.

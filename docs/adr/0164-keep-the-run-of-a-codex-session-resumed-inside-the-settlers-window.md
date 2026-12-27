---
status: amended
date: 2026-12-27
amended-by: 0176-tell-a-resumed-codex-session-that-its-agent-run-ended.md
---

# Keep the run of a Codex session resumed inside the settler's window

[ADR 0086](0086-orphan-runs-of-a-stopped-or-restarted-managed-codex-daemon.md)
hands the end of a daemon-hosted Codex session's Agent Run to a settler. It
watches the managed daemon for 10 s after the `SessionEnd` and ends the run if
the daemon is still running. It does not look at the session. A session
resumed at the same Worktree inside those 10 s was working again when the
settler ended its run, and went on with no Issue Binding, although
`work show` had named the Issue a moment earlier
([#717](https://github.com/ned2/dashpot/issues/717)).

This was measured on `codex-cli` 0.180.0 on Linux, with Dashpot's real hook
publisher
([harness reference](../agent-harness-server-client-reference.md#resume-inside-the-settlers-window-at-01800),
[trace](../spikes/measurements/issue-717-codex-trace.jsonl)):

- The run was lost each time the resumed session's `SessionStart` came inside
  the window. It was lost when the resume was retried until the daemon let the
  thread go, when it was started after the thread had closed, and when it
  carried no launch options. It was lost, too, when a resume with no launch
  options started as soon as the client had exited: the daemon then ended the
  thread it still held and started it again.
- A resume that carries launch options, as the bundled skills' resume commands
  do, runs in **its own client process**. That client is the session's new
  Host Process, and the daemon lives on beside it. A resume with no launch
  option is hosted by the same daemon.
- `SessionStart` comes with the resumed session's first turn, not when the
  client opens.

## Decision

A session that starts again at its run's Worktree inside the window keeps the
run. At each poll that finds the daemon live, the settler reads the session's
freshest hook record. The session has resumed when that record:

1. carries the same harness and Agent Session Identity as the deferred end;
2. places the session at the Worktree that holds the run;
3. has not ended; and
4. carries a `SessionStart` later than the deferred `SessionEnd`.

What happens to the run then depends on the Host Process the record names:

- **The same daemon.** The run is left as it is. It already names this
  session and this Host Process, and the thread's next unload publishes a
  `SessionEnd` of its own.
- **Another process, observed live.** The run is handed to that process. It
  keeps its identity, `startedAt`, Issue Binding and Worker Assignments, and
  only its recorded Host Process and label change. That client's own
  `SessionEnd` then ends the run at once, as ADR 0015 has it.
- **Another process, proved gone.** Nothing is handed over. The daemon's
  unload stands, and the run ends at the deadline.
- **A process that cannot be observed, or that the record does not name.**
  Nothing is handed over while that is so. If it is still so at the deadline,
  the run is left as it is rather than ended, as ADR 0086 leaves the run of a
  daemon it cannot observe. Unknown is evidence of neither.

The settler acts at the first poll that sees the resume, within about half a
second. A daemon stopped after that poll therefore cannot orphan a run whose
session is already live in its own client. One stopped between the
`SessionStart` and that poll still can.

After a hand-over the settler watches the session's record for 2 s more. A
client that quits just as the run is handed to it can have looked for its run
while the run still named the daemon, and so have ended nothing. When the
record shows that the session has ended, the settler ends the run itself, if it
is still exactly as it was handed over.

Any other run of the session that still names the daemon ends at the hand-over,
such as the copy an interrupted Live Relocation leaves at another Worktree. The
session did not start again there, so the unload stands for it.

The hand-over is the write
[ADR 0053](0053-continue-an-orphaned-agent-run-when-its-session-resumes.md)'s
continuation makes, through the same function: a compare-and-replace under the
run's lock. It loses to a `work start`, `work stop` or `work relocate` that
changed the run first, and to another settler. A run that carries a Relocation
Intent is never touched, as before. The settler's `hook.outcome` reports
`continued` for a hand-over, `unchanged` for a run left as it is, and `ended`
as before, or when it ended a run it had handed over. ADR 0053's rule for hooks
is unchanged: a hook still continues no run whose recorded Host Process is
live. Only the settler does, on the evidence above.

### Why this is not adopting a run on a reappearing identity

ADR 0029 and ADR 0053 refuse to infer continuity because an identity
reappears, and
[ADR 0072](0072-keep-every-codex-host-process-non-exclusive.md) refuses to
read a Codex Host Process's exit as the end of one session. Neither inference
is made here. The daemon published this session's own `SessionEnd` and lived
on, so the end of the first incarnation was observed, not inferred. The second
incarnation's `SessionStart` was observed after it. Codex's thread writer lock
keeps the two from overlapping. The run was still active, because the settler
had not yet ended it. After the deadline there is no run to keep, and nothing
is brought back.

## Considered options

- **Keep the run only for a start on the same daemon.** This was the triage
  direction. Rejected: the resume the Issue reports runs in its own client, so
  the rule would not have covered it.
- **Leave the run under the daemon, whichever process resumed.** Rejected. The
  client's later `SessionEnd` names another Host Process than the run's, so it
  ends nothing. The run would stay bound to a live daemon until someone
  stopped it. Until then `work start` and `work relocate` from the resumed
  client would be refused, as another live runtime's run, and `work assign`
  refuses too.
- **Hand the run over from the resumed session's own hook.** Rejected. That
  hook sees a live daemon named in the run, and no evidence that the daemon let
  the thread go. The settler holds that evidence.
- **Flag the ended run instead of keeping it.** Rejected. A flag asks the
  person to repair what Dashpot has the evidence to keep.
- **Watch for longer than 10 s.** Not taken here. The window was sized to tell
  a stopped daemon from an unload. A longer one would list the runs of sessions
  that really ended, against a live daemon, for that much longer.

## Consequences

- Amends ADR 0086. "Nothing is continued or adopted. The settler only ends or
  leaves a run" no longer holds for a session resumed inside the window, and a
  daemon live at the deadline ends only the runs of sessions that did not
  resume. Its consequence that a resumed thread looks bound "until the settler
  ends it" is replaced by this decision.
- Amends [ADR 0015](0015-reconcile-the-agent-run-at-session-end.md): a settler
  that sees the daemon still running does not end the run of a session that has
  resumed.
- Amends [ADR 0029](0029-preserve-agent-runs-through-declared-codex-relocation.md):
  "an undeclared `SessionEnd` still ends the run" has this exception, at the
  run's own Worktree only. A declared relocation is still the only way a
  sequential resume moves a run to another Worktree.
- Amends [ADR 0067](0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md):
  this is a further route by which a run keeps its identity, `startedAt` and
  Issue Binding across a boundary.
- Amends ADR 0072: "Codex does not continue in any mode" has this one
  exception. Every Codex Host Process stays non-exclusive, and a run whose
  Host Process is gone is still recovered with `work start`.
- **A later resume still loses the run.** The daemon unloads a thread about
  60 s after its last client leaves, so the window closes about 70 s after the
  exit. A resume with no launch options opened before then makes the daemon end
  the thread at once, so its window starts when that client opens. Because
  `SessionStart` comes with the first turn, a session resumed in time but
  prompted later is lost too. The bundled skills tell the user to wait about a
  minute before resuming, which lands on that edge. The resumed session checks `work show` and runs `work start` when it is unbound. At the
  run's own Worktree that check no longer names a run about to end, unless the
  `SessionStart` came in the last moments of the window.
  [ADR 0176](0176-tell-a-resumed-codex-session-that-its-agent-run-ended.md)
  has the hook tell such a session that its run ended.
- For up to about half a second after the `SessionStart`, the run still names
  the daemon, and a `work start` or `work relocate` from the resumed client is
  refused as another live runtime's run. Repeating the command works.
- A client that quits as its run is handed over, and whose `SessionEnd` hook
  takes more than 2 s from looking for its run to removing its record, still
  leaves the run orphaned. So does one whose session starts again elsewhere
  within half a second, before the settler first looks, because the new record
  hides the end. `work start` recovers the run, as it does any Orphaned Agent
  Run.
- When the resumed client cannot be observed at the deadline, the run stays
  bound to the daemon, and that client's own end does not end it. It is listed
  until the thread's next unload by the daemon, the daemon's exit, or a `work
  stop`.
- Amends
  [ADR 0095](0095-keep-an-ended-sessions-sub-agents-listed-until-they-stop.md):
  "the unloaded lead's run still ends when the settler finds the daemon live"
  has this exception.
- Amends
  [ADR 0096](0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md):
  a Lead that starts again in time keeps its Worker Assignments with its run.
- A hook record that cannot be read is not evidence of a resume, so the run
  ends as ADR 0086 has it.

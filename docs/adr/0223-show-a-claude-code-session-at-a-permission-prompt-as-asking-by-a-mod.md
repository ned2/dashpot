---
status: amended
date: 2026-12-29
amended-by: 0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md
---

# Show a Claude Code session at a permission prompt as asking, by a mod

[ADR 0219](0219-show-an-opencode-session-waiting-on-a-permission-ask-as-asking.md)
gave Dashpot the state `asking`, for OpenCode only. A Claude Code session at a
permission prompt went on reading `running`, because nothing reliable said when
the prompt was over ([#531](https://github.com/ned2/dashpot/issues/531)):

- **Hooks** say that a prompt opens, and publish nothing when it is answered.
- **The transcript's modification time** changes while a prompt is still open,
  whenever the session has something else at work
  ([measured](../agent-harness-server-client-reference.md#permission-prompts-at-21358)).
- **`claude agents --json`** answers correctly, but can take the lock Claude
  Code refreshes its login under
  ([measured](../agent-harness-server-client-reference.md#what-claude-agents---json-changes-at-21358)).

A mod can say it. A mod is a Claude Code plugin with a JavaScript module that
Claude Code runs inside its own process. Its `session.state` event says that
the session waits on a `permission prompt`, and changes within a tenth of a
second of the answer. It held in every arrangement of sub-agents tried
([measured](../agent-harness-server-client-reference.md#what-a-mods-sessionstate-event-says-at-21358)).
It does not say which prompt, or whose.

## Decision

**`dashpot integrate claude-code` installs a managed mod, and a session whose
mod reports an open permission prompt reads `asking`.** The state is ADR
0219's: its Glyph, order, `ACTIVITY` and `askedAt` are the same. A session
whose mod reports nothing reads as it did before.

### What the mod does

The mod hooks `session.state` alone. When a prompt opens, and again when none
is open any more, it runs the hook publisher the hooks run, with a
`PermissionAsked` or a `PermissionReplied`. It reads and changes nothing else.

- **It waits a second before it reports a prompt**, and does not report one
  that is over by then. A prompt that a person's own hook answers is open for
  under a tenth of a second, and would cost two runs of the publisher for
  nothing.
- **A publisher that fails is not run again at once.** What the failed run
  wrote is not known, so the next change of state reports again, whichever way
  it goes. The mod never fails the session.

### One ask for the whole session

The mod cannot say who asks, so the hook record keeps one ask, the session's.
Several prompts open at once are that one ask, and it is over when none is
left. Who asks matters to what else may end it:

- **While the record lists a Sub-agent, the prompt may be the Sub-agent's.**
  The session's own `Stop`, `UserPromptSubmit` and the like leave the ask open.
- **While it lists none, only the session itself can be asking.** Its next
  boundary ends the ask, as ADR 0219 has it for OpenCode.
- **Once nobody is left who could be asking**, with no turn running and no
  Sub-agent listed, the ask goes.
- Another Host Process taking the session over ends it, as before.

The mod's own report ends an ask in all but a few cases. The other rules are
for a mod that goes quiet with a prompt open: turned off, reloaded, or unable
to run its publisher.

### A report changes the ask and nothing else

The mod's report runs beside Claude Code's hooks, in no order with them. When
a person allows `EnterWorktree`, the answer and the hook that says the session
moved were recorded 42 ms apart in one run, and the answer still names the
Worktree the session left. So a report from the mod goes to the
session's freshest record, wherever that is, as a Sub-agent's event does
([ADR 0067](0067-observe-conversations-apart-from-the-runtimes-that-serve-them.md)),
and opens or ends the ask there. Everything else in the record stays as the
hooks left it:

- **The place.** A report relocates and continues no Agent Run.
- **The turn.** An ask begins none. One stored after the `Interrupt` of its own
  turn would otherwise leave an idle session `running`.
- **The last event and its time.** A `SessionEnd` older than its record is
  refused as stale, so an answer stored just before the end must not make the
  record look newer
  ([ADR 0192](0192-ignore-a-cut-short-turns-end-once-its-session-has-moved-on.md)).

A report finds only a live session's record. It makes none, and does not revive
an ended session.

### How it is installed

The mod is three files in `skills/dashpot-mod/` under Claude Code's
configuration directory, beside the bundled skills. Claude Code loads a plugin
it finds there in place, as `dashpot-mod@skills-dir`, with nothing to register
and no question asked.

- The directory is Dashpot's while its module starts with Dashpot's marker.
  Anything else of that name is refused and left alone.
- **The hooks alone say whether Claude Code is integrated.** An integration
  without the mod, or with an older one, has an update waiting, which
  `dashpot integrate --installed` makes.
- `--status` reports a mod that is missing, older, bound to a publisher that is
  gone, or turned off by the person. Installing again never turns it back on.
- `--remove` takes away the three files and the directories that leaves empty.

## Alternatives considered

- **Install with `claude plugin install`.** It needs a marketplace, runs Claude
  Code's own command, and has Claude Code edit the person's settings. Files in
  a directory Dashpot already manages need none of that, and are removed the
  way they were written.
- **Take the opening from the `PermissionRequest` hook**, which names the
  Sub-agent, and only the end from the mod. With two prompts open nothing says
  which was answered, so knowing who asked does not say whose ask is over. It
  would also show an ask that no mod is there to end.
- **Report the state again whenever a session starts.** It costs every session
  a run of the publisher, to mend a record the boundaries mend anyway.
- **Report every state.** `busy` and `idle` are what the hooks say already.
- **Show `input needed` and `sandbox request` too.** Both wait for a person, and
  the event names both. #531 asked for permission prompts, and ADR 0219 left
  OpenCode's questions out as well.

## Consequences

- A prompt a person has to answer costs two runs of the publisher, and a turn
  with none costs nothing. `asking` shows one to two seconds after the prompt
  opens, and goes within half a second of the answer, or a second or two on a
  busy machine
  ([measured](../agent-harness-server-client-reference.md#permission-prompts-through-dashpot-at-21358)).
- **It needs Claude Code 2.1.287 or later**, and a session started, or its
  plugins reloaded, after the mod was installed. Claude Code loads no mod with
  `--safe-mode`, in an untrusted directory, or where an organization's settings
  refuse it. In each case the prompt reads `running`, as it did.
- A mod is code that runs inside Claude Code without a sandbox. This one is
  short, imports nothing, and is shipped as it runs, but for the publisher's
  path.
- An ask can outlast its prompt where the mod goes quiet beside a listed
  Sub-agent. It then shows until the next prompt is over, or until the last
  Sub-agent stops and the turn ends. The same holds where an answer is
  published in the instant the session enters another Worktree.
- An ask can also go while its prompt is open. A prompt queued in the terminal
  runs in a turn no hook announces, so if that turn asks, and the last listed
  Sub-agent then stops, the record takes nobody to be left who could ask. The
  session reads `waiting`, as such a turn did before.
- An asking session keeps what a running one has: its record says `running`
  underneath, so Cleanup and its Agent Run treat it as at work.
- A Codex session at an approval prompt still reads `running`.
- Amends [ADR 0219](0219-show-an-opencode-session-waiting-on-a-permission-ask-as-asking.md),
  which covered OpenCode only, and ended a session's own ask at its next
  boundary whoever was listed.
- Amends [ADR 0006](0006-observe-agent-activity-at-turn-boundaries.md): a
  Claude Code permission prompt and its answer are observed inside a turn.
- [ADR 0226](0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md)
  has the mod also report a turn that goes on past its `Stop`.

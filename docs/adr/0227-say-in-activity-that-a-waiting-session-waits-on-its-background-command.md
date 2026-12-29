---
status: accepted
date: 2026-12-29
---

# Say in ACTIVITY that a waiting session waits on its Background Command

[ADR 0113](0113-name-a-background-command-by-its-process-and-show-it-on-a-waiting-claude-code-session.md)
decided that a waiting Claude Code session whose latest `Stop` reported a
running Background Command reads as waiting on that command, not on a person.
It left to [#517](https://github.com/ned2/dashpot/issues/517) the form, whether
`work show` carries it, and whether it crosses a `/clear` and the fork that
"Move to background and exit" starts.

A mistake is worse in one direction. A session wrongly shown as waiting on a
command tells a person not to answer a session that needs them. A session
wrongly shown as plainly waiting is what they see today.

## Decision

**The `ACTIVITY` cell says it.** A session that waits on one command reads
`waiting on command 5m`, on more `waiting on 2 commands 5m`, where one that
waits for a person reads `idle 5m`. The words tell them apart, not a colour.
The state stays `waiting`, with its Glyph `◐` and its place in the order.

**Dashpot keeps and publishes only how many.** The hook record gains
`backgroundCommands`, the number of the `Stop`'s `background_tasks` with `type`
`shell` and `status` `running`. An Agent Run in `dashpot --json` gains the same
key: the number while the session waits on a command, and `null` otherwise. An
entry also has an ID, a description and its command line, which can hold a
secret. The cell needs none of them, so none is read or stored.

- An entry of another shape is not counted, and never costs the event.
- A `monitor`, a command Claude Code watches for events with its `Monitor` tool,
  is not counted. ADR 0113 names only `shell`.
- A `subagent` is not counted. While it works, it holds the session running
  ([ADR 0016](0016-hold-a-session-running-while-its-sub-agents-work.md)).

**The count lasts only while the session is in that wait.** The next `Stop`
replaces it, with none where it reports none. A prompt, a turn a goal continues,
an interrupt or an API error, a `SessionStart` and a `SessionEnd` end it too. The
rest leave it or lower it:

- **A compaction leaves it**: the session goes on in the same wait
  ([ADR 0100](0100-keep-a-compacted-sessions-turn-state.md)).
- **A permission ask and its answer leave it.** The session reads `asking`
  meanwhile.
- **A `SubagentStop` can lower it, never raise it.** It lists the whole
  session's tasks, as a `Stop` does. Fewer commands than were counted means that
  one has ended. One more may be the Sub-agent's own, whose end resumes that
  Sub-agent and not the session.
- **A `SubagentStart` ends it.** With no turn running, a Sub-agent may start
  because a command counted here has ended and resumed it, or because another
  Sub-agent started it. Nothing tells the two apart.

**It does not cross a `/clear` or the exit to the background.** The next session
reads plainly waiting until its own first `Stop`, which
[lists the commands again](../agent-harness-server-client-reference.md#waiting-on-a-background-command-at-21358).

- After a `/clear` the person has an empty conversation in front of them, which
  does wait for them.
- The fork starts in another Host Process, as the first session ends or just
  before, and nothing it publishes names that session. Matching them would be a
  guess.
- [ADR 0101](0101-move-a-conversation-switchs-sub-agents-to-the-session-that-runs-them.md)
  carries Sub-agents because losing one lifts a Cleanup blocker. Nothing depends
  on this count, and the `process` blocker still names the command.

**`work show` does not carry it.** It reports the Issue Binding and says nothing
of any session's lifecycle state, so a count alone would have nothing to
qualify.

## Alternatives considered

- **A state of its own**, as ADR 0016 weighs for Sub-agents. Every reader of
  `state` in the JSON would meet a new value. It would also move the session away
  from the others that wait, though a command that never ends, such as a
  development server, leaves the session waiting for a person in all but name.
- **A mark beside the Glyph.** It takes width from every row and has to be
  learned, where the cell that says what the session is doing has room for words.
- **Show the command's description.** It helps to tell a server from a build, but
  it is text the model wrote about a command, kept on disk for a display that
  does without it.
- **Check that the command still runs.** The list gives no process ID, and
  finding one from the command line would mean keeping it.

## Consequences

- **A command that never ends keeps the note.** The cell says that something
  still runs, not that the session will carry on soon.
- **A command the person stops in `/tasks` keeps the note until the session's
  next turn or compaction.** Claude Code publishes nothing for it, as measured at
  2.1.358. A command killed from outside does wake the session.
- **A Sub-agent that starts between turns takes the note away** though the
  command may still run, until the session's next `Stop`.
- **After an interrupt or an API error the note is gone though an earlier command
  may still run**, since neither event lists the tasks. The command's end still
  wakes the session.
- A command started by a Sub-agent counts on its session. Its end resumes the
  Sub-agent, whose `SubagentStart` ends the count.
- An older Dashpot reads the record as before and shows the session as `idle`.
  Each prompt, stop or start it stores drops the count.
- Codex and OpenCode sessions read as before, for the reasons ADR 0113 gives.
- Carries out ADR 0113, whose rule that the flag clears at the next `Stop` this
  narrows.

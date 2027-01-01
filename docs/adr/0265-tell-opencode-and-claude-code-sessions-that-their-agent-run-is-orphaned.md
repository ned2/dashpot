---
status: accepted
date: 2027-01-02
---

# Tell OpenCode and Claude Code sessions that their Agent Run is orphaned

[ADR 0255](0255-tell-a-restarted-codex-session-that-its-agent-run-is-orphaned.md)
tells a Codex session, at its `SessionStart`, that its Agent Run is orphaned and
which `dashpot work start` takes the work up again. Two other cases were left
([#1014](https://github.com/ned2/dashpot/issues/1014)):

- **OpenCode.** When a server exits, each run it hosted is orphaned. Another
  server resumes the sessions, and only the session's own `work start` recovers
  a run. The plugin had no way to say so.
- **Claude Code.** A session resumed at its run's Worktree continues the run
  ([ADR 0053](0053-continue-an-orphaned-agent-run-when-its-session-resumes.md)).
  One resumed at another Worktree does not, and was told nothing.

## Decision

Both sessions are told what ADR 0255 tells a Codex session, by its rules: the
message binds and records nothing; a Host Process that cannot be observed, a
pending relocation, an unreadable record, or a Worktree another session has
taken over gives no message; and a Sub-agent's own event tells nothing. The
message names the Issue by its reference alone.

Each session is told **once each time it starts again**, and never at its later
turns. For OpenCode that is once on each server that takes it up, and for Claude
Code once after each `SessionStart`, which a `/resume` within one process sends
too. No marker is kept, so a session that starts again while its run is still
orphaned is told again, as a Codex one is. One that has run `work start` since
is not.

### Claude Code: at the first prompt after the start

The hook speaks at `UserPromptSubmit`, and only when the session's latest event
before it was a `SessionStart` of the same Host Process, other than a
compaction's. It does not speak at `SessionStart`. When a supervisor replaces a
background session's process, the replacement's `SessionStart` reports the
directory the session was dispatched from, and its run continues at the next
prompt, in the run's Worktree
([ADR 0075](0075-end-an-orphaned-run-at-its-replacements-session-end.md)). At
`SessionStart` that session looks the same as one resumed elsewhere. By the
prompt its run has continued, and it is told that instead.

### OpenCode: before the prompt, or after the first tool call

The plugin asks Dashpot's helper whether the session's run is orphaned, and adds
the answer to the session with `ctx.session.synthetic`. OpenCode's model reads
such a message as user input, so it opens by saying that it is an automatic
message from Dashpot and not from the user. It is added with `resume: false`, so
it never starts the agent.

The plugin asks from two hooks that OpenCode documents and waits for:

- `ctx.session.hook("prompt")`, before OpenCode admits a prompt. The message is
  then in the turn's first model request.
- `ctx.tool.hook("execute.after")`, for a turn that the new server resumed by
  itself, which has no prompt. Its first request goes out without the message,
  and the request after its first tool call carries it. A resumed turn that
  calls no tool is told at the session's next prompt.

Neither adds a model request. Two kinds of prompt ask nothing, and leave the
question to the session's next tool call or prompt:

- **A queued prompt.** OpenCode takes a queued prompt alone, after everything
  else that waits. A message added before it would get a model request, and an
  answer, of its own.
- **The first prompt after an undo.** OpenCode keeps an undo open until the next
  prompt, and then deletes all that came after the point it returns to. That
  would delete the message as well.

What the question may cost a session is bounded:

- **It asks once.** The server's plugin keeps, in memory, which sessions it has
  asked about. A prompt or tool call that comes while the question is open waits
  for the same answer. It never asks about a child session.
- **It asks nothing about a session that began on this server**, since no
  earlier process ran it. `session.created` or `session.forked` shows that, but
  OpenCode may not load the plugin for a location before its first prompt, so the
  first sessions there begin with no instance to receive the event. The plugin
  therefore also reads the session's own times before its first prompt. A
  session that was created after the server's process started, and has no
  execution recorded, began here. Anything else is asked about: a session that
  another server with the same database created and ran since then, and an older
  one that a clock set back dates later. A session whose first turn began with no
  prompt is asked about as well, which costs one needless wait.
- **It waits 2 s at most.** The prompt or the tool call waits for the answer.
  After 2 s it goes on, and a late answer is dropped, since the session may
  have bound again by then. The session is not asked about again on that
  server. A machine too slow to answer in 2 s would otherwise pay the wait at
  every prompt.
- **It never fails the session.** A failed question or call is swallowed and not
  repeated. An OpenCode without these methods, and an older Dashpot helper, which
  refuses the unknown question, leave everything as it was.

## Measured

On Linux on 2027-01-02, with Dashpot's real hooks, plugin and helper, a local
model server and isolated configurations.

On Claude Code 2.1.358
([reference](../agent-harness-server-client-reference.md#resuming-away-from-an-orphaned-run-at-21358)):

- A session killed at its run's Worktree and resumed at another was told at its
  first prompt, in that turn's first model request, and not at the next prompt.
  Killed and resumed again, it was told again. The command in the message took
  the work up at the Worktree the session was in.
- A killed `--bg` session's replacement reported the directory it was dispatched
  from at its `SessionStart`. Its next prompt, in the run's Worktree, continued
  the run, and it was never told to start work.

On OpenCode 2.7.0
([reference](../agent-harness-server-client-reference.md#telling-a-session-that-its-run-is-orphaned-at-270)):

- An idle session was told in the first model request of its next prompt, which
  was that turn's only one.
- A turn that the new server resumed sent its first request without the message.
  The request after its first tool call carried it. A resumed turn with no tool
  call was not told, and the session's next prompt was.
- No session was asked about on the server it began on.
- **What the question adds.** In a Worktree where the server had already run a
  turn, a prompt that asked reached the model in 178 to 192 ms, and one that did
  not in 18 to 31 ms. So the question added about 0.16 s. The first turn in a
  Worktree on each server took longer with no question too, 256 to 541 ms. Most of
  that is probably not a cost of this decision, but the trace does not say what
  it is.

## Considered options

- **Tell a Claude Code session at `SessionStart`, as a Codex one.** Rejected: it
  would tell a replaced background session to start work that is about to
  continue by itself.
- **Tell it at `SessionStart` unless it is a background session.** Rejected: the
  hook input does not say which it is, and a background session resumed
  elsewhere needs the message too.
- **Add OpenCode's message when a turn starts.** Rejected. The plugin receives
  `session.execution.started` without OpenCode waiting for it, so the first
  request would go out without the message, and a turn of one request would make
  another to deliver it.
- **Add it through the `context` hook.** Rejected: an edit made there is not kept
  in the conversation, so it would be repeated in every request or lost after
  the first.
- **Ask again after a timeout.** Rejected, as above.
- **Keep a record that the session was told.** Rejected, as in ADR 0255.
- **Skip the question by the creation time alone.** Rejected: two servers can
  share one database, and a session made on the other since this one started may
  have left an orphaned run. Its recorded execution shows that.

## Consequences

- Amends ADR 0255, which left these two cases out, and
  [ADR 0090](0090-observe-opencode-v2-through-its-own-session-identity-and-event-order.md):
  the plugin also asks the helper a question that publishes nothing, and adds a
  message to a session.
- The first prompt of each session that a server takes up waits for one run of
  Dashpot's helper.
- An OpenCode session whose prompts are all queued, and whose turns call no
  tool, is not told.
- Nor is one created on another server with the same database since this one
  started, if its recorded execution is gone: an undo removed the end of its
  every turn, or the release is older than 2.2.2, which first recorded when one
  starts, and no turn of it ended.
- Nor may one be that was imported from another database, since OpenCode
  announces an import as a creation; nor one that this server took up, another
  server with the same database then ran, and this one takes up again. Both need
  a second server beside the shared service.
- A Claude Code session is not told when another of its events comes between the
  `SessionStart` and its first prompt: a Sub-agent's event, or a `/compact`
  typed first. Nothing then shows that the prompt is the first.
- An OpenCode session is not told on a server where the question failed or took
  too long. Its run stays listed as orphaned, as before.
- Recovery still depends on the agent acting on the message.

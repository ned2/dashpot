# Recover Issue work safely

Follow the branch matching the observed refusal. Keep resolution, Worktree
preparation, session relocation, Issue Binding, repository delivery, and cleanup
as separate actions.

## Version mismatch or missing skill

Ask the user to run `<dashpot> integrate <harness>` explicitly. The command
updates the lifecycle hooks and this skill together. Restart the harness only if
it does not detect the installed skill. Recheck `<dashpot> --version` before
resuming the workflow.

## Wrong Observation Location

Run `<dashpot> integrate <harness> --status` and inspect the `Agent Session
identity claimed here` line. A shell tool's `cd`, a sub-agent working elsewhere,
or a prompt that merely names a path does not move the Agent Session. Use
Claude Code's `EnterWorktree`, OpenCode's session move, or the sequential
Codex resume flow in [dispatch](dispatch.md), then retry `work show` only
after fresh hook evidence places the session there. Run `work start` only when
no preserved run is shown. If `EnterWorktree` is refused, follow "Claude Code
refuses `EnterWorktree`" below; if the OpenCode move fails, hand the work to a
new OpenCode session in the Worktree as [dispatch](dispatch.md) describes.

## Issue work recorded elsewhere

A `work-session-elsewhere` Diagnostic means the session's hooks place it at one
Worktree while its Agent Run is recorded at another. For Claude Code this
follows a shell `cd` that persisted into another Worktree: later hooks report
that Worktree, but the run stays where it was bound, and `EnterWorktree` refuses
the directory the shell is already in. Return with `cd` to the Worktree that
holds the run. Only when the work belongs in the new Worktree, run
`<dashpot> work start <reference>` there, which switches the run, and confirm
it with `work show`. For OpenCode it follows a move of the session to another
Repository or outside every Project, which this skill never makes; tell the
user, who can move it back to the Worktree that holds the run.

## Claude Code refuses `EnterWorktree`

A tool missing from the first tool list is not a refusal: load it as
[dispatch](dispatch.md#move-a-claude-code-session) says. Otherwise match the
refusal's text:

- **`… is not under <repository>/.claude/worktrees`**, or **`… does not exist,
  so … cannot be a worktree managed by Claude Code`**: the session is still
  inside a Worktree it entered, perhaps before it was resumed. Return first,
  as the first step of the Claude Code move in [dispatch](dispatch.md)
  describes, and check that `ExitWorktree`'s result names the directory the
  session is back in. Then call `EnterWorktree` once more.
- **`… is the current working directory`**: a shell `cd` reached the
  Worktree first. Follow "Issue work recorded elsewhere" above.
- **`… is the main working tree`**: `EnterWorktree` never enters the main
  checkout. Only `ExitWorktree` with `action: "keep"` returns there, and only
  for a session that entered its Worktree from there.

When `ExitWorktree` reports that no worktree session is active, the retry is
refused again, or the user declines the move, stop retrying. Do not change
directory with the shell or run `work start` where the session is. Hand the
work to a fresh session with the quoted command in [dispatch](dispatch.md).

## Installed hooks have not published this session

Do not continue past an unconfirmed identity. The harness may be skipping a new
or changed hook that the user has not approved, and a non-interactive client may
be unable to ask for that approval. Rerunning `integrate` cannot approve a hook.

- **Codex.** Run `<dashpot> integrate codex --status`. When it reports hooks not
  approved, changed since they were approved, or disabled, ask the user to
  review the hooks it names with `/hooks` in an interactive Codex client. When
  it reports hooks not loaded, tell the user the reason it gives. When it could
  not check, as in some sandboxes, the hooks may still be unapproved: ask the
  user to run the same command in their own terminal. When it reports every
  registered hook approved, approval is not the cause: show the user the rest
  of the status output.
- **Another harness.** Ask the user to review the installed hook in an
  interactive client, and approve it if the harness asks.

Once the user has done that, ask them to send a new prompt: the fresh turn lets
`SessionStart` or `UserPromptSubmit` publish the record. Do not turn off a
harness's hook approval as an ordinary workflow shortcut.

## Existing Worktree or Branch collision

Report the paths and recovery commands from `worktree create`. Reuse an existing
Worktree only when the user selects it. Use `--branch NAME` only when the user
chooses a distinct approach. Do not delete, reset, force, or rename existing
work to clear a collision.

## Initializing lock or partial creation

Follow the recovery commands in Dashpot's refusal exactly. Inspect before
removing any lock or partial path, and ask before any destructive action. Retry
`worktree create` so Dashpot can revalidate the complete operation.

## Incompatible configuration or dirty Worktree

Do not bypass the Project configuration check or move uncommitted work. Report
the mismatch or dirty paths and let the user choose the correct base, Project,
or recovery action.

## Orphaned Agent Run

A run whose session process is gone without a graceful end, as after a
crash. Resuming that Claude Code session at the same Worktree continues it,
and the hook says so; confirm with `work show`, then rerun `issue show` as
step 5 of [SKILL.md](../SKILL.md#establish-the-workflow) says, rather than
running `work start` again. An OpenCode run never continues by itself: resume the
session with `opencode <worktree-path> --session <session-id>`, then run
`work start` with the same Issue there, which reports that it restarted the
run. A turn that a restarted OpenCode service resumed can run `work start` at
once, without that. A Codex run never continues by itself either: resume the session in
the Worktree the run is in with `codex resume <session-id> -C
<worktree-path>`, which the dashboard's Sessions pane copies with `y`, adding
the [preserved launch options](dispatch.md#preserve-launch-options), then
run `work start` with the same Issue there, which reports that it restarted
the run. After a Codex daemon restart the conversation is already loaded, so
its next turn can run `work start` without a resume while it stays loaded;
once it unloads, resume it as above. On every harness, `work show`
identifies the orphaned run. End an orphan only with the explicit
`work stop --session <session-key>` management command and only when the
user asked to end that exact run. Never edit the Work Store directly.

## Pending Codex relocation

`work show` names the intended Worktree while the Relocation Intent is pending.
Resume the same session there. A target hook waits while an old client remains
live or unobservable; exit that client cleanly and begin another target turn.
A hook at a different Worktree cannot complete or reassign the run, so resume at
the named target instead. If resume at the target fails, resume the same session
at its original Worktree and run `<dashpot> work relocate .` to cancel the
intent without restarting the run. If the move is abandoned with no session to
resume, use the exact `work stop --session <session-key>` command from the
`work-relocation-pending` Diagnostic after confirming that run should end.

## Failed Codex resume

Keep the prepared Worktree. If the old client is still running, the target
client stays read-only: exit the old client. A command without launch
options can then be retried with `R` there. With them, exit the read-only
client and run the command again: on Codex 0.180.0, `R` resumes the thread
with its saved permissions, without the ones the command names (measured).
On Codex 0.166.0 on Linux, a thread the managed daemon hosted stays held
about 60 s after its last client exits, longer when its cleanup is slowed,
and a resume with launch options is refused until then. An `R` retry after
that resumes the thread without sending the command's prompt, so type it
again (measured). If the installed Codex cannot resume the confirmed
identity with `-C`, use the fresh-session fallback from
[dispatch](dispatch.md) and disclose that it starts a new Agent Session. A
fresh session cannot complete a Relocation Intent for another Agent Session;
end the old run explicitly, then run `work start` and `work show` in the new
session.

## Claude Code Worktree still occupied after leaving

A `process` blocker that names a process "started under the Host Process" of
this Claude Code session, in a Worktree the session left with `ExitWorktree`,
is usually its language server, such as `pyright-langserver` for the
`pyright` LSP plugin. Claude Code starts it when the session first edits a
file that plugin serves or calls `LSP`, in the directory the session is in
at the time. `ExitWorktree` neither stops nor moves it, so it keeps the
Worktree from Cleanup until it or the session ends.

Tell the user the pid and command the blocker names, and relay what the
blocker says ending it does: it leaves the session running, and frees the
Worktree when nothing else is inside. Ending the session ends it too: at
2.1.358 Claude Code asked a stub language server to shut down and then sent
it SIGTERM, after `/exit` and after the session's terminal was killed. If a
later check still names the pid, the user has to end that process. Never end
it yourself.

## Codex Worktree still occupied after leaving

When Cleanup still finds a Codex session or its client in a Worktree the
session left, read the blocker before acting:

- An `agent-session` blocker naming the old session after `/cd`: `/cd`
  forked a new session and left the old one loaded there. Codex unloads it
  about a minute after `/cd`; check again then.
- A `process` blocker naming `codex`, or the shell of the terminal it runs
  in: Codex never changes its client process's directory, so a client whose
  terminal started inside the Worktree stays there after `/cd`, and so does
  one resumed from such a terminal with `-C` naming another directory. Tell
  the user to exit that client and leave the Worktree in that terminal;
  never end the process yourself.

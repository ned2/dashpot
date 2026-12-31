---
name: dashpot-issue-work
description: Manage declared Dashpot Issue work, including starting, switching, finishing, handing off, recovering, and preparing or reusing Issue Worktrees. Use whenever repository work belongs to an Issue observed by Dashpot.
---

<!-- dashpot-managed-skill: dashpot-issue-work -->

# Work on a Dashpot Issue

This skill is written for Dashpot 0.1.0.

## Establish the workflow

1. Read the repository's agent instructions, contribution workflow, and domain
   language before changing anything. Use the Dashpot invocation they prescribe;
   otherwise use `dashpot`.
2. Run `<dashpot> --version`. If it is not `0.1.0`, stop and ask the user to
   rerun `<dashpot> integrate <harness>` before continuing. Do not guess at a
   newer or older command contract.
3. Run `<dashpot> issue show <reference> --json`. Continue only when exactly one
   fresh Issue resolves from the configured Issue Source and Profile.
4. Run `<dashpot> integrate <harness> --status` from the intended Worktree,
   using `codex` for Codex, `claude-code` for Claude Code, or `opencode` for
   OpenCode, and require its
   `Agent Session identity claimed here` line to be confirmed. If a Worktree
   must be selected, prepared, or entered, read
   [dispatch](references/dispatch.md) and complete that branch first.
   Under OpenCode, when its `OpenCode Host Process mode` line reads
   `standalone`, tell the user once, before binding, that quitting that
   `--standalone` client stops its server and orphans the Agent Run.
5. Run `<dashpot> work show` from that Worktree. When it already reports this
   Agent Session working on the intended Issue, retain that Agent Run. Otherwise
   run `<dashpot> work start <reference>`, then `work show`. Continue only when
   `show` reports the intended Issue at the intended Worktree.
   Whenever the session keeps an Agent Run instead of starting one, here or
   after a move or a resume, rerun `<dashpot> issue show <reference> --json`
   from that Worktree and continue only when it succeeds: `work show` reads
   only local state, so it cannot tell whether the session still reaches the
   Issue Source.
6. Follow the repository's implementation, test, commit, push, review, and CI
   workflow. Keep the Issue Binding active across the entire engagement.

When `issue show`, `work start`, `gh` or a push fails for credentials, stop
and tell the user what failed. Pass on the line in which Dashpot names the
cause, if it printed one, and link
[Credentials in a linked Worktree](https://github.com/ned2/dashpot/blob/main/docs/installation.md#credentials-in-a-linked-worktree).
Never switch to or borrow credentials you were not given: don't load the
environment of a checkout other than the one a command works in, export a
token yourself, point `GH_CONFIG_DIR` at another store, or run
`gh auth login` on the user's behalf. Any arrangement the user set up, or
mechanism the repository's agent instructions name, still applies.

Never infer an Issue Binding from a Branch, Worktree, conversation, or Issue
lookup. Only `work start` declares it; `work relocate`, Claude Code's
`EnterWorktree`, and OpenCode's session move can preserve that existing
binding but cannot create one.
Observation commands and dashboards stay passive; run a management command
only for the action the user requested.

When one pull request will close several Issues, bind the primary one, which
is the one an Issue Worktree was prepared for, and keep it bound to the end:
`work start` on another switches the Agent Run rather than adding to it. The
pull request names every Issue, gives each GitHub Issue its own closing line,
and says which were rolled in. A rolled-in Issue shows no Agent Run of its own
in Dashpot, which is expected.

A Sub-agent shares this Agent Session, so it never runs `work` commands of
its own. A session that delegates another Issue to a Sub-agent, as the lead
of `dashpot-execute-issues` does, keeps its one Issue Binding and attributes
the Sub-agent to that Issue with `<dashpot> work assign <reference> --worker
<id> --worktree <path>`. The assignment ends with this session's Agent Run,
or with `<dashpot> work unassign <id>`, and `work show` lists it. The Issue
reads `running` only while the hooks report that Sub-agent, or one Dashpot
knows it started, working.

## Finish the engagement

Wait until this Agent Session and every agent or process it started are done,
the final push has landed, and required CI is green. Then run `<dashpot> work
stop` and `<dashpot> work show`. Completion means `show` reports no active Issue
work for this Agent Session.

Then, if this session is in an Issue Worktree, take it out of that Worktree.
A session there, even an idle one, keeps the Worktree from Cleanup. This step
is the instruction to do so; do not wait for the user to ask. Under Claude
Code, load `ExitWorktree` first if only its name is listed, as
[dispatch](references/dispatch.md#move-a-claude-code-session) says; a tool
not yet loaded is not a refusal.

- **Claude Code, entered with `EnterWorktree`.** Call `ExitWorktree` with
  `action: "keep"`, and only after `show` reports no active Issue work: an
  Agent Run still bound would move back with the session. Check that the
  result names the directory the session is back in; if that is another
  Issue Worktree, the session was started there, as in the next case. Never
  use `remove`. `ExitWorktree` does not take along a language server the
  session started in the Worktree. Afterwards run `<dashpot> worktree check
  <worktree-path>`, and if a `process` blocker names this session, follow
  [recovery](references/recovery.md#claude-code-worktree-still-occupied-after-leaving).
- **Claude Code, started in the Worktree.** There is nothing to exit. If you
  cannot tell which case applies, call `ExitWorktree` with `action: "keep"`
  anyway: in a session that did not enter its Worktree, it reports that no
  worktree session is active and changes nothing. Here that answer is
  expected, not a refusal to recover from or a reason to hand off. Tell the
  user this session keeps the Worktree from Cleanup until it ends or enters
  another Worktree.
- **Claude Code, reached by a shell `cd`.** Change the shell back to the
  directory the session started in.
- **Codex.** The model cannot move its own session: no tool it holds
  changes the session's directory. Tell the user this session keeps the
  Worktree from Cleanup until its client exits, and that
  `codex resume <session-id> -C <directory> <launch-options>` continues it
  elsewhere after that. Carry the original sandbox, directory, network,
  cache and permission-posture options; for a profile launch, use
  `--profile <name> -c 'default_permissions="<name>"'`. Follow
  [Preserve launch options](references/dispatch.md#preserve-launch-options)
  for the measured boundary and the unmeasured legacy-options case.
  A daemon-hosted thread ends about 60 s after its last client leaves.
  Codex never changes its client process's directory, so if the client's
  terminal was started inside the Worktree, that client and terminal keep
  it from Cleanup as running processes until they exit or leave it, so the
  user should run the resume command from a terminal outside it.
- **OpenCode.** Move the session to the Repository's main Worktree, the
  first entry of `git worktree list`, with steps 2 and 3 of the
  [OpenCode move](references/dispatch.md#move-an-opencode-session), and only after `show` reports
  no active Issue work: an Agent Run still bound would move with the
  session. Move only when its Host Process mode is `shared-service`, as
  that section requires. Run no `work start` there. If the move fails, or
  the mode rules it out, tell the user the
  session keeps the Worktree from Cleanup until it is moved to another
  location in OpenCode, it is deleted with
  `opencode session delete <session-id>`, or the OpenCode server it runs in
  stops; quitting a client of the shared service leaves it running, and
  quitting a `--standalone` client stops its server.

If the user asks for follow-up changes afterwards, a session that left goes
back to the same Worktree and checks `<dashpot> work show` before any
`work start`: Claude Code enters it again with `EnterWorktree`, as steps 2
and 3 of the Claude Code move in [dispatch](references/dispatch.md)
describe, and OpenCode moves there with every step of the
[OpenCode move](references/dispatch.md#move-an-opencode-session). A session
still in the Worktree, or resumed there, continues from step 5 of
[Establish the workflow](#establish-the-workflow).

Keep the Issue Worktree and its Branch in place unless the user explicitly
requests Cleanup. Cleanup remains a separate preview-and-confirm workflow.
When listed sub-agents block a Worktree's removal, show the user the
preview, including the `--despite-subagents` value it offers, and leave that
flag and the Cleanup dialog's matching toggle to the user. Each asserts that
none of those sub-agents works in the Worktree, which only the user can
check, so never pass the flag or tick the toggle yourself. For a Worktree
whose Branch's own Pull Request has merged at its tip, Dashpot may let the
user remove it with only a warning, but keeps the block for you: only a person
can weigh a sub-agent that may still be working there. Tell the user they can
run the removal from a shell of their own, and never run it for them outside
your harness or without its variables to get past the block. Never run
`<dashpot> work forget-subagents` either, on your own sub-agents or, as a
sub-agent, on your siblings: it asserts that they no longer work, which is
the user's to check too.

## Recover a refusal

Read [recovery](references/recovery.md) only when a command is refused, the
session is observed at the wrong location, resume is unavailable, or existing
state prevents the ordinary workflow. Preserve the refusal's safety boundary;
do not repair Dashpot state by hand.

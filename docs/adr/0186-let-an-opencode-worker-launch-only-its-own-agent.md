---
status: amended
date: 2026-12-28
amended-by: 0247-deny-an-opencode-worker-scripted-requests-to-opencodes-api.md
---

# Let an OpenCode worker launch only its own agent

[ADR 0093](0093-install-an-opencode-worker-agent-that-cannot-move-sessions.md)
installs the `dashpot-worker` agent, whose permissions take OpenCode's
session-move tool away, so that a worker cannot move its lead by mistake. On
the release it measured, a worker had no Sub-agents: OpenCode nested them one
deep, and a worker is already one deep.

OpenCode 2.6.0 raised that default to two, so a worker can launch Sub-agents.
A Sub-agent runs under its own agent's permissions, not its parent's. While
accepting OpenCode 2.6.7
([#759](https://github.com/ned2/dashpot/issues/759)), a trial of the self-move
acceptance run had a `dashpot-worker` launch a Sub-agent as OpenCode's built-in
`general` agent. The worker had no move tool, and its Sub-agent did: it moved
the lead's session to another Worktree.

OpenCode 2.6.0 also offers every local session `opencode.session.create`, which
starts an independent session under a primary agent, the move tool included,
and passes on none of the calling agent's denies.

## Decision

`dashpot-worker` also carries two `subagent` rules, a deny of every agent and
an allow of `dashpot-worker`. OpenCode checks that action against the name of
the agent being launched, and the last matching rule decides. A worker can
therefore launch only another `dashpot-worker`, which has the same denies.

A deny of `*session_create` takes the other route away. An independent session
would also be outside the Arc: the lead would not be told when it ends, and
its work would not belong to the lead's Agent Run.

Measured on 2.6.7 by the self-move acceptance run
([harness reference](../agent-harness-server-client-reference.md#the-shared-service-through-dashpot-at-2022),
[trace](../spikes/measurements/issue-423-opencode-2.6.7-trace.jsonl)), with
every other tool allowed: a worker has neither the move tool nor the create
tool, its launch of `general` is refused, its
launch of `dashpot-worker` starts, that Sub-agent has neither the move tool nor
the `subagent` tool, and the lead stays where it was.

The limit ADR 0093 states still stands: this guards against a mistake, not
against a process determined to move a session. `opencode.session.prompt`, on
by default since 2.6.0 too, is left alone: like the `opencode run --session`
a worker reports with, it can ask the lead to act, and cannot act for it.

## Considered options

- **Deny `subagent` altogether.** It closes the same gap, but takes away what
  2.6.0 gave: a worker that launches its own reviewer, as a Claude Code
  worker does.
- **Also allow `explore`.** OpenCode's read-only search agent denies every
  action it does not name, the move among them. A user can redefine it,
  though, and Dashpot does not own that definition as it does its worker's.
- **Say it in the skill alone.** The brief can tell a worker which agent to
  launch, but ADR 0093 installed an agent because an instruction is not a
  guard. The skill says it too.

## Consequences

- Amends ADR 0093: the agent's `permissions` hold these three rules beside the
  one deny of `*session_move`.
- Amends
  [ADR 0092](0092-ship-a-user-invoked-execute-issues-skill-for-every-harness.md):
  from OpenCode 2.6.0 a worker launches its own reviewer. The lead still
  launches it on an earlier release, or where `dashpot-worker` is missing.
- A worker cannot use `general`, `explore` or an agent of the user's own. It
  gives a `dashpot-worker` the same prompt instead.
- Rerun `dashpot integrate opencode` to update an installed agent;
  `--status` reports an update available until then.
- Amended by
  [ADR 0247](0247-deny-an-opencode-worker-scripted-requests-to-opencodes-api.md):
  since OpenCode 2.7.0 a script can also create a session, or switch its own
  session's agent, through OpenCode's API, so the agent denies `opencode_api`.

---
status: accepted
date: 2026-12-30
---

# Deny an OpenCode worker scripted requests to OpenCode's API

[ADR 0186](0186-let-an-opencode-worker-launch-only-its-own-agent.md) lets the
`dashpot-worker` agent launch only itself and create no session, since either
could hand the session-move tool to an agent that has it.

OpenCode 2.7.0 opens a third way. A script a session runs through its
`execute` tool can now call `fetch("opencode:///api/…")`, which reaches part
of OpenCode's own HTTP API: among other routes, creating, deleting and
prompting a session, and switching a session's agent. The move is not among
them ([allowed routes](https://github.com/anomalyco/opencode/blob/v2.7.0/packages/core/src/codemode/api.ts)).
One permission action covers them all, `opencode_api`, with the method and path
as its resource, and OpenCode's base policy allows it.

Checking 2.7.0 ([#935](https://github.com/ned2/dashpot/issues/935)), a trial of
the self-move acceptance run, whose trace is not retained, had a worker without
this deny make two such requests. It created a session under the `build` agent
in another Worktree, and it switched its own session to `build`. The `subagent`
rules then no longer applied to it: it launched a `general` Sub-agent, which
moved the lead's session to another Worktree.

## Decision

`dashpot-worker` also denies `opencode_api` on `*`.

Measured on 2.7.0 by the same acceptance run
([trace](../spikes/measurements/issue-423-opencode-2.7.0-trace.jsonl)), with
every other tool allowed: both of the
worker's requests answer `Permission denied: opencode_api`, its launch of
`general` is refused, and the lead stays where it was, while the lead's own
request to the API is still answered. A worker's `fetch` of a web address is
also answered: it has its own action, `webfetch`, which the agent does not deny.

## Considered options

- **Deny only the requests that create a session or switch its agent.**
  Rejected: OpenCode can add a route in any release, and a worker needs none of
  those there are. Deleting and interrupting a session are among them.
- **Deny `execute`.** Rejected: a worker reads web pages through it since
  2.7.0, which removed the `webfetch` tool.
- **Leave it to the skill's text.** Rejected for the reason ADR 0186 gives: an
  instruction is not a guard.

## Consequences

- Amends ADR 0186, and through it
  [ADR 0093](0093-install-an-opencode-worker-agent-that-cannot-move-sessions.md):
  the agent's `permissions` hold this deny beside theirs and the `question` deny
  of
  [ADR 0241](0241-deny-an-opencode-worker-questions-and-report-other-definitions-of-its-agent.md).
- A worker cannot read from the API either, such as another session's messages.
- An earlier release still loads the agent, since a permission rule's action is
  any string (measured on 2.6.7). It has no use for the deny: 2.6.7 refuses
  these requests outside OpenCode's own development builds, whatever its flags
  say ([source](https://github.com/anomalyco/opencode/blob/v2.6.7/packages/schema/src/config/flag.ts#L64-L65)).
- The limit ADR 0093 states still stands: a shell can reach OpenCode's HTTP API,
  the move included, so this guards against a mistake, not against a determined
  process.
- Rerun `dashpot integrate opencode` to add the deny to an installed agent;
  `--status` reports an update available until then.

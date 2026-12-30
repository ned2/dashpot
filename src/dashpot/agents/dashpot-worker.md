---
# dashpot-managed-agent: dashpot-worker
# Installed by `dashpot integrate opencode`, which rewrites this file when it
# differs from the copy Dashpot ships; `--remove` deletes it.
# The first deny removes OpenCode's session-move tool from this agent, so a
# worker cannot move its lead by mistake. A sub-agent gets its own agent's
# permissions, not its parent's, so the subagent rules let a worker launch
# only this same agent, and the session_create deny keeps it from starting a
# session under another. The opencode_api deny refuses what a script in
# `execute` asks of OpenCode's own API since OpenCode 2.7.0, which could do
# that too, or switch this session to an agent without these denies. The
# question deny is there because a worker's question would wait for a person
# who may not be watching it. They are no security boundary: a shell can still
# move a session through OpenCode's HTTP API.
# No body follows, so OpenCode's default system prompt applies.
description: The worker agent the dashpot-execute-issues skill launches each worker as. Use it only for such a worker or a sub-agent that worker launches. It cannot move any session, its own or its lead's.
mode: subagent
permissions:
  - action: "*session_move"
    resource: "*"
    effect: deny
  - action: "*session_create"
    resource: "*"
    effect: deny
  - action: opencode_api
    resource: "*"
    effect: deny
  - action: subagent
    resource: "*"
    effect: deny
  - action: subagent
    resource: dashpot-worker
    effect: allow
  - action: question
    resource: "*"
    effect: deny
---

---
status: amended
date: 2026-12-30
amended-by: 0250-install-opencodes-integration-where-opencode-config-dir-points.md
---

# Deny an OpenCode worker questions, and report other definitions of its agent

[ADR 0093](0093-install-an-opencode-worker-agent-that-cannot-move-sessions.md)
installs the `dashpot-worker` agent for the workers of the
`dashpot-execute-issues` skill, and
[ADR 0186](0186-let-an-opencode-worker-launch-only-its-own-agent.md) gave it
two more denies. Two gaps remained:

- The agent could still ask questions
  ([#645](https://github.com/ned2/dashpot/issues/645)). OpenCode's base policy
  allows every action a custom agent does not deny. A worker's question waits
  for a person, who may be watching another session, and any `opencode run`
  report running at the time cancels it. OpenCode's own `general` agent denies
  the `question` tool.
- OpenCode merges every definition of one agent, and ADR 0093 recorded that
  Dashpot checks only its own
  ([#437](https://github.com/ned2/dashpot/issues/437)). Rules append and the
  last one that matches decides, so a definition read after Dashpot's can lift
  a deny, and `disabled: true` removes the agent.

What follows was read from OpenCode 2.6.7's
[agent loader](https://github.com/anomalyco/opencode/blob/v2.6.7/packages/core/src/config/plugin/agent.ts)
and
[configuration loader](https://github.com/anomalyco/opencode/blob/v2.6.7/packages/core/src/config.ts),
not measured.

## Decision

**The deny.** `dashpot-worker` also denies `question` on `*`. A worker says what
it needs to know in a report or in its hand-back.

**The report.** `dashpot integrate opencode --status` warns of every other
definition of `dashpot-worker` it finds, naming the file and whether OpenCode
reads it before Dashpot's, where Dashpot's denies still hold, or after, where
they may not. It looks in:

- `agent/`, `agents/`, `mode/` and `modes/` of each configuration directory. A
  file defines the agent when its frontmatter says `name: dashpot-worker`,
  whatever the file is called, or when it has no name and its path gives that
  one;
- the `agents` map of each `opencode.json` and `opencode.jsonc`, and the `agent`
  and `mode` maps that OpenCode still migrates from v1.

A configuration file that cannot be parsed is said to be unread, and the rest
of the report goes on.

**Project definitions are in scope.** `--status` is a user-wide check, but it
already looks in the project it runs in for copies of the plugin. A lead's
workers run at the lead's location, and a project's definition is always read
after Dashpot's, so it is the likeliest to lift a deny. The report covers the
project of the directory it runs in, and no other.

**One search for both reports.** The search that finds other copies of the
plugin also finds definitions. It had stopped at the Git root, while OpenCode
2.6.7 reads each `.opencode` up to the filesystem root, so it now does too, for
both reports. For the same reason it no longer always looks in `~/.opencode`,
which OpenCode 2.6.7 reads only when the home directory is on that way up.

**A report only.** Dashpot never edits, moves or removes a definition it did not
install, on `--status`, on installing or on `--remove`.

## Considered options

- **Refuse to install while another definition exists.** Rejected: it may be
  meant, such as one that sets the workers' model, and the agent is still
  better installed than not.
- **Work out whether a definition really lifts a deny.** Rejected: it would
  repeat OpenCode's wildcard matching, and its reading of v1 permissions, to
  save a person from opening one file that the warning names.
- **Add a YAML parser.** Rejected: the report needs an agent's `name` and one
  boolean, which are written on one line.

## Consequences

- Amends ADR 0093: the agent's `permissions` hold the `question` deny beside
  those of ADR 0186, and the limit in its "Ownership, repair and status" section
  now covers only the places below.
- Not looked at: the file `OPENCODE_CONFIG` names, the text in
  `OPENCODE_CONFIG_CONTENT`, the system-wide and managed configuration, what a
  connected service supplies, and the personal project directory OpenCode can
  keep beside its global configuration.
- `OPENCODE_CONFIG_DIR` can keep OpenCode from reading Dashpot's agent at all
  ([#912](https://github.com/ned2/dashpot/issues/912)). While it names another
  directory, the report says that it cannot tell how the definitions combine.
- `--status` sees the variables of the shell it runs in. The shared service may
  have been started with others.
- A name or a boolean written in a YAML form that spans lines, or with an
  anchor, is not read.
- Rerun `dashpot integrate opencode` to add the deny to an installed agent;
  `--status` reports an update available until then.
- Amended by [ADR 0250](0250-install-opencodes-integration-where-opencode-config-dir-points.md)
  ([#912](https://github.com/ned2/dashpot/issues/912)): `OPENCODE_CONFIG_DIR`
  replaces the global directory, Dashpot's agent is installed where it points,
  and the report says how each definition combines with it.

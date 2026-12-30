---
status: accepted
date: 2026-12-30
---

# Install OpenCode's integration where `OPENCODE_CONFIG_DIR` points

[ADR 0130](0130-write-integrates-configuration-where-each-harness-reads-it.md)
has `dashpot integrate` write into each harness's configuration directory as
the harness resolves it. For OpenCode it named only `$XDG_CONFIG_HOME/opencode`,
else `~/.config/opencode`. OpenCode v2 has a variable of its own,
`OPENCODE_CONFIG_DIR`, and Dashpot took it for one more directory OpenCode reads
beside the global one
([#912](https://github.com/ned2/dashpot/issues/912)).

It replaces the global one. OpenCode 2.7.0 was run in an isolated
configuration, with a differently named plugin, terminal plugin, agent, skill
and `opencode.json` in each directory:

| `OPENCODE_CONFIG_DIR` | What the shared service loaded | What a terminal loaded |
| --- | --- | --- |
| unset | All of the default directory's | The default directory's terminal plugin |
| an absolute path | All of that directory's, and nothing of the default one's | That directory's terminal plugin |
| set on the terminal alone | The default directory's | The variable's |
| set on the service alone | The variable's | The default directory's |
| empty | As unset | Nothing: it exits with an error before it starts |
| a relative path | Agents, skill and `opencode.json`, resolved from the home directory; no plugin | The terminal plugin, resolved from its own working directory, for `../name`; none for `name` or `./name` |

A `--standalone` terminal and its private server both followed an absolute path
too. The service listed the skills in `~/.claude/skills` and `~/.agents/skills`
whatever the variable said.

So a person who set the variable got an integration that OpenCode never loaded.
Their sessions went unobserved, their workers had no `dashpot-worker` agent, and
`--status` approved it.

Only 2.7.0 was run, on Linux, and neither the runner nor a trace is retained. Its
source gives the reasons for the last two rows: the
service [moves to the home directory](https://github.com/anomalyco/opencode/blob/v2.7.0/packages/cli/src/server-process.ts)
when it starts, and the client creates the directory it was given
([global paths](https://github.com/anomalyco/opencode/blob/v2.7.0/packages/util/src/global.ts)).
Its log shows a relative plugin path being taken for the name of a package to
install. That 2.0.22, 2.2.5 and 2.6.7 replace the directory the same way was
read from their source during triage, not run.

## Decision

**`integrate opencode` works where the variable points.** While
`OPENCODE_CONFIG_DIR` is set and not empty, `dashpot integrate opencode`,
`--installed`, `--status` and `--remove` all use the directory it names: for
both plugins, the skill copies and the worker agent. As for the other harnesses'
variables, `--status` opens by naming the directory and the variable.

**What Dashpot cannot know, it says.** The shared service keeps the environment
it was started with, which may not be this shell's. So while the variable names
another directory than the default one, `integrate opencode` and `--status` add:

> OPENCODE_CONFIG_DIR is set here; an OpenCode service or terminal started
> without the same value does not load what is installed in `<path>`

It says what decides, and nothing of what a running service was started with.

**A relative path is refused.** `integrate`, `--installed` and `--remove` refuse
it with the reason, and `--status` reports that reason in place of the rest of
the harness's report. OpenCode's server runs no plugin from a relative
directory, so no place Dashpot could install would have the sessions observed.

**The variable's directory is the global one in every report.** The search for
other copies of the plugin and other definitions of `dashpot-worker` no longer
adds it to the default directory. What is left in the default directory is not
loaded, so it is not reported. The warning that Dashpot cannot tell how a
definition combines with its own is gone, since the order is now known.

## Considered options

- **Only report the variable.** Rejected: the person would still have no way to
  have those sessions observed, other than copying files by hand.
- **Install into both directories.** Rejected: a service reads one of them, and
  ADR 0130 has a harness's own variable decide. A person who starts OpenCode
  both ways can run `integrate` once with the variable and once without.
- **Resolve a relative path as OpenCode does.** Rejected: its processes resolve
  one value to different directories, and the server loads no plugin from any
  of them.
- **Read the running service's environment** to say which directory it uses.
  Rejected: it needs a read of another process's environment, which may hold
  credentials, and the next client may start another service.

## Consequences

- Amends [ADR 0079](0079-install-opencode-as-one-managed-plugin-and-keep-it-unsupported-until-acceptance.md) and ADR 0130,
  whose OpenCode directory was always the one under `$XDG_CONFIG_HOME`, and
  [ADR 0241](0241-deny-an-opencode-worker-questions-and-report-other-definitions-of-its-agent.md),
  whose report could not say how definitions combine while the variable was set.
- Anyone whose variable names another directory must run `dashpot integrate
  opencode` again. What an earlier build installed in the default directory stays
  there until `env -u OPENCODE_CONFIG_DIR dashpot integrate opencode --remove`,
  which would remove the only copy if the variable named the default directory.
- `dashpot integrate --installed` run with a relative value reports OpenCode as
  refused, and exits with an error, after refreshing the other harnesses.
- OpenCode also keeps its service's settings in this directory, and a personal
  project directory. Dashpot reads neither.

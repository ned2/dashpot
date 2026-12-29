---
status: amended
date: 2026-12-28
amended-by: 0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md
---

# Load only what a command runs, and read records without models for a key

Dashpot is run far more often than it is left open: a hook for every prompt,
and `dashpot work` by every agent. Each start paid for nearly the whole
package. Importing `dashpot` built the read model, every command loaded every
other command's modules, and every model built its validator on import, used
or not ([#765](https://github.com/ned2/dashpot/issues/765)).

A start has a target, as the median of the whole command:

| Kind of command | Target |
| --- | ---: |
| Bound to a key | 150 ms, and 250 ms at the 90th percentile |
| Ordinary, such as `work show` and `work start` | 300 ms |
| A hook event | 200 ms |

A command that waits on GitHub or changes Git has no target of its own, and
anything always on screen, such as a mark on a tmux tab, starts no process.
The [measurements](../spikes/start-up-time-measurements.md) say where the time
went.

## Decision

**A command loads no other group's module, and a model builds when used.**

- Importing `dashpot` loads none of the models it exports. Each loads when it
  is first read from the package.
- The root App names each command group by its module's path, and Cyclopts
  loads the one chosen. Root help loads them all, since it describes them.
- A module that several groups share loads what only one of them needs when
  that one runs. The exception is `composition.py`, through which a query
  command still loads Cleanup, and which neither `dashpot work` nor a hook
  loads.
- `DashpotModel` defers its validator to first use. A process that validates
  on several threads first loads and builds every one they share, because
  Pydantic before 2.14 does not lock a first build.
- A name that a hook or `dashpot work` needs lives in a module of its own
  when the module that owned it brings in the read model, the coordinator or
  GitHub.
- The installed commands start in `entry.py`, which pauses Python's cyclic
  garbage collector while modules load and leaves what loaded out of later
  collections.

`LIGHT_PATHS` in `tests/test_module_boundaries.py` holds what each path
leaves unloaded. CI checks those imports, never a time, which a shared runner
cannot hold steady.

**One question observes a Host Process once.** Identifying the enclosing
Agent Session, and `work show`, each read the same process several times, at
two `ps` runs a time. Within either, a process already observed is not
observed again. No recurring observation and no write that must see a process
exit does this.

**A command bound to a key will load neither Pydantic nor Cyclopts.** Starting
Python and importing those two takes 140 of its 150 ms, before any of Dashpot's
code. No such command exists yet. When one is built, it reads the hook records
and Work Store records with the standard library, as the one exception to [ADR
0013](0013-adopt-pydantic-models-by-seam.md)'s rule that persisted state is
read through a model, on these terms:

- It has its own console script and module, and `LIGHT_PATHS` holds it to the
  standard library.
- It only reads, and only to find where to go: a Worktree, a session or a
  pane. It writes no record, prunes none, and prints nothing another program
  reads as Dashpot's answer.
- It checks the record's version and the type of each field it uses. A record
  that fails is skipped, never repaired or guessed at.
- One module holds that reading, and a test gives it and the models the same
  records, malformed ones included, and requires the same answer.
- What needs more, such as a judgement of Session Liveness, runs as an
  ordinary command.

## Considered options

- **Keep the models for a key, without Cyclopts.** Listing a Repository's
  sessions through the stores took 147 ms, and with one small model of its
  own 105 ms, against 31 ms with the standard library. The first leaves
  nothing of the target for the `ps` and tmux calls a jump makes. The second
  leaves some on a quiet machine, but its model would drift from the stores'
  as easily as plain checks.
- **A resident process that answers keys.** It would answer fastest, but
  Dashpot would gain a service to start, stop and upgrade, for a passive view
  that has none. The dashboard cannot stand in, since it may not be running.
- **Writing a small index for keys to read.** Every hook would pay to keep it,
  and it could disagree with the records it copies.
- **Dropping Pydantic from the hook.** The hook writes the records every
  other command trusts, and it meets its target with Pydantic on a quiet
  machine. On a busy one it does not, and Pydantic is the largest part of what
  is left.
- **Checking times in CI.** A runner's speed varies more than the changes
  worth catching.
- **Turning off Pydantic's plugin lookup** through its environment variable
  would save about 2 ms and reach every process a command starts.

## Consequences

- A command pays for a module where it first uses it, so an import error in
  one group shows only when that group runs. The type checker and the suite
  load them all.
- A test that replaces a function loaded on use patches the module that owns
  it.
- A module that `LIGHT_PATHS` keeps out can come back through one new import.
  The failing test names the path, and the remedy is to import it where it is
  used, or to move the shared name.
- The interpreter and Pydantic are half of a hook's time, and with Cyclopts
  more than half of `work show`'s. Little is left to gain without replacing
  them.
- [ADR 0226](0226-show-a-turn-no-prompt-announced-as-running-from-the-harnesss-own-report.md)
  lets one hook read a record without its model as well: Codex's, after a model
  request that changes nothing.

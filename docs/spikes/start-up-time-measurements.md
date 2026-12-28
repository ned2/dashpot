---
status: research
date: 2026-12-28
---

# Dashpot start-up time

[Issue #765](https://github.com/ned2/dashpot/issues/765) sets a start-up
target for each kind of command. This records where the time went, what the
change that followed saved, and what remains.
[ADR 0190](../adr/0190-load-only-what-a-command-runs-and-read-records-without-models-for-a-key.md)
holds the decisions.

## Method

[`scripts/measure_startup.py`](../../scripts/measure_startup.py) times each
command from start to exit, in non-editable installations given to it. It
interleaves the installations and the commands, drops a warming round, and
records the load average, the CPU time beside the wall time, and the bare
interpreter as a baseline. The commands run in a disposable Project with a
Local Issue, under a stand-in Host Process and a home directory of their own.

```bash
uv run python scripts/measure_startup.py \
  --install before=BEFORE_ENV --install after=AFTER_ENV --instructions
```

`--instructions` counts user-space instructions with Linux's `perf`. That
count barely moves with the load, so it compared one change with the next.
Python's `-X importtime` and the same count, taken for each module added in
import order, gave each module's share.

The machine is a shared Linux x86-64 host with CPython 3.14.10, Pydantic
2.14.4 and Cyclopts 4.25.3. "Before" is `de6af438`.

## Before and after

Twenty interleaved runs at a load average of 2.4 to 3.5. Times are medians,
with the 90th percentile after the stroke. They were taken before the
review's fixes, which left the instruction counts of the commands with a target
within 2% of these.

| | Target | Before | After | Instructions before | After |
| --- | ---: | ---: | ---: | ---: | ---: |
| Bare interpreter | | 13 / 13 ms | 13 / 13 ms | 40 M | 40 M |
| Standard library and one `git` call | | 28 / 29 ms | 28 / 29 ms | 89 M | 89 M |
| `from pydantic import BaseModel` | | 90 / 92 ms | 91 / 92 ms | 358 M | 358 M |
| Cyclopts and `BaseModel` | | 140 / 144 ms | 141 / 145 ms | 581 M | 581 M |
| `import dashpot` | | 153 / 156 ms | 18 / 19 ms | 590 M | 62 M |
| `import dashpot.hook` | | 249 / 259 ms | 174 / 181 ms | 959 M | 703 M |
| `import dashpot.cli` | | 431 / 447 ms | 198 / 204 ms | 1601 M | 811 M |
| `dashpot --version` | | 525 / 544 ms | 238 / 243 ms | 1851 M | 1015 M |
| `dashpot work show` | 300 ms | 469 / 508 ms | 239 / 242 ms | 1668 M | 993 M |
| `dashpot work start` | 300 ms | 468 / 509 ms | 266 / 284 ms | 1646 M | 1068 M |
| `UserPromptSubmit` hook | 200 ms | 271 / 282 ms | 178 / 186 ms | 984 M | 694 M |

**The targets hold on a quiet machine, with little to spare for the hook.** A
review's own twenty runs, taken while it ran other checks at a load average of
4.5 to 11.5, gave 249 ms for the hook, 335 ms for `work start` and 336 ms for
`work show`.

On a busy machine nothing meets them. Twenty interleaved runs at a load
average of 12.7 to 17.2, where the bare interpreter itself takes nearly twice
as long, gave:

| | Target | Before | After |
| --- | ---: | ---: | ---: |
| Bare interpreter | | 24 / 30 ms | 24 / 29 ms |
| `dashpot work show` | 300 ms | 843 / 973 ms | 468 / 510 ms |
| `dashpot work start` | 300 ms | 859 / 953 ms | 516 / 538 ms |
| `UserPromptSubmit` hook | 200 ms | 503 / 628 ms | 349 / 379 ms |

The saving is much the same at either load: about a third for the hook, and
40 to 50% for the two commands.

## Where the time went

Before the change, in millions of instructions:

- Importing `dashpot` built the read model and the Issue Profile: 550 of the
  hook's 959, about 320 of them Pydantic itself.
- Every model built its validator on import. `core/runtime_events.py`, which
  every process loads, took 89, and takes about 60 without.
- The command line loaded every group, with the coordinator, the Query
  Sources, Cleanup and the integration code. With those and the read model
  left out, importing `dashpot.cli.work` went from 1602 to 976.
- The garbage collector looked through the new modules again and again.
  Pausing it took importing `dashpot.hook` from 163 to 133 ms in nine runs.

Running, rather than loading, is the smaller part. A `UserPromptSubmit` hook
starts `ps` twice and `git` three times, about 15 ms in all. `work show`
started `ps` seven times and `git` four; it now starts `ps` three times.

## What remains

Of the hook's 694, the interpreter is 40, Pydantic about 320, Dashpot's own
modules about 235, and the run and the standard library the rest. The largest
of Dashpot's are the Runtime Event models (61), the hook scan (27), the Work
Store (20) and the process adapter (19). No single one is worth a departure
from the design, so the hook's floor with Pydantic is near where it is now.
That is what keeps a hook over its target on a busy machine.

`work show` adds Cyclopts, about 220 more. `work start` also loads the Issue
Source its Project configures.

## A command bound to a key

No such command exists. Three throwaway probes listed the sessions and Issue
Bindings of every Worktree of the Repository, with one `git` call and one
session. Twenty runs each, at a load average of 2 to 5:

| How it reads the records | Median | 90th percentile |
| --- | ---: | ---: |
| The standard library | 31 ms | 34 ms |
| Pydantic, with one small model | 105 ms | 107 ms |
| Dashpot's stores and their models, no Cyclopts | 147 ms | 158 ms |

Pydantic and Cyclopts together take 141 ms before either reads anything. The
target is 150 ms, and a real jump also runs `ps` and tmux. ADR 0190
therefore decides on the standard library for it, within limits. The probes were
throwaway and are not committed.

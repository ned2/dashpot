---
status: research
date: 2026-12-30
---

# A navigable terminal map of code structure

The experiment for [Issue #910](https://github.com/ned2/dashpot/issues/910)
asks whether small pictures made on demand (what calls what, which file
imports which, and a jump from the picture to an editor) help a person
understand a codebase, and how to build them. It follows the
[survey of existing tools](../research/code-structure-explorers-research.md),
none of which did all of this. A prototype, `dashpot map`, was built and
measured on two Python projects, Dashpot and
[snek](https://github.com/ned2/snek). The prototype is not merged; this
document is what is kept.

**It can be built, and it is quick, readable and mostly right. Whether it
helps is not shown.** Agents standing in for the operator answered six of ten
questions with it, which meets that half of the bar set beforehand, but read
most answers in the function list and the code pane rather than in the
picture. None would use it in place of grep and an editor, though two would
use it beside an editor to see who calls a function and what it leans on. The commonest gap was data: the map
shows what a function calls, while the answer was often a constant, a
configuration field or an attribute.

| Question | Bar set beforehand | Result |
| --- | --- | --- |
| Does it help? | Six of ten questions answered without grep, and the operator would reach for it again | **Six of ten, by agents.** The operator has begun trying it and has not decided |
| Are the links complete enough? | 90% of the links of 20 hand-traced functions, and never "no callers" when only calls were checked | **Met: 271 of 272.** Reads of constants and properties were not scored. A wider check found ty missing many callers in snek's tests |
| Is it readable? | At 120×40, every group of non-test files visible, names uncut | **Met** for all but 39 of 2,587 functions, which are wider than 120 columns and scroll |
| Is it quick? | First picture within 3 s, refocus within 0.5 s | **Met** in the final run: at most 0.76 s and 0.37 s |
| Does the editor round trip work? | Emacs opens at the line, the map refocuses from Emacs, each keeps its place | **Met** in a private tmux server and a private Emacs |

## Recommendation

**Rework it, and only if the operator, having tried it, would reach for it
again; otherwise drop it.** Do not land it as it is. The plan's rule kept
Rework for links or pictures that fall short; here those passed and the first
question is half open, which the rule did not foresee. Agents already read code
quickly by text, so they are weak evidence about a picture's value to a
person, in either direction. The operator's own trial on five of the questions
is the evidence still missing.

A rework would start with these, in order:

1. Show the uses of a name that ty cannot explain as possible callers, apart
   from the confirmed ones ([below](#why-ty-loses-callers)). An unmarked "no
   callers" that is wrong does more harm than a missing constant.
2. Put constants, fields and attributes on the map, with what reads them, and
   let one be opened by its line. All four partly answered questions needed
   this.
3. Give the code more of the screen, since most of the reading happened there.

The imports view and the chain between two files should be dropped or left
for last: the agents that had them found little or no use for them.

## The prototype

`dashpot map FILE:LINE` opens a Textual app in its own tmux pane, on the
function around a line. Callers are on the left and callees on the right, the
selection's code is below, and the arrows, `Enter` and `Backspace` move
through the links. This is `run_cleanup`, as printed at 120×40:

```text
CALLERS                  FOCUS                  CALLEES

                                             ┌─ cleanup_protection
                                             │  composition.py:176
                                             │
                                             ├─ FinishedCheck.asking_github
                                             │  repository/cleanup/finished.py:70
                                             │
                                             ├┄ NO_ACKNOWLEDGEMENT
                                             │  repository/cleanup/override.py:60 (mentioned)
                                             │
                                             ├─ listed_in
                                             │  repository/cleanup/override.py:133
            _cleanup ─── run_cleanup ────────┤
cli/worktrees.py:222     composition.py:135  ├─ CleanupConfirmation
                                             │  repository/cleanup/perform.py:96
                                             │
                                             ├─ cleanup_git
                                             │  repository/cleanup/perform.py:161
                                             │
                                             ├─ perform_cleanup
                                             │  repository/cleanup/perform.py:189
                                             │
                                             └─ inspect_cleanup
                                                repository/cleanup/preview.py:60
                                                + 1 call not resolved
```

A function with many neighbours folds them by file, and tests always fold.
`shell_command` has callers in nine files:

```text
CALLERS                                      FOCUS               CALLEES

                            in_directory ─┐
                        core/shell.py:27  │
                                          │
          ▸ sessions/session_exits.py  2 ─┤
                                          │
                         assess_worktree ─┤
     repository/cleanup/assessment.py:98  │
                                          │
    ▸ repository/cleanup/obstacles.py  9 ─┤
                                          │
      ▸ repository/cleanup/perform.py  4 ─┤
                                          ├─ shell_command       + 2 outside the checkout
      ▸ repository/cleanup/preview.py  4 ─┤  core/shell.py:9
                                          │
                       sub_agent_blocker ─┤
    repository/cleanup/sub_agents.py:151  │
                                          │
     ▸ repository/worktrees/create.py  4 ─┤
                                          │
                          check_worktree ─┤
repository/worktrees/removability.py:121  │
                                          │
                               ▸ 2 tests ─┘
```

How it gets its links:

- **A language server answers who uses what:** call hierarchy, references and
  definition, from the project's own ty, or else basedpyright. Call hierarchy
  alone reports no caller for a function only passed as a value, so every
  reference is read too. One that is not a call is drawn dashed, as a mention.
- **Python's `ast` says what each place is:** a call, an import or a passed
  name, and which function it is in. The plan was to take enclosing functions
  from the server's document symbols, but basedpyright gives none for a file
  that is not open. Another language would need its own parser.
- **`ruff analyze graph` supplies imports**, for the whole checkout in under
  0.1 s. It has to be told the import roots: by default it silently left out
  11 of Dashpot's 2,877 imports, all of scripts in directories with no
  `__init__.py`. The roots are guessed, which was checked on these two projects
  only; the prototype's independent reviewer made up a layout where the guess invents an import.

## Does it help?

Two independent agents wrote candidate questions and answer keys from the
source, and the ten used were fixed before any trial: Dashpot's first seven and
snek's first three. Four other agents then answered them using the map, file names and
documentation, without grep or reading source directly. The implementing agent
graded their answers against the keys, and the reviewer graded them again.
"Yes" needs both the key's required points and the agent's own verdict that it
had answered the question with the prototype, which includes its function list
and code pane.

| Question | Answered? | What did the work, or was missing |
| --- | --- | --- |
| What decides asking, running or waiting, and what leaves a session stuck? | Partly | The table giving each event's first state is a constant |
| What happens to a session's row and Issue work after a crash or reboot? | Yes | Callers of the rule, then the code |
| How is a squash-merged Branch judged landed? | Yes | The callees are the steps of the algorithm |
| What stops a Cleanup deleting something changed since its preview? | Yes | The callees served as a reading list |
| What stays on screen when GitHub refuses, and when is it retried? | Partly | The first backoff is a constant |
| Can a broken hook block or slow the agent? | Partly | Timeouts, exit status and caught exceptions are constants |
| What if `work start` finds existing Issue work? | Yes | The function list and one long function's code |
| What must a new game option touch? | Partly | Every place was found, but mostly not by links; the lists to edit are constants |
| What decides the snake's speed? | Yes | Callers and callees, with a head start from the README |
| What does a terminal resize do to a game? | Yes | Mostly the function list and code, with links for one stretch |

The two gradings differ on one answer. The new game option's meets every
required point of its key, which alone would make seven; it is graded partly
because the agent judged it so: it could not tell whether its list was
complete.

The six are generous in other ways. In two of them, the agents credited the
function list and code pane more than the links, so counting only what the
picture itself answered gives four. In two others,
documentation read beforehand gave away part of the answer, and the agent
asked about `work start` already knew some of its rules from `AGENTS.md`. Two
agents in the first round used terminals of 400 and 600 rows. Both projects also
flatter the tool, with near-complete annotations, descriptive names and, in
Dashpot, full docstrings.

What the agents found it good for was "who relies on this?". One added the
shape of a function made of well-named steps.

## Where the links fall short

**The hand trace.** An agent traced ten functions of each project by reading
and grep, without seeing the tool. Both servers found 271 of the 272 links;
the one missed is a call inside a test's nested function. ty reported one more
caller in a test that the trace does not have.

**The wider check.** The independent reviewer compared the map with every use of a name,
for 150 functions of each project whose names are defined only once. Some
"missed" uses are unrelated names, so these are upper bounds. It found no
genuine miss outside tests, though a later sample did
([below](#why-ty-loses-callers)).

| Project, server | Uses | Missed | Of those, in tests |
| --- | --- | --- | --- |
| Dashpot, ty | 720 | 43 | 37 |
| Dashpot, basedpyright | 720 | 41 | 35 |
| snek, ty | 640 | 83 | 80 |
| snek, basedpyright | 640 | 24 | 21 |

- **ty loses callers it cannot type**, and returns no reference and no error.
  [Why](#why-ty-loses-callers) is below. `GameScreen.restart_game` in snek shows
  one caller with ty and four with basedpyright; the other three are tests. A
  trial agent met the same fault in another method, found it by comparing the
  servers, and called it the most serious one.
- **Constants and fields a function reads are not listed**, only names passed
  whole as an argument or a default. Property reads are linked from the
  property's side only. The map does not say so, which hindered every trial.
- **Run-time calls are not seen:** a framework's `on_mount`, a function called
  through a field, an implementation called through a protocol. A method's map
  names the base method it overrides, but a base's map does not name overrides.
- **Calls through a value are counted, not followed:** a parameter, a field or a
  local name that holds a function. That was 169 of 11,036 named calls under
  `src` in Dashpot, and 16 of 935 in snek. A call of another call's result, or
  of an item in a table, is not counted either.
- **A map left open shows an edit only in part.** It says when the selection's
  file has changed, but not when another file gains a new caller, until the
  focus is read again.
- **Smaller faults left in:** ty counts an overloaded function once per
  definition, renamed imports lose mentions, and an outer function claims the
  calls of the ones nested in it.

### Why ty loses callers

This was worked out after the trials. The 83 uses that ty missed in snek, by the
type it gave what the method is called on:

| Uses | What ty made of it |
| --- | --- |
| 58 | `Never`: it takes the code to be unreachable |
| 10 | `Screen[object]`, which has no such method: `app.screen` used without a check |
| 9 | `Unknown`, from a parameter without an annotation |
| 6 | Not misses: another thing of the same name |

Textual types `App.screen` as `Screen[object]`, and snek's screens are
`Screen[None]`. `Screen` is invariant in that parameter, so after
`assert isinstance(app.screen, GameScreen)` ty concludes that the code below can
never run, and finds no references in it. basedpyright narrows to the subclass
instead. ty 1.4.0 and 1.5.0 do the same, with `strict-generic-narrowing` on or
off. Type checking the tests would not show it, since ty reports nothing in code
it takes to be unreachable. It is not only in tests: ty also misses Dashpot's two
calls of `DashboardScreen.cycle_list_focus` in `src/dashpot/ui/app.py`, which
follow such a check.

Using basedpyright throughout is a poor trade. For 40 functions of Dashpot, its
median time to read the links was 0.20 s against ty's 0.02 s, 10 took over
0.5 s, and opening the map took over 4 s, which is past the bar of 3 s.

A better way was first tried in a script: find every other use of
the function's name, and ask ty what each refers to. Where ty names something
else, the use is unrelated. Where ty has no answer, it is a possible caller. For
150 random functions of each project:

| | Dashpot | snek |
| --- | --- | --- |
| Uses only basedpyright found | 7 | 51 |
| Of those, flagged as possible | 7 | 51 |
| All uses flagged | 55 | 72 |
| Of those, unrelated when read | 47 | 5 |
| Functions with any flagged | 8 | 15 |
| Added time, 90th percentile (worst) | 0.06 s (1.07 s) | 0.003 s (0.06 s) |

In Dashpot most flagged uses are another class's method of the same name, in
tests whose fixtures have no annotations. So a possible caller there is a prompt
to look, not a likely caller.

This shows only that nothing basedpyright found was lost. Uses neither server
resolves were not checked against anything else, and a call that never spells the
name is still missed. The times leave out indexing the names once. The prototype
has since gained this, in
[`f4a09291`](https://github.com/ned2/dashpot/commit/f4a09291), as one folded group
apart from the confirmed callers.

### Code without annotations

Every annotation except those on class fields was removed from a copy of each
project, and the map's calls compared with those of the original. Dashpot's
figures are from a sample of 290 functions with ty and 145 with basedpyright.

| Calls still found | snek, ty | snek, basedpyright | Dashpot, ty | Dashpot, basedpyright |
| --- | --- | --- | --- | --- |
| Callers, not in tests | 85% | 96% | 90% | 90% |
| Callers in tests | 88% | 98% | 81% | 100% |
| Callees | 85% | 96% | 89% | 94% |

So the approach degrades rather than fails. Every lost call was to a method,
whose receiver the server could no longer type. The danger is a picture that
looks complete: with ty, 12 snek functions that had callers then showed none.
The map now counts a function's own calls that the server could not resolve,
but cannot count callers it was never told of. The check for
[possible callers](#why-ty-loses-callers) was not tried on this code.

## Readability and speed

Every function under `src` and `tools` was drawn at 120×40: 2,320 in Dashpot and 267 in
snek. None failed, none was taller than 40 rows, and no entry or name was cut.
39 of Dashpot's were wider than 120 columns, at most 155.

Ten functions of each project were timed in a real tmux pane, from starting
the command to the picture, and from `Enter` to the next picture:

| | First picture, median (worst) | Refocus, median (worst) |
| --- | --- | --- |
| Dashpot | 0.57 s (0.76 s) | 0.16 s (0.37 s) |
| snek | 0.54 s (0.58 s) | 0.04 s (0.05 s) |

One of Dashpot's ten refocuses gave no time and is left out. That function,
`shell_command`, has only groups and calls outside the checkout nearest the
focus, so the script had probably selected nothing it could refocus on.
Earlier runs, while other work used the machine, reached 1.48 s and 0.51 s.

## The editor

- **From the map,** `e` runs a template such as `emacsclient -n +{line} {file}`
  without a shell. Both that and a tmux helper opened the right line. Without a
  template, `$VISUAL` or `$EDITOR` opens in a new tmux window.
- **From the editor,** `dashpot map --goto FILE:LINE` refocuses the open map
  over a private Unix socket. From Emacs it took 0.34 s, and `Backspace`
  returned to the earlier place. It uses the saved file's lines, so unsaved
  edits put it off.
- The language server ended with the map however the map ended, including by
  `SIGKILL`.

## Method, review and limits

- **Agents replaced the operator** in writing the questions and in the trials,
  at the operator's request.
- **One trial was disturbed.** An agent typed into another's private tmux
  server through a shared script. The disturbed agent checked its three main
  functions again in fresh maps, but not every view from that time.
- **The last two trials had fixes the first two did not:** a code pane that scrolls
  and shows long functions whole, a filter that clears, and the imports view.
  The independent review's fixes came after every trial had started.
- **An independent agent reviewed the prototype.** It found false "none found"
  wording, missing imports, stale pictures after an edit and an invented caller
  for decorator factories, which were fixed. The hand trace, sweep and timings
  above were run again afterwards, and the reviewer repeated snek's runs without
  annotations with the same result. The wider check and Dashpot's runs without
  annotations were not repeated.
- **The prototype tested here has a fault found later:** on a map larger than its
  pane, an arrow key can scroll the map instead of moving the selection. No trial
  report mentions it. The branch's later commit
  [`70d69101`](https://github.com/ned2/dashpot/commit/70d69101) fixes it. The two
  commits after the tested one also put the code beside the map in a terminal of
  140 columns or more, and scroll the map across to show the selection's whole
  column, not only its name. The operator asked for both after trying the
  prototype, and nothing above was measured again with them.
- **The full coverage run was waived** by the operator for the prototype's
  branch, since its code is thrown away. Focused tests and every commit hook ran.
- Two Python projects on one Linux machine, by one author, are not a sample of
  codebases. basedpyright 1.40.2 and tmux 3.8a were used, and each project's
  own ty: 1.5.0 in Dashpot and 1.4.0 in snek.

## Reproduce

The prototype is on the branch
[`910-spike-a-navigable-terminal-map-of-code-structure`](https://github.com/ned2/dashpot/tree/199cba0e9077851ecbbf0cd176cec7c803997170)
at `199cba0e`. In a checkout of that commit:

```bash
uv sync --locked --group dev
uv run dashpot map src/dashpot/composition.py:135            # the map
uv run dashpot map src/dashpot/composition.py:135 --draw     # the picture alone
uv run pytest -q -n 8 tests/test_codeflow.py
```

The hand traces, questions, answer keys, trial reports, results and scripts
are in
[`scripts/experiments/map-910/`](https://github.com/ned2/dashpot/tree/199cba0e9077851ecbbf0cd176cec7c803997170/scripts/experiments/map-910)
of the same commit, and those behind
[why ty loses callers](#why-ty-loses-callers) are at the later commit
[`41f5fe05`](https://github.com/ned2/dashpot/tree/41f5fe05af9f6698b2e09f57b08659091bd1853e/scripts/experiments/map-910).
Its README says which script belongs to which question and
what to change before running one. They were measured on Dashpot at `a6efc770`,
except the wider check, at `57068c0a`, and on snek at `e02280c`. Keep the
branch: it is never merged, and it is the only copy of the evidence.

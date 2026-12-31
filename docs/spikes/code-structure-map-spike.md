---
status: research
date: 2027-01-01
---

# A navigable terminal map of code structure

The experiment for [Issue #910](https://github.com/ned2/dashpot/issues/910)
asks whether pictures made on demand (what calls what, which file imports
which, and a jump from the picture to an editor) help a person understand a
codebase, and how to build them. It follows the
[survey of existing tools](../research/code-structure-explorers-research.md),
none of which did all of this. A prototype, `dashpot map`, was built and tried on
Dashpot, a second Python project, and two TypeScript projects. The other
projects are not named here, and the prototype is not merged: this document is
what is kept.

**It is worth building.** The operator, having used the prototype, called it
"absolutely useful already" and means to build it into Dashpot for several
languages. The links are complete enough in Python, and nearly so in TypeScript,
where a known fault can show a false "no callers". The pictures are readable, and
most of the code is shared between the languages.

| Question | Bar set beforehand | Result |
| --- | --- | --- |
| Does it help? | Six of ten questions answered without grep, and the operator would reach for it again | **Met.** Agents answered six of ten. The operator called it "absolutely useful already", when it mapped only Python |
| Are Python's links complete enough? | 90% of the links of 20 hand-traced functions, and never "no callers" when only calls were checked | **Met: 271 of 272**, though a wider check found more missing in tests |
| Are TypeScript's? | The same | **Met for the 90%:** 219 of 232 uses when first scored, 221 after a review's fixes, and 39 of 41 of what the functions use. **Not met for the rest:** one way of re-exporting a name can still show "no callers" |
| Is a function's map readable? | At 120×40, every group of non-test files visible, names uncut | **Met,** as first tested, for all but 39 of 2,587 functions, which are wider and scroll |
| Is it quick? | First picture within 3 s, refocus within 0.5 s | **Met** in Python, as first tested: at most 0.76 s and 0.37 s. Not timed in this way for TypeScript |
| Does the editor round trip work? | Emacs opens at the line, the map refocuses from Emacs, each keeps its place | **Met** in a private tmux server and a private Emacs |
| Can languages share one foundation? | Nothing outside a language's own modules names it, and Python's links stay as they were | **Nearly.** Two languages share it and no confirmed Python link changed, but a rule added for TypeScript gave one Dashpot function four false possible uses. Rust, on paper, needs three more changes |

Two things are still open:

- whether the operator would reach for the map again on TypeScript
- whether the import map helps a person find their way in a codebase that is new
  to them, which is one of its two main uses

## Two uses

The operator thinks it likely that they would use it many times a day, in two ways
that start from different places:

- **Exploring**, above all a codebase that is new. It starts from the whole: the
  import map.
- **Understanding a change.** It starts from the functions a Branch has changed.
  The prototype does not have this.

Agents and the operator disagreed about imports. The agents that answered
questions with the early file-imports view found little use for it, and the first
advice was to drop it or leave it for last. The operator wanted a map of
every import, to explore with. Answering a question and learning a codebase are
different tasks, and the trials only tested the first.

## The function map

`dashpot map FILE:LINE` opens a Textual app in its own tmux pane, on the
function around a line. Callers are on the left and what it uses is on the
right, the selection's code is below or beside, and the arrows, `Enter` and
`Backspace` move through the links. This is `run_cleanup`:

```text
CALLERS                  FOCUS                  CALLEES

                                             ┌─ cleanup_protection
                                             │  composition.py:176
                                             │
                                             ├─ cleanup_git
                                             │  repository/cleanup/perform.py:161
                                             │
                                             ├─ FinishedCheck.asking_github
                                             │  repository/cleanup/finished.py:70
                                             │
                                             ├─ inspect_cleanup
            _cleanup ─── run_cleanup ────────┤  repository/cleanup/preview.py:60
cli/worktrees.py:222     composition.py:135  │
                                             ├─ CleanupConfirmation
                                             │  repository/cleanup/perform.py:96
                                             │
                                             ├─ listed_in
                                             │  repository/cleanup/override.py:133
                                             │
                                             ├─ perform_cleanup
                                             │  repository/cleanup/perform.py:189
                                             │
                                             └┄ ▸ 4 values used
                                                + 1 call not resolved
```

What it uses is in the order the code uses it, values are folded apart from
calls, and tests always fold. A dashed line is a mention rather than a call.

How it gets its links:

- **A language server answers who uses what:** call hierarchy, references and
  definitions. Call hierarchy alone reports no caller for a function only passed
  as a value, so every reference is read too.
- **A parser says what each place is:** a call, an import, a read or a passed
  name, and which function it is in. Python uses its own `ast`; TypeScript uses
  tree-sitter.
- **Imports are read without a server:** by `ruff analyze graph` for Python, and
  from the syntax and the project's settings for TypeScript. `ruff` has to be
  told the import roots, or it leaves some imports out without saying so.

### Say what is not known

A server leaves things out without a word, and a map that says "no callers" when
there are some does more harm than one that shows less. Three things came of it:

- **Possible uses.** Every other use of the function's name is found in the text,
  and the server is asked what each one is. One it cannot explain is shown as
  possible, apart from the confirmed ones.
- **What could not be read is said:** calls that could not be resolved, and files
  that do not parse.
- **A function with no known caller is never said to be unused.** The map says when
  the language itself may call it, as with Python's `__enter__`, or when it
  replaces a method from outside the checkout. Otherwise it says only that it may
  still be called by name.

## The import map

`dashpot map` with no place draws every import of a checkout. A box is a
directory, or a file of a directory that was opened, and is above all it imports,
except in a loop.
This is Dashpot on the prototype's branch, with `composition.py` selected:

```text
imports point down, loops aside · side by side, neither imports the other · ◆ nothing here imports
it

    scripts/                                       src/dashpot/

                                                      __main__.py ◆

                                                      entry.py

     ← smoke_install.py ◆                           ← cli/ 13
              └─────────────────────────────────────────┴──┐
       experiments/ 347 ◆                             composition.py      serialization.py
                                                           └─────────────────────────────────┐
                                                      ui/ 51                                 │
                                                            ┌────────────────────────────────┤
                                                    → observation/ 12      preflight.py      │
                                                                        ┌────────────────────┤
                                                      hook.py    → repository/ 25            │
                                                         ┌───────────────────────────────────┤
                                                    → queries/ 6      sessions/ 48           │
                                                                                             │
                                                      event_logs.py      issues/ 13          │
                                                         ┌───────────────────────────────────┤
                                                    → project/ 6                             │
                                                                                             │
       benchmark_tests.py ◆                           __init__.py      codeflow/ 20          │
                                                         ┌───────────────────────────────────┤
       review_coverage.py ◆                         → github/ 5                              │
                                                        ┌────────────────────────────────────┘
       ci_lane.py                                   → core/ 31

these import nothing else here

no imports to or from the rest
       check_distributions.py                         plugins/ 3      preflight_probe.py
       check_local_paths.py
       check_quality.py      check_release.py
       maintain_docs.py      measure_startup.py
       trace_drift.py
```

The operator questioned whether the first version was meant to look as it did, and
what changed since says most about what makes such a map readable:

| Tried | What happened |
| --- | --- |
| Boxes in layers, with links marked only by an arrow on each name | In the implementing agent's view, it read like a list of words |
| Lines from the selected box alone, not from every box | The operator found the lines "very helpful. much more so than the panel" |
| Boxes side by side because their import chains were as long | The operator asked why unrelated modules shared a line. Nothing answered it |
| A column for each parent directory | Now across says where a module lives, and down says what it builds on |
| A side panel listing every linked file as text | To the operator it felt "a bit like a list of text". It now has the map's colours and order, with a heading and a count for each box |

The operator has given no verdict on the last two changes yet.

- **Loops are the weak spot.** Files that import each other cannot be put in
  order, so they are framed together. In one TypeScript project 13 of the main
  boxes are in one loop, and the map says little about how they relate.
- **It needs no language server,** so it opens on any checkout whose imports can
  be read.
- **It can leave links out without saying so:** a file that cannot be parsed or read
  is not said to be missing its imports. A real build has to say it.
- **Not in it:** a search, the path between two files, the import's own line, and
  colours for a light terminal.

## Agents' trials

Two independent agents wrote candidate questions and answer keys from the
source, and the ten used were fixed before any trial. Four other agents then
answered them using the function map of the time, file names and documentation,
without grep or reading source directly. The implementing agent graded their
answers against the keys, and an independent reviewer graded them again.

| Question | Answered? | What did the work, or was missing |
| --- | --- | --- |
| What decides asking, running or waiting, and what leaves a session stuck? | Partly | The table giving each event's first state is a constant |
| What happens to a session's row and Issue work after a crash or reboot? | Yes | Callers of the rule, then the code |
| How is a squash-merged Branch judged landed? | Yes | The callees are the steps of the algorithm |
| What stops a Cleanup deleting something changed since its preview? | Yes | The callees served as a reading list |
| What stays on screen when GitHub refuses, and when is it retried? | Partly | The first backoff is a constant |
| Can a broken hook block or slow the agent? | Partly | Timeouts, exit status and caught exceptions are constants |
| What if `work start` finds existing Issue work? | Yes | The function list and one long function's code |
| Second project: what must a new option touch? | Partly | Every place was found, but mostly not by links; the lists to edit are constants |
| Second project: what sets the main loop's speed? | Yes | Callers and callees, with a head start from the README |
| Second project: what does a terminal resize do? | Yes | Mostly the function list and code, with links for one stretch |

The two gradings differ on one answer, the new option's, which met every point of
its key but whose agent could not tell whether its list was complete.

The six are generous. Two agents used terminals of 400 and 600 rows, which show
far more at once than a person's. In two answers, the agents credited the function list and code pane
more than the links, so counting only what the picture itself answered gives
four. In two others, documentation read beforehand gave away part of the answer.
None of the agents would use the map in place of grep and an editor, though two
would use it beside one. Agents read code quickly by text, so they are weak
evidence about a picture's value to a person. The operator's own use is what
settled it.

All four partly answered questions turned on a constant, which the map did not
show. It has since gained constants, fields and properties, with what reads and
sets them. The trials were not run again.

## How complete the links are

### Python

An agent traced ten functions of each project by reading and grep, without seeing
the tool. With either ty or basedpyright, the map had 271 of the 272 links. The
one missed is a call inside a test's nested function.

The independent reviewer then compared the map with every use of a name, for 150
functions of each project whose names are defined only once. Some "missed" uses
are unrelated names, so these are upper bounds:

| Project, server | Uses | Missed | Of those, in tests |
| --- | --- | --- | --- |
| Dashpot, ty | 720 | 43 | 37 |
| Dashpot, basedpyright | 720 | 41 | 35 |
| Second project, ty | 640 | 83 | 80 |
| Second project, basedpyright | 640 | 24 | 21 |

**ty loses callers it cannot type.** Of those 83, by the type ty gave what the
method is called on:

| Uses | What ty made of it |
| --- | --- |
| 58 | `Never`: it takes the code to be unreachable |
| 10 | `Screen[object]`, which has no such method: `app.screen` used without a check |
| 9 | `Unknown`, from a parameter without an annotation |
| 6 | Not misses: another thing of the same name |

Textual types `App.screen` as `Screen[object]`, and the project's screens are
`Screen[None]`. `Screen` is invariant in that parameter, so after an `isinstance`
check for one of its own screens ty concludes that the code below can never run,
and finds no references in it. basedpyright narrows to the subclass instead. ty
1.4.0 and 1.5.0 do the same, with `strict-generic-narrowing` on or off. It is not
only in tests: ty also misses Dashpot's two calls of
`DashboardScreen.cycle_list_focus` in `src/dashpot/ui/app.py`.

Using basedpyright throughout is a poor trade. For 40 functions of Dashpot its
median time to read the links was 0.20 s against ty's 0.02 s, and opening the map
took over 4 s, past the bar of 3 s. Possible uses close the gap instead. For 150
random functions of each project:

| | Dashpot | Second project |
| --- | --- | --- |
| Uses only basedpyright found | 7 | 51 |
| Of those, shown as possible | 7 | 51 |
| All uses shown as possible | 55 | 72 |
| Of those, unrelated when read | 47 | 5 |
| Added time, 90th percentile (worst) | 0.06 s (1.07 s) | 0.003 s (0.06 s) |

So in Dashpot a possible use is a prompt to look, not a likely caller. Uses that
neither server resolves were not checked against anything else, and a call that
never spells the name is still missed.

**Code without annotations.** Every annotation except those on class fields was
removed from a copy of each project, and the calls compared with the original's.
This was before possible uses were shown. Dashpot's figures are from a sample of
290 functions with ty and 145 with basedpyright.

| Calls still found | Second project, ty | Second project, basedpyright | Dashpot, ty | Dashpot, basedpyright |
| --- | --- | --- | --- | --- |
| Callers, not in tests | 85% | 96% | 90% | 90% |
| Callers in tests | 88% | 98% | 81% | 100% |
| Callees | 85% | 96% | 89% | 94% |

So the approach degrades rather than fails. Every lost call was to a method whose
receiver the server could no longer type. The danger is a picture that looks
complete: with ty, 12 functions of the second project that had callers then showed
none. Possible uses were made for this, but were not tried on this code.

### TypeScript

Two agents each traced 20 functions by hand, half in each project. The first set
was used to find faults. The second was traced fresh, before the map was
scored on it:

| Second set | Found |
| --- | --- |
| Uses of the functions | 221 of 232, and 5 more as possible |
| What the functions use | 39 of 41 |
| Uses of members declared only in a type | 25 of 25 |
| The methods a method overrides | 4 of 4 |
| The methods that override it | 7 of 10 |

The other 6 of the 232 are lines the map leaves out because the same user also calls
the function, so no user was missing. It also showed 5 uses the trace does not
have. Before the independent review's fixes, the first count was 219, with 7
possible.

This is with the server in TypeScript 7.1.2, `tsc --lsp`. On the first set,
`typescript-language-server` 6.1.0 with TypeScript 6.0.3 scored the same, so a project
that has not moved to TypeScript 7 can be mapped too. What it took:

- **A server answers only from the projects it was shown, and does not say so.**
  Asked with no other file opened, it gave 61 of 110 uses on the first set,
  against 99 with them. For each settings file, opening one test and one other
  file that contain the name scored the same as opening every such file.
- **Neither has type hierarchy,** so overrides are worked out from the syntax,
  references and implementations.
- **References mix methods that override each other,** so each use is checked by
  its definition. One that may be a library's is only possible.
- **`{ name }` is a second identity,** whose uses have to be followed.

### Known gaps

- A function called through a field or a parameter is counted as not resolved, not
  followed. That was 169 of 11,036 named calls in Dashpot and 16 of 935 in the
  second project, when first tested.
- A method that a framework calls by its name, such as Textual's `on_mount`, is not
  recognised as called.
- Python's import roots are guessed, and a made-up layout was found where the guess
  invents an import.
- Unsure uses of JavaScript's `toString`, `toJSON` and `valueOf` are left out without
  a word.
- In TypeScript, a name that a file imports and then exports under another name
  can show **no callers** when it is used from another project, with nothing to say
  so. This breaks the rule above and has to be fixed in a real build.
- Also in TypeScript, an object typed by an interface may not be said to implement
  it, and some forms of a package's `exports` are not read.
- A map left open does not show a new caller in another file until it is read
  again.

## Readability and speed

Every function under `src` and `tools` was drawn at 120×40: 2,320 in Dashpot and 267 in
the second project. None failed, none was taller than 40 rows, and no name was
cut. 39 of Dashpot's were wider than 120 columns, at most 155.

Ten functions of each were timed in a real tmux pane, from starting the command to
the picture, and from `Enter` to the next picture:

| | First picture, median (worst) | Refocus, median (worst) |
| --- | --- | --- |
| Dashpot | 0.57 s (0.76 s) | 0.16 s (0.37 s) |
| Second project | 0.54 s (0.58 s) | 0.04 s (0.05 s) |

One of Dashpot's ten refocuses gave no time and is left out. Earlier runs, while
other work used the machine, reached 1.48 s and 0.51 s. The drawing check and
these times are of the prototype as first tested. Much was added later, and
neither was done again.

Reading every import took 1.2 s and 4.2 s for the two TypeScript projects. In the
slower one, working out one move on the import map took 34 ms on its first screen
and 212 ms with every directory open, which is 825 boxes.

## One foundation for several languages

The shared part draws, moves, asks the server and decides what a link is. A
language supplies which files are its own and which are tests, how a file's syntax reads as plain facts
about places in the text, its servers and their settings, and its imports. One
module lists the languages.

Drawing this line needed a second language. TypeScript forced changes that looked
like Python details only afterwards:

| The shared part had assumed | TypeScript has |
| --- | --- |
| A line says which function code is in | Several functions on one line |
| A name's own part is after its last dot | Names with a dot of their own, and functions in objects that are in no class |
| An import is whole lines | Imports that share a line with code |
| A server that is installed will do, and knows the checkout | Older versions that are no server, and servers that must be shown files |
| References are the function's own | Uses of every method that overrides it |
| A file parses or it does not | A parser that carries on after an error |

Python's confirmed links stayed the same on both Python projects, but its possible
uses did not quite. Every link of every symbol under `src` was
compared before and after:

- **The second project:** identical, with ty and with basedpyright.
- **Dashpot, with ty:** 1 of 5,744 symbols gained four possible uses, in two tests,
  all false. ty can answer for a module's name with an import line in its package, which a rule
  added for TypeScript takes for an import that leads nowhere. So uses of the
  module `adapter` were offered for an unrelated function `adapter`.

By the same rule, a name imported from a package that is not installed now counts as
a possible use of any function with that name. So what counts as an import that leads
nowhere is probably for each language to say, and a change to the shared part needs
this comparison for every language.

### Rust, on paper

This was read from rust-analyzer's source at `fbe78172`, of 2026-12-29, and
`tree-sitter-rust` 0.24.2 was run on a few lines. No Rust map was built and the server was not run.

| The shared part must | Because |
| --- | --- |
| Wait until a server says it is ready | Until its files are loaded, rust-analyzer answers with nothing and no error, which would be shown as "no callers". It announces when it is ready, if asked to. It can also refuse an answer because the files changed, and has to be asked again |
| Let the language say what a method belongs to | Rust's methods are in `impl` blocks apart from their type, sometimes in another file |
| Allow tests inside a file that is no test | Rust's unit tests usually sit in the file they test |

Overrides, uses the server cannot explain, and kinds with their own names seem to
fit as they are. A Rust module would have to find calls inside macros by itself,
since the parser sees `assert_eq!(f(), 1)` as loose words. Files of a crate may
import each other freely, so large loops are likely.

## A server can act on its own

A map only reads, but what it starts may not:

- **Both TypeScript servers ran `npm install`** for the types of what a project
  imports. That used the network, wrote a cache in the home directory, and sent
  names of the project's dependencies to the registry. The settings that turn it
  off work, which was checked by tracing the processes.
- **rust-analyzer runs a project's build scripts and macros** by default. Those
  can be turned off, but its own documentation says that a project's settings
  can still name any program for it to run.

So every server added needs this check. For exploring code that is not yet
trusted, starting a server should be the person's choice.

## The editor

- **From the map,** `e` runs a template such as `emacsclient -n +{line} {file}`
  without a shell. Without one, `$VISUAL` or `$EDITOR` opens in a new tmux window.
- **From the editor,** `dashpot map --goto FILE:LINE` refocuses the open map
  over a private Unix socket. From Emacs it took 0.34 s, and `Backspace` returned
  to the earlier place. It uses the saved file's lines, so unsaved edits put it
  off.
- With the Python servers, the language server ended with the map however the map
  ended, including by `SIGKILL`.

## Recommendation

**Build it, starting afresh from `main` in reviewed pieces, not by landing the
prototype.** What it should be is for a proposal and its ADRs to settle, above all
that Dashpot would explain code as well as watch work. These are proposals for it.
The last two follow from what was measured or seen. The first two rest on the
operator's answers, on design work and on reading:

1. Keep the two maps in one place, the import map as the way in and a function's
   map below it, and reach the changed functions of a Worktree from its row.
2. Build on several languages from the start, with at least the three changes
   Rust seems to need.
3. Never let an empty answer pass for "none".
4. Start a language server only when a function is first opened.

## Method, review and limits

- **Agents stood in for the operator** in writing the questions and in the trials,
  at the operator's request. One trial was disturbed by another agent typing into
  its terminal, and two had fixes the first two did not.
- **Independent agents reviewed the prototype** at each stage, and their findings
  were fixed or are listed above. For the import map, a checker followed the
  drawn lines in about 35,000 pictures of made-up codebases, and in pictures of
  real ones, and found no fault in the last version.
- **The full coverage run was waived** by the operator for the prototype, since
  its code is thrown away. Focused tests and every commit hook ran.
- **One person's view** is the evidence that it helps. Four projects on one Linux
  machine are not a sample of codebases. Both Python projects have near-complete
  annotations and descriptive names, which flatters the tool.
- **It cannot be reproduced from this Repository.** The prototype, the hand traces,
  the questions and their keys, and the scripts are not published here, so the
  numbers above rest on this account. The operator keeps them until the feature is
  built.
- Versions: basedpyright 1.40.2, tmux 3.8a, and each Python project's own ty, 1.5.0 in
  Dashpot and 1.4.0 in the other.

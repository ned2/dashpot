---
status: amended
date: 2027-01-02
amended-by: 0323-name-the-marks-of-the-code-map-in-a-title-row-and-explain-the-rest-on-one-key.md, 0325-count-what-a-map-leaves-out-and-doubts-in-a-strip-that-never-moves.md
---

# Go from the imports to a function and back in one widget

The map of a checkout's imports shows where to look, and the Function Map shows what
is there ([#1019](https://github.com/ned2/dashpot/issues/1019)). A person goes from
one to the other and back many times, and expects to find each as they left it. The
dashboard is to hold the same maps later, beside other panes.

## Decision

**One widget holds the steps a person went.** `CodeMapView` in
[`ui/code_map.py`](../../src/dashpot/ui/code_map.py) keeps a list of steps: the
imports, what a file defines, a function's map. The last is shown, and the rest stay
mounted and hidden, so that going back shows one with the same opened and selected.
No language server is asked for that. Only the list of a file is read from it again.
Of more than 30 steps the oldest is dropped.

**A step knows only itself.** It says by a message that something was gone into or
that it was left, and the widget does that. `Backspace` first goes out within a step,
to the function before or out of the directory around the selection, and then leaves
the step. Directories that were open as a person came to a later step are not closed on
the way.

**The widget owns both readers, and its steps share them.** This changes who owns the
language server of
[ADR 0304](0304-hold-one-language-server-while-a-map-is-open.md): `FunctionMapView`
closes its reader only when it stands alone. The server starts when the first function
is gone into, so a person who reads only the imports needs none. The imports are read
once, when the first step that shows them is itself first shown, and again only on
`r`. Closing the widget stops what either reader runs.

**A function's map is not shown before it can be.** It is read out of sight, and
what is shown stays until that is done. If it fails, nothing has moved and the reason
is said where the person is, as `--goto` does in
[ADR 0301](0301-open-a-place-in-the-persons-editor-and-let-it-move-an-open-map.md).
So is a Repository that is not trusted: the terminal is the map's own by then, so nothing
can be asked there, and the map shows the command that gives trust
([ADR 0297](0297-trust-a-repository-before-running-its-own-programs.md)). The next
`Enter` looks at the answer again.

**The map says all that matters by itself.** The list of imports beside it is hidden at
first. In a trial, the lines in the picture helped far more than the list did, and the
list took their room. What is left out or in doubt is therefore said under the map,
and the list has the detail. Note of 2027-01-03: the information screen that `?` opens
has every doubt of every file in full
([ADR 0323](0323-name-the-marks-of-the-code-map-in-a-title-row-and-explain-the-rest-on-one-key.md)),
and under the map they are counted, no longer named
([ADR 0325](0325-count-what-a-map-leaves-out-and-doubts-in-a-strip-that-never-moves.md)).

## Considered and rejected

- **A Textual screen for each step.** Going back would come for free, but a screen
  takes the whole terminal, and the dashboard could not show a map beside a pane.
- **Making a step again on the way back,** from what was selected and opened. It would
  hold less, but the files may have changed meanwhile, and then the map that a person
  returns to is not the one they left.
- **One reader for each step.** Each would start a server and read the checkout again.

## Consequences

- A function's map that is gone back to shows what was read then. It says that
  files changed once it notices. An import map shows a newer read if another step
  asked for one.
- Up to 30 hidden steps hold their pictures in memory.

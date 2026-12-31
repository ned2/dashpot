---
status: accepted
date: 2026-12-31
---

# List each assigned Worker under its Lead in the Sessions pane

A Lead's Workers share its Agent Session, so the Sessions pane showed one row
for all of them
([#444](https://github.com/ned2/dashpot/issues/444)). Which Issues they work
on, and which of them waits for a person, had to be read off the Issues pane
or `dashpot work show`.
[ADR 0096](0096-attribute-a-leads-workers-to-their-issues-by-explicit-assignment.md)
left their rows to a later decision, and
[ADR 0124](0124-keep-sub-agent-workers-and-qualify-root-session-workers-per-harness.md)
set what those rows must do.

## Decision

**Every assigned Worker always has a row under its Lead's.** The maintainer
chose this over a closed line per Lead that a key opens, because it shows which
Issue is stuck without a key press.

- **The row is the Worker Assignment's.** It appears and goes with the
  assignment, never with the Worker's activity. A Worker that nothing reports
  at work reads `not listed`, since that does not say it is done. A Sub-agent
  no Lead assigned has no row.
- **It claims nothing a Worker does not have.** It is no Agent Session and is
  not counted as one. It has no Agent Run, Issue Binding, Branch or working
  directory. Its Worktree carries `⇢`, because the Lead declared it and nothing
  observed it. It offers none of the pane's keys and takes no part in
  related-row emphasis.
- **Its Issue and that Issue's Pull Request lead it.** The Pull Request is the
  newest open one linked to the Issue, else the newest merged one. It is the
  Issue's, and may not be the Worker's own. One closed without merging is not
  shown.
- **What cannot be known is said.** A working Worker reads `working, asks ?`
  where no ask would name it: under Claude Code, whose asks name nobody, and
  Codex, whose asks Dashpot does not observe
  ([ADR 0249](0249-show-a-worker-that-its-harness-names-as-asking-as-asking.md)).
  Its Glyph stays `●`, as in the Issues pane, since it is known to work.
- **The title counts them.** After the sessions come the Workers, then those
  `asking` and those `unknown`, which are the `asks ?` Workers and those whose
  own state is unknown. A count of none is left out. The title is the last thing
  a short terminal hides, so these counts never fold away.
- **Groups keep their order.** Leads sort as before, and a Lead reads at least
  as urgent as any of its Workers. Workers keep the order they were assigned in.
- **When a Worker's row goes from under the cursor, the cursor moves to its
  Lead**, not to whichever row took its place.

`ISSUE` and `ACTIVITY` move ahead of `TARGET` for every row, so that both stay
in view on an 80-column terminal. `ISSUE` is clipped at 32 characters rather
than 36, which leaves `ACTIVITY` room for `waiting on 2 commands 5m`. `TARGET`
is shown whenever a Worker is listed, as only it can name the declared
Worktree.

The Issues that Workers are assigned to join the one query that already
resolves the bound Issues. It asks for up to 24 Issues in a request, so a
Worker adds an identity and no request of its own. An Issue that query does not
show, such as one of another Repository, reads by the reference its assignment
kept.

## Alternatives considered

- **One line per Lead, which a key opens.** It keeps the pane short but hides
  which Issue is stuck, and adds a key and a state to remember. It can still
  follow if the pane gets crowded.
- **Show `asks ?` only while the Lead asks.** For Claude Code that would be
  narrower, but it reads as a promise that nobody asks at other times, which a
  session without Dashpot's mod does not keep.
- **Drop the row once nothing lists the Worker.** A Claude Code Worker that
  waits on background work of its own is not listed either, and the row would
  come and go.

## Consequences

- A Lead with ten Workers takes eleven rows. The pane scrolls once it reaches
  its share of the terminal.
- An ask by an OpenCode Worker's own Sub-agent still shows on the Lead alone,
  and the Worker reads `working` (ADR 0249).
- A Worker assigned to an Issue with several open Pull Requests shows one of
  them. Dashpot keeps 20 linked Pull Requests for an Issue, those numbered
  lowest, so past that the newest may be missing.
- A terminal much narrower than 80 columns cuts the title, counts included, as
  it does every pane's.

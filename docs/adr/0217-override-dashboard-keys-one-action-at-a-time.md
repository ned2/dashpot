---
status: accepted
date: 2026-12-29
---

# Override dashboard keys one action at a time

Every dashboard key was fixed in the code. A key that a person's terminal,
tmux or keyboard layout keeps for itself could not be moved, and neither could
one that they find awkward.
[#277](https://github.com/ned2/dashpot/issues/277) makes the keys
configurable. The dashboard can delete Branches and remove Worktrees, so a
wrong setting must not lose an action, hide the way out, or bring a
confirmation closer.

## Decision

### Overrides by ID, in the machine-local settings

Each action a person can press a key for is a Key Action with a stable ID.
The `[keys]` table of `config.toml` gives a Key Action one key in place of its
built-in one, and an action that is not named keeps its own. There is no
complete keymap to copy: it would go out of date with each release, and a new
action would have no key in it.

An override cannot be blank, and cannot give several keys. Removing an
action's key saves nothing, and a list would need a rule for which key each
text shows.

`key_actions.py` holds the IDs and the built-in keys in one table, which the
bindings read. An action offered in two places has one ID, so it has one key:
Fetch on Dashboard and in the Cleanup preview, Review changes in two tables,
and the Legend's key, which also closes it.

### Textual applies them

Textual already has binding IDs and an app-wide keymap, and Dashpot uses them
rather than building its own. They leave three gaps:

- A keymap entry that lands on a key another binding of the same screen or
  table has removes that binding, and says nothing. So Dashpot checks every
  override before it gives Textual any.
- A binding given a new key is still hidden from a focused filter by its
  *built-in* key. So an app action whose built-in key is a letter is not
  offered from a filter even on a key that types nothing, as before the
  override.
- A priority binding is matched ahead of the focused control. The two keys
  that cycle the Peer Screens are priority bindings
  ([ADR 0051](0051-adopt-long-lived-peer-dashboard-screens.md)).

### A filter keeps its keys, also from the cycling keys

The built-in cycling keys still work from a filter and still take its word
selection, as ADR 0051 decided. A key configured for them does not get that
power. If it types a character, the focused filter gets it, and if a filter or
menu uses it for something else, it is refused. No other action is a priority
binding, so for those the focused control always comes first.

### What is refused

The check reads the binding declarations of each place a key can be pressed,
from the focused widget up to the app, so a new binding is checked without a
second list. It refuses:

- text that names no key, or a combination that some terminals send as the bytes
  of another key, such as `Ctrl+M` for `Enter`;
- `Escape`, `Tab`, `Shift+Tab`, `Ctrl+Q`, `Ctrl+P` and `Ctrl+C`, everywhere;
- a key with a fixed use where the action is offered, such as `Down` in a
  table;
- a key that another action has in the same place.

Refresh and Reload Files are the one pair that may share a key in one place.
Both are `r` built in, and only one of them is ever offered. Swapping two
actions' keys is allowed.

The key that opens a Cleanup preview, or the list of Finished Worktrees, is
checked as if it were offered inside it too. A held key repeats into the
dialog it opened, so it may do nothing there. That rules out `Enter`, which
presses a focused button, even where a person has freed it in the tables, and
`Space`, which ticks a choice.

### One wrong key keeps every built-in key

The dashboard opens whatever the settings hold, as it does for every other
setting. When any override is refused, none is applied, and one error
Diagnostic names each problem. Applying the rest was rejected: a refused
override's action would go back to a built-in key that an accepted one may
have taken, and a person would face a mixture of the two sets.

An ID this Dashpot does not know is ignored with a warning, as an unknown
settings field is, because two versions can share the file. A value that is
not text fails the settings file, as any other invalid value does. The
settings module checks only that much: hooks load it, and must not load
Textual.

### The ways out

`Escape`, `Ctrl+Q` and the command palette are fixed, and the palette now
lists the Legend beside Quit. `dashpot --default-keys` opens one run with the
built-in keys, which covers an override that is valid and still never arrives
from this terminal. The documentation says that this happens and names no
combinations, since such a list would go out of date.

### Text follows the keys

A text that names a Key Action's key holds the ID in braces, and is filled
with the key in effect when it is shown. Text from the modules that do not
know the dashboard, such as a Cleanup's report, which the command line prints
too, names the action rather than a key.

## Left out

These keys belong to no Key Action:

- `Escape`, and `Enter` on a Cleanup's report: the way out must be the same
  for everyone.
- `Tab`, `Shift+Tab`, the arrow keys and the other keys that move within a
  list, a scrolling view or a Cleanup's choices: they work as they do in any
  Textual application. `Up` and `Down` on Runtime Stats are Key Actions, since
  Dashpot binds them itself and they already had IDs.
- The keys of a filter, a button, a checkbox or a menu.

Reloading the keys while the dashboard runs, an editor for them, and actions
or keys supplied by a plugin are not provided.

## Consequences

- This amends [ADR 0052](0052-read-machine-local-settings-as-toml.md): the
  settings file's keys are flat and snake_case except in `[keys]`, whose keys
  are Key Action IDs. It amends ADR 0051: only the built-in cycling keys take
  a focused filter's word selection.
- A Key Action ID is never renamed or reused. A new binding needs an ID or a
  place in the test's list of fixed ones.
- A new built-in key can clash with a person's override. Their dashboard then
  opens with the built-in keys and says which two actions clash.
- Prose about keys is only right through the braces, so a literal key in a new
  text is wrong for anyone who has moved it.

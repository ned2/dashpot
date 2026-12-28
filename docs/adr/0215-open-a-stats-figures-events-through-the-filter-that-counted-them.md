---
status: amended
date: 2026-12-29
amended-by: 0216-read-the-event-log-files-on-the-events-tab.md
---

# Open a Stats figure's events through the filter that counted them

Runtime Stats says that eight refreshes failed or that `git` ran 3,000 times,
and the Events tab beside it lists the events those numbers count
([ADR 0098](0098-show-runtime-events-and-stats-as-tabs-of-one-temporary-screen.md)).
Getting from one to the other meant remembering the figure, switching tab and
rebuilding its filter by hand. Two of the filters did not exist: nothing kept
one program's commands, or only the last refresh's requests
([#453](https://github.com/ned2/dashpot/issues/453)).

## Decision

### One filter both counts a figure and shows its events

A figure that opens events has an `EventFilter`. Its count is the number of
buffered events that filter keeps, and selecting it opens the Events tab with
the same filter. The programs are counted together: one filter keeps every
command of the window, and the table groups them by the same reading of a
command's program as the Program filter compares. So while the buffer is
unchanged the row count is the figure. The buffer keeps moving, and the Events
tab moves with it: the figure is what was true when the Stats tab last drew.

The first figures are failed refreshes, the GitHub requests of the last
refresh and of the window, and each program's commands. A figure of zero opens
too, on an empty table that names its filter. A figure ends with `→`. A row
without one opens nothing: most count what no filter names yet, such as one
operation's requests or one refresh key.

A filter is settled against a sequence of events, wherever they were read
from, given the level in force and when the window starts. It knows nothing of
the in-memory buffer, so [#452](https://github.com/ned2/dashpot/issues/452) can
apply it to events read from the Event Log's files.

### Two filters more, set by hand too

- **Program** keeps one program's commands. It offers the programs the buffer
  holds a command of, and the chosen one once its commands have gone. The
  choices do not change while the list is open.
- **Period** keeps the *Stats window*, or the *last GitHub refresh*. The
  window is the one the Stats headings name. A span is stamped when it started
  but buffered when it ended, so the buffer can hold a span from before the
  window; Any time shows it and the figures leave it out. The last GitHub
  refresh is the latest ended refresh that sent a request, as on the Stats
  tab, with every span under it. It is found again as the buffer moves, so
  the rows change when a newer refresh ends.

A figure replaces the whole filter rather than adding to it, since a leftover
filter would make the counts disagree, and the table follows the newest event
again. The filter bar shows every part of the filter, each control can be set
back by hand, and `c` clears them all.

### Each Stats section is a list of rows

Every section is a focusable list, so `Enter` and a click are the same
selection. `Up` and `Down` move row by row on through the sections, and `Tab`
moves from section to section. Page Up, Page Down, Home, End and the wheel
scroll the tab. The Footer offers `Enter` only on a row that opens events.

### A refresh fails when a key's work fails

The refresh span always ended successfully, whatever happened to its keys, so
a count of failed refreshes would have been zero for ever. A refresh now fails
when the work of any observation or query key it asked for failed.

- **Only failed work counts.** A key that was skipped, dropped or superseded
  does not fail its refresh unless its work raised. Nor does a query GitHub
  refused, or one a Rate Limit Pause held back: it lands an answer that says
  so, and the refusal fails the `github.request` span, which the requests
  figures count.
- **The error is a code its keys already record.** When keys fail with
  several codes the refresh takes the first in alphabetical order, so the
  code does not depend on which key landed last. It never carries a message.
- **A later success does not undo it.** When a key runs again under the same
  refresh and succeeds, the refresh stays failed. The figure asks which
  refreshes had something go wrong, and the failed key's span is still there
  to explain it.

A failed span is written at `standard` whatever its own level
([ADR 0059](0059-keep-an-append-only-event-log-in-each-checkout.md)), so a
failed refresh now adds one line to the Event Log at `standard`, beside the
line its failed key already wrote.

## Considered options

- **Clickable spans inside a section's text**: rejected because they answer
  only to the mouse.
- **A link on the section's heading**: rejected because a section such as
  Commands has several figures, and the heading would name none of them.
- **Count a refresh as failed in Runtime Stats, from its keys' spans**:
  rejected because the Events tab's Errors only filter would still show no
  failed refresh, and the two would need a rule each.
- **Fail a refresh when any GitHub request under it fails**: rejected because
  every refresh during a GitHub outage or a pause would count as failed though
  its other keys and its own work landed, and the request figures say it
  already.
- **Freeze the events a figure counted when it is selected**: rejected
  because the Events tab would then show something other than what its filter
  bar says.

## Consequences

- The filter bar takes two lines. Under 80 columns its right-hand end, with
  the count of matching events and whether the table follows, is cut short and
  then lost.
- Refresh keys can open their events once there is a filter on the key.
- A new figure that opens events needs a filter that names what it counts, not
  a count and a filter written apart.

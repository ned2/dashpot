---
status: accepted
date: 2026-12-29
---

# Read the Event Log files on the Events tab

The Events tab showed one dashboard's in-memory buffer
([ADR 0098](0098-show-runtime-events-and-stats-as-tabs-of-one-temporary-screen.md)).
What hooks, commands and other dashboards recorded, and what this dashboard
did before it was last started, could only be read with `dashpot events`.
[#452](https://github.com/ned2/dashpot/issues/452) lets the tab show them.
A day of `full` is about 100 MB and 200,000 events, so how the files are read
and held matters as much as what is shown.

## Decision

### A Source, never a merge

A Source control beside Show chooses between *This dashboard*, the default,
and *Event Log files*. The two are never merged: the buffer holds every event
of one process and the files hold what every process recorded at its level, so
a merged list would hold some events twice and say nothing true of either.

The files are those of one Project's Repository, found and read as
`dashpot events` reads them: the Event Log of each of its Worktrees, then the
machine-local one. As there, an event those files hold about another Project
is shown. The Project is the one a person chose, which lasts until the
dashboard exits; else that of the row selected on the Peer Screen that opened
the Runtime screen; else, when that row or screen names none, the first
observed Project.

The files of today and yesterday are read, or on request those of the last 7
days or all of them. These are UTC days, because the files are named for them,
and the header says so.

### A file is held compactly and read again only when it changed

A file is read whole, on a thread, by the reader `dashpot events` uses, and
held as its compressed lines beside each event's time and *facets*: its level,
kind, program and whether it failed. Those are all the filters ask, so a
filter is answered from the few distinct facets without reading a line, and
only the events shown are parsed again.

A file is read again only when its identity, size or modification time has
changed, or on `r`, which reads every shown file again. The files are checked
when the tab is shown and on the dashboard's automatic refresh, never while a
read runs, and after a read not for four times as long as it took. So a
dashboard writing a large file at `full` spends at most a fifth of its time
reading it. What was read is held while the dashboard runs, so opening the
tab again reads only what changed; leaving the Runtime screen lets go of files
the last read did not use.

A newer choice of Project or days cancels the read before it, and a newer
filter the filtering before it. The cancelled one's answer is dropped and its
thread is told to stop. An older read can therefore never replace a newer one.

### The newest 2,000 events are shown, and the rest are counted

A table of 10,000 rows takes most of a second to lay out, during which the
dashboard answers no key. The table takes the newest 2,000 events the filter
keeps, and the tab says how many older ones it left out. A narrower filter
reaches them, since it is applied to every event held.

### What the filters mean for files

Show, Kind, Program and Errors only keep their meaning. They can only narrow
what the files hold: an event the level in force did not record is not there
for *All levels* to show, and the tab says so.

Period is not offered. The *Stats window* is the stretch one dashboard's
buffer covers, which files have no equal of. The *last GitHub refresh* is one
dashboard's too: files can hold several dashboards' refreshes, and the latest
of them all would be an arbitrary one's. The choice of days takes its place,
and a Period set for the buffer is kept for it but filters no file, so
clearing the filters over files leaves it as it was.

A Stats figure counts this dashboard's buffer, so it always opens *This
dashboard*, whatever the tab was reading.

### What cannot be read is counted

The tab counts the Event Logs, files and lines that could not be read, as
`dashpot events` reports them, before it says how many events it left out, so
a terminal with one line for both cuts the less pressing. A file that failed is tried again at each
check. A failure to find the files at all, or to filter them, is shown with its
reason, beside the events last shown, and is tried again too.

## Considered options

- **Hold the events as they are read**: rejected because the 200,000 events of
  a 100 MB day take about 800 MB once validated, against about 8 MB for their
  compressed lines, times and facets.
- **Hold only the events shown, and read the files again for each filter**:
  rejected because each change of a filter would take the 5 seconds a 100 MB
  day does.
- **Read only the lines appended since**: left as a follow-up. It would make a
  growing file cheap to follow, but a file that shrank or was replaced must
  still be read whole, so the whole-file path is needed first.
- **Offer the last GitHub refresh of each dashboard run**: rejected for now
  because it needs a control for the run, and `dashpot events` can already
  select one.

## Consequences

- Reading a 100 MB day takes about 5 seconds on a thread, while the dashboard
  goes on answering keys.
- A change that leaves a file's identity, size and modification time as they
  were is not seen until `r`. An Event Log is only ever appended to, so
  nothing Dashpot does makes one.
- `r` means Reload Files while files are shown and Refresh everywhere else.
- The filter bar's right-hand end, which
  [ADR 0215](0215-open-a-stats-figures-events-through-the-filter-that-counted-them.md)
  recorded as cut short under 80 columns, moved to the event table's border,
  so with the Source added every control still fits 71 columns. Below that
  the last control of each row takes a row of its own. The files take another
  row for the Project and for what the tab says of them.
- On a terminal both short and narrow, the detail pane is two lines with an
  edge and no frame, whichever the Source, which leaves the table a line more.
- The events of another Repository, or of an independent clone, are read by
  choosing a Project that lives there.

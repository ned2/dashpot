---
status: accepted
date: 2027-01-03
---

# Explain the screen that the key is pressed on

`?` opened the whole Legend from every screen of the dashboard: 54 sections for the
columns of every pane, and after them 15 groups of keys. On the Runtime screen, which has
none of those columns, a person scrolled past all of them to reach its keys. The Code Map
has an information screen of its own since
[ADR 0323](0323-name-the-marks-of-the-code-map-in-a-title-row-and-explain-the-rest-on-one-key.md)
([#1094](https://github.com/ned2/dashpot/issues/1094)).

## Decision

**`?` explains the screen it is pressed on, and no other.** It opens the information
screen of ADR 0323 everywhere, and the key bar calls it "Info". First are the screen's
keys, then its columns and Glyphs, and last what it shares with the other screens. The
keys come first because they fit on a small terminal without scrolling, and because a
column can also be read from its header's tooltip.

**A dialog's keys are with the screen it opens over.** A dialog has no `?`, so that is
the one place to read them.

**Each screen names its part.** `information()` on the screen's class gives its title,
its groups of keys and its sections of the Legend. The app keeps no list of which screen
has what, and the Legend's own groups of keys are put together from the same parts. A
test fails for a section or a group of keys that is in no screen's part, and for a new
screen that explains nothing.

**The explanations are the Legend's.** A section has the heading, the Glyphs and the
words that it has in the Legend, and a Glyph has the colour that its cell has. They are
written once, as
[ADR 0050](0050-describe-every-pane-column-once-for-the-tooltip-and-the-legend.md) has
it for the tooltip and the Legend.

**Only keys that do something are listed.** The Issue view and the Runtime screen leave
out the global keys that a Peer Screen alone has, such as `1` and `e`, and they have no
status bar to explain. `Tab` moves the focus there, and does not go through lists, so it
is told in other words.

**The whole Legend stays in the command palette,** under its name, for a person who looks
for something without knowing where it is. The Key Action ID stays `app.legend`, as
settings files name it.

**The dashboard's start pays nothing for it.** What builds the parts is loaded with the
first `?`, and on these screens it loads nothing of the Code Map. The whole Legend does
load the Code Map's widgets, for their keys.

## Considered and rejected

- **The Legend with a title and fewer sections.** That was the first proposal, before
  ADR 0323. There would be two screens that do the same on one key, each with its own
  look and its own rules for what is on a line.
- **Going to the screen's part of the whole Legend.** The way to its keys is as long as
  before, and what is around the part belongs to other screens.
- **Explaining the pane that has the focus.** The Glyphs of the panes beside it are on
  the screen too, and a person would have to move the focus to read of them.

## Consequences

- A section has a key beside its heading, which is the key of its column. The Legend's
  widgets are named for their pane and that key, and no longer for their place in the
  list.
- The Issue view has the Legend's sections for an Issue's state and labels, as it shows
  the same colours. Their words are those of the Issue table, and so name its column and
  its `o` key too.
- `Line` in the information screen takes a Glyph as well as an ink of the map's. The
  module for the Glyphs is one that `dashpot map` loads already.
- The dashboard's screens and the Code Map each list keys in their own way. The Code Map
  asks which keys do something where the focus is. A screen of the dashboard lists those
  of all its panes, as it shows them all.

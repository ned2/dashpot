---
status: amended
date: 2027-01-03
amended-by: 0324-explain-the-screen-that-the-key-is-pressed-on.md, 0325-count-what-a-map-leaves-out-and-doubts-in-a-strip-that-never-moves.md
---

# Name the marks of the Code Map in a title row, and explain the rest on one key

The Code Map says what it knows in sentences: in a line above the map, in notes under
it, and in two rows at the bottom. The sentences move as the selection does, and on
Dashpot's own code the notes no longer fit in 40 rows, so the last is cut off. What the
marks on a box mean was said in one long line that wrapped, and in the dashboard's
Legend, which `dashpot map` does not have
([#1093](https://github.com/ned2/dashpot/issues/1093)).

## Decision

**Every view has a title row.** It is one row at any width, over the whole width of the
view, and nothing below it moves with what it says. At the left is the name of the
Worktree. At the right are a few words for each mark that the map on show can have. They
depend on the width and the name alone, not on the selection. Where the row is narrow
the name is cut first, down to 24 columns, and then marks go whole, in a set order.

**A message takes the place of the marks.** What is being read stays there while that
lasts. A remark or a failure stays until the next key, and one that is too long ends
with the key that shows it whole. Where there is no map at all, the whole failure stands
in the map's place. What is typed to search or filter is typed in this row too.

**`l` hides the words for the marks**, in every view and for every checkout, until the
app closes. It is not saved.

**An information screen has everything in full.** `?` opens it over any view, in the
dashboard and in `dashpot map`, and the key bar calls it "Info". It has the message that
stands, then what this map leaves out, doubts and notes, each without the limits that
the picture has, then every mark, how to read the map and what it can never see, and
then the keys of the view. It shows what was known as it opened. Its Key Action ID stays
`app.legend`, as a person may have given that another key.

**Each mark is defined once,** in [`ui/map_marks.py`](../../src/dashpot/ui/map_marks.py):
its symbol, its few words, its full meaning, its colour, and when it gives way. The title
row, the information screen and the dashboard's Legend read it. It imports nothing of
`codeflow`, which the dashboard's start does not load
([ADR 0298](0298-give-the-code-map-a-peer-screen-of-its-own.md)), and so a test holds it
to the symbols that the pictures draw.

**A box that was not read in full has `!`**, and no longer `?`, which is now the key next
to it. `--draw` draws the same.

**What is said of a map is sorted by what it means to a reader:** left out, in doubt, or
another remark on this one map. What holds for every map, such as that the starts of
imports are guessed, is none of these and is said once, with how to read the map.
[`codeflow/map_notes.py`](../../src/dashpot/codeflow/map_notes.py) does the sorting.

## Considered and rejected

- **Words only for the marks that the map on show has.** The row would change with every
  directory opened, and a person would look for a word where it was a moment ago.
- **The Legend for the Code Map too.** It explains the cells of every pane, and loads
  them. It has no place for what is known of the one map on show.
- **Showing the keys of the title row in the key bar.** At 80 columns that is full.
- **Saving the choice of `l`.** The other choices of what a view shows last as long as
  the app does.

## Consequences

- `?` on the Code Map no longer opens the dashboard's Legend. It is there on the other
  screens and in the command palette.
- Amended 2027-01-03 by [ADR 0324](0324-explain-the-screen-that-the-key-is-pressed-on.md):
  `?` opens an information screen on the other screens too. The Legend is in the command
  palette alone.
- While the information screen is open, `dashpot map` refuses a place that `--goto` sends,
  as the dashboard does. The map would change under what was said of it.
- At 80 columns the key bar has no room for every key beside "Info" and "Quit". It leaves
  out the last ones whole, and the information screen has them.
- The dashboard's alert lies over the right end of the title row, which keeps clear of
  it. So the words for some marks go while there is an alert.
- The notes under the pictures, and the line above the map of the imports, stay for now.
  Counting them in a fixed place, and taking them off the map, is a second change. Note of
  2027-01-03: that is done, and `--draw` alone has them
  ([ADR 0325](0325-count-what-a-map-leaves-out-and-doubts-in-a-strip-that-never-moves.md)).

---
status: amended
date: 2027-01-02
amended-by: 0325-count-what-a-map-leaves-out-and-doubts-in-a-strip-that-never-moves.md
---

# Show the selected code under the map, as the file now is, and count all that is hidden

The map that `dashpot map FILE:LINE` opens
([ADR 0304](0304-hold-one-language-server-while-a-map-is-open.md)) is read beside an
editor by some and alone by others, often in half a terminal. Both need it to stay
the same picture, and both need to trust what it leaves out
([#1019](https://github.com/ned2/dashpot/issues/1019)).

## Decision

**The code is under the map, and has a fixed share of the rows.** A picture is wide
and a column beside it would push names out of view. The map is laid out for the rows
it has with the code shown, whether or not it is. So `c` moves nothing but what has
to scroll. Where the map would have fewer than eight rows, there is no code. Note of
2027-01-03: now that no notes are under the picture, that is fewer than seven, and the
strip that counts them is under the code
([ADR 0325](0325-count-what-a-map-leaves-out-and-doubts-in-a-strip-that-never-moves.md)).

**The code is the file's text at that moment.** It is read when an entry is selected,
not kept from when the map was read. Where the file changed since, the line over the
code says so, since the lines may be others than those the map is about.

**A file is text from a stranger.** What is shown has each character that is not
printable replaced, and is never read as markup. Only a bounded part of a long
line or passage is held, and it is read and coloured away from the screen's own
thread. Nothing that is not a regular file is opened.

**Colours come from the language's own facts.** `Language.highlighter` in
[`codeflow/language.py`](../../src/dashpot/codeflow/language.py) names a lexer. A
language without one, or a passage too long to colour soon, is shown plain.

**What a person hides is counted where it would be.** A folded Group says how many
Symbols it holds. A filter says under each side, and for each entry gone on from, how
many it hides, with possible uses apart. Nothing is said to have no callers or to
lead nowhere because of a filter.

**A hidden selection goes to the nearest thing still drawn.** That is the Group it was
folded into, else the entry it hangs from, else the Focus.

## Considered and rejected

- **The code beside the map.** It halves the width, which a map needs more than
  height.
- **The code as it was when the map was read.** It would hold every file in memory,
  and show text that an editor beside it no longer has.
- **Giving the map the code's rows while it is hidden.** The picture is airier in
  more rows, so each `c` would move every entry.
- **A filter that only marks matches.** In a map of a hundred callers most would still
  have to be scrolled past.

## Consequences

- With the code hidden, a small map leaves rows empty under it.
- `Space`, `/`, `o` and `c` are taken in the map, so a Key Override that gives one
  to an app action is refused.
- A very short terminal shows no code, and the map says why when it is asked for.
- Each selection reads a file up to the lines it needs, which takes longer far down a
  very large one.

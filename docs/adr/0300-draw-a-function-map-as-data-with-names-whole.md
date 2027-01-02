---
status: amended
date: 2027-01-02
amended-by: 0323-name-the-marks-of-the-code-map-in-a-title-row-and-explain-the-rest-on-one-key.md, 0325-count-what-a-map-leaves-out-and-doubts-in-a-strip-that-never-moves.md
---

# Draw a Function Map as data, with names whole and doubts always shown

The Code Map ([ADR 0270](0270-show-how-a-checkouts-code-fits-together-beside-its-declared-work.md))
draws a Function Map as a picture, with callers on the left, the Focus in the
middle and what it uses on the right. `dashpot map --draw` prints it, and an
interactive map is to draw the same picture and move a selection about in it
([#1019](https://github.com/ned2/dashpot/issues/1019)). The maintainer used the
prototype's picture and settled how it looks.

## Decision

**A picture is data.** `draw` in
[`codeflow/picture.py`](../../src/dashpot/codeflow/picture.py) takes a Function Map
and a width and height, and returns rows of text in terminal cells, where each
entry is, and which entries are next to each other. Each piece of text says what
it is, such as a name, a place or a line. What prints or paints it chooses the
colours. So the command and the interactive map cannot draw two different
pictures, and neither terminal codes nor Textual are in `codeflow`.

**A name is never cut.** When space is short, the picture gives way in this order:

1. The blank rows between entries go.
2. Places go beside names, not under them.
3. The last entries of a side are replaced by how many Symbols are left out.

Where the width is short, each file is given by its name alone. A picture still
too wide is wider than it was asked to be. In the prototype, 39 of 2,587
functions were wider than 120 columns.

**What is in doubt is never left out for space.** Possible uses, what was not
looked for, and files that could not be read are drawn even where that makes the
picture taller than it was asked to be. The same goes for an entry gone on from:
what its own map could not tell is said under the picture, beside its name. Note of
2027-01-03: in an interactive map all of it is also one key away in full, where the
picture names only the first few of many
([ADR 0323](0323-name-the-marks-of-the-code-map-in-a-title-row-and-explain-the-rest-on-one-key.md),
[#1093](https://github.com/ned2/dashpot/issues/1093)). Second note of 2027-01-03: an
interactive map no longer draws any of this under the picture. It counts it in a strip
that is always in view, and `--draw` still has it in words
([ADR 0325](0325-count-what-a-map-leaves-out-and-doubts-in-a-strip-that-never-moves.md)).

**No meaning is carried by colour alone.** A coloured class or value also says its
kind in words. A dashed line marks a mention, a possible use, an override or a
value that the Focus uses. The entry or its group's heading says which, and a
folded group of mentions, such as tests, says it once it is opened.

## Considered and rejected

- **Cutting long names.** Names that differ only at their end, as those of tests
  do, would look the same.
- **Returning text with terminal codes in it.** The interactive map would have to
  read it back to know where each entry is.
- **Drawing with Textual alone.** `--draw` works in a pipe, and loads no Textual.

## Consequences

- A very wide picture wraps in a terminal. Printing it through a pager that does
  not wrap, such as `less -S`, keeps it readable.
- The layout can change in any release, as the
  [compatibility contract](0034-publish-an-alpha-with-patch-compatible-interfaces.md)
  says of every terminal layout.

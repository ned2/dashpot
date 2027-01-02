---
status: accepted
date: 2027-01-03
---

# Count what a map leaves out and doubts in a strip that never moves

[ADR 0323](0323-name-the-marks-of-the-code-map-in-a-title-row-and-explain-the-rest-on-one-key.md)
gave the Code Map an information screen with everything in full, and left the sentences
around the map where they were: a line over the map of the imports, notes under every
picture, and two rows that said what is selected and how much more there was to read.
Those changed their place and their number of lines with the selection, and took rows
from the map. With the full text one key away, they can go
([#1093](https://github.com/ned2/dashpot/issues/1093)).

## Decision

**Every view has a strip of three rows, directly over the key bar.** At the left is what
is selected: where it is, what points to it, and what it points to. At the right is what
holds for the whole map: what is left out, what is in doubt, and how many other notes
there are. The keys and the values start in the same columns in every view, and no
selection, message, search or failure changes the strip's height or the map's. The code
of a function is over the strip.

**What is counted there is in full on the information screen.** The interactive map draws
no explanation and no notes. What belongs to one place on the map stays there: what a
Focus calls outside what is read, what a filter hides on a side, the title of a loop, and
which files have no import. `--draw` has no second screen to go to, so it keeps every
sentence, as `--print` and `--json` do.

**What is in doubt is always counted in view.** This changes
[ADR 0300](0300-draw-a-function-map-as-data-with-names-whole.md), which had all of it in
view in words. Where there is little room, the number in doubt is what stays. It counts
the files that the map does not draw too, such as a test that could not be read. Under 76
columns all that is at the right is one value, such as `4 in doubt · 1 note · ?`. Where
the map would have fewer than six rows, the strip is one row, with the path and that
value.

**Nothing is called none that was not looked for.** A value tells apart `none`,
`none found` where a language server answered, `not read yet`, `not known` where reading
failed, and `-` for what this view does not look up. What a function's map leaves out is
never `nothing`, since there are always kinds of use that it does not look for. No
question is asked of a server for the strip: what it says of an entry beside the Focus
comes from the map that is read ahead.

**A value too long for its place loses whole parts.** First the keys to press go, then
the last parts, and it then says how many more there are. What is in doubt gives its
whole number in place of its parts. A path is cut at its front.

## Considered and rejected

- **A panel at the side, with the words in full.** A map needs the width more than a
  sentence does.
- **A strip that is as high as what it has to say.** The map would be laid out again with
  each selection, which is what was wrong with the notes.
- **Leaving out the strip in a short terminal.** The map would then not say that it is
  in doubt.

## Consequences

- A function's map has one or two rows fewer than before, and had two to four rows of
  notes in them. The other maps have as many rows or more.
- What is in doubt is a number until `?` is pressed. A person who never presses it does
  not learn what the doubt is, but always that there is one.
- A view without a list of importers has less to say at the left. Its second row has
  another key, such as what kind of thing is selected, and the third may be empty.
- Only the map of a function notices that files changed, as before. The other views say
  nothing of it until they are read again.
- The code of a function is shown where the map keeps seven rows beside it. That was
  eight, of which the notes took some
  ([ADR 0305](0305-show-the-code-under-the-map-as-the-file-now-is.md)).

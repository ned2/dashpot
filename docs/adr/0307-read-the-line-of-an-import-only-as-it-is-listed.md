---
status: accepted
date: 2027-01-02
---

# Read the line of an import only as it is listed

The Import Map knows which file imports which, and not where
([#1019](https://github.com/ned2/dashpot/issues/1019)). ruff, which resolves the imports
([ADR 0303](0303-have-ruff-resolve-imports-under-dashpots-own-settings.md)), gives
files alone. A person who looks at an import wants its statement, and to have it opened
in their editor.

## Decision

**The language that reads the imports finds their lines too.** `Language.import_lines`
takes the files of a map and some of its imports, and gives the numbers of the lines
that their statements start on. Shared code never sees a syntax node, and nothing
but the language knows what a statement looks like.

**Lines are read for the imports in the list, as it is shown.** The list beside the map
has those of one box, so only the files that import something there are parsed, on a
thread, and the map does not wait. Selecting another box gives up what was still to be
read for the one before.

**They are the lines of the file as it now is**, as the code under a Function Map is
([ADR 0305](0305-show-the-code-under-the-map-as-the-file-now-is.md)), since a line is
there to be opened. They are read as a box is selected, and so are as old as that. The
imports themselves are those that were read before. So an import can be on no line by
now, and the list says that rather than leaving it out. A file that cannot be read or
parsed is said to be so.

**A statement is matched by where its names lead.** ruff does not say which statement an
import comes from, so it is that of the files that its names can lead to, by the same
Import Roots. Where several files have a name, it is the one Python would find. A name
that is found nowhere is given to a file only if no other of the files known to be
imported has the name, and no statement was found for that one. Never is the name of a
standard module. This can be wrong in one case, which reading the imports again puts
right: where the statement was deleted since, and the file still imports a library of
the same name, the library's line is shown.

## Considered and rejected

- **Parse every file with the map.** Each file would be parsed on each read, for lines of
  which few are looked at. The first picture would be later by that time.
- **Have the line in the picture.** The picture has a line from box to box, which can
  stand for hundreds of imports.
- **Keep the lines with the map, as they were when it was read.** After an edit, the
  editor would open at the wrong line, with nothing said.

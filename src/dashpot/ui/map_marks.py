"""What each mark on a Code Map means: the one place that says it.

The title row over a map, the information screen and the dashboard's Legend all read
it here. The dashboard loads this at its start, and so it loads nothing of the Code
Map itself (ADR 0298). A test holds its symbols to those that the pictures draw.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

# The colour of a mark, by what it is called among the inks of a map.
type Ink = Literal["plain", "muted", "good", "attention", "both"]

# Stands for the selected box in the short words of a mark.
SELECTED = "[it]"


@dataclass(frozen=True, slots=True)
class MapMark:
    """One mark, or some that mean one thing together, and what that is."""

    symbol: str
    # In full, for a person who asks.
    meaning: str
    # A few words for the title row, and none where the map itself says it or a key
    # does.
    words: str = ""
    # How long it stays in a title row that gets narrower, where the highest is the
    # last to go. Those with the same go together.
    rank: int = 0
    ink: Ink = "plain"


@dataclass(frozen=True, slots=True)
class MarkGroup:
    """The marks of one kind of map, and how that map is read."""

    title: str
    marks: tuple[MapMark, ...]
    reading: tuple[str, ...] = ()

    @property
    def in_title(self) -> tuple[MapMark, ...]:
        """Those that the title row has words for."""
        return tuple(one for one in self.marks if one.words)


# What both a function's map and the lists tell apart by colour.
_COLOURED = (
    MapMark("class", "a class has this colour", ink="attention"),
    MapMark("value", "a constant, field or property has this colour", ink="good"),
)
IMPORT_MARKS = MarkGroup(
    "the map of imports",
    (
        MapMark(
            "◆",
            "nothing on the map imports it; tests that are left out may",
            "unimported here",
            rank=4,
        ),
        MapMark("←", "imports the selected one", f"imports {SELECTED}", 3, "good"),
        MapMark(
            "→",
            "is imported by the selected one",
            f"{SELECTED} imports",
            3,
            "attention",
        ),
        MapMark(
            "↔",
            "both imports the selected one and is imported by it",
            "both",
            2,
            "both",
        ),
        MapMark(
            "!",
            "not all that it imports could be read, so it may belong higher, and may "
            "import what is marked ◆",
            "partly read",
            1,
        ),
        MapMark("[ ]", "the selected file or directory"),
        MapMark("▸", "the selected import, in the list beside the map"),
        MapMark("╌ ┊", "the frame of a loop: these import each other", ink="muted"),
    ),
    (
        "imports point down: a box is above all that it imports, except in a loop",
        "of two boxes side by side, neither imports the other",
        "a column holds the boxes of one directory; a name that ends in / is a closed "
        "directory, with the number of its files",
    ),
)
FUNCTION_MARKS = MarkGroup(
    "the map of a function",
    (
        MapMark(
            "┄",
            "named, overridden, a value, or only possible, rather than called",
            "not a call, or only possible",
            3,
            "muted",
        ),
        MapMark("─", "called; of a value, read or set", ink="muted"),
        MapMark(
            "‹ ›",  # ruff: ignore[ambiguous-unicode-character-string]
            "it leads on: the arrow key that way opens what is past it",
            "leads on",
            2,
            "both",
        ),
        MapMark(
            "↺",
            "already on the way to where it stands, so it opens no further",
            "already on the way",
            1,
            "muted",
        ),
        MapMark("[ ]", "the selected function, class or value"),
        MapMark("▸ ▾", "a group of several, closed and open", ink="both"),
        *_COLOURED,
        MapMark("<module>", "the code of a file in no function or class", ink="muted"),
    ),
    (
        "what uses it is at the left, and what it uses at the right",
        "a caller is given with the line of its first call, and anything else with the "
        "line it is defined at",
    ),
)
LIST_MARKS = MarkGroup(
    "the lists of what a file defines and of what changed",
    (
        MapMark("[ ]", "the selected one"),
        MapMark("▸ ▾", "a file or the tests, closed and open", ink="both"),
        *_COLOURED,
    ),
)
MARK_GROUPS = (IMPORT_MARKS, FUNCTION_MARKS, LIST_MARKS)

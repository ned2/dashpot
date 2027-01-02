"""All there is to know of a Code Map, as the parts of its information screen.

The dashboard loads this with the first map, or as a person asks why there is none. So
it loads nothing of the Code Map itself.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .information_screen import Line, Part, Passage, told
from .map_marks import MARK_GROUPS, MarkGroup
from .map_title import Said

if TYPE_CHECKING:
    from ..codeflow.map_notes import MapNotes

_MESSAGE_HEADINGS = {
    "under way": "BEING READ",
    "remark": "SAID LAST",
    "failure": "WHAT WENT WRONG",
}


def message_part(said: Said) -> Part:
    """A message whole, as the title row may have had to cut it."""
    return Part(_MESSAGE_HEADINGS[said.kind], (Passage((Line(said.text),)),))


def map_part(
    name: str,
    path: str,
    notes: MapNotes | None,
    *,
    standing: str = "",
    selected: tuple[str, ...] = (),
) -> Part:
    """Which checkout this is, and what its map leaves out or is in doubt of.

    ``standing`` is what holds of the whole map for now, such as that its checkout
    is gone, and ``selected`` what there is to say of the selection alone. Without
    ``notes`` there is no map yet to say anything of.
    """
    about = Passage(
        (
            Line(name, "Worktree"),
            Line(path, "Path"),
            Line("experimental: what it shows and its keys can still change", "State"),
        )
    )
    doubts = (standing,) if standing else ()
    if notes is None:
        said = (*doubts, "nothing is known of it before it is read")
        return Part("THIS MAP", (about, told("In doubt", said)))
    return Part(
        "THIS MAP",
        (
            about,
            told("Left out", notes.left_out, "nothing"),
            told("In doubt", (*doubts, *notes.in_doubt), "none found"),
            told("Notes", notes.notes, "none"),
            *((told("The selected one", selected),) if selected else ()),
        ),
    )


def marks_part(shown: MarkGroup | None, always: tuple[str, ...] = ()) -> Part:
    """What every mark means, those of the map that is shown first, and how to read it.

    ``always`` is what no map of that kind can tell.
    """
    groups = sorted(MARK_GROUPS, key=lambda one: one is not shown)
    passages = list[Passage]()
    for group in groups:
        marks = tuple(Line(one.meaning, one.symbol, one.ink) for one in group.marks)
        passages.append(Passage(marks, f"On {group.title}"))
        if group.reading:
            passages.append(told("How to read it", group.reading))
        if always and group is shown:
            passages.append(told("What it can never see", always))
    return Part("MARKS", tuple(passages))

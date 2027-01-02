"""The strip under every Code Map: what is selected, and what the whole map lacks.

It has the same rows in the same place whatever is selected, so nothing moves as that
changes. At the left is where the selection is, what points to it and what it points
to. At the right each thing that holds for the whole map is counted, and the
information screen has it in words.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import override

from rich.cells import cell_len
from rich.text import Text
from textual.widget import Widget

from ..codeflow.canvas import shortened, shown
from ..core.text import counted
from .key_actions import effective_keys_of
from .map_colors import colors_of

# The rows of the strip, and those it has where the map would have fewer than
# ``FEWEST_MAP_ROWS`` beside it.
ROWS = 3
FEWEST_MAP_ROWS = 6

# What a value says that is no count. ``NOT_SOUGHT`` is of what this kind of map does
# not look up, so that it is never read as none.
NOT_SOUGHT = "-"
READING = "reading…"
NOT_READ_YET = "not read yet"
NOT_KNOWN = "not known"

# The columns of the longest key at each side with the blanks after it, which every
# value starts behind, and the blank before the first.
_LEFT_KEY, _RIGHT_KEY = 13, 10
_EDGE = 1
# The fewest columns of the strip, and how many at its right are then for what holds
# for the whole map. With fewer than the last, all of it is one value.
_RIGHT = ((100, 40), (76, 36))
_ONE_VALUE = 28
# The fewest columns in which every value has its place.
_FEWEST = 60
_AND = " · "


@dataclass(frozen=True, slots=True)
class Fact:
    """One part of a value, which is left out whole where there is no room for it."""

    text: str
    # What to press for more of it, which goes before any fact does.
    press: str = ""


@dataclass(frozen=True, slots=True)
class Pair:
    """A key of the strip and its value: a place, or some facts."""

    key: str = ""
    facts: tuple[Fact, ...] = ()
    # The path of a file or directory, which its end says most of.
    place: str = ""


@dataclass(frozen=True, slots=True)
class Doubts:
    """What is in doubt of a map, of every kind, and how many that are."""

    number: int = 0
    facts: tuple[Fact, ...] = ()


@dataclass(frozen=True, slots=True)
class Whole:
    """What holds for a whole map, whatever is selected on it."""

    left_out: tuple[Fact, ...]
    in_doubt: Doubts
    notes: int = 0
    # Whether files are no longer as they were when the map was read.
    is_stale: bool = False


def place(key: str, path: str) -> Pair:
    """A pair that says where something is."""
    return Pair(key, place=path or NOT_SOUGHT)


def told(key: str, *facts: str) -> Pair:
    """A pair that says some facts, without those that are empty."""
    return Pair(key, tuple(Fact(one) for one in facts if one))


def count_or(number: int, noun: str = "", *, none: str = "none") -> str:
    """How many there are, or how it is said that there are none."""
    if not number:
        return none
    return counted(number, noun) if noun else str(number)


class MapStrip(Widget):
    """Three rows that are always there, or one where the map has few itself."""

    DEFAULT_CSS = f"""
    MapStrip {{ height: {ROWS}; background: $panel; color: $text; }}
    MapStrip.-one-row {{ height: 1; }}
    """

    def __init__(self) -> None:
        super().__init__()
        self._selected: tuple[Pair, ...] = ()
        # Or why nothing is known of the map.
        self._whole: Whole | str = READING
        self._is_gone = False

    @staticmethod
    def rows_in(height: int) -> int:
        """The rows that the strip has in a step of some height, with its title row."""
        return ROWS if height - 1 - ROWS >= FEWEST_MAP_ROWS else 1

    def tell(self, selected: Sequence[Pair], whole: Whole | str) -> None:
        """Say what is selected, and what holds for the map or why that is not known."""
        if (said := tuple(selected), whole) != (self._selected, self._whole):
            self._selected, self._whole = said, whole
            self.refresh()

    def tell_gone(self, is_gone: bool) -> None:
        """Say that the checkout of the map is gone, or no more."""
        if is_gone != self._is_gone:
            self._is_gone = is_gone
            self.refresh()

    @override
    def render(self) -> Text:
        """Each pair at its place, and its value cut to the room there is."""
        width, is_one_row = self.size.width, self.size.height < ROWS
        at = next((width - _EDGE - own for few, own in _RIGHT if width >= few), None)
        rows: list[Text] = []
        for number, pair in enumerate(self._selected[: 1 if is_one_row else ROWS]):
            if is_one_row or (at is None and number == ROWS - 1):
                value = self._one_value()
                # With next to no room, it takes no more than it needs.
                own = _ONE_VALUE if width >= _FEWEST else cell_len(value)
                beside = max(width - _EDGE - own, 0)
                row = self._row(self._left(pair, beside), beside)
                row.append(value)
            elif at is None:
                row = self._left(pair, width)
            else:
                row = self._row(self._left(pair, at), at)
                row += self._right(number, width - _EDGE - at)
            rows.append(row)
        text = Text("\n", no_wrap=True, end="").join(rows)
        text.no_wrap = True
        return text

    @staticmethod
    def _row(left: Text, width: int) -> Text:
        left.truncate(width, pad=True)
        return left

    def _left(self, pair: Pair, width: int) -> Text:
        """One pair of the selection, with a blank after it in some columns."""
        room = max(width - _EDGE - _LEFT_KEY - 1, 1)
        if pair.place:
            value = _path_in(shown(pair.place), room)
        else:
            value = self._fitted(pair.facts, room)
        return self._pair(" " * _EDGE, pair.key, _LEFT_KEY, value)

    def _pair(self, before: str, key: str, columns: int, value: str) -> Text:
        muted = colors_of(self).inks.muted
        return Text.assemble(before, (key.ljust(columns), muted), value)

    def _right(self, number: int, width: int) -> Text:
        room, whole = max(width - _RIGHT_KEY, 1), self._whole
        key = ("Left out", "In doubt", "Notes")[number]
        if isinstance(whole, str):
            value = self._in_doubt(None, room) if key == "In doubt" else whole
        elif key == "Left out":
            value = self._fitted(whole.left_out or (Fact("nothing"),), room)
        elif key == "In doubt":
            value = self._in_doubt(whole, room)
        elif whole.notes:
            facts = (Fact(str(whole.notes), f"press {self._key('app.legend')}"),)
            value = self._fitted(facts, room)
        else:
            value = "none"
        return self._pair("", key, _RIGHT_KEY, value)

    def _standing(self, whole: Whole | None) -> tuple[Fact, str] | None:
        """What puts all of a map in doubt, and the same in the fewest words."""
        if self._is_gone:
            return Fact("checkout is gone"), "checkout gone"
        if whole is not None and whole.is_stale:
            return Fact("files changed", self._key("map.read-again")), "changed"
        return None

    def _in_doubt(self, whole: Whole | None, room: int) -> str:
        """What is in doubt, of which the number is said whatever the room."""
        standing = self._standing(whole)
        doubts = whole.in_doubt if whole is not None else Doubts()
        if standing is None:
            if whole is None:
                return str(self._whole)
            facts = doubts.facts or (Fact("none found"),)
            return _first_that_fits(
                (
                    _joined(facts, with_keys=True),
                    _joined(facts),
                    # How many kinds do not fit would be read as how many doubts.
                    f"{doubts.number} in doubt{_AND}{self._key('app.legend')}",
                    f"{doubts.number} in doubt",
                ),
                room,
            )
        first, short = standing
        if not doubts.number:
            return self._fitted((first,), room)
        number = f"{doubts.number} in doubt"
        return _first_that_fits(
            (
                _joined((first, *doubts.facts), with_keys=True),
                _joined((first, *doubts.facts)),
                _joined((first, Fact(number)), with_keys=True),
                _joined((first, Fact(number))),
                f"{short}{_AND}{number}",
            ),
            room,
        )

    def _one_value(self) -> str:
        """What is in doubt and how many notes there are, in the place of all else."""
        whole, key = self._whole, self._key("app.legend")
        standing = self._standing(None if isinstance(whole, str) else whole)
        if isinstance(whole, str):
            return whole if standing is None else f"{standing[0].text}{_AND}{key}"
        number = whole.in_doubt.number
        doubt = f"{number} in doubt" if number else "no doubt found"
        notes = (counted(whole.notes, "note"),) if whole.notes else ()
        if standing is None:
            tries: Iterable[Sequence[str]] = (
                (doubt, *notes, key),
                (doubt, key),
            )
        else:
            own = (doubt,) if number else ()
            first, short = standing
            tries = (
                (first.text, *own, *notes, key),
                (first.text, *own, key),
                (short, *own, key),
                (short, *own),
            )
        return _first_that_fits(map(_AND.join, tries), _ONE_VALUE)

    def _fitted(self, facts: Sequence[Fact], room: int) -> str:
        return fitted(facts, room, self._key("app.legend"))

    def _key(self, action_id: str) -> str:
        return effective_keys_of(self.app).fill(f"{{{action_id}}}")


def fitted(facts: Sequence[Fact], room: int, key: str) -> str:
    """Some facts in some columns: all, or as many as fit and how many more there are.

    ``key`` is the one that shows all of them.
    """

    def tries() -> Iterator[str]:
        yield _joined(facts, with_keys=True)
        yield _joined(facts)
        for kept in range(len(facts) - 1, 0, -1):
            more = f"{_joined(facts[:kept])} + {len(facts) - kept} more"
            yield f"{more}{_AND}{key}"
            yield more
        if len(facts) > 1:
            yield f"{_joined(facts[:1])}…"

    return _first_that_fits(tries(), room)


def _joined(facts: Iterable[Fact], *, with_keys: bool = False) -> str:
    return _AND.join(
        part
        for one in facts
        for part in (shown(one.text), one.press if with_keys else "")
        if part
    )


def _first_that_fits(tries: Iterable[str], room: int) -> str:
    """The first of some texts that there is room for, or else the last one cut."""
    last = ""
    for last in tries:
        if cell_len(last) <= room:
            return last
    return shortened(last, room)


def _path_in(path: str, room: int) -> str:
    """A path in some columns, cut at its front where that is needed.

    It starts at the name of a directory, or inside one where even the last does not
    fit.
    """
    if cell_len(path) <= room:
        return path
    at = path.find("/", 1)
    while 0 <= at < len(path) - 1:
        if cell_len(path[at:]) < room:
            return f"…{path[at:]}"
        at = path.find("/", at + 1)
    return _end_of(path, room)


def _end_of(text: str, room: int) -> str:
    while text and cell_len(text) >= room:
        text = text[1:]
    return f"…{text}"

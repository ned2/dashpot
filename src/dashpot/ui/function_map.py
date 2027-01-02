"""The Function Map to move over: into what it links to, and back.

A widget that any screen can hold. It reads on threads, through a reader that it
closes when it is removed, and never takes the keyboard focus by itself.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar, Literal, override

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.geometry import Size
from textual.message import Message
from textual.widgets import Static

from ..codeflow.canvas import shortened, shown, wrapped
from ..codeflow.entries import (
    Side,
    leads_on,
    notes_added,
    notes_below,
    notes_beside,
    titles,
)
from ..codeflow.model import CodeMapError, FunctionMap, Symbol
from ..codeflow.picture import FOCUS, Node, Picture, Way, draw
from ..codeflow.reader import LinkReader, PutOffError
from ..core.errors import DashpotError, failure_text, one_line
from ..core.text import counted
from .key_actions import action_binding, effective_keys_of
from .picture_view import PictureView

# The most maps kept to go back to.
MAX_BACK = 30
# The most entries of one map that are read past before anyone asks.
MAX_AHEAD = 40
# After this many of those in a row went wrong, none is tried until something
# that was asked for has been read.
_SETBACKS = 3
# How often a map is read again from the start as files change under it.
_ATTEMPTS = 3
# The rows under the picture, which are always there so that it keeps its size.
_STATUS_ROWS = 2

_SIDE_KEYS: dict[Side, Literal["left", "right"]] = {
    "incoming": "left",
    "outgoing": "right",
}


@dataclass(eq=False, slots=True)
class _Position:
    """One Focus and everything done to its map: what going back returns to."""

    found: FunctionMap
    # How many changes to the checkout had been met when it was read.
    changes: int
    selected: str = FOCUS
    # The row of the screen that the selection was on when it was left.
    row: int | None = None
    beyond: dict[str, FunctionMap] = field(default_factory=dict)
    # What is past each entry, read ahead, or why it could not be.
    ahead: dict[str, FunctionMap | str] = field(default_factory=dict)

    def take(self, again: _Again) -> None:
        """Take in a new reading, and try again what could not be read past."""
        if again.changes != self.changes or again.found != self.found:
            self.ahead = dict[str, FunctionMap | str](again.beyond)
        self.ahead = {
            key: one for key, one in self.ahead.items() if not isinstance(one, str)
        }
        self.found, self.changes = again.found, again.changes
        self.beyond = dict(again.beyond)
        for key, failure in again.failures.items():
            self.ahead.setdefault(key, failure)


@dataclass(frozen=True, slots=True)
class _Again:
    """A map read anew, with all that was opened in it and is still there."""

    found: FunctionMap
    changes: int
    beyond: dict[str, FunctionMap]
    # Why an entry that was opened could not be read past, and so is closed.
    failures: dict[str, str]
    # The key that the Focus, and each opened entry, has now.
    keys: dict[str, str]


@dataclass(frozen=True, slots=True)
class _Wish:
    """What was asked for: what to call it, and where its answer goes."""

    name: str
    # Gone on to beyond this entry, or the map on the screen read again, or else
    # the Focus of a new position.
    beyond: str | None = None
    is_again: bool = False


class FunctionMapView(Vertical):
    """Move over a Function Map with the arrows, go into an entry, and go back.

    The reader is its own from here on.
    """

    DEFAULT_CSS = f"""
    FunctionMapView {{ height: 1fr; }}
    FunctionMapView > PictureView {{ height: 1fr; }}
    FunctionMapView > #map-status {{
        height: {_STATUS_ROWS}; background: $panel; color: $text;
    }}
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("up", "move('up')", "Move", show=False),
        Binding("down", "move('down')", "Move", show=False),
        Binding("left", "move('left')", "Move", show=False),
        Binding("right", "move('right')", "Move", show=False),
        action_binding("map.go-in", "go_in", "Go in"),
        action_binding("map.go-back", "go_back", "Back"),
        action_binding("map.read-again", "read_again", "Read again"),
    ]

    @dataclass
    class Answered(Message):
        """What was asked for, read on a thread, or why it could not be."""

        number: int
        wish: _Wish
        found: FunctionMap | _Again | Exception
        changes: int

    @dataclass
    class ReadAhead(Message):
        """What is past an entry nobody has gone to, or why it was not read."""

        position: _Position
        key: str
        found: FunctionMap | Exception
        changes: int

    def __init__(self, reader: LinkReader, path: Path, line: int) -> None:
        super().__init__()
        self._reader = reader
        self._start = (path, line)
        self._position: _Position | None = None
        self._history: deque[_Position] = deque(maxlen=MAX_BACK)
        # Counts what was asked for; an answer to anything but the last is late.
        self._asked = 0
        # What is being read, until its answer is here.
        self._wish: _Wish | None = None
        # What to say of the last key, until the next.
        self._remark = ""
        self._is_failure = False
        self._is_reading_ahead = False
        self._setbacks = 0

    @override
    def compose(self) -> ComposeResult:
        """The picture, and under it what is selected and what is not shown."""
        yield PictureView()
        yield Static(id="map-status")

    def on_mount(self) -> None:
        """Read the first map."""
        self._read_first()

    async def on_unmount(self) -> None:
        """Stop the language server, off the event loop as it can take a second."""
        await asyncio.to_thread(self._reader.close)

    def on_resize(self) -> None:
        """Draw the map again for its new size, once it is laid out."""
        self.call_after_refresh(self._show)

    @property
    def _view(self) -> PictureView:
        return self.query_one(PictureView)

    # --- Reading ------------------------------------------------------------

    def _read_first(self) -> None:
        path, line = self._start
        name = f"{path.as_posix()}:{line}"
        self._ask(lambda: self._reader.at(path, line), _Wish(name))

    def _ask(self, read: Callable[[], FunctionMap | _Again], wish: _Wish) -> None:
        self._asked += 1
        number = self._asked
        self._wish = wish

        def work() -> None:
            # Another key may have come before this thread did.
            if number != self._asked:
                return
            found = _outcome(read)
            self.post_message(self.Answered(number, wish, found, self._reader.changes))

        self.run_worker(work, thread=True, exit_on_error=False)
        self._say()

    def on_function_map_view_answered(self, message: Answered) -> None:
        """Show what was read, unless something else was asked for since."""
        message.stop()
        if message.number == self._asked:
            self._take_answer(message)

    def _take_answer(self, message: Answered) -> None:
        self._wish = None
        wish, found = message.wish, message.found
        if isinstance(found, Exception):
            self._remark = f"could not read {wish.name}: {_why(found)}"
            if self._position is None:
                key = effective_keys_of(self.app).fill("{map.go-in}")
                self._remark += f"; {key} tries again"
            self._is_failure = True
            self._say()
            return
        self._setbacks = 0
        position = self._position
        keep = None
        if isinstance(found, _Again):
            if position is not None:
                keep = self._take_again(position, found)
        elif wish.beyond is None or position is None:
            self._leave()
            self._position = _Position(found, message.changes)
        elif message.changes == position.changes:
            self._go_beyond(position, wish.beyond, found)
        else:
            # It is of other text than the map it would be drawn beside.
            self._remark = f"{wish.name} was not opened"
        self._show(keep=keep)

    def _read_again(self, position: _Position) -> None:
        """Read the map on the screen anew, with all that is opened in it."""
        picture, room = self._view.picture, self._view.room
        nodes = [picture.node(key) for key in position.beyond] if picture else []
        opened = [one for one in nodes if one is not None]
        focus = position.found.focus
        self._ask(
            lambda: _again(self._reader, focus, opened, room),
            _Wish(focus.name, is_again=True),
        )

    def _take_again(self, position: _Position, again: _Again) -> tuple[str, int] | None:
        """Keep the same entry selected in a new reading, or what it hangs from.

        Gives it with the row of the screen it was on.
        """
        before, node = self._view.picture, self._node()
        position.take(again)
        picture = self._drawn(position)
        while before is not None and node is not None and node.entry is not None:
            row = self._view.row_of(node.key)
            if (same := _located(picture, node, again.keys)) is not None:
                position.selected = same.key
                return None if row is None else (same.key, row)
            node = before.node(node.owner)
        position.selected = FOCUS
        return None

    def _go_beyond(self, position: _Position, key: str, found: FunctionMap) -> None:
        """Open an entry onto what is past it, and go there if it is still selected."""
        position.beyond[key] = position.ahead[key] = found
        if position.selected != key:
            return
        picture = self._drawn(position)
        node = picture.node(key)
        if node is None or node.side is None:
            return
        further = picture.neighbour(node, _SIDE_KEYS[node.side])
        if further is not None:
            position.selected = further.key
            return
        # What was not resolved or read is said after it, with the selection.
        self._remark = f"nothing found past {found.focus.name}"

    def _read_ahead(self) -> None:
        """Read past the nearest entry nobody has gone to, so that its mark is known.

        One at a time, and none while something asked for is being read.
        """
        if self._is_reading_ahead or self._wish or not self.children:
            return
        position, picture = self._position, self._view.picture
        if position is None or picture is None:
            return
        if self._setbacks >= _SETBACKS or len(position.ahead) >= MAX_AHEAD:
            return
        found = _nearest_unread(picture, position)
        if found is None:
            return
        key, symbol = found
        self._is_reading_ahead = True

        def work() -> None:
            read = _outcome(lambda: self._reader.ahead_of(symbol))
            changes = self._reader.changes
            self.post_message(self.ReadAhead(position, key, read, changes))

        self.run_worker(work, thread=True, exit_on_error=False)

    def on_function_map_view_read_ahead(self, message: ReadAhead) -> None:
        """Mark whether an entry leads further, and read past the next."""
        message.stop()
        self._is_reading_ahead = False
        if self.children:
            self._take_ahead(message)

    def _take_ahead(self, message: ReadAhead) -> None:
        position, found = message.position, message.found
        self._setbacks = self._setbacks + 1 if isinstance(found, Exception) else 0
        # Read across a change, it is of other text than what is drawn. One put
        # off is tried again.
        if message.changes == position.changes and not isinstance(found, PutOffError):
            # An exception would keep what was read up to it in memory.
            is_read = isinstance(found, FunctionMap)
            position.ahead[message.key] = found if is_read else _why(found)
        if message.changes != position.changes:
            self._setbacks = _SETBACKS
        if position is self._position:
            self._view.repaint(self._drawn(position))
            self._say()
        self._read_ahead()

    # --- Showing ------------------------------------------------------------

    def _show(self, *, keep: tuple[str, int] | None = None) -> None:
        if not self.children:
            # A drawing that waited for the layout can come after the removal.
            return
        position = self._position
        if position is not None:
            picture = self._drawn(position)
            if picture.node(position.selected) is None:
                position.selected = FOCUS
            self._view.show(picture, position.selected, keep=keep)
        self._say()
        self._read_ahead()

    def _drawn(self, position: _Position) -> Picture:
        room = self._view.room
        return draw(
            position.found,
            width=room.width,
            height=room.height,
            beyond=position.beyond,
            ahead={
                key: one
                for key, one in position.ahead.items()
                if not isinstance(one, str)
            },
            scrolls=True,
        )

    def _node(self) -> Node | None:
        """The selected node, once there is a map."""
        picture, position = self._view.picture, self._position
        if picture is None or position is None:
            return None
        return picture.node(position.selected)

    def _say(self) -> None:
        """Say what is going on or selected, then what the map may lack."""
        width = max(self.query_one("#map-status").size.width, 1)
        if self._is_failure and self._wish is None:
            # In full if it can be: it is all there is to go by.
            head, *rest = wrapped(shown(self._remark), width)
            rows = [head, *([" ".join(rest)] if rest else [])]
        else:
            rows = ["  ·  ".join(self._said()), "  ·  ".join(self._lacking())]
        text = Text("\n".join(shortened(shown(one), width) for one in rows))
        self.query_one("#map-status", Static).update(text)

    def _said(self) -> Iterator[str]:
        if self._wish is not None:
            yield f"asking {self._reader.server_name} about {self._wish.name}…"
        elif self._remark:
            yield self._remark
        position, node = self._position, self._node()
        if position is None or node is None:
            return
        entry = node.entry
        symbol = position.found.focus if entry is None else entry.symbol
        if symbol is None:
            label = entry.label if entry else ""
            yield f"{label}: a group, which does not open here yet; --print lists it"
            return
        line = symbol.name_line if entry is None else entry.line
        yield f"{symbol.kind} {symbol.path.as_posix()}:{line}"
        if entry is not None and node.side is not None and symbol.kind != "module":
            if entry.is_repeat:
                yield "↺ already on the way here"
            elif node.key not in position.ahead:
                yield "not read past yet"
            elif isinstance(past := position.ahead[node.key], str):
                yield f"could not be read past: {past}"
            elif not leads_on(past, node.side):
                # What is missing first, where a narrow pane does not cut it.
                beside = notes_beside(past, node.side)
                if node.side == "outgoing":
                    beside.reverse()
                said = "; ".join([*beside, *notes_added(position.found, past)])
                heading = titles(past)[node.side == "outgoing"].lower()
                yield f"{heading}: {said}"

    def _lacking(self) -> Iterator[str]:
        """What a person must know of the map that may not be in view."""
        position = self._position
        if position is None:
            return
        found = position.found
        # These are short, and first, so that a narrow pane does not cut them.
        # The picture has them in full.
        if found.unread:
            yield f"{counted(len(found.unread), 'file')} not read"
        if found.checked.complaints:
            yield "links may be missing"
        if found.listing_warnings:
            yield "git gave warnings"
        if self._is_stale(position):
            key = effective_keys_of(self.app).fill("{map.read-again}")
            yield f"files changed since this was read: {key} reads it again"
        yield from notes_below(found)

    def _is_stale(self, position: _Position) -> bool:
        """Whether the map may be of other text than the files now have.

        Every file is looked at when something is read; here only that of the
        selection is, which is quick enough for each key.
        """
        if position.changes != self._reader.changes:
            return True
        node = self._node()
        entry = node.entry if node else None
        symbol = entry.symbol if entry and entry.symbol else position.found.focus
        return self._reader.has_changed(symbol.path)

    # --- Keys ---------------------------------------------------------------

    def _forget_remark(self) -> None:
        self._remark, self._is_failure = "", False

    def _select(self, key: str) -> None:
        if self._position is not None:
            self._position.selected = key
            self._show()

    def action_move(self, way: Way) -> None:
        """Select the next node that way, reading further out where it must."""
        self._forget_remark()
        picture, node = self._view.picture, self._node()
        if picture is None or node is None:
            return
        if (other := picture.neighbour(node, way)) is not None:
            self._select(other.key)
        elif way in ("up", "down"):
            # What is said under the picture may be out of view.
            self._view.read_on(1 if way == "down" else -1)
            self._say()
        elif node.side is not None and way == _SIDE_KEYS[node.side]:
            self._open(node)
        else:
            self._say()

    def _open(self, node: Node) -> None:
        """Go on from an entry to what is past it, beside the map as it is."""
        symbol = self._symbol_past(node)
        if symbol is not None and node.entry is not None and not node.entry.is_repeat:
            wish = _Wish(symbol.name, beyond=node.key)
            self._ask(lambda: self._reader.of(symbol), wish)
        else:
            self._say()

    def _symbol_past(self, node: Node) -> Symbol | None:
        """The Symbol of an entry that has a map of its own."""
        symbol = node.entry.symbol if node.entry else None
        if symbol is not None and symbol.kind == "module":
            self._remark = "this code is in no function, so it has no map of its own"
            return None
        return symbol

    def action_read_again(self) -> None:
        """Read the map again, from wherever on it the selection is."""
        self._forget_remark()
        if self._position is not None:
            self._read_again(self._position)
        elif self._wish is None:
            self._read_first()

    def action_go_in(self) -> None:
        """Make the selected entry the Focus, or read the Focus again."""
        self._forget_remark()
        position, node = self._position, self._node()
        if position is None or node is None:
            # The first map could not be read, or is still being read.
            if self._wish is None:
                self._read_first()
            return
        if node.entry is None:
            self._read_again(position)
            return
        symbol = self._symbol_past(node)
        if symbol == position.found.focus:
            # Reading it again would close all that was opened on the way here.
            self._select(FOCUS)
        elif symbol is not None:
            self._ask(lambda: self._reader.of(symbol), _Wish(symbol.name))
        else:
            self._say()

    def action_go_back(self) -> None:
        """Return to the Focus before this one, as it was left.

        While an entry is being read, that is given up instead.
        """
        self._forget_remark()
        wish = self._wish
        if wish is not None and not wish.is_again and self._position is not None:
            self._asked += 1
            self._reader.give_up()
            self._wish = None
            self._remark = f"no longer reading {wish.name}"
            self._show()
            return
        if not self._history:
            self._remark = "nothing to go back to"
            self._say()
            return
        position = self._history.pop()
        self._position = position
        row = position.row
        self._show(keep=None if row is None else (position.selected, row))
        # Its files may have changed since it was left.
        self._read_again(position)

    def _leave(self) -> None:
        """Keep the position to go back to, with where its selection was."""
        if self._position is not None:
            self._position.row = self._view.row_of(self._position.selected)
            self._history.append(self._position)


def _nearest_unread(picture: Picture, position: _Position) -> tuple[str, Symbol] | None:
    """The entry to read past next: on the selection's side first, then by rows."""
    chosen = picture.node(position.selected) or picture.nodes[0]
    waiting = [
        (node, node.entry.symbol)
        for node in picture.nodes
        if node.entry is not None
        and node.entry.symbol is not None
        and node.entry.symbol.kind != "module"
        and not node.entry.is_repeat
        and node.key not in position.ahead
    ]
    if not waiting:
        return None
    node, symbol = min(
        waiting,
        key=lambda one: (one[0].side != chosen.side, abs(one[0].row - chosen.row)),
    )
    return node.key, symbol


def _again(
    reader: LinkReader, focus: Symbol, opened: Sequence[Node], room: Size
) -> _Again:
    """Read a map and all that was opened in it, every one of the same text.

    An opened entry that cannot be read past does not keep the rest from it.
    """
    with reader.together() as read:
        for _ in range(_ATTEMPTS):
            found, changes = read(focus), reader.changes
            beyond: dict[str, FunctionMap] = {}
            failures: dict[str, str] = {}
            keys = {FOCUS: FOCUS}
            # Each was opened after what it hangs from.
            for node in opened:
                picture = draw(
                    found,
                    width=room.width,
                    height=room.height,
                    beyond=beyond,
                    scrolls=True,
                )
                same = _located(picture, node, keys)
                entry = same.entry if same else None
                symbol = entry.symbol if entry and not entry.is_repeat else None
                if same is None or symbol is None:
                    continue
                keys[node.key] = same.key
                try:
                    beyond[same.key] = read(symbol)
                except PutOffError:
                    raise
                except Exception as exc:
                    failures[same.key] = _why(exc)
            if reader.changes == changes:
                return _Again(found, changes, beyond, failures, keys)
    raise CodeMapError("files of the checkout changed while they were read")


def _located(picture: Picture, node: Node, keys: Mapping[str, str]) -> Node | None:
    """An entry in a later picture of its map, where an edit may have moved it.

    ``keys`` has the key that what it hangs from has now.
    """
    owner, entry = keys.get(node.owner), node.entry
    near = [
        one for one in picture.nodes if one.side == node.side and one.owner == owner
    ]
    if entry is None or entry.symbol is None:
        # The key of a group ends in what it is a group of.
        own = node.key.rpartition(">")[2]
        return next((one for one in near if one.key.rpartition(">")[2] == own), None)
    was = entry.symbol
    alike = [
        (abs(now.name_line - was.name_line), index)
        for index, one in enumerate(near)
        if (now := one.entry.symbol if one.entry else None) is not None
        and (now.path, now.name) == (was.path, was.name)
    ]
    # A file can define one name more than once.
    return near[min(alike)[1]] if alike else None


def _outcome[T](read: Callable[[], T]) -> T | Exception:
    """What a read gives, or what went wrong, which is the map's to say."""
    try:
        return read()
    except Exception as exc:
        # Any other than a DashpotError is a fault of Dashpot's own, and must
        # not end an app that only holds the map.
        return exc


def _why(failure: Exception) -> str:
    if isinstance(failure, DashpotError):
        return one_line(failure_text(failure))
    return one_line(f"{type(failure).__name__}: {failure}")

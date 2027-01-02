"""The Function Map to move over: into what it links to, and back, with its code.

A widget that any screen can hold, alone or as a step of the Code Map. It reads on
threads, and never takes the keyboard focus by itself.
"""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import ClassVar, Literal, override

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Input

from ..codeflow.canvas import shown
from ..codeflow.entries import Listing, Side, leads_on
from ..codeflow.map_notes import (
    FunctionDoubts,
    MapNotes,
    filtered_out,
    notes_of_entry,
    notes_of_function,
)
from ..codeflow.model import CodeMapError, FunctionMap, Symbol
from ..codeflow.passage import Passage
from ..codeflow.picture import FOCUS, Node, Picture, Way, draw
from ..codeflow.reader import LinkReader, PutOffError
from ..core.text import counted
from .code_pane import MAYBE, USE, CodePane
from .key_actions import action_binding
from .map_marks import FUNCTION_MARKS
from .map_step import MapStep, outcome, why
from .map_strip import (
    NOT_KNOWN,
    NOT_READ_YET,
    NOT_SOUGHT,
    READING,
    Doubts,
    Fact,
    Pair,
    Whole,
    count_or,
    place,
    told,
)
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
# The row of the title over the picture.
_TITLE = 1
# The rows the code has where there are enough, its title's included, and the
# fewest it is shown in. The map has this many before the code has any.
_CODE_ROWS = 9
_FEWEST_CODE_ROWS = 4
_MAP_ROWS = 7
# The most lines named of those that make one link.
_LINES_NAMED = 3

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
    # The groups that are open, and those folded while a filter opens the rest.
    opened: set[str] = field(default_factory=set)
    folded: set[str] = field(default_factory=set)
    beyond: dict[str, FunctionMap] = field(default_factory=dict)
    # What is past each entry, read ahead, or why it could not be.
    ahead: dict[str, FunctionMap | str] = field(default_factory=dict)
    # The filter that was on as a place from outside took its place on the screen.
    matching: str = ""

    def take(self, again: _Again, opening: Collection[str]) -> None:
        """Take in a new reading, and try again what could not be read past.

        What was closed while it was read stays closed, unless it is ``opening``.
        """
        if again.changes != self.changes or again.found != self.found:
            self.ahead = dict[str, FunctionMap | str](again.beyond)
        self.ahead = {
            key: one for key, one in self.ahead.items() if not isinstance(one, str)
        }
        self.found, self.changes = again.found, again.changes
        wanted = {FOCUS, *self.beyond, *opening}
        self.beyond = dict(again.beyond)
        for before, now in again.keys.items():
            if before not in wanted:
                self.close(now)
        for key, failure in again.failures.items():
            self.ahead[key] = failure
        self.opened = {again.now(one) for one in self.opened}
        self.folded = {again.now(one) for one in self.folded}

    def is_open(self, node: Node) -> bool:
        """Whether an entry was gone on to, and there was anything past it."""
        past = self.beyond.get(node.key)
        return past is not None and node.side is not None and leads_on(past, node.side)

    def close(self, key: str) -> None:
        """Close what an entry was gone on to, and all that was opened past it."""
        for one in [*self.beyond]:
            if one == key or one.startswith(f"{key}>"):
                del self.beyond[one]


@dataclass(frozen=True, slots=True)
class _Again:
    """A map read anew, with all that was opened in it and is still there."""

    found: FunctionMap
    changes: int
    # All there was in the map before, and is now, folded or not.
    before: Picture
    whole: Picture
    beyond: dict[str, FunctionMap]
    # Why an entry that was opened could not be read past, and so is closed.
    failures: dict[str, str]
    # The key that the Focus, and each opened entry, has now.
    keys: dict[str, str]

    def now(self, group: str) -> str:
        """The key that a group has now, whether or not it is still there.

        It starts with that of the entry it hangs from, which an edit can change.
        """
        owners = [one for one in self.keys if group.startswith(f"{one}>")]
        owner = max(owners, key=len, default="")
        return self.keys[owner] + group[len(owner) :] if owner else group


@dataclass(frozen=True, slots=True)
class _Wish:
    """What was asked for: what to call it, and where its answer goes."""

    name: str
    # Gone on to beyond this entry, or the map on the screen read again, or else
    # the Focus of a new position.
    beyond: str | None = None
    is_again: bool = False
    # The entries that it opens: that one, or more in a map that is read again.
    opening: tuple[Node, ...] = ()
    # Whether it came from outside the map, by no key of the person's.
    is_sent: bool = False


class FunctionMapView(MapStep):
    """Move over a Function Map with the arrows, go into an entry, and go back.

    The code of the selection is under it, across its width, and over the strip. The
    map is drawn the same with the code or without, so that nothing in it moves as
    that is shown.
    What it shows first is at a line, or is the ``symbol`` that a line cannot tell
    from others. The reader is its own from here on, and closed when it is removed.
    With ``is_step`` the reader stays with what holds this, and going back from the
    first map leaves it.
    """

    DEFAULT_CSS = """
    FunctionMapView { height: 1fr; }
    FunctionMapView > PictureView { height: 1fr; }
    """

    marks = FUNCTION_MARKS

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding(
            "up",
            "move('up')",
            "Move",
            show=False,
            tooltip="select another; left and right also open what is past it",
        ),
        Binding(
            "down",
            "move('down')",
            "Move",
            show=False,
            tooltip="select another; left and right also open what is past it",
        ),
        Binding(
            "left",
            "move('left')",
            "Move",
            show=False,
            tooltip="select another; left and right also open what is past it",
        ),
        Binding(
            "right",
            "move('right')",
            "Move",
            show=False,
            tooltip="select another; left and right also open what is past it",
        ),
        # The most used first, as a narrow terminal cuts off the last.
        action_binding(
            "map.go-in",
            "go_in",
            "In",
            explained="put the selected one in the middle, or read the one there again",
        ),
        action_binding(
            "map.go-back", "go_back", "Out", explained="go back to the one before"
        ),
        action_binding(
            "map.filter",
            "filter",
            "Filter",
            explained="only what has some text in its name or path",
        ),
        action_binding(
            "map.show-code",
            "show_code",
            "Code",
            explained="show the code of the selection, or hide it",
        ),
        action_binding(
            "map.open-in-editor",
            "open_in_editor",
            "Edit",
            explained="open the selection in your editor, at the line that uses the other",
        ),
        action_binding(
            "map.open-group",
            "open_group",
            "Open",
            explained="open or close the group, or what is past the selection",
        ),
        action_binding(
            "map.change-order",
            "change_order",
            "Order",
            explained="list what it uses by file, or again as it is used",
        ),
        action_binding(
            "map.read-again", "read_again", "Read", explained="read the map again"
        ),
        Binding(
            "pagedown",
            "scroll_code(1)",
            "Scroll code",
            show=False,
            tooltip="scroll the code",
        ),
        Binding(
            "pageup",
            "scroll_code(-1)",
            "Scroll code",
            show=False,
            tooltip="scroll the code",
        ),
        Binding(
            "escape",
            "clear_filter",
            "Clear filter",
            show=False,
            tooltip="show again what the filter hides",
        ),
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

    @dataclass
    class Started(Message):
        """That the first map is there, or why it could not be read."""

        step: FunctionMapView
        problem: str = ""

    def __init__(
        self,
        reader: LinkReader,
        path: Path,
        line: int,
        *,
        symbol: Symbol | None = None,
        is_step: bool = False,
    ) -> None:
        self._filter = Input(
            id="map-filter", placeholder="filter by name or path", compact=True
        )
        super().__init__(reader.root, self._filter)
        self._reader = reader
        self._start = (path, line)
        self._symbol = symbol
        self._is_step = is_step
        self._position: _Position | None = None
        self._history: deque[_Position] = deque(maxlen=MAX_BACK)
        # Counts what was asked for; an answer to anything but the last is late.
        self._asked = 0
        # What is being read, until its answer is here.
        self._wish: _Wish | None = None
        self._is_reading_ahead = False
        self._setbacks = 0
        # What is looked for, in every map until it is cleared.
        self._matching = ""
        self._by_file = False
        self._shows_code = True
        # Held, and not looked up, as something can still be said of the map
        # while it is removed and some of these are gone.
        self._view = PictureView()
        self._code = CodePane(reader)

    @override
    def compose(self) -> ComposeResult:
        """The picture, the code of what is selected, and the strip."""
        yield self.title
        yield self._no_map
        yield self._view
        yield self._code
        yield self._strip

    def on_mount(self) -> None:
        """Read the first map already where it is hidden until that is done."""
        if not self.display:
            self._read_first()

    def on_show(self) -> None:
        """Read the first map as this first comes into view."""
        if not self._asked:
            self._read_first()

    async def on_unmount(self) -> None:
        """Stop the language server, off the event loop as it can take a second."""
        if not self._is_step:
            await asyncio.to_thread(self._reader.close)

    @property
    @override
    def keys(self) -> Widget:
        """The picture."""
        return self._view

    @property
    @override
    def selected_path(self) -> Path | None:
        """The file of the selection, or of the Focus where that is of several."""
        position, node = self._position, self._node()
        if position is None:
            return self._start[0]
        entry = node.entry if node else None
        symbol = entry.symbol if entry else None
        return (symbol or position.found.focus).path

    @override
    def come_back(self) -> None:
        """Say whether files have changed, and go on reading ahead."""
        self._say()
        self._read_ahead()

    def on_resize(self) -> None:
        """Draw the map again for its new size, once it is laid out."""
        self._lay_out()

    def _lay_out(self) -> None:
        """Give the code its rows, and draw the map once it has the rest."""
        rows = self._code_rows
        self._code.styles.height = rows
        self._code.display = self._shows_code and rows > 0
        self.call_after_refresh(self._show)

    @property
    def _code_rows(self) -> int:
        """The rows there are for the code: a third, or what the map can spare."""
        rows = self.size.height - _TITLE - self.strip_rows
        code = min(max(rows // 3, _CODE_ROWS), rows - _MAP_ROWS)
        return code if code >= _FEWEST_CODE_ROWS else 0

    # --- Reading ------------------------------------------------------------

    def _read_first(self) -> None:
        path, line = self._start
        symbol = self._symbol
        if symbol is not None:
            self._ask(lambda: self._reader.of(symbol), _Wish(symbol.name))
            return
        name = f"{path.as_posix()}:{line}"
        self._ask(lambda: self._reader.at(path, line), _Wish(name))

    def go_to(self, path: Path, line: int) -> None:
        """Make what is at a place the Focus, which was asked for from outside.

        The map before stays until this one is read, and is what a person then
        goes back to.
        """
        if self._position is None:
            # There is no other map to fall back on, so this is the one to try again.
            self._start, self._symbol = (path, line), None
        if not self.children:
            # It is about to read that one, or has been removed.
            return
        self._forget_remark()
        wish = _Wish(f"{path.as_posix()}:{line}", is_sent=True)
        self._ask(lambda: self._reader.at(path, line), wish)

    def _ask(self, read: Callable[[], FunctionMap | _Again], wish: _Wish) -> None:
        self._asked += 1
        number = self._asked
        self._wish = wish
        # Where there was no map to show, this may give one.
        self._problem = ""

        def work() -> None:
            # Another key may have come before this thread did.
            if number != self._asked:
                return
            found = outcome(read)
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
            said = f"could not read {wish.name}: {why(found)}"
            if self._position is None:
                self.post_message(self.Started(self, said))
                key = self._key("map.go-in")
                self._problem, said = f"{said}; {key} tries again", ""
            self.say(said, is_failure=bool(said))
            return
        self._problem = ""
        self._setbacks = 0
        position = self._position
        keep = None
        if isinstance(found, _Again):
            if position is not None:
                keep = self._take_again(position, found, wish)
        elif wish.beyond is None or position is None:
            if position is None:
                self.post_message(self.Started(self))
            if (
                wish.is_sent
                and position is not None
                and not self._matching
                and not self._is_filtering
                and (found.focus, message.changes)
                == (position.found.focus, position.changes)
            ):
                # It is on the screen, with all that was opened there.
                position.selected = FOCUS
            else:
                self._leave()
                if wish.is_sent:
                    self._set_filter_aside()
                self._position = _Position(found, message.changes)
        elif message.changes == position.changes:
            self._go_beyond(position, wish.beyond, found)
        else:
            # It is of other text than the map it would be drawn beside.
            self._remark = f"{wish.name} was not opened"
        self._show(keep=keep)

    def _read_again(self, position: _Position, opening: tuple[Node, ...] = ()) -> None:
        """Read the map on the screen anew, with all that is opened in it.

        ``opening`` has the entries to open as well.
        """
        focus, changes = position.found.focus, position.changes
        before = _whole(position.found, position.beyond)
        nodes = [before.node(key) for key in position.beyond]
        opened = [one for one in nodes if one is not None]
        opened += [one for one in opening if one.key not in position.beyond]
        named = self._symbol_past(opening[-1]) if opening else None
        self._ask(
            lambda: _again(self._reader, focus, changes, before, opened),
            _Wish((named or focus).name, is_again=True, opening=opening),
        )

    def _opening(self) -> tuple[Node, ...]:
        """The entries that what is being read will open, if any."""
        return self._wish.opening if self._wish is not None else ()

    def _with_closed(self, position: _Position, again: _Again) -> _Again:
        """Know the new key of each closed entry too that has groups open past it."""
        keys, groups = dict(again.keys), position.opened | position.folded
        for node in again.before.nodes:
            if node.key in keys or not any(
                one.startswith(f"{node.key}>") for one in groups
            ):
                continue
            same = _located(again.whole, again.before, node, again.keys)
            if same is not None:
                keys[node.key] = same.key
        return replace(again, keys=keys)

    def _take_again(
        self, position: _Position, again: _Again, wish: _Wish
    ) -> tuple[str, int] | None:
        """Keep the same entry selected in a new reading, or what it hangs from.

        Gives it with the row of the screen it was on.
        """
        again = self._with_closed(position, again)
        was = now = position.selected
        while (node := again.before.node(was)) is not None and was != FOCUS:
            if node.entry is not None and node.entry.is_group:
                now = again.now(was)
                break
            if (
                same := _located(again.whole, again.before, node, again.keys)
            ) is not None:
                now = same.key
                break
            was = now = node.owner
        else:
            # A filter can have groups of its own.
            now = again.now(was)
        row = self._view.row_of(was)
        position.take(again, {one.key for one in wish.opening})
        position.selected = _still_shown(self._drawn(position), now)
        keep = (now, row) if row is not None and position.selected == now else None
        if wish.opening:
            last = again.keys.get(wish.opening[-1].key)
            if last is None or last != position.selected:
                if last not in position.beyond:
                    self._remark = f"{wish.name} was not opened"
            elif (past := position.beyond.get(last)) is not None:
                self._go_past(position, last, past)
        return keep

    def _go_beyond(self, position: _Position, key: str, found: FunctionMap) -> None:
        """Open an entry onto what is past it, and go there if it is still selected."""
        position.beyond[key] = position.ahead[key] = found
        if position.selected == key:
            self._go_past(position, key, found)

    def _go_past(self, position: _Position, key: str, found: FunctionMap) -> None:
        """Select the nearest entry past one just opened, or say why there is none."""
        picture = self._drawn(position)
        node = picture.node(key)
        if node is None or node.side is None:
            return
        further = picture.neighbour(node, _SIDE_KEYS[node.side])
        if further is not None:
            position.selected = further.key
            return
        if leads_on(found, node.side):
            self._remark = f"the filter hides all there is past {found.focus.name}"
            return
        # What was not resolved or read is said after it, with the selection.
        self._remark = f"nothing found past {found.focus.name}"

    def _read_ahead(self) -> None:
        """Read past the nearest entry nobody has gone to, so that its mark is known.

        One at a time, and none while something asked for is being read.
        """
        if self._is_reading_ahead or self._wish or not self.children:
            return
        if not (self.display and self.screen.is_active):
            # Another step is shown, which may want the server, or another screen,
            # under which nothing is read that nobody asked for.
            return
        if self._is_filtering:
            # Each letter opens other groups. What is past them can wait.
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
            read = outcome(lambda: self._reader.ahead_of(symbol))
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
            position.ahead[message.key] = found if is_read else why(found)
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
            position.selected = _still_shown(picture, position.selected)
            self._view.show(picture, position.selected, keep=keep)
            self._show_code()
        self._say()
        self._read_ahead()

    def _drawn(self, position: _Position) -> Picture:
        # As with the code shown, or showing it would move everything.
        height = self.size.height - _TITLE - self.strip_rows - self._code_rows
        return draw(
            position.found,
            width=self._view.room.width,
            height=max(height, 1),
            opened=position.opened,
            matching=self._matching,
            folded=position.folded,
            by_file=self._by_file,
            beyond=position.beyond,
            ahead={
                key: one
                for key, one in position.ahead.items()
                if not isinstance(one, str)
            },
            scrolls=True,
            is_explained=False,
        )

    def _node(self) -> Node | None:
        """The selected node, once there is a map."""
        picture, position = self._view.picture, self._position
        if picture is None or position is None:
            return None
        return picture.node(position.selected)

    def _show_code(self) -> None:
        """Show the code of the selection, where there is any to show."""
        position, node, pane = self._position, self._node(), self._code
        if position is None or node is None or not pane.display:
            return
        entry, legend = node.entry, ""
        if entry is None:
            focus = position.found.focus
            passage = Passage.of(focus, focus.name_line)
        elif entry.symbol is None:
            pane.say("no code: this is a group of several")
            return
        elif node.side == "incoming":
            # Only what uses another has the lines that do in its own code.
            passage = Passage.of(
                entry.symbol, entry.line, entry.uses, entry.possible_uses
            )
            name = self._owner_of(position, node).name
            sure = f"{USE} where it uses {name}" if entry.uses else ""
            unsure = f"{MAYBE} where it may use {name}" if entry.possible_uses else ""
            legend = "  ·  ".join(filter(None, (sure, unsure)))
        else:
            passage = Passage.of(entry.symbol, entry.line)
            legend = self._used_at(position, node)
        pane.show(passage, legend=legend, is_old=self._is_stale(position))

    def _used_at(self, position: _Position, node: Node) -> str:
        """Where the function that an entry hangs from uses it, or nothing."""
        entry = node.entry
        if entry is None or node.side != "outgoing":
            return ""
        file = self._owner_of(position, node).path.name
        sure, unsure = _some(entry.uses), _some(entry.possible_uses)
        if not sure:
            return f"possibly used at {file}:{unsure}" if unsure else ""
        return f"used at {file}:{sure}" + (f", possibly at {unsure}" if unsure else "")

    def _owner_of(self, position: _Position, node: Node) -> Symbol:
        """The Symbol that an entry is linked to, one nearer the Focus."""
        owner = self._view.picture.node(node.owner) if self._view.picture else None
        entry = owner.entry if owner else None
        symbol = entry.symbol if entry else None
        return symbol or position.found.focus

    def _beyond(self, position: _Position) -> list[tuple[Side, FunctionMap]]:
        """Each map that is opened and drawn, with the side that it is on.

        What is opened in a closed group, or is filtered, is not on the map.
        """
        picture = self._view.picture
        return [
            (node.side, past)
            for key, past in position.beyond.items()
            if picture is not None
            and (node := picture.node(key)) is not None
            and node.side is not None
        ]

    def _not_read_past(self, position: _Position) -> Iterator[tuple[str, str]]:
        """The label of each entry that could not be read past, and why."""
        picture = self._view.picture
        for key, past in position.ahead.items():
            node = picture.node(key) if picture is not None else None
            if isinstance(past, str) and node is not None and node.entry is not None:
                yield node.entry.label, past

    @property
    @override
    def notes(self) -> MapNotes | None:
        """What is to be said of the map, and of each that is opened in it."""
        position = self._position
        if position is None:
            return None
        beyond = self._beyond(position)
        listing = Listing(matching=self._matching.lower())
        notes = notes_of_function(position.found, beyond, listing)
        unlisted, doubts = [], []
        if self._matching:
            number = filtered_out(position.found, beyond, listing)
            unlisted.append(
                f"{number} by the filter: what has no “{shown(self._matching)}” in its "
                "name or path"
            )
        if self._is_stale(position):
            doubts.append("files changed since this was read")
        for label, why_not in self._not_read_past(position):
            doubts.append(shown(f"could not read past {label}: {why_not}"))
        return replace(
            notes,
            left_out=(*unlisted, *notes.left_out),
            in_doubt=(*doubts, *notes.in_doubt),
        )

    @override
    def _under_way(self) -> Iterator[str]:
        if self._wish is not None:
            yield f"asking {self._reader.server_name} about {self._wish.name}…"

    @override
    def _pairs(self) -> tuple[Pair, Pair, Pair]:
        position, node = self._position, self._node()
        if position is None or node is None:
            unknown = NOT_KNOWN if self._problem else READING
            path, line = self._start
            if self._symbol is not None:
                line = self._symbol.name_line
            return (
                place("Path", f"{path.as_posix()}:{line}"),
                told("Used by", unknown),
                told("Uses", unknown),
            )
        entry = node.entry
        if entry is None:
            found = position.found
            return (place("Path", found.focus.place), *_linked(found))
        if entry.symbol is None:
            label = entry.label.replace("  ", ": ")
            return place("Path", ""), told("Group", label), Pair()
        past = self._past(position, node)
        at = f"{entry.symbol.path.as_posix()}:{entry.line}"
        if isinstance(past, FunctionMap):
            return place("Path", at), *_linked(past)
        return place("Path", at), told("Used by", past), told("Uses", past)

    def _past(self, position: _Position, node: Node) -> FunctionMap | str:
        """The map of an entry where one was read, or what there is to say instead.

        Nothing is read for it. An entry that leads back to where the way here came
        through has its map from there.
        """
        symbol = node.entry.symbol if node.entry else None
        if symbol is None or symbol.kind == "module":
            return NOT_SOUGHT
        if isinstance(past := position.ahead.get(node.key), FunctionMap):
            return past
        read = (position.found, *position.beyond.values(), *position.ahead.values())
        for one in read:
            if isinstance(one, FunctionMap) and one.focus == symbol:
                return one
        if past is not None:
            return NOT_KNOWN
        is_read_now = self._wish is not None and self._wish.beyond == node.key
        return READING if is_read_now else NOT_READ_YET

    @override
    def _whole(self) -> Whole | None:
        position = self._position
        if position is None:
            return None
        found, beyond, notes = position.found, self._beyond(position), self.notes
        doubts = FunctionDoubts.of(found, beyond)
        counts = (
            (doubts.not_resolved, "not resolved"),
            (doubts.not_read, f"file{'' if doubts.not_read == 1 else 's'} not read"),
            (doubts.may_be_missing, "may be missing"),
            (sum(1 for _ in self._not_read_past(position)), "not read past"),
            (doubts.possible, "possible"),
        )
        # There is always something that is not looked for (ADR 0270).
        left_out = [Fact("some uses", f"press {self._key('app.legend')}")]
        if self._matching:
            listing = Listing(matching=self._matching.lower())
            number = filtered_out(found, beyond, listing)
            # Both are to fit, and the key of the first is the one to say.
            left_out = [Fact(f"{number} by filter", "Esc"), Fact("some uses")]
        return Whole(
            tuple(left_out),
            Doubts(
                sum(number for number, _ in counts),
                tuple(Fact(f"{number} {what}") for number, what in counts if number),
            ),
            len(notes.notes) if notes is not None else 0,
            self._is_stale(position),
        )

    @property
    @override
    def about_selection(self) -> tuple[str, ...]:
        """What kind of thing is selected, and what its own map would say of it."""
        position, node = self._position, self._node()
        if position is None or node is None or node.entry is None:
            return ()
        symbol = node.entry.symbol
        if symbol is None:
            return ()
        said = [f"{symbol.kind} {symbol.name}"]
        if at := self._used_at(position, node):
            said.append(at)
        if node.entry.is_repeat:
            said.append("already on the way here, so it opens no further")
        past = self._past(position, node)
        if isinstance(past, FunctionMap) and past.focus != position.found.focus:
            said += notes_of_entry(position.found, past)
        return tuple(map(shown, said))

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
            # What is said under a side may be out of view.
            self._view.read_on(1 if way == "down" else -1)
            self._say()
        elif node.side is not None and way == _SIDE_KEYS[node.side]:
            if node.entry is None or not node.entry.is_group:
                self._open(node)
            elif not node.entry.is_open:
                self._toggle(node)
            elif (first := picture.neighbour(node, "down")) is not None:
                self._select(first.key)
        else:
            self._say()

    def _open(self, node: Node) -> None:
        """Go on from an entry to what is past it, beside the map as it is."""
        symbol = self._symbol_past(node)
        if symbol is not None and node.entry is not None and not node.entry.is_repeat:
            position = self._position
            if self._wish is not None and self._wish.is_again and position is not None:
                # It opens in the new reading, which is still wanted.
                opening = self._opening()
                if node.key in [one.key for one in opening]:
                    self._say()
                else:
                    self._read_again(position, (*opening, node))
                return
            wish = _Wish(symbol.name, beyond=node.key, opening=(node,))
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
        self.post_message(self.ReadAgain())
        self._forget_remark()
        if self._position is not None:
            self._read_again(self._position, self._opening())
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
            self._read_again(position, self._opening())
            return
        if node.entry.is_group:
            self._toggle(node)
            return
        symbol = self._symbol_past(node)
        if symbol == position.found.focus:
            # Reading it again would close all that was opened on the way here.
            self._select(FOCUS)
        elif symbol is not None:
            self._ask(lambda: self._reader.of(symbol), _Wish(symbol.name))
        else:
            self._say()

    def _toggle(self, node: Node) -> None:
        """Open a group, or fold it."""
        if self._position is not None:
            # A filter has every group open, but for those folded since.
            groups = self._position.folded if self._matching else self._position.opened
            groups ^= {node.key}
            self._show()

    def action_open_group(self) -> None:
        """Open or close the selected group, or what is past the selected entry."""
        self._forget_remark()
        position, node = self._position, self._node()
        if position is None or node is None or node.entry is None:
            self._say()
        elif node.entry.is_group:
            self._toggle(node)
        elif position.is_open(node):
            position.close(node.key)
            self._show()
        else:
            self._open(node)

    def action_change_order(self) -> None:
        """List what is used by file, or again in the order it is used."""
        self._forget_remark()
        self._by_file = not self._by_file
        order = "by file, the nearest first" if self._by_file else "as they are used"
        self._remark = f"the right side is in order: {order}"
        self._show()

    def action_open_in_editor(self) -> None:
        """Ask for the selection to be opened, at its link where it uses another."""
        self._forget_remark()
        position, node = self._position, self._node()
        if position is not None and node is not None:
            entry, focus = node.entry, position.found.focus
            symbol = focus if entry is None else entry.symbol
            if symbol is None:
                self._remark = "a group is in no one place: open it and choose an entry"
            else:
                line = focus.name_line if entry is None else entry.line
                # It is for the app to say whether it did open.
                self._remark = f"asked for {symbol.path.as_posix()}:{line} in an editor"
                if self._is_stale(position):
                    self._remark += ", a line from before files changed"
                self.post_message(self.OpenPlace(self._reader.root, symbol.path, line))
        self._say()

    # --- The code -----------------------------------------------------------

    def action_show_code(self) -> None:
        """Show the code of the selection, or hide it."""
        self._forget_remark()
        self._shows_code = not self._shows_code
        if self._shows_code and not self._code_rows:
            self._remark = "there is no room for the code here"
        self._lay_out()

    def action_scroll_code(self, pages: int) -> None:
        """Read on in the code, or back."""
        self._code.read_on(pages)

    # --- The filter ---------------------------------------------------------

    @property
    def _is_filtering(self) -> bool:
        """Whether the filter is there to type in."""
        return self.title.is_typing

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Leave a key to what is around this where it would do nothing here."""
        if action == "clear_filter":
            return bool(self._matching) or self._is_filtering
        if action == "scroll_code":
            return self._code.display
        return super().check_action(action, parameters)

    def action_filter(self) -> None:
        """Ask for what names or paths must hold."""
        if not self.display:
            # The key was on its way here as another step took the place of this one.
            return
        self.title.show_field()
        self.give_keys_to(self._filter)
        self._say()

    def action_clear_filter(self) -> None:
        """Show every entry again."""
        self._filter.value = ""
        self._match("")
        self._leave_filter()

    @on(Input.Changed, "#map-filter")
    def _filter_as_typed(self, message: Input.Changed) -> None:
        message.stop()
        self._match(message.value.strip())

    @on(Input.Submitted, "#map-filter")
    def _keep_filter(self, message: Input.Submitted) -> None:
        message.stop()
        self._leave_filter()

    def _match(self, text: str) -> None:
        if text == self._matching:
            return
        self._forget_remark()
        self._matching = text
        for one in (self._position, *self._history):
            if one is not None:
                one.folded.clear()
        self._show()

    @on(Input.Blurred, "#map-filter")
    def _filter_was_left(self, message: Input.Blurred) -> None:
        """Put the filter away as another widget takes the keys, but not the app."""
        message.stop()
        if self.app.app_focus and not self._filter.has_focus:
            self._put_filter_away()

    def _leave_filter(self) -> None:
        """Go back to the map, with what was typed still looked for."""
        self.give_keys_to(self._view)
        self._put_filter_away()

    def _set_filter_aside(self) -> None:
        """Show all of a map that was sent, and keep the filter for the one before.

        What was looked for there would hide the links of what was asked for now.
        """
        if self._history:
            self._history[-1].matching = self._matching
        self._matching = self._filter.value = ""
        if self._is_filtering:
            self._leave_filter()

    def _put_filter_away(self) -> None:
        if self._is_filtering:
            self.title.hide_field()
            self._say()
            self._read_ahead()

    @override
    def go_out(self) -> None:
        """Return to the Focus before this one, as it was left, or leave this map.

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
        if wish is not None and wish.opening and self._position is not None:
            # The map is still to be read again, without opening anything.
            self._remark = f"no longer opening {wish.name}"
            self._read_again(self._position)
            return
        if not self._history and self._is_step:
            self.post_message(self.Left(self))
            return
        if not self._history:
            self._remark = "nothing to go back to"
            self._say()
            return
        position = self._history.pop()
        self._position = position
        if position.matching:
            self._matching = self._filter.value = position.matching
            position.matching = ""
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


def _some(lines: Sequence[int]) -> str:
    """The first lines of those that make a link, and how many more do."""
    more = len(lines) - _LINES_NAMED
    said = ", ".join(map(str, lines[:_LINES_NAMED]))
    return f"{said} and {more} more" if more > 0 else said


def _still_shown(picture: Picture, key: str) -> str:
    """The key of what was selected, or of the nearest to it that is still drawn.

    That is the group it is folded into, else what it hung from, else the Focus.
    """
    while picture.node(key) is None:
        if (holder := picture.holder(key)) is not None:
            return holder.key
        # A key starts with that of what it hangs from. A name can have this
        # character too, and then a few of these are the key of nothing.
        key, hangs, _ = key.rpartition(">")
        if not hangs:
            return FOCUS
    return key


def _again(
    reader: LinkReader,
    focus: Symbol,
    since: int,
    before: Picture,
    opened: Sequence[Node],
) -> _Again:
    """Read a map and all that was opened in it, every one of the same text.

    An opened entry that cannot be read past does not keep the rest from it.
    """
    with reader.together() as read:
        for _ in range(_ATTEMPTS):
            found, changes = read(focus, since), reader.changes
            beyond: dict[str, FunctionMap] = {}
            failures: dict[str, str] = {}
            keys = {FOCUS: FOCUS}
            # Each was opened after what it hangs from.
            for node in opened:
                same = _located(_whole(found, beyond), before, node, keys)
                entry = same.entry if same else None
                symbol = entry.symbol if entry and not entry.is_repeat else None
                if same is None or symbol is None:
                    continue
                keys[node.key] = same.key
                try:
                    beyond[same.key] = read(symbol, None)
                except PutOffError:
                    raise
                except Exception as exc:
                    failures[same.key] = why(exc)
            if reader.changes == changes:
                whole = _whole(found, beyond)
                return _Again(found, changes, before, whole, beyond, failures, keys)
    raise CodeMapError("files of the checkout changed while they were read")


def _whole(found: FunctionMap, beyond: Mapping[str, FunctionMap]) -> Picture:
    """A map with every group open and no filter, to find an entry in."""
    return draw(found, width=80, height=24, opened=None, beyond=beyond, scrolls=True)


def _located(
    picture: Picture, before: Picture, node: Node, keys: Mapping[str, str]
) -> Node | None:
    """An entry in a later picture of its map, where an edit may have moved it.

    ``keys`` has the key that what it hangs from has now.
    """
    was = _alike(before, node, node.owner)
    now = _alike(picture, node, keys.get(node.owner))
    if len(was) == len(now) and node.key in (order := [one.key for one in was]):
        # A file can define one name more than once, and keeps their order.
        return now[order.index(node.key)]
    line = _line_of(node)
    return min(now, key=lambda one: abs(_line_of(one) - line), default=None)


def _alike(picture: Picture, node: Node, owner: str | None) -> list[Node]:
    """What hangs from an owner and has the name and file of an entry, by line."""
    symbol = node.entry.symbol if node.entry else None
    if symbol is None:
        return []
    found = [
        one
        for one in picture.nodes
        if (one.side, one.owner) == (node.side, owner)
        and (other := one.entry.symbol if one.entry else None) is not None
        and (other.path, other.name) == (symbol.path, symbol.name)
    ]
    return sorted(found, key=_line_of)


def _line_of(node: Node) -> int:
    return node.entry.symbol.name_line if node.entry and node.entry.symbol else 0


def _linked(found: FunctionMap) -> tuple[Pair, Pair]:
    """How much uses what a map is of, and how much that uses."""
    incoming, outgoing = (
        [one.kind for one in links] for links in (found.incoming, found.outgoing)
    )
    possible = incoming.count("possible")

    def some(number: int, what: str) -> str:
        return f"{number} {what}" if number else ""

    return (
        told(
            "Used by",
            count_or(len(incoming) - possible, none="none found"),
            some(possible, "possible"),
            some(len(found.overrides), "overridden"),
        ),
        told(
            "Uses",
            count_or(len(outgoing), none="none found"),
            f"{counted(found.outside, 'call')} outside" if found.outside else "",
            some(found.unresolved + found.unresolved_names, "not resolved"),
            some(len(found.overridden_by), "overriding it"),
            some(found.within, "of its own code"),
        ),
    )

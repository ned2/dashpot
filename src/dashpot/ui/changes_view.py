"""What changed in a checkout, listed by file to choose from: the step from a row."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from contextvars import copy_context
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, override

from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.message import Message
from textual.widget import Widget

from ..codeflow.changes import Changes
from ..codeflow.changes_picture import (
    ChangeRow,
    draw_changes,
    key_near,
    rows_of,
    said_of_file,
)
from ..codeflow.map_notes import MapNotes, notes_of_changes
from ..codeflow.model import CodeMapError
from ..core.commands import RunningCommands
from ..core.text import counted
from .key_actions import action_binding
from .map_marks import LIST_MARKS
from .map_step import MapStep, outcome, why
from .map_strip import (
    NOT_SOUGHT,
    READING,
    Doubts,
    Fact,
    Pair,
    Whole,
    place,
    told,
)
from .picture_view import PictureView

# Reads what changed. It is given what says whether that is still wanted, and what to
# tell how many files it has compared, and of how many.
type ChangesRead = Callable[[Callable[[], bool], Callable[[int, int], None]], Changes]


class NotThisCheckoutError(CodeMapError):
    """Changes were asked for of a place that is not the checkout that is mapped."""


class ChangesView(MapStep):
    """Move over what changed, and go into a file or a function of it.

    It is read on a thread, which ends early once this is removed. Where nothing
    changed, or that could not be told, there is nothing to list, and whatever holds
    this shows something else in its place.
    """

    DEFAULT_CSS = """
    ChangesView { height: 1fr; }
    ChangesView > PictureView { height: 1fr; }
    """

    marks = LIST_MARKS

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("up", "move(-1)", "Move", show=False, tooltip="select another"),
        Binding("down", "move(1)", "Move", show=False, tooltip="select another"),
        Binding(
            "pagedown", "page(1)", "Move", show=False, tooltip="select one further on"
        ),
        Binding(
            "pageup", "page(-1)", "Move", show=False, tooltip="select one further on"
        ),
        action_binding(
            "map.go-in",
            "go_in",
            "In",
            explained="go into the selected one, or open the group",
        ),
        action_binding("map.go-back", "go_back", "Out", explained="go back"),
        action_binding(
            "map.open-group",
            "open_group",
            "Open",
            explained="open or close the file or group",
        ),
        action_binding(
            "map.open-in-editor",
            "open_in_editor",
            "Edit",
            explained="open the selection in your editor",
        ),
        action_binding(
            "map.read-again", "read_again", "Read", explained="read again what changed"
        ),
    ]

    @dataclass
    class Answered(Message):
        """What changed, read on a thread, or why it could not be read."""

        number: int
        found: Changes | Exception

    @dataclass
    class CameTo(Message):
        """How far a read has come."""

        number: int
        done: int
        of: int

    @dataclass
    class NothingToList(Message):
        """There is nothing for this step to show, and why."""

        step: ChangesView
        said: str
        is_failure: bool

    def __init__(
        self, root: Path, read: ChangesRead, like: ChangesView | None = None
    ) -> None:
        super().__init__(root)
        self._root = root
        self._read_changes = read
        self._changes: Changes | None = None
        self._rows: Sequence[ChangeRow] = ()
        # What a person opened or closed, by its key, and what is selected. Another
        # list of the same checkout's goes on as the last one was.
        self._toggled: dict[str, bool] = {} if like is None else {**like._toggled}
        self._selected = "" if like is None else like._selected
        # What was listed before, by which to find what is nearest to the selection.
        self._before: Sequence[ChangeRow] = () if like is None else like._rows
        # Counts the reads; an answer to any but the last is of an older state.
        self._asked = 0
        # What the read that is going on runs, to be stopped with it.
        self._commands: RunningCommands | None = None
        self._progress = ""
        # Held, and not looked up, as an answer can come while this is removed.
        self._view = PictureView()

    @override
    def compose(self) -> ComposeResult:
        """The list, and what is selected in it."""
        yield self.title
        yield self._no_map
        yield self._view
        yield self._strip

    @property
    @override
    def keys(self) -> Widget:
        """The list."""
        return self._view

    @property
    @override
    def selected_path(self) -> Path | None:
        """The file that the selection is or is in."""
        row = self._row
        return None if row is None or row.file is None else row.file.path

    def on_mount(self) -> None:
        """Read what changed."""
        self._read()

    def on_unmount(self) -> None:
        """Give up what is being read."""
        self.give_up()

    def on_resize(self) -> None:
        """Draw the list again for its new size, once it is laid out."""
        self.call_after_refresh(self._show)

    def read_from(self, read: ChangesRead) -> None:
        """Read it anew for a row."""
        self._read_changes = read
        self._read()

    @override
    def come_back(self) -> None:
        """Read it again, as more may have changed since."""
        self._read()

    # --- Reading ------------------------------------------------------------

    def _read(self) -> None:
        self.give_up()
        if self._is_failure:
            # It was of an earlier read, or as good as.
            self._remark, self._is_failure = "", False
        number, commands = self._asked, RunningCommands()
        self._commands = commands

        def tell(done: int, of: int) -> None:
            self.post_message(self.CameTo(number, done, of))

        def read() -> Changes:
            commands.adopt()
            return self._read_changes(lambda: not commands.closed, tell)

        def work() -> None:
            # The thread is a shared one, whose later commands are not this one's.
            found = outcome(lambda: copy_context().run(read))
            self.post_message(self.Answered(number, found))

        self.run_worker(work, thread=True, exit_on_error=False)
        self._say()

    def give_up(self) -> None:
        """Stop the read there is, whose answer then comes too late."""
        self._asked += 1
        self._progress = ""
        if self._commands is not None:
            self._commands.interrupt()
            self._commands = None

    def on_changes_view_came_to(self, message: CameTo) -> None:
        """Say how far a read has come."""
        message.stop()
        if message.number == self._asked:
            self._progress = f"{message.done} of {message.of} files"
            self._say()

    def on_changes_view_answered(self, message: Answered) -> None:
        """Show what was read, with the same selected, or say why there is nothing."""
        message.stop()
        if message.number != self._asked:
            return
        found, self._commands, self._progress = message.found, None, ""
        if isinstance(found, Exception):
            said = f"could not tell what changed: {why(found)}"
            # What is listed stays, unless it is of another place than was asked for.
            if self._changes is None or isinstance(found, NotThisCheckoutError):
                self.post_message(self.NothingToList(self, said, is_failure=True))
            self.say(said, is_failure=True)
        elif found.is_nothing:
            said = f"nothing changed in {found.title}"
            # For whatever is shown instead to say, as this may list something later.
            self.post_message(self.NothingToList(self, said, is_failure=False))
            self.say("")
        else:
            self._changes = found
            self._show()

    # --- Showing ------------------------------------------------------------

    @property
    def _row(self) -> ChangeRow | None:
        return next((one for one in self._rows if one.key == self._selected), None)

    def _show(self) -> None:
        if not self.children:
            # A drawing that waited for the layout can come after the removal.
            return
        if self._changes is not None:
            self._rows = rows_of(self._changes, self._toggled)
            self._selected = key_near(self._rows, self._selected, self._before)
            self._before = self._rows
            # Less the scrollbar, which a list as long as most of these has.
            width = self._view.room.width - 1
            picture = draw_changes(self._changes, self._rows, width=width)
            self._view.show(picture, self._selected)
        self._say()

    @property
    @override
    def notes(self) -> MapNotes | None:
        """What the list leaves out, or could not tell."""
        return None if self._changes is None else notes_of_changes(self._changes)

    @override
    def _under_way(self) -> Iterator[str]:
        if self._commands is not None:
            again = "" if self._changes is None else " again"
            yield f"reading what changed{again}…"
            if self._progress:
                yield self._progress

    @override
    def _pairs(self) -> tuple[Pair, Pair, Pair]:
        row, path = self._row, ""
        if row is None:
            about = (READING if self._changes is None else NOT_SOUGHT,)
        elif row.changed is not None:
            symbol, path = row.changed.symbol, row.changed.symbol.place
            about = (f"{'new' if row.changed.is_new else 'changed'} {symbol.kind}",)
        elif row.file is not None:
            about, path = said_of_file(row.file), row.file.path.as_posix()
        else:
            about = (row.about,)
        return place("Path", path), told("Change", *about), Pair()

    @override
    def _whole(self) -> Whole | None:
        changes = self._changes
        if changes is None:
            return None
        deleted = sum(one.deleted for one in (*changes.files, *changes.deleted))
        left_out = (
            (deleted, f"{counted(deleted, 'name')} deleted"),
            (len(changes.deleted), f"{counted(len(changes.deleted), 'file')} deleted"),
            (len(changes.others), f"{counted(len(changes.others), 'file')} not read"),
        )
        unread = len(changes.unread)
        facts = (Fact(f"{counted(unread, 'file')} not compared"),) if unread else ()
        return Whole(
            tuple(Fact(said) for number, said in left_out if number),
            Doubts(unread, facts),
            len(changes.warnings),
        )

    # --- Keys ---------------------------------------------------------------

    def action_move(self, by: int) -> None:
        """Select the row before or after, or scroll to the end past the last."""
        self.say("")
        keys = [one.key for one in self._rows]
        if self._selected not in keys:
            self._view.scroll_relative(y=by, animate=False, force=True)
            return
        at = keys.index(self._selected) + by
        if 0 <= at < len(keys):
            self._select(keys[at])
        else:
            self._view.read_on(by)

    def action_page(self, pages: int) -> None:
        """Select the row a screen before or after, or scroll past the last."""
        by = pages * max(self._view.size.height - 2, 1)
        self.say("")
        keys = [one.key for one in self._rows]
        at = keys.index(self._selected) if self._selected in keys else None
        if at is None or (at == len(keys) - 1 and by > 0):
            self._view.scroll_relative(y=by, animate=False, force=True)
        else:
            self._select(keys[min(max(at + by, 0), len(keys) - 1)])

    def _select(self, key: str) -> None:
        self._selected = key
        if self._view.picture is not None:
            # Nothing else of a long list changes, so it is not drawn again.
            self._view.show(self._view.picture, key)
        self._say()

    def action_go_in(self) -> None:
        """Go into the selected function or file, or open the tests."""
        self.say("")
        row = self._row
        if row is None:
            return
        if row.changed is not None:
            self.post_message(self.WentInto(self, row.changed.symbol))
        elif row.file is not None:
            self.post_message(self.WentInto(self, row.file.path))
        else:
            self._toggle(row)

    def action_open_group(self) -> None:
        """List what changed in the selected file, or close what holds the selection."""
        self.say("")
        row = self._row
        if row is None:
            return
        if row.changed is not None and row.file is not None:
            key = row.file.path.as_posix()
            row = next(one for one in self._rows if one.key == key)
        if row.is_open is None:
            self.say("no function, class or value is new or changed in it")
        else:
            self._toggle(row)

    def _toggle(self, row: ChangeRow) -> None:
        self._toggled[row.key] = not row.is_open
        self._selected = row.key
        self._show()

    @override
    def go_out(self) -> None:
        """Leave the list, or what is being read for it where there is none yet."""
        if self._changes is None and self._commands is not None:
            self.give_up()
            said = "no longer reading what changed"
            self.post_message(self.NothingToList(self, said, is_failure=False))
            return
        self.post_message(self.Left(self))

    def action_read_again(self) -> None:
        """Read again what changed."""
        self.post_message(self.ReadAgain())
        self.say("")
        self._read()

    def action_open_in_editor(self) -> None:
        """Ask for what is selected to be opened, or the file that it is."""
        row = self._row
        if row is None or row.file is None:
            self.say("the tests are in no one place: open them and choose a file")
            return
        line = 1 if row.changed is None else row.changed.symbol.name_line
        # It is for the app to say whether it did open.
        self.say(f"asked for {row.file.path.as_posix()}:{line} in an editor")
        self.post_message(self.OpenPlace(self._root, row.file.path, line))

"""What each map on the way from every import to one function has in common.

A step knows neither what is before it nor what comes after. It says what a person
asks for, and the widget that holds it does that.
"""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from rich.text import Text
from textual import events, on
from textual.containers import Vertical
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Input, Static

from ..codeflow.canvas import shown
from ..codeflow.map_notes import MapNotes
from ..codeflow.model import Symbol
from ..codeflow.places import shown_path
from ..core.errors import DashpotError, failure_text, one_line
from .key_actions import effective_keys_of
from .map_marks import MarkGroup
from .map_title import MapTitle, Said


class MapStep(Vertical):
    """One map that is gone into from another, and left again.

    Each has the title row on top, where it says what is going on, and two rows at
    the bottom for what is selected and what the map may lack. ``field`` is what a
    person types in, which the title row then shows.
    """

    # The marks that this map draws, of which the title row explains some.
    marks: ClassVar[MarkGroup]
    # The ``id`` of the two rows at the bottom.
    STATUS_ID: ClassVar[str]

    DEFAULT_CSS = """
    MapStep > .no-map {
        display: none; height: auto; max-height: 75%; padding: 1; overflow-y: auto;
    }
    """

    @dataclass
    class OpenPlace(Message):
        """A wish to have a place open in an editor, which is not a map's to do."""

        root: Path
        # Relative to ``root``, the checkout's.
        path: Path
        line: int

    @dataclass
    class WentInto(Message):
        """A file, or something that one defines, was gone into."""

        step: MapStep
        target: Path | Symbol

    @dataclass
    class ReadAgain(Message):
        """A person asked for what is shown to be read again, which this step does."""

    @dataclass
    class Left(Message):
        """Backspace came where this step has nothing of its own to go back to."""

        step: MapStep

    @dataclass
    class GaveUp(Message):
        """Backspace came while what this step awaits was being read."""

        step: MapStep

    def __init__(self, root: Path, field: Input | None = None) -> None:
        super().__init__()
        # What is read for another step that will take this one's place.
        self.awaited = ""
        self._is_told = False
        # Why there is no map to show at all, until it is read again.
        self._problem = ""
        # What to say of the last key, until the next.
        self._remark = ""
        self._is_failure = False
        # Held, and not looked up, as something can still be said while this is
        # removed and some of these are gone.
        name = shown_path(root.name)
        self.title = MapTitle(name, self.marks.in_title, field)
        self._no_map = Static(classes="no-map", markup=False)
        self._status = StepStatus(id=self.STATUS_ID, markup=False)

    @on(events.Mount)
    def make_sure_it_is_told(self) -> None:
        """Be told of being shown and of the size, even where Textual tells neither.

        It is silent to what comes into view just as it rebuilds its layout after
        something has scrolled. A step reads on the one and draws on the other, so it
        would stay empty. This is to be asked for as a step comes into view.
        """
        self._is_told = False
        self.tell_if_untold()

    def tell_if_untold(self) -> None:
        """Be told once this is laid out, unless it was told since it came into view.

        For whoever holds the map and shows it again. What was told already is not
        drawn again, which would scroll away from what a person was reading.
        """
        self.call_after_refresh(self._tell_if_shown)

    @on(events.Show)
    def _was_told(self) -> None:
        self._is_told = True

    def _tell_if_shown(self) -> None:
        # What is in something hidden is not laid out, and has no size.
        if self.size and not self._is_told:
            self.post_message(events.Resize(self.outer_size, self.virtual_size))
            self.post_message(events.Show())

    @property
    @abstractmethod
    def keys(self) -> Widget:
        """What has the keyboard focus while this step does."""

    @property
    @abstractmethod
    def selected_path(self) -> Path | None:
        """The file or directory that the selection is or is in."""

    @property
    @abstractmethod
    def notes(self) -> MapNotes | None:
        """What there is to say of the map in full, or nothing before there is one."""

    # --- What is said -------------------------------------------------------

    def say(self, remark: str, *, is_failure: bool = False) -> None:
        """Say something in the title row until the next key, or no more of it."""
        self._remark, self._is_failure = remark, is_failure
        self._say()

    @property
    def message(self) -> Said | None:
        """What the title row says in the place of the marks, if anything."""
        if under_way := [one for one in (self.awaited, *self._under_way()) if one]:
            return Said(_together((*under_way, self._remark)), "under way")
        if self._remark:
            kind = "failure" if self._is_failure else "remark"
            return Said(shown(self._remark), kind)
        return None

    @property
    def problem(self) -> str:
        """Why there is no map to show at all, which stands in its place."""
        return shown(self._problem)

    def _under_way(self) -> Iterable[str]:
        """What is being read for this step."""
        return ()

    def _say(self) -> None:
        """Say what is going on, what is selected, and what the map may lack."""
        if not self.children:
            return
        self.title.say(self.message)
        self._no_map.display = bool(self._problem)
        self._no_map.update(self.problem)
        self._status.tell(self._facts(), self._lacking())

    def _facts(self) -> Iterable[str]:
        """What is selected, and what is known of it."""
        return ()

    def _lacking(self) -> Iterable[str]:
        """What a person must know of the map that may not be in view."""
        return ()

    @on(events.Key)
    def _be_done_with_the_last_key(self, event: events.Key) -> None:
        """Say no more of the last key as another comes, whatever that one does.

        A key comes through here before the app looks up what it does, so what is said
        of it then stays. The one that tells all of a message leaves it there.
        """
        if self._remark and event.key != effective_keys_of(self.app).key("app.legend"):
            self.say("")

    def give_keys_to(self, widget: Widget) -> None:
        """Have one of this step's widgets take the keys, while this step is shown.

        At once, as ``focus`` would do it later, and by then another step may have
        taken this one's place, and would get no key.
        """
        if self.display:
            self.screen.set_focus(widget)

    def come_back(self) -> None:
        """Be shown again after another step was."""

    def wait_for(self, awaited: str) -> None:
        """Say what is being read for another step, or nothing once it is done."""
        self.awaited = awaited
        self.say("")

    @abstractmethod
    def go_out(self) -> None:
        """Undo the last going in of this step's own, or leave it."""

    def action_go_back(self) -> None:
        """Go out, or give up what is being read for another step."""
        if self.awaited:
            self.post_message(self.GaveUp(self))
        else:
            self.go_out()


class StepStatus(Static):
    """Two rows under a map, which are always there so that it keeps its size."""

    DEFAULT_CSS = """
    StepStatus {
        height: 2;
        background: $panel;
        color: $text;
        text-wrap: nowrap;
        text-overflow: ellipsis;
    }
    """

    def tell(self, said: Iterable[str], lacking: Iterable[str]) -> None:
        """Say what is selected, then what the map may lack."""
        self.update(Text("\n".join(map(_together, (said, lacking)))))


def _together(said: Iterable[str]) -> str:
    """Several things on one row, safe to draw."""
    return shown("  ·  ".join(one for one in said if one))


def outcome[T](read: Callable[[], T]) -> T | Exception:
    """What a read gives, or what went wrong, which is the map's to say."""
    try:
        return read()
    except Exception as exc:
        # Any other than a DashpotError is a fault of Dashpot's own, and must
        # not end an app that only holds the map.
        return exc


def why(failure: Exception) -> str:
    """What went wrong, on one line."""
    if isinstance(failure, DashpotError):
        return one_line(failure_text(failure))
    return one_line(f"{type(failure).__name__}: {failure}")

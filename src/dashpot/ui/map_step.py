"""What each map on the way from every import to one function has in common.

A step knows neither what is before it nor what comes after. It says what a person
asks for, and the widget that holds it does that.
"""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from rich.text import Text
from textual import events, on
from textual.containers import Vertical
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Static

from ..codeflow.canvas import shown
from ..codeflow.model import Symbol
from ..core.errors import DashpotError, failure_text, one_line


class MapStep(Vertical):
    """One map that is gone into from another, and left again."""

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

    def __init__(self) -> None:
        super().__init__()
        # What is read for another step that will take this one's place.
        self.awaited = ""
        self._is_told = False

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

    @abstractmethod
    def say(self, remark: str, *, is_failure: bool = False) -> None:
        """Say something until the next key, and why something failed in full."""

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
    StepStatus.-failed {
        height: auto;
        min-height: 2;
        max-height: 50%;
        text-wrap: wrap;
        text-overflow: fold;
    }
    """

    def tell(self, said: Iterable[str], lacking: Iterable[str]) -> None:
        """Say what is selected or going on, then what the map may lack."""
        self.remove_class("-failed")
        rows = (shown("  ·  ".join(one)) for one in (said, lacking))
        self.update(Text("\n".join(rows)))

    def tell_failure(self, why: str) -> None:
        """Say why something failed, in full, as it can end with what to do."""
        self.add_class("-failed")
        self.update(Text(shown(why)))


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

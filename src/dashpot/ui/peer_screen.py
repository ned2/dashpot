"""What both Peer Screens share so switching between them redoes no settled work.

Textual restyles every widget of the screen a mode switch resumes, and rebuilds
a Footer each time its screen is suspended or resumed. The Peer Screens are long-lived,
so a switch usually finds both as it left them.
"""

from __future__ import annotations

from typing import override

from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.screen import Screen
from textual.widgets import Footer

type ShownKeys = tuple[bool, tuple[tuple[Binding, bool, str], ...]]
type StyleInputs = tuple[str, frozenset[str], frozenset[str]]


class PeerFooter(Footer):
    """A Footer that recomposes only when the keys it shows have changed."""

    # What the entries on screen were composed from; nothing until some were.
    _composed_keys: ShownKeys | None = None

    def shown_keys(self) -> ShownKeys:
        """Everything an entry is composed from, for every key the Footer shows."""
        # Selects what ``Footer.compose`` selects: a key it showed and this
        # left out would not be followed.
        return self.show_command_palette, tuple(
            (active.binding, active.enabled, active.tooltip)
            for key, active in self.screen.active_bindings.items()
            if active.binding.show or key == self.app.COMMAND_PALETTE_BINDING
        )

    @override
    def compose(self) -> ComposeResult:
        # Recorded here, beside the base class's own reading, rather than in
        # ``recompose``: that awaits the old entries' removal first, and the
        # keys can change meanwhile. Read only once the base class yields an
        # entry: it yields none until the bindings are ready, and before that
        # the app may have no screen to read them from.
        keys: ShownKeys | None = None
        for widget in super().compose():
            if keys is None:
                keys = self.shown_keys()
            yield widget
        self._composed_keys = keys

    @override
    async def recompose(self) -> None:
        # A Footer removed while this waited has no screen to read keys from;
        # the base class returns quietly for one.
        if (
            self.is_attached
            and self._composed_keys is not None
            and self._composed_keys == self.shown_keys()
        ):
            return
        await super().recompose()


class PeerScreen(Screen[None]):
    """A long-lived screen restyled on resume only when it may have missed a change.

    A class or focus change restyles the widgets it touches even while their
    screen is inactive. A change to what the application itself contributes to
    a selector does not reach an inactive peer, so that is what is compared.
    """

    # The inputs the screen was last styled with, from when a switch leaves it
    # until it resumes; without them Textual's own choice stands.
    _left_style_inputs: StyleInputs | None = None

    def style_inputs(self) -> StyleInputs:
        """What the application contributes to every widget's styles."""
        app = self.app
        return app.theme, app.classes, frozenset(app.pseudo_classes)

    def note_style_inputs(self) -> None:
        """Record what the screen is styled with, just before a switch leaves it.

        ``ScreenSuspend`` is too late: it is handled after the switch, so a
        change made in between would be recorded as one the screen has shown.
        """
        self._left_style_inputs = self.style_inputs()

    def show_toasts(self, shown: bool) -> None:
        """Draw or hide the toasts this screen holds.

        The screen on top draws a copy of each of its own, so one left here
        would show twice, and beneath a removal dialog in another place. They
        are hidden one by one: ``App.SUSPENDED_SCREEN_CLASS`` would restyle
        every widget of both screens at each switch.
        """
        for rack in self.query_children("ToastRack"):
            rack.query("Toast").set(visible=shown)

    def on_screen_suspend(self, _: events.ScreenSuspend) -> None:
        self.show_toasts(False)

    # Textual runs this beside a subclass's handler and before its own on
    # ``Screen``, all on the one event.
    def on_screen_resume(self, event: events.ScreenResume) -> None:
        if self._left_style_inputs == self.style_inputs():
            event.refresh_styles = False
        self._left_style_inputs = None
        self.show_toasts(True)

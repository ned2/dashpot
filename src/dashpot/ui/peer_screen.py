"""What every Peer Screen shares: its chrome, and a switch that redoes no settled work.

Textual restyles every widget of the screen a mode switch resumes, and rebuilds
a Footer each time its screen is suspended or resumed. The Peer Screens are long-lived,
so a switch usually finds each as it left it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, cast, override

from textual import events
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.css.query import NoMatches
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import Footer, Static

from .alerts import Alert, list_diagnostics, summarize_alerts
from .list_pane import ListPane
from .messages import BodyResized
from .navigation_summary import navigation_summary
from .status_bar import PeerStatusBar

if TYPE_CHECKING:
    # Only named in annotations: the app imports this module.
    from .app import DashpotApp
    from .panes import ListPaneId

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


class PeerBody(Container):
    """One peer's pane stack and the height budget its list panes fit into."""

    def on_resize(self, event: events.Resize) -> None:
        self.post_message(BodyResized(event.size))


def paint_readout(
    widget: Static,
    readout: Alert | None,
    *,
    shown: str,
    text: Callable[[Alert], str],
) -> None:
    """Show one shared readout with its severity, or hide it entirely.

    A readout quotes Diagnostics, errors and Project labels, so ``widget`` is
    one composed with ``markup=False``.
    """
    widget.set_class(readout is not None, shown)
    for severity in ("error", "warning", "info"):
        widget.set_class(
            readout is not None and readout.severity == severity, f"-{severity}"
        )
    widget.update("" if readout is None else text(readout))


def peer_surfaces_mounted(
    screen: Screen[None],
    pane_ids: tuple[ListPaneId, ...],
    *,
    extra_selectors: tuple[str, ...] = (),
) -> bool:
    """Whether updates can still reach one peer's complete rendered surface."""
    try:
        panes = tuple(screen.query_one(f"#{pane_id}", ListPane) for pane_id in pane_ids)
        widgets = (
            screen.query_one(PeerStatusBar),
            screen.query_one("#alert", Static),
            screen.query_one("#diagnostics", Static),
            *(screen.query_one(selector, Widget) for selector in extra_selectors),
            *(pane.table for pane in panes),
        )
    except NoMatches:
        return False
    return all(widget.is_mounted for widget in widgets)


class PeerScreen(Screen[None]):
    """A long-lived screen restyled on resume only when it may have missed a change.

    A class or focus change restyles the widgets it touches even while their
    screen is inactive. A change to what the application itself contributes to
    a selector does not reach an inactive peer, so that is what is compared.
    """

    # The inputs the screen was last styled with, from when a switch leaves it
    # until it resumes; without them Textual's own choice stands.
    _left_style_inputs: StyleInputs | None = None
    # The widget that had the keys last.
    _had_keys: Widget | None = None

    @property
    def dashpot(self) -> DashpotApp:
        """Narrow `self.app` once: the store and the runners live there.

        Use `dashpot` for Dashpot-owned state (the store, the observation
        and page runners, the flows) and plain `app` for the Textual API.
        """
        return cast("DashpotApp", self.app)

    def status_bar(self) -> PeerStatusBar:
        """The persistent peer navigation chrome on this screen."""
        return self.query_one(PeerStatusBar)

    def surfaces_mounted(self) -> bool:
        """Report whether updates can still reach every surface of this screen."""
        return peer_surfaces_mounted(self, ())

    def cycle_list_focus(self, step: int) -> bool:
        """Move focus to the next list when a list has it; otherwise decline."""
        return False

    def selected_project_id(self) -> str | None:
        """The Project of what is selected here, if it is in one Dashpot observes."""
        return None

    def reconcile_lists(self) -> None:
        """Re-list every record this screen shows from the shared store."""

    def redraw(self, *, lists: bool) -> None:
        """Reconcile every surface with the shared facts.

        ``lists`` re-lists the records too, which only a landed change or page
        needs; the status bar and readouts always repaint.
        """
        if lists:
            self.reconcile_lists()
        self.update_status()
        self.update_diagnostics()

    def update_status(self) -> None:
        """Render current location and the shared Project Totals summary."""
        if self.is_mounted:
            self.status_bar().show_summary(
                navigation_summary(self.dashpot.store.totals)
            )

    def update_alert(self) -> None:
        """Render the exceptional-state readout, or hide it entirely."""
        app = self.dashpot
        alert = summarize_alerts(
            app.store,
            failures=app.observations.errors,
            refreshing=app.observations.refreshing,
            fetching=tuple(app.fetches.fetching),
            page_states=app.queries.page_states,
            first_observations_in_flight=(
                app.observations.first_observations_in_flight
            ),
        )
        paint_readout(
            self.query_one("#alert", Static),
            alert,
            shown="-visible",
            text=lambda value: value.text,
        )

    def update_diagnostics(self) -> None:
        """Render every Diagnostic in the Diagnostics box, then the alert."""
        app = self.dashpot
        paint_readout(
            self.query_one("#diagnostics", Static),
            list_diagnostics(app.own_diagnostics(), app.observed_diagnostics()),
            shown="-has-messages",
            text=lambda value: value.lines,
        )
        self.update_alert()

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

    def on_descendant_focus(self, event: events.DescendantFocus) -> None:
        """Remember which widget has the keys."""
        self._had_keys = event.widget

    # Textual runs this beside a subclass's handler and before its own on
    # ``Screen``, all on the one event.
    def on_screen_resume(self, event: events.ScreenResume) -> None:
        if self._left_style_inputs == self.style_inputs():
            event.refresh_styles = False
        self._left_style_inputs = None
        self.show_toasts(True)
        had_keys = self._had_keys
        if (
            self.focused is None
            and had_keys is not None
            and had_keys.is_attached
            and all(node.display for node in had_keys.ancestors_with_self)
        ):
            # The terminal lost the focus here and got it back on another screen, as
            # where a place was sent meanwhile. Textual would take the first widget.
            # It may still be without the focus, and then this is the one to get it.
            self.set_focus(had_keys, scroll_visible=False)

"""The Runtime screen: recent Runtime Events and this dashboard's Runtime Stats.

A full-screen temporary screen over the Peer Screen that opened it, with
two tabs reading the same in-memory buffer over the same window: Events,
one row per event, and Stats, their aggregation. Events can show a Project's
Event Log files instead, which are read again as the dashboard refreshes and
on ``r`` (ADR 0216). A header above both names the Event Level, what is shown
and how many events it holds; ``l`` changes the level for the rest of the run
from either tab. The screen sends no request and keeps no figure of its own:
it redraws the shown tab from what the dashboard already holds, on a short
interval while it is open (ADR 0098). A figure selected on Stats opens Events
on the events of this dashboard it counts (ADR 0215).
"""

from __future__ import annotations

from dataclasses import replace
from typing import ClassVar, Literal, Protocol, override

from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Vertical
from textual.geometry import Size
from textual.screen import Screen
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import Footer, Static, TabbedContent, TabPane

from ..core.event_log import EventLog
from ..core.text import counted
from .key_actions import (
    DEFAULT_KEYS,
    EffectiveKeys,
    action_binding,
    effective_keys_of,
)
from .legend import KeyGroup, ScreenInformation
from .runtime_events_view import (
    STACK_BELOW_WIDTH,
    WRAP_FILTERS_BELOW_WIDTH,
    EventsPane,
    EventsSubject,
    EventTable,
)
from .runtime_stats_view import (
    RuntimeStatsPane,
    RuntimeStatsSubject,
    StatsSection,
    buffer_since,
    covered_text,
    next_level,
)

RuntimeTab = Literal["events", "stats"]
# Below this height the space above the filter bar goes to the event table.
SHORT_BELOW_HEIGHT = 20


class RuntimeSubject(RuntimeStatsSubject, EventsSubject, Protocol):
    """What the Runtime screen reads from the dashboard that opened it."""


def header_text(
    log: EventLog,
    files: str | None = None,
    *,
    keys: EffectiveKeys = DEFAULT_KEYS,
) -> str:
    """The Event Level, whose events these are, the window, and how many it holds.

    ``files`` says the same of the Event Log files, while those are shown.
    """
    change = keys.fill("{runtime.change-level}")
    level = f"Event Level: {log.level} ({change} changes it)"
    if files is not None:
        return f"{level} · {files}"
    now = log.clock()
    buffered = log.recent_events()
    since = buffer_since(log, buffered, now=now)
    count = counted(len(buffered), "event", thousands=True)
    return f"{level} · this dashboard · {covered_text(log, since, now)} · {count}"


class RuntimeScreen(Screen[None]):
    """Show recent Runtime Events and this dashboard's Runtime Stats, updating while open."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "close", "Close"),
        action_binding("runtime.events-tab", "show_tab('events')", "Events"),
        action_binding("runtime.stats-tab", "show_tab('stats')", "Stats"),
        action_binding("runtime.change-level", "cycle_level", "Change Event Level"),
        action_binding("runtime.reload-files", "reload_files", "Reload Files"),
    ]

    @classmethod
    def information(cls) -> ScreenInformation:
        """The keys of the screen and of both tabs; their tables explain themselves."""
        keys = (
            *cls.BINDINGS,
            *EventTable.BINDINGS,
            *EventsPane.BINDINGS,
            *StatsSection.BINDINGS,
            *RuntimeStatsPane.BINDINGS,
        )
        return ScreenInformation(
            "Runtime", (KeyGroup("Runtime", keys, include_hidden=True),)
        )

    def __init__(
        self, subject: RuntimeSubject, *, tab: RuntimeTab, update_seconds: float
    ) -> None:
        super().__init__()
        self.subject = subject
        self.initial_tab: RuntimeTab = tab
        self.update_seconds = update_seconds
        self.update_timer: Timer | None = None

    @override
    def compose(self) -> ComposeResult:
        with Vertical(id="runtime-view"):
            yield Static("", id="runtime-header", markup=False)
            with TabbedContent(initial=self.initial_tab, id="runtime-tabs"):
                with TabPane("Events", id="events"):
                    yield EventsPane(self.subject, id="runtime-events")
                with TabPane("Stats", id="stats"):
                    yield RuntimeStatsPane(self.subject, id="runtime-stats")
        yield Footer()

    def on_mount(self) -> None:
        self.subject.measure_event_log()
        self.apply_layout(self.size)
        self.show_tab_content()
        self.update_timer = self.set_interval(self.update_seconds, self.update_shown)

    @property
    def tab(self) -> RuntimeTab:
        """The tab shown now."""
        return "stats" if self.tabs.active == "stats" else "events"

    @property
    def tabs(self) -> TabbedContent:
        return self.query_one("#runtime-tabs", TabbedContent)

    def update_shown(self) -> None:
        """Redraw the header and the shown tab from what the dashboard holds now."""
        events_pane = self.query_one(EventsPane)
        events_shown = self.tab == "events"
        if events_shown:
            events_pane.update_events()
        self.query_one("#runtime-header", Static).update(
            header_text(
                self.subject.event_log,
                events_pane.source_text() if events_shown else None,
                keys=effective_keys_of(self.app),
            )
        )
        if not events_shown:
            self.query_one(RuntimeStatsPane).update_stats()

    @on(TabbedContent.TabActivated, "#runtime-tabs")
    def tab_shown(self) -> None:
        self.show_tab_content()

    def show_tab_content(self) -> None:
        """Draw the tab now shown, give it focus, and offer the other tab's key."""
        self.refresh_bindings()
        self.update_shown()
        self.check_files()
        self.tab_focus(self.tab).focus()

    @property
    def showing(self) -> bool:
        """Whether the screen has its widgets: composed, and not yet being removed.

        The dashboard's refresh timer and a read that lands can both reach it
        before the one or after the other.
        """
        return self.is_mounted and self.app.is_running and self.is_current

    def check_files(self) -> None:
        """Read the Event Log files that have changed, while the Events tab shows them."""
        if self.showing and self.tab == "events":
            self.query_one(EventsPane).check_files()

    @on(EventsPane.SourceChanged)
    @on(EventsPane.FilesChanged)
    def source_changed(self) -> None:
        """Say in the header, the table and the Footer what the Events tab now shows."""
        if self.showing:
            self.refresh_bindings()
            self.update_shown()

    def tab_focus(self, tab: RuntimeTab) -> Widget:
        """What a tab focuses when shown: the event table, or the last section used."""
        if tab == "events":
            return self.query_one(EventsPane).table
        return self.query_one(RuntimeStatsPane).section

    @on(RuntimeStatsPane.FigureSelected)
    def show_figure_events(self, message: RuntimeStatsPane.FigureSelected) -> None:
        """Show the events a figure counts, from the newest, as the tab opens.

        The figure counts this dashboard's events, so those are what opens,
        whatever the tab was reading.
        """
        pane = self.query_one(EventsPane)
        pane.show_source(replace(self.subject.runtime_event_source, name="dashboard"))
        pane.show_filter(message.opens)
        pane.table.action_follow()
        self.action_show_tab("events")

    @override
    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        """Offer each tab's key only from the other tab, and a reload only of files."""
        if action == "show_tab":
            return parameters != (self.tab,)
        if action == "reload_files":
            return self.tab == "events" and self.query_one(EventsPane).reads_files
        return True

    def action_show_tab(self, tab: RuntimeTab) -> None:
        # A focus left in the tab being hidden moves to a widget beside it,
        # and TabbedContent shows the pane that widget is in, so the tab
        # being shown takes the focus first.
        self.tab_focus(tab).focus()
        self.tabs.active = tab

    def action_reload_files(self) -> None:
        """Read every shown Event Log file again, changed or not."""
        self.query_one(EventsPane).reload_files()

    def action_cycle_level(self) -> None:
        """Move to the next Event Level for the rest of this run, never the settings."""
        self.subject.set_event_level(next_level(self.subject.event_log.level))
        self.update_shown()

    def action_close(self) -> None:
        self.dismiss(None)

    def on_resize(self, event: events.Resize) -> None:
        self.apply_layout(event.size)

    def apply_layout(self, size: Size) -> None:
        """Stack and wrap on a narrow terminal, and save a line on a short one."""
        view = self.query_one("#runtime-view")
        view.set_class(size.width < STACK_BELOW_WIDTH, "-stacked")
        view.set_class(size.width < WRAP_FILTERS_BELOW_WIDTH, "-wrapped")
        view.set_class(size.height < SHORT_BELOW_HEIGHT, "-short")

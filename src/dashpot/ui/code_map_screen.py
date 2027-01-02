"""The Code Map as a Peer Screen: one checkout to explore, from its imports on.

Nothing of the map is loaded, found or read before the screen is first shown. What it
loads is therefore only named here in annotations.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, override

from rich.cells import cell_len
from textual import events
from textual.app import ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.theme import Theme
from textual.widgets import Static
from textual.widgets._footer import FooterKey

from ..core.errors import DashpotError, failure_text, one_line
from .key_actions import action_binding, effective_keys_of
from .open_places import OpenPlaces
from .peer_screen import PeerFooter, PeerScreen
from .status_bar import PeerStatusBar

if TYPE_CHECKING:
    from ..codeflow.channel import PlaceListener
    from .code_map import CodeMapView
    from .map_step import MapStep
    from .mapped_checkout import MappedCheckout

# Finds the checkout that holds a directory, or by default the one that the
# dashboard was started in. It may run Git, so it is called off the event loop.
type CheckoutFinder = Callable[[Path | None], MappedCheckout]


def find_nothing(_place: Path | None) -> MappedCheckout:
    """The finder of a dashboard that was given none."""
    raise LookupError("this dashboard was given no checkout to map")


class CodeMapFooter(PeerFooter):
    """The keys of what is shown, each whole, and as many as there is room for.

    Where there is no room for all, the command palette is left out first, then the
    app's own keys but for the way out and the Legend, which has every key, and then
    the map's from the last, as its most used come first.
    """

    # Left out only where there is room for no other.
    _KEPT: ClassVar[tuple[str, ...]] = ("legend", "quit")

    def __init__(self) -> None:
        super().__init__(compact=True)

    @override
    def compose(self) -> ComposeResult:
        entries = list(super().compose())
        self._fit([one for one in entries if isinstance(one, FooterKey)])
        yield from entries

    def on_resize(self) -> None:
        """Show what the new width has room for."""
        self._fit(list(self.query(FooterKey)))

    def _fit(self, entries: list[FooterKey]) -> None:
        shown = [one for one in entries if not one.has_class("-disabled")]
        # Nothing has to follow the last one.
        room = self.app.size.width + 1 - sum(map(self._width, shown))
        for one in sorted(shown, key=self._rank):
            one.set_class(room < 0, "-left-out")
            if room < 0:
                room += self._width(one)

    def _rank(self, entry: FooterKey) -> tuple[int, int, int]:
        """How early a key is left out, the lowest first, whichever key it is set to."""
        if entry.has_class("-command-palette"):
            return 0, 0, 0
        if entry.action in self._KEPT:
            return 2, self._KEPT.index(entry.action), 0
        active = self.screen.active_bindings.get(entry.key)
        if active is None:
            return 1, 0, 0
        # A Key Override moves a key to the end of the Footer, so its place there does
        # not say how much it is used. Where it is declared does. What is around the
        # map, the app last, has less used keys than the map.
        declared = [one.action for one in Binding.make_bindings(active.node.BINDINGS)]
        place = declared.index(entry.action) if entry.action in declared else 0
        return 1, len(active.node.ancestors), -place

    @staticmethod
    def _width(entry: FooterKey) -> int:
        """The columns of an entry: its key, its label, and the space behind each."""
        return cell_len(entry.key_display) + cell_len(entry.description) + 2


class CodeMapScreen(PeerScreen):
    """Hold the Code Map of one checkout at a time, and name it.

    It has one focus and one history for as long as the checkout stays the same.
    What is being read as the screen is left ends by itself, and nothing else of the
    map runs until it is shown again: no refresh of the dashboard's reaches it. A
    language server that a function's map started stays for the next question, until
    it is idle, its checkout is left or removed, or the dashboard ends.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        # The map's own comes first wherever there is a map. This one reads again
        # where there is none, so that the key never means the dashboard's refresh.
        action_binding("map.read-again", "read_again", "Read"),
    ]

    def __init__(self, find_checkout: CheckoutFinder = find_nothing) -> None:
        super().__init__()
        self._find_checkout = find_checkout
        # The directory whose checkout is mapped, or by default the one that the
        # dashboard was started in.
        self._place: Path | None = None
        self._mapped: MappedCheckout | None = None
        self._map: CodeMapView | None = None
        # The map of the checkout before, until all that it started has ended.
        self._former: CodeMapView | None = None
        self._listener: PlaceListener | None = None
        # The root of the map that a Cleanup was about to remove.
        self._vacated: Path | None = None
        # The Worktree whose changes are to be shown, until they are.
        self._changes_of: Path | None = None
        self._is_finding = False
        # Counts the checkouts asked for; what is found for any but the last is
        # dropped.
        self._asked = 0
        # Why there is no map, until it is looked for again.
        self._problem = ""
        self._is_gone = False
        self._changing = asyncio.Lock()
        self._places = OpenPlaces(self)

    @override
    def compose(self) -> ComposeResult:
        yield PeerStatusBar("code-map")
        # The alert shares the row that names the checkout. On the last row, where
        # the other Peer Screens have a pane's border, it would cover what the map
        # says that it lacks.
        with Horizontal(id="code-map-head"):
            yield Static(id="code-map-checkout", markup=False)
            yield Static("", id="alert", markup=False)
        with Vertical(id="code-map-body"):
            yield Static(id="code-map-said", markup=False)
        yield Static("", id="diagnostics", markup=False)
        yield CodeMapFooter()

    def on_mount(self) -> None:
        self.app.theme_changed_signal.subscribe(self, self.on_theme_changed)
        self.redraw(lists=False)

    def on_theme_changed(self, _theme: Theme) -> None:
        """Repaint the freshness Glyph for the new theme brightness."""
        self.update_status()

    # This runs beside the ``PeerScreen`` handler, so it does not call ``super()``.
    @override
    def on_screen_resume(self, event: events.ScreenResume) -> None:
        self._show_step()
        self.look()

    def _show_step(self) -> None:
        """Have the step that is shown drawn, and take the keys that no widget has.

        A step that came as another screen was shown has no size until now. And where
        the terminal lost the focus on this screen and got it back on another, Textual
        gives the keys to the first widget here, which can be in a step that is hidden.
        """
        code_map = self._map
        if code_map is None or not code_map.step.is_attached:
            return
        step = code_map.step
        step.tell_if_untold()
        if self.focused is None:
            step.give_keys_to(step.keys)

    # --- The checkout -------------------------------------------------------

    async def show_checkout(self, place: Path) -> None:
        """Map the checkout that holds a directory, with all of the former one closed.

        The same one again keeps its focus and its history. It is found and read once
        the screen is shown. One call waits for another before it.
        """
        async with self._changing:
            if not (self._is_gone or self._problem) and await self._is_of(place):
                return
            self._place = place
            self._asked += 1
            self._former = self._map
            self._mapped = self._map = self._vacated = None
            self.stop_listening()
            self._is_finding = self._is_gone = False
            self._problem = ""
            try:
                if self._former is not None and self._former.is_attached:
                    # Returns once everything that the map started has been stopped.
                    await self._former.remove()
            finally:
                self._former = None
            self.look()

    async def show_changes(self, worktree: Path) -> None:
        """Map a Worktree, and show what changed in it, as that now is.

        What was opened in the map of it stays, to be gone back to.
        """
        await self.show_checkout(worktree)
        self._changes_of = worktree
        self.look()

    @property
    def _is_open(self) -> bool:
        """Whether there is a screen to paint: not before its first show, nor at the end."""
        return self.is_mounted and self.app.is_running

    async def _is_of(self, place: Path) -> bool:
        """Whether a directory is of the checkout that is mapped, or being looked for."""
        if place == self._place:
            return True
        mapped = self._mapped
        return mapped is not None and await asyncio.to_thread(mapped.holds, place)

    def look(self) -> None:
        """Find the checkout where there is none yet, or see that it is still there."""
        if not (self._is_open and self.is_current):
            # The next resume looks, if there is one.
            return
        if self._former is not None:
            # No other map is opened before its server has ended.
            self._say()
            return
        if self._mapped is None:
            if not self._is_finding:
                self._is_finding, self._problem = True, ""
                self.run_worker(
                    partial(self._find, self._asked, self._place), exit_on_error=False
                )
        elif self._map is None:
            changes_of, self._changes_of = self._changes_of, None
            self._map = self._mapped.view(changes_of)
            self.run_worker(partial(self._open, self._map))
        else:
            self._show_changes(self._map, self._mapped)
            self._check()
            self._map.resume()
            self.used()
        self._say()

    def _show_changes(self, code_map: CodeMapView, mapped: MappedCheckout) -> None:
        """Show the changes that were asked for, once the map of them is there."""
        if self._changes_of is not None and code_map.children:
            changes_of, self._changes_of = self._changes_of, None
            code_map.show_changes(mapped.changes_of(changes_of))

    async def _find(self, asked: int, place: Path | None) -> None:
        mapped, problem = None, ""
        try:
            mapped = await self.dashpot.off_loop(partial(self._find_checkout, place))
        except Exception as exc:  # UI boundary: a map that cannot be must not exit.
            problem = one_line(failure_text(exc))
        if asked != self._asked:
            return
        self._is_finding = False
        self._mapped, self._problem = mapped, problem
        if mapped is None:
            self._say()
        else:
            self.look()

    async def _open(self, code_map: CodeMapView) -> None:
        if code_map is not self._map:
            # Another checkout was asked for before this one was there.
            return
        body = self.query_one("#code-map-body")
        if not body.is_attached:
            # The dashboard is being closed.
            return
        await body.mount(code_map)
        if code_map is self._map and self._mapped is not None:
            code_map.step.give_keys_to(code_map.step.keys)
            self._show_changes(code_map, self._mapped)
            await self._listen(code_map)

    def _check(self) -> None:
        """See whether the mapped checkout is still there."""
        if self._mapped is not None:
            self.run_worker(
                partial(self._see, self._asked, self._mapped),
                group="check",
                exclusive=True,
                exit_on_error=False,
            )

    async def _see(self, asked: int, mapped: MappedCheckout) -> None:
        is_there = await self.dashpot.off_loop(mapped.is_there)
        if asked != self._asked:
            return
        self._is_gone = not is_there
        self._say()
        if self._is_gone and self._map is not None:
            # None is left in a directory that is gone, whoever removed it.
            await self.dashpot.off_loop(self._map.stop_server)

    def _say(self) -> None:
        """Name the checkout, and say why there is no map where there is none."""
        if not self._is_open:
            return
        mapped = self._mapped
        said = ["Code Map", "experimental"]
        if mapped is not None:
            said = [f"Code Map of {mapped.name}", "experimental", mapped.path]
            if self._is_gone:
                # First, as a long name or the alert can leave little of the row.
                gone = (
                    "this checkout is gone"
                    if self._vacated is None
                    else "a Cleanup removed this checkout"
                )
                said.insert(0, f"{gone}; the map is as last read")
        self.query_one("#code-map-checkout", Static).update("  ·  ".join(said))
        line = self.query_one("#code-map-said", Static)
        line.display = mapped is None
        if self._problem:
            # It was loaded to look for the checkout.
            from ..codeflow.canvas import shown

            key = effective_keys_of(self.app).fill("{map.read-again}")
            said_why = f"no Code Map here: {self._problem}; {key} tries again"
            line.update(shown(said_why))
        else:
            line.update("finding the checkout…")

    async def action_read_again(self) -> None:
        """Look for a checkout again, or read again what the map shows."""
        if self._map is None:
            self.look()
        else:
            await self._map.step.run_action("read_again")

    # --- What the map has started ------------------------------------------

    def _maps(self) -> list[CodeMapView]:
        """The map, and the one before it while that is still being closed."""
        return [one for one in (self._former, self._map) if one is not None]

    def close(self) -> None:
        """Stop all that the map has started, and return once it has ended."""
        for one in self._maps():
            one.close()

    @contextmanager
    def vacated(self, worktree: Path) -> Generator[None]:
        """Have no language server in a Worktree for the block, from any thread.

        One in another checkout is left alone. Where the Worktree stays after all,
        the next question starts a server again.
        """
        worktree = worktree.resolve()
        concerned = [one for one in self._maps() if one.root.is_relative_to(worktree)]
        with ExitStack() as held:
            for one in concerned:
                self._vacated = one.root
                held.enter_context(one.vacated())
            try:
                yield
            finally:
                if concerned and worktree.is_dir():
                    # It was kept, so whatever removes it later is no Cleanup's doing.
                    self._vacated = None

    # --- The places that are sent ------------------------------------------

    async def _listen(self, code_map: CodeMapView) -> None:
        """Take the places that ``dashpot map --goto`` sends, while this map is open."""
        if self._mapped is None:
            return
        self._listener = listener = self._mapped.listener(self._receive)
        try:
            await listener.open()
        except DashpotError as exc:
            # The map itself needs no editor.
            said = f"--goto cannot reach this map: {exc}"
            self.app.notify(said, severity="warning", markup=False)
        if listener is not self._listener or self.dashpot.closing:
            # The map was left, or the dashboard began to end, as it opened.
            listener.close()

    def stop_listening(self) -> None:
        """Take no more places."""
        if self._listener is not None:
            self._listener.close()
            self._listener = None

    def on_unmount(self) -> None:
        """Take no more places, where the dashboard ends by a fault."""
        self.stop_listening()

    def used(self) -> None:
        """Be the map that answers ``--goto`` while it is the one used last."""
        if self._listener is not None:
            self._listener.used()

    def _receive(self, path: Path, line: int) -> None:
        """Show a place that was sent, from whichever Peer Screen is shown."""
        # It was loaded with the map.
        from ..codeflow.model import CodeMapError

        if self.dashpot.closing:
            raise CodeMapError("its dashboard is closing")
        if self._map is None or self._is_gone:
            raise CodeMapError("its checkout is gone")
        if not self.dashpot.is_peer_screen():
            # What a person has open there, such as a Cleanup to confirm, stays.
            raise CodeMapError("its dashboard shows something else over the map")
        # A row's changes that were not shown yet give way, as this was asked for later.
        self._changes_of = None
        self.dashpot.show_peer("code-map")
        self._map.go_to(path, line)

    # --- What the map asks for ----------------------------------------------

    def on_map_step_read_again(self, message: MapStep.ReadAgain) -> None:
        """See whether there is still something to read."""
        message.stop()
        self._check()

    def on_map_step_open_place(self, message: MapStep.OpenPlace) -> None:
        """Open a place in the person's editor."""
        message.stop()
        if self._mapped is not None:
            self._places.open(
                self._mapped.open_place, message.root, message.path, message.line
            )

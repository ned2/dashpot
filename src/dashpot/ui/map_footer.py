"""The key bar under a Code Map, of which a narrow terminal leaves out whole keys.

The dashboard loads this at its start, and so it loads nothing of the Code Map itself
(ADR 0298).
"""

from __future__ import annotations

from typing import ClassVar, override

from rich.cells import cell_len
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.widgets import Footer
from textual.widgets._footer import FooterKey


class MapFooter(Footer):
    """The keys of what is shown, each whole, and as many as there is room for.

    "Info", which has every key, and the way out are at the right and stay. Where
    there is no room for all, the command palette is left out first, then the app's
    own keys, and then the map's from the last, as its most used come first.
    """

    # Left out only where there is room for no other, the first of them first.
    _KEPT: ClassVar[tuple[str, ...]] = ("show_information", "quit")

    DEFAULT_CSS = """
    MapFooter FooterKey.-left-out { display: none; }
    MapFooter > .-kept { dock: right; width: auto; height: 1; }
    MapFooter > .-kept > FooterKey:last-of-type { margin: 0; }
    """

    @override
    def compose(self) -> ComposeResult:
        """The keys in the order of what has them, but for those two."""
        entries = list(super().compose())
        keys = [one for one in entries if isinstance(one, FooterKey)]
        self._fit(keys)
        kept = [one for one in keys if one.action in self._KEPT]
        yield from (one for one in entries if one not in kept)
        if kept:
            kept.sort(key=lambda one: self._KEPT.index(one.action))
            yield Horizontal(*kept, classes="-kept")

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

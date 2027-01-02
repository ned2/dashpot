"""Open the places that a Code Map asks for, off the event loop and once at a time."""

from __future__ import annotations

import asyncio
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from textual.dom import DOMNode
from textual.worker import get_current_worker

from ..core.errors import failure_text, one_line

if TYPE_CHECKING:
    # Only named in an annotation: the dashboard loads this at its start, and
    # nothing of the Code Map until that is shown (ADR 0298).
    from ..repository.editor_launcher import PlaceOpener

# How long, in seconds, it is said why no editor opened, which can be a setting.
PROBLEM_TIME = 10


class OpenPlaces:
    """Opens places for one host, and has the host say why one did not open."""

    def __init__(self, host: DOMNode) -> None:
        self._host = host
        # What an editor is being started for, as a key that is held repeats.
        self._opening: set[tuple[Path, Path, int]] = set()

    def open(self, opener: PlaceOpener, root: Path, path: Path, line: int) -> None:
        """Open a line of a file, unless that is being done already."""
        place = root, path, line
        if place not in self._opening:
            self._opening.add(place)
            self._host.run_worker(
                partial(self._open, opener, place), exit_on_error=False
            )

    async def _open(self, opener: PlaceOpener, place: tuple[Path, Path, int]) -> None:
        worker, (_root, path, line) = get_current_worker(), place
        try:
            await asyncio.to_thread(opener, *place, lambda: not worker.is_cancelled)
        # Whatever went wrong, the map itself goes on.
        except Exception as exc:
            # Whoever asked has loaded it, and the dashboard's start has not.
            from ..codeflow.canvas import shown

            said = f"{path.as_posix()}:{line} did not open: {failure_text(exc)}"
            self._host.app.notify(
                # A file's name, or what an editor printed, can hold an escape.
                shown(one_line(said)),
                severity="error",
                timeout=PROBLEM_TIME,
                markup=False,
            )
        finally:
            self._opening.discard(place)

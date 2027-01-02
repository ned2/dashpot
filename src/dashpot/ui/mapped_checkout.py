"""A checkout as the Code Map's Peer Screen holds it, found when that is first shown.

Everything that the map needs is loaded with this module, so the dashboard loads it
on a pool thread and not at its start (ADR 0298).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from ..codeflow.channel import PlaceListener
from ..codeflow.git import checkout_git, checkout_of, project_checkouts
from ..codeflow.import_map import ImportMap
from ..codeflow.import_reader import ImportReader
from ..codeflow.imports import read_import_map
from ..codeflow.languages import language_of
from ..codeflow.model import CodeMapError
from ..codeflow.places import holding_checkout, shown_path
from ..codeflow.reader import LinkReader
from ..core.pydantic import build_deferred_models
from ..core.working_directory import current_directory
from ..repository.editor_launcher import PlaceOpener, configure_editor
from .code_map import CodeMapView

# The fewest seconds that a language server has for an answer, as ``dashpot map``
# gives it. The first in a large checkout takes longer than any Git command.
_ANSWER_TIME = 30


@dataclass(frozen=True, slots=True)
class MappedCheckout:
    """One checkout to map: its root, what reads it, and the way to an editor."""

    root: Path
    imports: ImportReader
    open_place: PlaceOpener
    open_reader: Callable[[Path], LinkReader]

    @property
    def name(self) -> str:
        """The name of its directory, on one line whatever is in it."""
        return shown_path(self.root.name)

    @property
    def path(self) -> str:
        """Where it is, on one line whatever is in that."""
        return shown_path(self.root)

    def view(self) -> CodeMapView:
        """The map of it, opening on every import."""
        return CodeMapView(self.root, self.imports, self.open_reader)

    def listener(self, receive: Callable[[Path, int], None]) -> PlaceListener:
        """What takes the places that are sent to the map of it, once opened."""
        return PlaceListener(self.root, receive)

    def holds(self, place: Path) -> bool:
        """Whether a directory is in this checkout, and in none inside it."""
        place = place.resolve()
        return place == self.root or self.root == holding_checkout(place, [self.root])

    def is_there(self) -> bool:
        """Whether it is still a checkout, which a Cleanup may have removed."""
        return _is_checkout(self.root)


def find_checkout(
    place: Path | None, environ: Mapping[str, str], timeout: float
) -> MappedCheckout:
    """The checkout that holds a directory, by default the working one.

    No program of the checkout's is run, and none of its imports is read yet. Each
    command, now and later, has ``timeout`` seconds, and each answer of a language
    server no fewer than it has in ``dashpot map``.
    """
    place = current_directory() if place is None else place
    if not place.is_dir():
        raise CodeMapError(f"{shown_path(place)} is gone")
    root = checkout_of(place, timeout)
    checkouts = project_checkouts(root, checkout_git(root, timeout))

    def read() -> ImportMap:
        if not _is_checkout(root):
            raise CodeMapError("the checkout is gone")
        return read_import_map(root, timeout=timeout)

    # The models loaded with this module, before two threads can share one.
    build_deferred_models()
    return MappedCheckout(
        root,
        ImportReader(read),
        configure_editor(environ, checkouts, timeout),
        lambda path: LinkReader(
            root, language_of(path), timeout=max(timeout, _ANSWER_TIME)
        ),
    )


def _is_checkout(root: Path) -> bool:
    return (root / ".git").exists()

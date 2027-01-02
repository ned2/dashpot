"""Keeps the Import Map of a checkout for as long as anything shows it.

Every import is read at once, so opening a directory or going back needs no new
read, and only a person's asking brings one.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from contextvars import copy_context

from ..core.commands import RunningCommands
from .import_map import ImportMap


class ImportReader:
    """Reads an Import Map for any thread that asks, and gives all the same one.

    ``read`` runs on the thread that asks. Closing stops the command it waits for,
    so that whoever closes a map does not wait for it.
    """

    def __init__(self, read: Callable[[], ImportMap]) -> None:
        # The last one read.
        self.found: ImportMap | None = None
        self._read = read
        self._reading = threading.Lock()
        self._commands = RunningCommands()

    def newer_than(self, known: ImportMap | None) -> ImportMap:
        """One read after the one known, by whoever asked for it first."""
        # The thread may be a shared one, whose later commands are not this one's.
        return copy_context().run(self._newer_than, known)

    def _newer_than(self, known: ImportMap | None) -> ImportMap:
        self._commands.adopt()
        with self._reading:
            if self.found is None or self.found is known:
                self.found = self._read()
            return self.found

    def close(self) -> None:
        """Stop what is being read, and read nothing more."""
        self._commands.interrupt()

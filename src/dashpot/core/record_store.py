"""One locked, atomic JSON record store beneath the hook and Work stores."""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
import time
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any

from .errors import DashpotError
from .file_locks import locked_path, prune_lock_file
from .state_paths import ensure_state_directory


class RecordKeyError(DashpotError):
    """A record key the store refuses because it could escape the directory."""


# A writer's temporary file lives for milliseconds between creation and
# rename; one this old was left behind by a crash and will never be renamed
# into place.
TEMPORARY_MAX_AGE_SECONDS = 3600.0


def replace_atomically(
    path: Path, content: str, *, temporary_prefix: str, durable: bool = False
) -> None:
    """Write ``content`` beside ``path`` and rename it into place, never partially.

    A ``durable`` write is flushed to disk before the rename and the rename
    itself is fsynced through the directory entry, so a crash never leaves
    ``path`` pointing at a partially persisted record; the temporary is
    named ``<temporary_prefix><random>`` in ``path``'s directory.
    """
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=temporary_prefix, dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(content)
            if durable:
                stream.flush()
                os.fsync(stream.fileno())
        os.replace(temporary, path)
        if durable:
            directory_descriptor = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_descriptor)
            finally:
                os.close(directory_descriptor)
    finally:
        if temporary.exists():
            temporary.unlink()


def list_records(directory: Path) -> list[Path]:
    """Every record file in a store's ``directory``, in path order; none where it is absent.

    An ``OSError`` says that the directory exists, or may, and its records
    cannot be reached, so a caller never takes them for none. ``Path.glob``
    swallows that error, and ``Path.is_dir`` raises for an inaccessible parent
    on some Python versions and answers false on others. A path the system
    cannot hold, or one below a file, names no directory, so its store is
    absent; a file at ``directory`` itself is an error.
    """
    try:
        names = sorted(name for name in os.listdir(directory) if name.endswith(".json"))
        if names:
            # Listing needs read permission alone, and reading what it lists
            # search permission too, which looking up the directory's own
            # ``.`` tests. ``Path`` would drop that component.
            os.stat(os.path.join(directory, "."))
    except (FileNotFoundError, ValueError):
        return []
    except NotADirectoryError:
        if not os.path.lexists(directory):
            return []
        raise
    return [directory / name for name in names]


def describe_unlistable(kind: str, directory: Path, exc: OSError) -> str:
    """Name a store whose records ``list_records`` could not reach, and why."""
    return f"Cannot list the {kind} at {directory}: {exc.strerror or exc}"


class LockedRecordStore:
    """Keep keyed JSON records in one directory, replaced atomically under a lock.

    Each key owns a ``<key>.json`` record and a ``.<key>.lock`` file; writers
    replace records durably via a same-directory temporary file, and sweeps
    reclaim locks that guard no record and temporaries a crash left behind.
    A store beneath a checkout's Project-local state directory names that
    ``checkout``, so its writers create the directory ignoring itself in Git;
    a store elsewhere, such as the machine-local hook store, names none.
    """

    def __init__(
        self,
        directory: Path,
        key_pattern: re.Pattern[str],
        key_error: str,
        *,
        checkout: Path | None = None,
    ) -> None:
        self.directory = directory
        self._key_pattern = key_pattern
        self._key_error = key_error
        self._checkout = checkout

    def record_path(self, key: str) -> Path:
        """The key's record path, refusing keys that could escape the store."""
        if not self._key_pattern.fullmatch(key):
            raise RecordKeyError(self._key_error)
        return self.directory / f"{key}.json"

    def lock_path(self, key: str) -> Path:
        """The lock file that serializes writers of the key's record."""
        return self.directory / f".{key}.lock"

    @contextmanager
    def locked(self, key: str, *, create: bool = True) -> Generator[bool]:
        """Hold the key's lock, yielding whether it is held.

        A writer creates the store directory when absent, and always holds
        the lock. A conditional change of a record that may exist (``create``
        false) never creates a directory: a store whose directory is gone,
        such as one beneath a Worktree a Cleanup removed, holds no record to
        change, so nothing is locked and the context yields false.
        """
        self.record_path(key)
        if create:
            if self._checkout is not None:
                ensure_state_directory(self._checkout)
            self.directory.mkdir(parents=True, exist_ok=True)
        with ExitStack() as stack:
            try:
                stack.enter_context(locked_path(self.lock_path(key)))
            except FileNotFoundError:
                if create:
                    raise
                held = False
            else:
                held = True
            yield held

    def replace(self, key: str, record: dict[str, Any]) -> None:
        """Replace the key's record atomically and durably."""
        replace_atomically(
            self.record_path(key),
            json.dumps(record, indent=2) + "\n",
            temporary_prefix=f".{key}.",
            durable=True,
        )

    def sweep(self) -> None:
        """Reclaim the store's leftovers without letting cleanup fail a scan.

        Runs stopped before their lock files were reclaimed leave orphaned
        locks behind; sweep those that guard nothing, and the temporary files
        a crashed writer never renamed into place.
        """
        # Looking for them fails too where the store cannot be listed.
        with contextlib.suppress(OSError):
            for key in self.orphaned_locks():
                with contextlib.suppress(OSError):
                    self.prune_lock(key)
        with contextlib.suppress(OSError):
            self.sweep_temporaries()

    def prune_lock(self, key: str) -> bool:
        """Delete the key's lock file once no record remains behind it."""
        return prune_lock_file(self.lock_path(key), self.record_path(key))

    def orphaned_locks(self) -> list[str]:
        """Keys of lock files in this store that guard no record."""
        if not self.directory.is_dir():
            return []
        orphaned: list[str] = []
        for path in sorted(self.directory.glob(".*.lock")):
            key = path.name[1 : -len(".lock")]
            if not self._key_pattern.fullmatch(key):
                continue
            if not self.record_path(key).exists():
                orphaned.append(key)
        return orphaned

    def sweep_temporaries(self, max_age: float = TEMPORARY_MAX_AGE_SECONDS) -> int:
        """Remove crash-leftover temporaries no writer will rename into place.

        A live writer's temporary is younger than ``max_age``; a lock file, a
        record, or a name no key of this store could have produced is not a
        temporary and is left alone. Returns how many files were removed.
        """
        if not self.directory.is_dir():
            return 0
        removed = 0
        now = time.time()
        for path in sorted(self.directory.glob(".*")):
            # A record's ``.json`` suffix can never be a mkstemp suffix, so a
            # record for a leading-dot key is never mistaken for a temporary.
            if (
                path.name.endswith(".lock")
                or path.name.endswith(".json")
                or not path.is_file()
            ):
                continue
            # ``mkstemp(prefix=f".{key}.")`` names are ``.<key>.<random>``.
            key, separator, _suffix = path.name[1:].rpartition(".")
            if not separator or not self._key_pattern.fullmatch(key):
                continue
            with contextlib.suppress(OSError):
                if now - path.stat().st_mtime >= max_age:
                    path.unlink()
                    removed += 1
        return removed

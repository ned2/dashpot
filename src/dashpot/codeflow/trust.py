"""Keep a person's answer on whether a Repository's own code may run, outside the Repository.

An answer is for one Git Repository and all its Worktrees. What tells one from
another is its shared Git directory: where it is, and that it is the same
directory as when the answer was given, since another Repository can be made at
the same path later. Whatever cannot be told counts as no trust
([ADR 0297](../../../docs/adr/0297-trust-a-repository-before-running-its-own-programs.md)).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from ..core.errors import DashpotError
from ..core.git import Git, GitError
from ..core.pydantic import (
    FrozenMapping,
    NonEmptyString,
    PersistedRecord,
    Rfc3339Timestamp,
    describe_validation_error,
)
from ..core.record_store import LockedRecordStore, list_records
from ..core.state_paths import machine_state_directory
from ..core.timestamps import utc_now
from ..core.worktree_paths import worktree_paths, worktree_root

VERSION = 1
_KEY = re.compile(r"[0-9a-f]{64}")


class TrustError(DashpotError):
    """An answer on trust that could not be kept, read or taken back."""


class TrustRecord(PersistedRecord):
    """One answer, and what the Repository it is for looked like then."""

    version: Literal[1]
    git_directory: NonEmptyString
    inode: int
    # Each entry directly in the Git directory, by its inode and when it last
    # changed. A Repository keeps some of them for good, and one made later has
    # none, even where its directory is given the same inode again.
    entries: FrozenMapping[str, str]
    # The checkout the answer was given in, which Git does not always record.
    checkout: NonEmptyString
    is_trusted: bool
    answered_at: Rfc3339Timestamp


@dataclass(frozen=True, slots=True)
class Trust:
    """Whether a Repository's own code may run, and why not where it may not."""

    is_given: bool
    # Empty where trust is given.
    reason: str = ""
    # Whether a person has given no answer yet, and so may be asked for one.
    is_open: bool = False


@dataclass(frozen=True, slots=True)
class KeptAnswer:
    """One answer in the store, which may be one that cannot be read."""

    path: Path
    record: TrustRecord | None
    # Why the record cannot be read.
    problem: str = ""


TRUSTED = Trust(is_given=True)


def trust_directory() -> Path:
    """Where a person's answers are kept on this machine."""
    return machine_state_directory() / "trust"


def trust_of(checkout: Path, git: Git) -> Trust:
    """Whether the code of a checkout's Repository may run. Writes nothing."""
    try:
        directory = _git_directory(checkout, git)
        kept = _read(_store().record_path(_key(directory)))
        if kept is None:
            return Trust(False, "no one has said that it is trusted", is_open=True)
        if kept.record is None:
            return Trust(False, f"the answer on trusting it {kept.problem}")
        record = kept.record
        if not _is_same(record, directory):
            return Trust(
                False,
                "another Repository was there when the answer on trusting it was given",
                is_open=True,
            )
        if not record.is_trusted:
            return Trust(False, "you said not to trust it")
        if not _is_checkout(checkout, record.checkout, directory, git):
            return Trust(
                False, f"Git does not list {checkout} as a Worktree of {directory}"
            )
    except (OSError, ValueError, DashpotError) as exc:
        return Trust(False, f"whether it is trusted cannot be told: {exc}")
    return TRUSTED


def keep_answer(checkout: Path, git: Git, *, is_trusted: bool) -> Path:
    """Keep an answer for a checkout's Repository, and return its Git directory."""
    store = _store()
    try:
        directory = _git_directory(checkout, git)
        key = _key(directory)
        record = TrustRecord(
            version=VERSION,
            git_directory=str(directory),
            inode=directory.stat().st_ino,
            entries=_entries(directory),
            checkout=str(worktree_root(checkout, git)),
            is_trusted=is_trusted,
            answered_at=utc_now(),
        )
        if not _is_checkout(checkout, None, directory, git):
            raise TrustError(
                f"Git does not list {checkout} as a Worktree of {directory}, so an "
                "answer for it would be one for another checkout's Repository"
            )
        with store.locked(key):
            kept = _read(store.record_path(key))
            if kept is not None and kept.record is None:
                raise TrustError(
                    f"the answer already at {kept.path} {kept.problem}; take it back "
                    "first with `dashpot trust remove`"
                )
            store.replace(key, record.model_dump(mode="json"))
    except (OSError, ValueError) as exc:
        raise TrustError(f"cannot keep the answer: {exc}") from exc
    return directory


def take_back(path: Path, git: Git) -> Path | None:
    """Forget the answer for the Repository at a path; ``None`` if there is none.

    ``path`` is in one of its checkouts, or is the checkout the answer was given
    in, which may be gone. Returns what the answer was for.
    """
    store = _store()
    try:
        key = _key_at(path, git)
        if key is None:
            return None
        with store.locked(key, create=False) as is_held:
            kept = _read(store.record_path(key)) if is_held else None
            if kept is None:
                return None
            kept.path.unlink()
        store.prune_lock(key)
    except (OSError, ValueError) as exc:
        raise TrustError(f"cannot take the answer back: {exc}") from exc
    return Path(kept.record.git_directory) if kept.record else kept.path


def _key_at(path: Path, git: Git) -> str | None:
    """Which answer is meant by a path: that of a Git directory, or of a checkout."""
    store = _store()
    if store.record_path(_key(path)).exists():
        return _key(path)
    # The checkout of an answer can be gone. Git would then find the Repository
    # around it, if any, and another can have been made in its place.
    found = {
        one.record.git_directory: one.path.stem
        for one in kept_answers()
        if one.record and one.record.checkout == str(path)
        if not os.path.lexists(path / ".git")
    }
    if path.exists():
        try:
            directory = _git_directory(path, git)
        except GitError:
            if not found:
                raise
        else:
            if store.record_path(_key(directory)).exists():
                found[str(directory)] = _key(directory)
    if len(found) > 1:
        raise TrustError(
            f"{path} can mean {' or '.join(sorted(found))}; name one of those"
        )
    return next(iter(found.values()), None)


def kept_answers() -> Iterator[KeptAnswer]:
    """Every answer there is, in no order of meaning. Writes nothing."""
    try:
        for path in list_records(trust_directory()):
            if (found := _read(path)) is not None:
                yield found
    except OSError as exc:
        raise TrustError(f"cannot list the answers: {exc}") from exc


def _store() -> LockedRecordStore:
    return LockedRecordStore(trust_directory(), _KEY, "no such answer on trust")


def _key(directory: Path) -> str:
    return hashlib.sha256(os.fsencode(directory)).hexdigest()


def _git_directory(checkout: Path, git: Git) -> Path:
    """The Git directory that every Worktree of a checkout's Repository shares."""
    asked = ("rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(git.at(checkout).text(*asked)).resolve(strict=True)


def _entries(directory: Path) -> dict[str, str]:
    """What is directly in a directory, each by its inode and its last change.

    No program can set the time a file was last changed, as it can the time it
    was written.
    """
    found: dict[str, str] = {}
    with os.scandir(directory) as entries:
        for entry in entries:
            try:
                status = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                # Git makes and removes its lock files at any time.
                continue
            found[entry.name] = f"{status.st_ino}:{status.st_ctime_ns}"
    return found


def _is_same(record: TrustRecord, directory: Path) -> bool:
    """Whether a Git directory is the very one that an answer was given for."""
    return (
        record.git_directory == str(directory)
        and record.inode == directory.stat().st_ino
        and not record.entries.items().isdisjoint(_entries(directory).items())
    )


def _is_checkout(
    checkout: Path, given_in: str | None, directory: Path, git: Git
) -> bool:
    """Whether a Repository knows a checkout for its own.

    Any directory can have a ``.git`` file that names another Repository's Git
    directory, so Git is asked from there. It does not know the checkout of a
    Git directory kept apart by ``--separate-git-dir`` and lists the directory
    itself, and then the checkout is the one the answer was given in.
    """
    root = worktree_root(checkout, git)
    listed = worktree_paths(git.at(directory).worktree_records())
    if root in listed:
        return True
    return directory in listed and given_in in (None, str(root))


def _read(path: Path) -> KeptAnswer | None:
    """A kept answer, or ``None`` where there is none."""
    try:
        raw = json.loads(path.read_bytes())
        version = raw.get("version") if isinstance(raw, dict) else None
        if isinstance(version, int) and version > VERSION:
            return KeptAnswer(path, None, "was written by a newer Dashpot")
        return KeptAnswer(path, TrustRecord.model_validate(raw))
    except FileNotFoundError:
        return None
    except ValidationError as exc:
        problem = describe_validation_error(exc)
    except (OSError, ValueError, RecursionError) as exc:
        problem = str(exc)
    return KeptAnswer(path, None, f"cannot be read: {problem}")

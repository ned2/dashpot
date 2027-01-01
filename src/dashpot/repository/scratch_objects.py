"""Keep the objects a comparison merge writes out of the Repository.

``git merge-tree --write-tree`` writes the merge's result as objects. Dashpot
only compares the result, and observation writes nothing to the Repository, so
Git is given a temporary directory to write to and the Repository's own object
directory to read from
([ADR 0285](../../../docs/adr/0285-write-a-comparison-merges-objects-to-a-temporary-directory.md)).
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path

from ..core.git import git_directory

_PREFIX = "dashpot-merge-"
# The system's temporary locations, as ``tempfile`` lists them, but without its
# last resort: the current directory, which is most often a checkout.
_NAMED_BY = ("TMPDIR", "TEMP", "TMP")
_LOCATIONS = ("/tmp", "/var/tmp", "/usr/tmp")


@contextmanager
def scratch_objects(common_dir: Path) -> Generator[Mapping[str, str]]:
    """Git's environment for a command whose new objects are thrown away.

    Git reads the Repository's objects through it as before. The directory is
    gone when the block ends, however it ends. Raises ``OSError`` where no
    temporary directory can be made outside the Repository of ``common_dir``.
    """
    with _temporary_directory(common_dir) as directory:
        yield {
            "GIT_OBJECT_DIRECTORY": directory,
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": quoted_alternate(
                common_dir.absolute() / "objects"
            ),
        }


def quoted_alternate(path: Path) -> str:
    """One entry of ``GIT_ALTERNATE_OBJECT_DIRECTORIES``, quoted as Git reads it.

    The variable separates its entries with ``:``. Git takes an entry that
    starts with a double quote as a C-style string, in which only ``"`` and
    the backslash are special, and a newline may stand as it is.
    """
    escaped = str(path).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _temporary_directory(common_dir: Path) -> tempfile.TemporaryDirectory[str]:
    refused: list[str] = []
    named = [os.environ.get(name, "") for name in _NAMED_BY]
    for location in dict.fromkeys((*named, *_LOCATIONS)):
        if not os.path.isabs(location):
            continue
        if _in_repository(Path(location), common_dir):
            refused.append(f"{location} is inside the Repository")
            continue
        try:
            return tempfile.TemporaryDirectory(
                prefix=_PREFIX, dir=location, ignore_cleanup_errors=True
            )
        except OSError as exc:
            refused.append(f"{location}: {exc.strerror or exc}")
    raise OSError(
        f"no temporary directory for a comparison merge: {'; '.join(refused)}"
    )


def _in_repository(location: Path, common_dir: Path) -> bool:
    """Whether a location is in the Git directory, or a checkout whose ``.git`` leads to it."""
    common = common_dir.resolve()
    place = location.resolve()
    for directory in (place, *place.parents):
        if directory == common:
            return True
        try:
            own = git_directory(directory)
        except (OSError, ValueError):
            # A ``.git`` that cannot be read says nothing of this Repository.
            continue
        # A linked Worktree's own Git directory is inside the common one.
        if own is not None and own.resolve().is_relative_to(common):
            return True
    return False

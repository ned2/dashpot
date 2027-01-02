"""Tell which checkout a path is of, by files alone, and keep their programs off ``PATH``.

Git is a program too, and a checkout can hold one by that name. So what says
which checkouts there are, before any program has run, cannot be Git.
"""

from __future__ import annotations

import os
from collections.abc import Collection, Iterable, Iterator
from contextlib import suppress
from pathlib import Path

from ..core.git import git_directory
from ..core.working_directory import current_directory
from .language import Language

# As many links as Linux follows on the way to one file.
_MOST_LINKS = 40


def shown_path(path: Path | str) -> str:
    """A path on one line, whatever is in its name."""
    return "".join(one if one.isprintable() else ascii(one)[1:-1] for one in str(path))


def checkouts_around(place: Path) -> list[Path]:
    """Each checkout that a place is in, and every other Worktree of their Repositories.

    The innermost is first. A home directory is the person's, also where they keep
    it in Git, unless the place is in no checkout inside it.
    """
    found: dict[Path, None] = {}
    for one in filter(_is_checkout, (place, *place.parents)):
        found |= dict.fromkeys((one, *_worktrees(one)))
    return without_home(found)


def without_home(checkouts: Iterable[Path]) -> list[Path]:
    """Some checkouts without the person's home directory, unless it is the first."""
    first, *others = [*checkouts] or [None]
    home = os.path.expanduser("~")
    # One that is not known is given back as it was, and is no directory.
    known = Path(os.path.realpath(home)) if os.path.isabs(home) else None
    return [one for one in (first, *others) if one and (one == first or one != known)]


def holding_checkout(path: Path, checkouts: Iterable[Path]) -> Path | None:
    """The innermost checkout that a path is in, if it is in one of these.

    That can be one inside them that Git does not tell of, as a submodule is of
    a Repository of its own.
    """
    around = [one for one in checkouts if path.is_relative_to(one)]
    if not around:
        return None
    known = max(around, key=lambda one: len(one.parts))
    # A link is where it is, whatever it leads to.
    places = path.parents if path.is_symlink() else (path, *path.parents)
    return next(one for one in places if one == known or _is_checkout(one))


def owners_of(
    path: Path, root: Path, checkouts: Collection[Path], languages: Iterable[Language]
) -> dict[Path, None]:
    """The checkouts that a path, or a link on the way to it, is of.

    A link inside a checkout is the checkout's too, wherever it leads.
    """
    owners: dict[Path, None] = {}
    for step in trail(path):
        found = [holding_checkout(step, checkouts)]
        if found == [None]:
            found = [one.owner_of(step, root, checkouts) for one in languages]
        for owner in filter(None, found):
            # Git knows no checkout at a directory that only holds the Repository
            # and its Worktrees, so nothing could be said of that one.
            owners[root if _only_holds(owner, root) else owner] = None
    return owners


def search_path(
    root: Path,
    checkouts: Collection[Path],
    languages: Collection[Language],
    allowed: Collection[Path] = (),
) -> str:
    """``PATH`` without the places that are a checkout's, but for those ``allowed``.

    Each place is made absolute, since a program started in the checkout would
    take any other for one of the checkout's. One with a ``git`` that leads into
    a checkout is left out too.
    """
    kept: list[str] = []
    for entry in os.get_exec_path():
        place = Path(entry) if os.path.isabs(entry) else current_directory() / entry
        if os.pathsep in str(place):
            # The working directory can have one in its name, and would be two.
            continue
        if owners_of(place / "git", root, checkouts, languages).keys() <= set(allowed):
            kept.append(str(place))
    # An empty one would stand for the directory a program is started in.
    return os.pathsep.join(kept) or os.devnull


def trail(path: Path) -> Iterator[Path]:
    """Each link followed on the way to a file, and the file itself."""
    here = Path("/")
    ahead = list(reversed(path.parts[1:]))
    links = 0
    while ahead and links < _MOST_LINKS:
        part = ahead.pop()
        if part == "..":
            here = here.parent
            continue
        step = here / part
        if step.is_symlink():
            links += 1
            yield step
            target = step.readlink()
            if target.is_absolute():
                here = Path("/")
            ahead += reversed(target.parts[target.is_absolute() :])
        else:
            here = step
    yield Path(os.path.realpath(path))


def _is_checkout(path: Path) -> bool:
    """Whether Git would take a directory for a checkout, or stop at it.

    It passes over a ``.git`` directory that is no Repository.
    """
    named = path / ".git"
    return os.path.lexists(named / "HEAD" if named.is_dir() else named)


def _only_holds(path: Path, root: Path) -> bool:
    """Whether a directory is the one around a checkout's shared Git directory."""
    return path != root and path == _holder(_shared_directory(root))


def _holder(shared: Path | None) -> Path | None:
    """The directory that a Git directory is in, where it is of that Repository.

    It is the main checkout, or holds a bare Repository that its ``.git`` names.
    """
    if shared is None or _shared_directory(shared.parent) != shared:
        return None
    return shared.parent


def _shared_directory(checkout: Path) -> Path | None:
    """The Git directory that all Worktrees of a checkout's Repository share."""
    try:
        own = git_directory(checkout)
        if own is None:
            return None
        common = own / "commondir"
        shared = own / common.read_text().strip() if common.exists() else own
        return shared.resolve()
    except (OSError, ValueError):
        return None


def _worktrees(checkout: Path) -> Iterator[Path]:
    """Every Worktree that a checkout's Repository has a record of."""
    shared = _shared_directory(checkout)
    if shared is None:
        return
    if (holder := _holder(shared)) is not None:
        yield holder
    for record in sorted(shared.glob("worktrees/*/gitdir")):
        with suppress(OSError, ValueError):
            yield (record.parent / record.read_text().strip()).resolve().parent

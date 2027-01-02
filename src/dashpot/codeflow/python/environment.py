"""Tell which checkout a Python environment kept outside it was made for."""

from __future__ import annotations

import os
from collections.abc import Collection, Iterator
from pathlib import Path
from urllib.parse import unquote, urlsplit

from pydantic import ConfigDict

from ...core.pydantic import PublishedModel
from ..places import holding_checkout


class DirectUrl(PublishedModel):
    """What an installer records of where a package came from, as PyPA specifies it."""

    model_config = ConfigDict(extra="ignore")

    url: str


def environment_owner(
    program: Path, root: Path, checkouts: Collection[Path]
) -> Path | None:
    """The checkout whose environment a program is in, if the environment shows it.

    uv says by a variable where the environment of the checkout in use is. Any
    other tells of a checkout only by what it has installed from there, as it has
    the project itself unless that is not a package. One that shows neither is
    taken for the person's own.
    """
    environment = program.parent.parent
    if not any((environment / one).exists() for one in ("pyvenv.cfg", "conda-meta")):
        return None
    given = os.environ.get("UV_PROJECT_ENVIRONMENT")
    if given and (root / given).resolve() == environment.resolve():
        return root
    owners = (
        holding_checkout(path, checkouts) for path in _installed_from(environment)
    )
    return next(filter(None, owners), None)


def _installed_from(environment: Path) -> Iterator[Path]:
    """Each directory that an environment says something was installed from."""
    for packages in environment.glob("lib*/python*/site-packages"):
        for record in packages.glob("*.dist-info/direct_url.json"):
            try:
                url = urlsplit(DirectUrl.model_validate_json(record.read_bytes()).url)
            except (OSError, ValueError):
                continue
            if url.scheme == "file":
                yield from _resolved(unquote(url.path))
        for listed in packages.glob("*.pth"):
            try:
                lines = listed.read_text(errors="replace").splitlines()
            except OSError:
                continue
            # A line that is no path is code, as ``import`` starts.
            for line in lines:
                if line.startswith("/"):
                    yield from _resolved(line)


def _resolved(path: str) -> Iterator[Path]:
    """Where a path leads, or nothing where it can be no path."""
    try:
        yield Path(path).resolve()
    except (OSError, ValueError):
        return

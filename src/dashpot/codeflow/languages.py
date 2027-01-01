"""The languages the Code Map can read: the one shared module that names them."""

from __future__ import annotations

from pathlib import Path

from .language import Language
from .model import CodeMapError
from .python.language import Python

LANGUAGES: tuple[Language, ...] = (Python(),)


def language_of(path: Path) -> Language:
    """The language of a file, by the end of its name."""
    for one in LANGUAGES:
        if path.suffix in one.suffixes:
            return one
    known = ", ".join(f"{one.name} ({', '.join(one.suffixes)})" for one in LANGUAGES)
    raise CodeMapError(
        f"the Code Map cannot read {path.as_posix()} yet; it reads {known}"
    )

"""Expand a path a person gave, refusing one that cannot be resolved by its name."""

from __future__ import annotations

from pathlib import Path

from .errors import DashpotError, failure_text


class GivenPathError(DashpotError):
    """A path from an option, a variable or a setting that cannot be resolved."""


def expand_given_path(
    given: str | Path, named: str, *, error: type[DashpotError] = GivenPathError
) -> Path:
    """Expand a leading ``~``, or refuse the path on one line as an ``error``.

    ``named`` says which option, variable or setting gave it. What refuses it
    is a user with no home directory, such as one that does not exist, or a
    name no lookup accepts.
    """
    try:
        return Path(given).expanduser()
    except (RuntimeError, ValueError) as exc:
        raise _refusal(given, named, exc, error) from exc


def resolve_given_path(
    given: str | Path,
    named: str,
    *,
    base: Path | None = None,
    error: type[DashpotError] = GivenPathError,
) -> Path:
    """The real path of a path given from outside, or a refusal as ``expand_given_path``'s.

    A relative path is taken from ``base``, else from the working directory.
    A path no system call accepts, such as one holding a NUL, is refused too.
    """
    path = expand_given_path(given, named, error=error)
    try:
        return (path if base is None else base / path).resolve()
    except (OSError, ValueError) as exc:
        raise _refusal(given, named, exc, error) from exc


def _refusal(
    given: str | Path, named: str, exc: Exception, error: type[DashpotError]
) -> DashpotError:
    # ``repr`` escapes what a terminal would act on or not show.
    return error(f"{named} {str(given)!r} cannot be resolved: {failure_text(exc)}")

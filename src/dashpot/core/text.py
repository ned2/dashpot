"""Word the English a person reads, so every surface agrees on it."""

from __future__ import annotations


def counted(count: int, noun: str, *, thousands: bool = False) -> str:
    """``1 commit`` or ``3 commits``: a count with its noun agreeing.

    ``thousands`` separates the count's thousands, ``3,000 commits``, where a
    count can run that high.
    """
    number = f"{count:,}" if thousands else str(count)
    return f"{number} {noun}" if count == 1 else f"{number} {noun}s"

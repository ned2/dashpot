"""Read the strip under a Code Map as a person does: each key and its value."""

from __future__ import annotations

from dashpot.ui.map_strip import MapStrip


def strip_rows(strip: MapStrip) -> list[str]:
    """The rows of the strip as they are on the screen."""
    return [strip.render_line(row).text for row in range(strip.size.height)]


def strip_values(strip: MapStrip) -> dict[str, str]:
    """The value of each key, and under ``"all"`` the one value of a narrow strip."""
    width = strip.size.width
    # Where the right block starts, as the widths in #1093 give it.
    block = 40 if width >= 100 else 36
    has_keys = width >= 76 and strip.size.height == 3
    at = width - 1 - (block if has_keys else 28)
    found: dict[str, str] = {}
    rows = strip_rows(strip)
    for number, row in enumerate(rows):
        is_last = number == len(rows) - 1
        left = row[:at] if has_keys or is_last else row
        found[left[1:14].strip()] = left[14:].strip()
        if has_keys:
            found[row[at : at + 10].strip()] = row[at + 10 :].strip()
        elif is_last:
            found["all"] = row[at:].strip()
    return found

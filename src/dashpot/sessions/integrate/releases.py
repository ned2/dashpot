"""Ask the harness on PATH for its release, and compare it with the last verified one.

``integrate`` and ``--status`` name the release they find, so that a person on
another one than Dashpot was last verified on is told. A newer one is expected
to work (ADR 0245). Nothing is refused for it here: OpenCode's plugin alone
refuses a release, v1 (ADR 0090).
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable, Container, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ...core.commands import CommandError, run_command
from ...core.harness_names import ACCEPTED_RELEASES, HARNESS_DISPLAY, Harness

VERSION_TIMEOUT_SECONDS = 5.0
# Output that names no release is quoted, but could be of any length.
QUOTED_WIDTH = 80

# Claude Code's changelog says that this release added ``Interrupt``. Measured
# at 2.1.317, a release that does not know the event opens a Settings Warning
# at each interactive start, and no hook runs until it is answered
# (ADR 0162, docs/spikes/claude-code-cut-short-turns-spike.md).
CLAUDE_CODE_INTERRUPT_RELEASE = "2.1.335"

_PROGRAMS: Mapping[Harness, str] = {
    "codex": "codex",
    "claude-code": "claude",
    "opencode": "opencode",
}

# Set for one harness's ``--version`` alone. ``codex --version`` creates helper
# links in the directory ``CODEX_HOME`` names, and ``~/.codex`` itself when it
# is missing. A path below a file can never be created, so Codex 0.180.0 warns
# on stderr, writes nothing, and answers (ADR 0243).
_PROBE_VARIABLES: Mapping[Harness, Mapping[str, str]] = {
    "codex": {"CODEX_HOME": f"{os.devnull}/codex-home"},
}

# One release, as every supported harness numbers its own.
RELEASE_PATTERN = r"(?P<release>[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}(?:-[0-9A-Za-z.-]+)?)"
# What each harness that reads its hooks from a hooks file prints. OpenCode's
# forms are its plugin's to read.
_REPORTED: Mapping[Harness, re.Pattern[str]] = {
    "codex": re.compile(rf"codex-cli {RELEASE_PATTERN}"),
    "claude-code": re.compile(rf"{RELEASE_PATTERN} \(Claude Code\)"),
}
# Ends the line of a release found on PATH, which only a new session would run.
RUNNING_ELSEWHERE = "; a running session may use another"


@dataclass(frozen=True, slots=True)
class VersionUnreadable:
    """A harness is on PATH but did not say its version."""

    reason: str


# Asks a harness on PATH for its version: what it printed, or ``None`` when
# PATH has no such harness.
VersionProbe = Callable[[Harness], str | VersionUnreadable | None]


def harness_version(harness: Harness) -> str | VersionUnreadable | None:
    """What ``--version`` of the harness on PATH prints; ``None`` when there is none.

    It never raises for what the harness does. Codex is asked with a
    ``CODEX_HOME`` that cannot exist, so that asking writes nothing in the
    person's own; a Codex that refuses to answer so is unreadable, and is not
    asked again with the real one.
    """
    program = _PROGRAMS[harness]
    found = shutil.which(program)
    if found is None:
        return None
    try:
        result = run_command(
            [found, "--version"],
            # Where the command runs, since a version manager's shim may choose
            # the release by directory.
            Path(),
            VERSION_TIMEOUT_SECONDS,
            environment=_PROBE_VARIABLES.get(harness),
            non_interactive=True,
        )
    except (CommandError, OSError) as exc:
        return VersionUnreadable(str(exc))
    if result.returncode != 0:
        return VersionUnreadable(
            f"'{program} --version' exited with status {result.returncode}"
        )
    return result.stdout.strip() or VersionUnreadable(
        f"'{program} --version' printed nothing"
    )


def release_status(
    harness: Harness,
    reported: str | VersionUnreadable | None,
    registered: Container[str],
) -> list[str]:
    """Name the release a hooks-file harness reported, and how it compares.

    One line, and one more to warn of a Claude Code that does not know the
    ``Interrupt`` event, when that is among the ``registered`` events: only
    then does it open a Settings Warning.
    """
    display = HARNESS_DISPLAY[harness]
    label = f"{display} release on PATH"
    if reported is None:
        return [f"{label}: none found"]
    if isinstance(reported, VersionUnreadable):
        return [f"{label}: unreadable: {reported.reason}"]
    match = _REPORTED[harness].fullmatch(reported)
    if match is None:
        printed = " ".join(reported.split())
        if len(printed) > QUOTED_WIDTH:
            printed = f"{printed[: QUOTED_WIDTH - 1]}…"
        return [
            f"{label}: unreadable: '{_PROGRAMS[harness]} --version' printed {printed!r}"
        ]
    release = str(match.group("release"))
    messages = [f"{release_line(label, harness, release)}{RUNNING_ELSEWHERE}"]
    if (
        harness == "claude-code"
        and "Interrupt" in registered
        and _compared(release, CLAUDE_CODE_INTERRUPT_RELEASE) == "older"
    ):
        messages.append(
            f"warning: Claude Code {release} does not know the Interrupt event "
            f"Dashpot registered, which {CLAUDE_CODE_INTERRUPT_RELEASE} added: each "
            "interactive start opens a Settings Warning, and no hook runs until it "
            "is answered; update Claude Code"
        )
    return messages


def release_line(label: str, harness: Harness, release: str) -> str:
    """Name one release, and how it compares with the harness's last verified one."""
    verified = ACCEPTED_RELEASES[harness]
    standing = {
        "same": "the last verified release",
        "newer": f"newer than the last verified release, {verified}",
        "older": f"older than the last verified release, {verified}",
    }[_compared(release, verified)]
    return f"{label}: {release}, {standing}"


def _compared(release: str, other: str) -> Literal["older", "same", "newer"]:
    """How a release stands to another that is no pre-release."""
    ours, theirs = _order(release), _order(other)
    if ours == theirs:
        return "same"
    return "older" if ours < theirs else "newer"


def _order(release: str) -> tuple[tuple[int, ...], bool]:
    """What orders releases, a pre-release just before the release it leads to."""
    numbers, _, prerelease = release.partition("-")
    return tuple(int(number) for number in numbers.split(".")), not prerelease

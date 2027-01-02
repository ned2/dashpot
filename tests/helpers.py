"""Typed conveniences shared by the test modules.

Observation results are honestly optional in the read model; a test that has
arranged for a value to exist says so through these helpers instead of
dereferencing an ``Optional``.
"""

from __future__ import annotations

import asyncio
import copy
import json
import math
import os
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel
from rich.color import Color
from rich.style import Style

from dashpot.core.harness_names import ACCEPTED_RELEASES, Harness
from dashpot.core.issue_profile import IssueProfile, conform_issue
from dashpot.core.model import ProjectObservation, ProjectSnapshot
from dashpot.sessions.processes import (
    ProcessAbsent,
    ProcessIdentity,
    ProcessLookup,
    ProcessObservation,
    ProcessPresent,
    ProcessUnobservable,
)
from dashpot.sessions.working_directories import (
    ProcessDirectory,
    ProcessScan,
    ScanGap,
    WorkingDirectories,
)
from dashpot.ui.information_screen import InformationScreen

_CONFORMANCE_FIXTURES = Path(__file__).parents[1] / "conformance" / "issue" / "fixtures"
_GITHUB_FIXTURE: dict[str, Any] = json.loads(
    (_CONFORMANCE_FIXTURES / "github.json").read_text()
)


def accepted_version(harness: Harness) -> str:
    """What ``--version`` of a harness prints at its last verified release."""
    release = ACCEPTED_RELEASES[harness]
    return {
        "codex": f"codex-cli {release}",
        "claude-code": f"{release} (Claude Code)",
        "opencode": f"opencode v{release}",
    }[harness]


async def wait_until(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    """Poll inside the running event loop until ``predicate`` holds.

    The deadline bounds a predicate that never holds; it is not a budget a
    passing test spends, since polling returns as soon as the predicate
    holds, and no test waits it out on purpose. It is generous because a
    frame is not: with the suite's workers oversubscribing a machine's cores,
    a single ``pilot.pause()`` can take longer than a second, and a correct
    app must not miss the deadline by a frame. A failing wait still reports
    within seconds.
    """
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError("condition was not met before timeout")
        await asyncio.sleep(0.01)


class FrameDriver(Protocol):
    """A driver that advances a running Textual app by a frame, as ``Pilot`` does."""

    async def pause(self) -> None: ...


async def settled[T](
    pilot: FrameDriver, read: Callable[[], T], what: str, *, frames: int = 20
) -> T:
    """Drive the app frame by frame until ``read`` holds, and return the reading.

    A proxy such as a breakpoint class, a pane's cap or a landed observation
    becomes true a frame or more before the layout it stands for, so geometry
    read the moment a ``wait_until`` on the proxy returns may not be laid out
    yet. This drives the app one frame at a time with ``pilot.pause()``, which
    lays out whatever is pending, and returns the reading once it has held
    for two frames in a row: under load, a widget's idle work, such as a
    table measuring its columns, can miss a frame. Wait on the proxy first,
    so that the change has begun, since an untouched reading holds at once.
    ``frames`` bounds the wait, so layout that never converges fails naming
    ``what`` rather than hanging a worker.

    Settle geometry, which converges on its layout. A widget that recomposes,
    such as the Footer, passes through an empty interim state that can last
    as long; wait on what it should show instead.
    """
    previous, held = read(), 0
    for _ in range(frames):
        await pilot.pause()
        current = read()
        held = held + 1 if current == previous else 0
        if held == 2:
            return current
        previous = current
    raise AssertionError(
        f"{what} did not settle within {frames} frames; last read {previous!r}"
    )


def reread[T](read: Callable[[], T]) -> T:
    """Read state again that an earlier assertion checked and has since changed.

    ty keeps what ``assert table.loading`` proved through every wait that
    follows, so it takes a later ``assert not table.loading`` to be
    impossible and leaves the rest of the test unchecked. It does not carry
    that proof into ``reread(lambda: table.loading)``.
    """
    return read()


def required[T](value: T | None) -> T:
    """Fail the test rather than dereference an absent value."""
    assert value is not None
    return value


def contrast(style: Style) -> float:
    """The WCAG contrast ratio of a style's two colours, whichever is on top."""

    def luminance(color: Color | None) -> float:
        assert color is not None and color.triplet is not None
        red, green, blue = (
            part / 12.92 if part <= 0.04045 else math.pow((part + 0.055) / 1.055, 2.4)
            for part in color.triplet.normalized
        )
        return 0.2126 * red + 0.7152 * green + 0.0722 * blue

    darker, lighter = sorted((luminance(style.color), luminance(style.bgcolor)))
    return (lighter + 0.05) / (darker + 0.05)


def snapshot_of(project: ProjectObservation | None) -> ProjectSnapshot:
    """A Project's observed snapshot, which the test expects to exist."""
    return required(required(project).snapshot)


def semantic_projection(issue: IssueProfile) -> dict[str, Any]:
    """Project the source-neutral facts the conformance contract compares."""
    return issue.model_dump(mode="json", by_alias=True, exclude={"origin", "location"})


def semantically_equivalent(left: IssueProfile, right: IssueProfile) -> bool:
    """Compare complete Issues after excluding provenance and location."""
    return semantic_projection(left) == semantic_projection(right)


def issue_payload(**overrides: object) -> dict[str, Any]:
    """Build a complete Issue wire payload from the conformance fixture."""
    payload = copy.deepcopy(_GITHUB_FIXTURE)
    payload.update(overrides)
    return payload


def make_issue(**overrides: object) -> IssueProfile:
    """Build a complete Issue Profile from the conformance fixture with overrides.

    Overrides use the wire's camelCase keys, exactly as a fixture document
    would spell them; the result is validated like any adapter's output.
    """
    return conform_issue(issue_payload(**overrides))


def jsonable(value: BaseModel) -> dict[str, Any]:
    """The wire document of a published model, exactly as ``--json`` prints it."""
    return value.model_dump(mode="json", by_alias=True)


def _event_log_files(event_log: Path) -> list[Path]:
    return sorted(event_log.glob("*.jsonl")) if event_log.is_dir() else [event_log]


def written_events(event_log: Path, name: str | None = None) -> list[dict[str, Any]]:
    """The Runtime Events written to an Event Log, each as its line's JSON object.

    ``event_log`` is the Event Log's directory, read file by file in name
    order, or one of its files. ``name`` keeps the events of that
    ``event.name`` alone. A line that is not JSON, or an Event Log that was
    never created, fails the test.
    """
    events = [
        json.loads(line)
        for path in _event_log_files(event_log)
        for line in path.read_bytes().splitlines()
    ]
    return [event for event in events if name in (None, event["event.name"])]


def written_text(event_log: Path) -> str:
    """Everything an Event Log holds, or one of its files, as text."""
    return "".join(path.read_text() for path in _event_log_files(event_log))


def present(identity: ProcessIdentity) -> ProcessLookup:
    """A process lookup that finds ``identity`` running at every PID."""
    return lambda _pid: ProcessPresent(identity)


def absent() -> ProcessLookup:
    """A process lookup whose host authoritatively reports every PID absent."""
    return lambda pid: ProcessAbsent(pid)


def unobservable(reason: str) -> ProcessLookup:
    """A process lookup that cannot observe any PID, for the given reason."""
    return lambda pid: ProcessUnobservable(pid, reason)


def scan_of(
    *processes: ProcessDirectory, incomplete: ScanGap | None = None
) -> ProcessScan:
    """A scan of process working directories that sees exactly ``processes``."""
    return lambda: WorkingDirectories(processes, incomplete)


def table_lookup(processes: Mapping[int, ProcessIdentity]) -> ProcessLookup:
    """A process lookup over a fixed process table; other PIDs are absent."""

    def lookup(pid: int) -> ProcessObservation:
        identity = processes.get(pid)
        if identity is None:
            return ProcessAbsent(pid)
        return ProcessPresent(identity)

    return lookup


def gone(pid: int) -> bool:
    """Whether ``pid`` has ended: no such process, or one only left to be reaped."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    stat = Path(f"/proc/{pid}/stat")
    try:
        return stat.read_text().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return False


def information_text(screen: InformationScreen) -> str:
    """All that the information screen says, from the top, one line for each thing."""
    lines = [screen.name_shown]
    for part in screen.parts:
        lines.append(part.heading)
        for passage in part.passages:
            lines += [passage.title] if passage.title else []
            lines += [f"{one.term} {one.text}".strip() for one in passage.lines]
    return "\n".join(lines)

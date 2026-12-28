"""Time Dashpot's commands and lifecycle hooks from start to exit, beside bare interpreters.

Each installation is an environment directory, such as a tool installation's,
whose ``bin`` holds Dashpot's console scripts. Installations and measurements
are interleaved, so machine load falls on them alike, and each round records
the load average. CPU time is reported beside wall time because a busy machine
stretches the wall time far more. ``--instructions`` adds one round under Linux's
``perf``, whose count of user-space instructions barely moves with the load.

The commands run in a disposable Project with a Local Issue, under a home
directory of their own, so they read and write nothing of the user's. A
command that belongs to an Agent Session needs a Host Process above it, so
this script runs its timing again through a link to its interpreter named
``claude`` and stands in for one.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import statistics
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

SESSION = "measured-session"
GIT_CALL = "import json, subprocess; subprocess.run(['git', 'rev-parse', 'HEAD'], stdout=subprocess.DEVNULL, check=True)"
LOCAL_ISSUE = {
    "id": "measured-issue",
    "number": 1,
    "reference": "measured",
    "state": "open",
    "stateReason": None,
    "labels": [],
    "assignees": [],
    "author": None,
    "relationships": {"parent": None, "subIssues": [], "blockedBy": [], "blocking": []},
    "issueType": None,
    "milestone": None,
    "createdAt": None,
    "updatedAt": None,
    "closedAt": None,
}


@dataclass(frozen=True, slots=True)
class Installation:
    """One environment holding an installed Dashpot, and what the report calls it."""

    label: str
    root: Path

    def program(self, name: str) -> str:
        """The path of one of the environment's programs."""
        return str(self.root / "bin" / name)

    @classmethod
    def parse(cls, value: str) -> Installation:
        """Read ``LABEL=DIRECTORY``, refusing a directory with no Dashpot in it."""
        label, separator, directory = value.partition("=")
        installation = cls(label, Path(directory).expanduser().absolute())
        if not separator or not Path(installation.program("dashpot")).is_file():
            raise argparse.ArgumentTypeError(
                f"{value!r} is not LABEL=DIRECTORY naming an environment with Dashpot"
            )
        return installation


@dataclass(frozen=True, slots=True)
class Measurement:
    """One command to time: a program of the environment, its arguments and input."""

    name: str
    program: str
    arguments: tuple[str, ...]
    stdin: str = ""


@dataclass(frozen=True, slots=True)
class Timing:
    """How long one run of one measurement took."""

    installation: str
    measurement: str
    wall_seconds: float
    # User and system time of the command and every process it waited for.
    cpu_seconds: float


@dataclass(frozen=True, slots=True)
class Results:
    """Every timing taken, with the machine they were taken on."""

    platform: str
    pythons: Mapping[str, str]
    load_averages: tuple[float, ...]
    timings: tuple[Timing, ...]
    # Millions of user-space instructions, by installation then measurement.
    instructions: Mapping[str, Mapping[str, float]]


def hook_event(name: str, project: Path) -> str:
    """The payload Claude Code sends for one lifecycle event of the measured session."""
    return json.dumps(
        {
            "session_id": SESSION,
            "hook_event_name": name,
            "cwd": str(project),
            "source": "startup",
            "prompt": "",
        }
    )


def measurements(project: Path, probes: Sequence[Path] = ()) -> list[Measurement]:
    """The commands timed: interpreters and imports, then whole commands and a hook."""

    def python(name: str, code: str) -> Measurement:
        return Measurement(name, "python", ("-c", code))

    return [
        python("Bare interpreter", "pass"),
        python("Standard library and one `git` call", GIT_CALL),
        python("`from pydantic import BaseModel`", "from pydantic import BaseModel"),
        python(
            "Cyclopts and `BaseModel`",
            "import cyclopts; from pydantic import BaseModel",
        ),
        python("`import dashpot`", "import dashpot"),
        python("`import dashpot.hook`", "import dashpot.hook"),
        python("`import dashpot.cli`", "import dashpot.cli"),
        Measurement("`dashpot --version`", "dashpot", ("--version",)),
        Measurement("`dashpot work show`", "dashpot", ("work", "show")),
        Measurement("`dashpot work start`", "dashpot", ("work", "start", "1")),
        Measurement(
            "`UserPromptSubmit` hook",
            "dashpot-claude-code-hook",
            (),
            hook_event("UserPromptSubmit", project),
        ),
        *(Measurement(f"`{path.name}`", "python", (str(path),)) for path in probes),
    ]


def run_timed(
    installation: Installation,
    measurement: Measurement,
    project: Path,
    environment: Mapping[str, str],
) -> Timing:
    """Run one measurement to its end, refusing one that failed."""
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    started = time.perf_counter()
    result = subprocess.run(
        [installation.program(measurement.program), *measurement.arguments],
        input=measurement.stdin,
        capture_output=True,
        text=True,
        cwd=project,
        env=environment,
    )
    wall = time.perf_counter() - started
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    if result.returncode:
        raise RuntimeError(
            f"{measurement.name} from {installation.label} exited "
            f"{result.returncode}: {result.stderr.strip()}"
        )
    cpu = after.ru_utime - before.ru_utime + after.ru_stime - before.ru_stime
    return Timing(installation.label, measurement.name, wall, cpu)


def count_instructions(
    installation: Installation,
    measurement: Measurement,
    project: Path,
    environment: Mapping[str, str],
) -> float:
    """Millions of user-space instructions one run takes, with the processes it starts."""
    with TemporaryDirectory(prefix="dashpot-perf-") as temporary:
        counted = Path(temporary) / "counted"
        command = [installation.program(measurement.program), *measurement.arguments]
        subprocess.run(
            ["perf", "stat", "-x,", "-e", "instructions:u", "-o", counted, *command],
            input=measurement.stdin,
            capture_output=True,
            text=True,
            cwd=project,
            env=environment,
            check=True,
        )
        row = next(
            line for line in counted.read_text().splitlines() if "instructions" in line
        )
    return int(row.partition(",")[0]) / 1_000_000


def create_project(
    installation: Installation, root: Path
) -> tuple[Path, dict[str, str]]:
    """Create one disposable Project, and the environment its commands run in."""
    project = root / "project"
    (project / "issues").mkdir(parents=True)
    (project / "issues/one.md").write_text(
        f"---\n{json.dumps(LOCAL_ISSUE)}\n---\n# Measured Issue\n"
    )
    environment = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(root),
        "LANG": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1",
        "CLAUDE_CODE_SESSION_ID": SESSION,
    }
    identity = ("-c", "user.name=Measured", "-c", "user.email=measured@example.invalid")
    for command in (
        ("git", "init", "-q", "-b", "main"),
        (installation.program("dashpot"), "init", "--markdown", "issues"),
        ("git", "add", "."),
        ("git", *identity, "commit", "-q", "-m", "Measured fixture"),
    ):
        subprocess.run(
            command, cwd=project, env=environment, check=True, capture_output=True
        )
    return project, environment


def measure(
    installations: Sequence[Installation],
    runs: int,
    probes: Sequence[Path] = (),
    *,
    instructions: bool = False,
) -> Results:
    """Time every measurement ``runs`` times in each installation, interleaved.

    The caller must be the stand-in Host Process. Each installation has its
    own Project, whose Agent Session one ``SessionStart`` publishes first. A
    round before the counted ones warms the caches and is dropped.
    """
    timings: list[Timing] = []
    loads: list[float] = []
    counts: dict[str, dict[str, float]] = {}
    with TemporaryDirectory(prefix="dashpot-startup-") as temporary:
        fixtures = {}
        for index, installation in enumerate(installations):
            project, environment = create_project(
                installation, Path(temporary).resolve() / str(index)
            )
            start = Measurement(
                "`SessionStart` hook",
                "dashpot-claude-code-hook",
                (),
                hook_event("SessionStart", project),
            )
            run_timed(installation, start, project, environment)
            fixtures[installation.label] = project, environment
        for run in range(runs + 1):
            loads.append(os.getloadavg()[0])
            # Each round starts with another installation, so none always runs
            # just after the same neighbour.
            offset = run % len(installations)
            ordered = [*installations[offset:], *installations[:offset]]
            columns = [
                measurements(fixtures[installation.label][0], probes)
                for installation in ordered
            ]
            for row in zip(*columns, strict=True):
                for installation, measurement in zip(ordered, row, strict=True):
                    timing = run_timed(
                        installation, measurement, *fixtures[installation.label]
                    )
                    if run:
                        timings.append(timing)
        for installation in installations if instructions else ():
            fixture = fixtures[installation.label]
            counts[installation.label] = {
                measurement.name: count_instructions(
                    installation, measurement, *fixture
                )
                for measurement in measurements(fixture[0], probes)
            }
    return Results(
        platform=platform.platform(),
        pythons={
            installation.label: subprocess.check_output(
                [installation.program("python"), "-V"], text=True
            ).strip()
            for installation in installations
        },
        load_averages=tuple(loads),
        timings=tuple(timings),
        instructions=counts,
    )


def milliseconds(seconds: Sequence[float], *, tenths: int = 5) -> str:
    """A quantile of some durations in whole milliseconds, the median by default."""
    ordered = sorted(seconds)
    value = (
        ordered[0]
        if len(ordered) == 1
        else statistics.quantiles(ordered, n=10, method="inclusive")[tenths - 1]
    )
    return f"{value * 1000:.0f} ms"


def report(results: Results) -> str:
    """The results as a Markdown table, with one group of columns per installation."""
    labels = list(results.pythons)
    names = list(dict.fromkeys(timing.measurement for timing in results.timings))
    columns = ("median", "p90", "CPU", *(["instructions"] * bool(results.instructions)))
    headings = [f"{label} {column}" for label in labels for column in columns]
    lines = [
        f"| | {' | '.join(headings)} |",
        f"| --- |{' ---: |' * len(headings)}",
    ]
    for name in names:
        cells: list[str] = []
        for label in labels:
            chosen = [
                timing
                for timing in results.timings
                if (timing.installation, timing.measurement) == (label, name)
            ]
            wall = [timing.wall_seconds for timing in chosen]
            cpu = [timing.cpu_seconds for timing in chosen]
            cells += [milliseconds(wall), milliseconds(wall, tenths=9)]
            cells.append(milliseconds(cpu))
            if results.instructions:
                cells.append(f"{results.instructions[label][name]:.0f} M")
        lines.append(f"| {name} | {' | '.join(cells)} |")
    runs = len(results.timings) // (len(labels) * len(names))
    lines += [
        "",
        f"{runs} interleaved runs. Load average {min(results.load_averages):.1f} to "
        f"{max(results.load_averages):.1f}. CPU is the median of user and system time. "
        f"{results.platform}; "
        f"{', '.join(f'{label}: {python}' for label, python in results.pythons.items())}.",
    ]
    return "\n".join(lines)


def beneath_stand_in(arguments: Sequence[str]) -> int:
    """Run this script again as the stand-in Host Process, and return its exit status."""
    with TemporaryDirectory(prefix="dashpot-host-") as temporary:
        stand_in = Path(temporary) / "claude"
        stand_in.symlink_to(Path(sys.executable).resolve())
        return subprocess.run(
            [stand_in, str(Path(__file__).resolve()), "--as-host-process", *arguments]
        ).returncode


def main(argv: Sequence[str] | None = None) -> int:
    """Measure the installations named, by default the environment running this script."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--install",
        type=Installation.parse,
        action="append",
        metavar="LABEL=DIRECTORY",
        help="an environment to measure; repeat it to compare several",
    )
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument(
        "--probe",
        type=lambda value: Path(value).absolute(),
        action="append",
        default=[],
        metavar="SCRIPT",
        help="a Python script to time as well, in each environment's interpreter",
    )
    parser.add_argument(
        "--instructions",
        action="store_true",
        help="count user-space instructions too, with Linux's perf",
    )
    parser.add_argument("--output", type=Path, help="write every timing here as JSON")
    parser.add_argument(
        "--as-host-process", action="store_true", help=argparse.SUPPRESS
    )
    options = parser.parse_args(arguments)
    if options.runs < 1:
        parser.error("--runs must be positive")
    if not options.as_host_process:
        if options.install is None:
            arguments += ["--install", f"current={sys.prefix}"]
        return beneath_stand_in(arguments)
    if len({install.label for install in options.install}) != len(options.install):
        parser.error("each --install needs a label of its own")
    results = measure(
        options.install,
        options.runs,
        options.probe,
        instructions=options.instructions,
    )
    if options.output is not None:
        options.output.write_text(json.dumps(asdict(results), indent=2) + "\n")
    print(report(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

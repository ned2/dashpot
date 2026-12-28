"""The start-up measurements run whole commands, and report what they measured."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import measure_startup
from scripts.measure_startup import Installation, Measurement, Results, Timing

sys.path.pop(0)

HERE = f"here={sys.prefix}"


def results(**changes: object) -> Results:
    values: dict[str, object] = {
        "platform": "Linux-test",
        "pythons": {"before": "Python 3.14.0", "after": "Python 3.14.0"},
        "load_averages": (1.0, 4.0),
        "timings": tuple(
            Timing(label, "`dashpot work show`", wall / 1000, wall / 2000)
            for label, walls in {
                "before": (500, 510, 520),
                "after": (200, 210, 220),
            }.items()
            for wall in walls
        ),
        "instructions": {},
        **changes,
    }
    return Results(**values)


def test_the_script_times_every_command_beneath_a_stand_in_host_process(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    probe = tmp_path / "probe.py"
    probe.write_text("pass\n")
    output = tmp_path / "results.json"

    status = measure_startup.main(
        ["--runs", "1", "--probe", str(probe), "--output", str(output)]
    )

    assert status == 0
    table = capfd.readouterr().out
    recorded = json.loads(output.read_text())
    names = [timing["measurement"] for timing in recorded["timings"]]
    assert names == [
        measurement.name
        for measurement in measure_startup.measurements(tmp_path, [probe])
    ]
    assert all(f"| {name} |" in table for name in names)
    assert all(timing["wall_seconds"] > 0 for timing in recorded["timings"])
    # The warm-up round is recorded as load, never as a timing.
    assert len(recorded["load_averages"]) == 2


def test_the_report_puts_installations_side_by_side() -> None:
    table = measure_startup.report(results())

    assert table.splitlines()[0] == (
        "| | before median | before p90 | before CPU "
        "| after median | after p90 | after CPU |"
    )
    assert (
        "| `dashpot work show` | 510 ms | 518 ms | 255 ms | 210 ms | 218 ms | 105 ms |"
        in table
    )
    assert "3 interleaved runs. Load average 1.0 to 4.0." in table


def test_the_report_adds_the_instructions_that_were_counted() -> None:
    table = measure_startup.report(
        results(
            instructions={
                "before": {"`dashpot work show`": 1650.4},
                "after": {"`dashpot work show`": 700.0},
            }
        )
    )

    assert "1650 M" in table
    assert "700 M" in table


def test_one_run_is_its_own_median() -> None:
    assert measure_startup.milliseconds([0.25]) == "250 ms"
    assert measure_startup.milliseconds([0.25], tenths=9) == "250 ms"


def test_instructions_are_counted_by_perf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[list[str]] = []

    def perf(command: list[str], **_options: object) -> None:
        ran.append(command)
        Path(command[command.index("-o") + 1]).write_text(
            "# started on a day\n\n1650400000,,instructions:u,1,100.00,,\n"
        )

    monkeypatch.setattr(measure_startup.subprocess, "run", perf)

    counted = measure_startup.count_instructions(
        Installation("here", tmp_path),
        Measurement("bare", "python", ("-c", "pass")),
        tmp_path,
        {},
    )

    assert counted == pytest.approx(1650.4)
    assert ran[0][-3:] == [str(tmp_path / "bin/python"), "-c", "pass"]


def test_a_measured_command_that_fails_is_refused(tmp_path: Path) -> None:
    broken = Measurement(
        "broken", "python", ("-c", "import sys; sys.exit('no good reason')")
    )

    with pytest.raises(RuntimeError, match="broken from here exited 1: no good reason"):
        measure_startup.run_timed(Installation.parse(HERE), broken, tmp_path, {})


@pytest.mark.parametrize("value", ["no-label", "here=/nowhere"])
def test_an_environment_without_dashpot_is_refused(value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError, match="is not LABEL=DIRECTORY"):
        Installation.parse(value)


@pytest.mark.parametrize(
    ("arguments", "refusal"),
    [
        (["--runs", "0"], "--runs must be positive"),
        (
            ["--as-host-process", "--install", HERE, "--install", HERE],
            "each --install needs a label of its own",
        ),
    ],
)
def test_arguments_that_measure_nothing_useful_are_refused(
    arguments: list[str], refusal: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        measure_startup.main(arguments)

    assert refusal in capsys.readouterr().err


def test_the_stand_in_returns_the_measurements_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refused(command: list[str], **_options: object) -> object:
        assert Path(command[0]).name == "claude"
        return subprocess.CompletedProcess(command, 3)

    monkeypatch.setattr(measure_startup.subprocess, "run", refused)

    assert measure_startup.main(["--runs", "1"]) == 3

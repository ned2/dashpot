"""The ``dashpot`` command in a pseudo-terminal, started as a person starts it."""

from __future__ import annotations

import os
import select
import sys
import sysconfig
from pathlib import Path

import pytest

from factories import dashpot_project, git

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.pseudo_terminal import Step, check_dashboard, drive

sys.path.pop(0)


def test_the_dashboard_starts_switches_both_peers_and_quits(tmp_path: Path) -> None:
    project = dashpot_project(tmp_path / "project")
    git(project, "add", ".")
    git(project, "commit", "-qm", "Project")
    home = tmp_path / "home"
    home.mkdir()

    check_dashboard(
        Path(sysconfig.get_path("scripts")) / "dashpot",
        project,
        home=home,
        issue_title="Build observer",
    )


@pytest.mark.parametrize(
    ("program", "failure"),
    [
        ("raise RuntimeError('early')", r"code 1, waiting(?s:.*)Traceback(?s:.*)early"),
        (
            "print('ready'); input(); raise RuntimeError('late')",
            r"code 1;(?s:.*)Traceback(?s:.*)late",
        ),
        ("print('ready'); input(); print('Traceback')", r"code 0;(?s:.*)Traceback"),
    ],
)
def test_a_command_that_crashes_fails_with_its_traceback(
    program: str, failure: str, tmp_path: Path
) -> None:
    with pytest.raises(AssertionError, match=failure):
        drive(
            [sys.executable, "-c", program],
            [Step(("ready",), "\n")],
            cwd=tmp_path,
            environment=os.environ,
        )


@pytest.mark.parametrize(
    ("ending", "failure"),
    [("wait", r"time limit, waiting(?s:.*)starting"), ("exit 3", r"code 3, waiting")],
)
def test_a_command_that_fails_leaves_no_process_running(
    ending: str, failure: str, tmp_path: Path
) -> None:
    # Its end of the pipe closes once every process that inherited it is gone.
    os.mkfifo(tmp_path / "held")
    held = os.open(tmp_path / "held", os.O_RDONLY | os.O_NONBLOCK)
    try:
        with pytest.raises(AssertionError, match=failure):
            drive(
                ["/bin/sh", "-c", f"exec 3>held; echo starting; sleep 600 & {ending}"],
                [Step(("ready",), "q")],
                cwd=tmp_path,
                environment=os.environ,
                timeout=3,
            )
        assert select.select([held], [], [], 10)[0]
        assert os.read(held, 1) == b""
    finally:
        os.close(held)

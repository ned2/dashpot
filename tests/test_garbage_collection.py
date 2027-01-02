"""Check that rarer garbage collection hides no resource a test leaves open."""

from __future__ import annotations

import gc
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import GARBAGE_THRESHOLD, SUITE_CHECKOUT

# A garbage collection can come at any moment. One that finds what an earlier test
# left behind while a later test is being set up fails that test before its body
# runs, so nothing the run must report depends on the body of a later test.
LEAKS = '''
import gc
import os

class Cycle:
    """Something only a garbage collection frees, with what it holds."""

    def __init__(self, held):
        self.held, self.itself = held, self

async def never_awaited():
    pass

# Alive, so frozen, when the first test starts.
KEPT = [Cycle(open(os.devnull))]

def test_leaves_a_file_open_and_awaits_no_coroutine():
    Cycle(open(__file__))
    Cycle(never_awaited())

def test_runs_last():
    pass

def teardown_module():
    # Part of the last test's teardown, which runs even when its setup fails.
    KEPT.clear()
'''

COLLECTS_BEFORE_EACH_TEST = """
def setup_function():
    gc.collect()
"""


def test_the_suite_sets_the_collector_unless_told_not_to(
    pytestconfig: pytest.Config,
) -> None:
    its_own = not pytestconfig.getoption("--python-gc")

    assert (gc.get_threshold()[0] == GARBAGE_THRESHOLD) is its_own
    assert (gc.get_freeze_count() > 0) is its_own


# One worker, since two would take a test each, and no later test would then run
# where the first one left things open.
@pytest.mark.parametrize(
    "arguments",
    [("-n", "1"), ("-n", "0"), ("-n", "1", "--python-gc")],
    ids=["worker", "serial", "python-gc"],
)
@pytest.mark.parametrize(
    "collects", ["", COLLECTS_BEFORE_EACH_TEST], ids=["unforced", "collected-early"]
)
def test_a_resource_left_open_until_the_last_test_fails_the_run(
    arguments: tuple[str, ...], collects: str, tmp_path: Path
) -> None:
    leaks = tmp_path / "test_leaks.py"
    leaks.write_text(LEAKS + collects)
    # This suite's own configuration and fixtures, over the tests above alone.
    command = [sys.executable, "-m", "pytest", "-q", "-p", "conftest", *arguments]
    # Its own temporary tree, since pytest keeps only the last three it made.
    command += ["--basetemp", str(tmp_path / "leaks")]
    command += ["-c", str(SUITE_CHECKOUT / "pyproject.toml"), str(leaks)]
    environment = {**os.environ, "PYTHONPATH": str(SUITE_CHECKOUT / "tests")}

    run = subprocess.run(
        command, cwd=tmp_path, env=environment, capture_output=True, text=True
    )

    assert run.returncode == pytest.ExitCode.TESTS_FAILED, run.stdout + run.stderr
    for left_open in ("test_leaks.py", os.devnull):
        named = rf"ResourceWarning: unclosed file .*{re.escape(left_open)}'"
        assert re.search(named, run.stdout), left_open
    assert "coroutine 'never_awaited' was never awaited" in run.stdout

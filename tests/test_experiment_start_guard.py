"""New experiment runners refuse to start inside a harness session or a sandbox.

``scripts/experiments/start-guard.mjs`` is the shared guard (#685). The
signals are checked on values here, and on real processes where this machine
allows it, with no harness installed: ``scripts/experiments/start-guard-685``
runs the guard under Codex's and Claude Code's own sandboxes.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

CHECKOUT = Path(__file__).resolve().parents[1]
GUARD = CHECKOUT / "scripts" / "experiments" / "start-guard.mjs"
VERIFIER = CHECKOUT / "scripts" / "experiments" / "start-guard-685" / "verify.mjs"
TRACE = CHECKOUT / "docs" / "spikes" / "measurements" / "issue-685-trace.jsonl"
NODE = shutil.which("node")
UNCONFINED = "Name:\tnode\nNoNewPrivs:\t0\nSeccomp:\t0\nSeccomp_filters:\t0\n"
SHELL = {"pid": 40, "comm": "bash", "cmdline": "bash"}
SYSTEMD = {"pid": 7, "comm": "systemd", "cmdline": "/usr/lib/systemd/systemd --user"}

pytestmark = pytest.mark.skipif(NODE is None, reason="needs Node.js")


def refusals(
    status: str = UNCONFINED,
    environment: Mapping[str, str] | None = None,
    ancestors: Sequence[Mapping[str, object]] = (),
) -> list[str]:
    """What the guard finds wrong with a process described by these values."""
    given = {
        "status": status,
        "environment": dict(environment or {}),
        "ancestors": list(ancestors),
    }
    program = (
        f"import {{ startRefusals }} from {json.dumps(GUARD.as_uri())};"
        f"console.log(JSON.stringify(startRefusals({json.dumps(given)})));"
    )
    result = subprocess.run(
        [str(NODE), "--input-type=module", "-e", program],
        capture_output=True,
        text=True,
        check=True,
    )
    found = json.loads(result.stdout)
    assert isinstance(found, list)
    return [str(reason) for reason in found]


def test_a_detached_unconfined_launch_may_start() -> None:
    # `setsid -f` leaves the runner under pid 1, which the walk leaves out, or
    # under a subreaper such as a user's systemd. Neither is a signal.
    assert refusals(environment={"PATH": "/usr/bin"}) == []
    assert refusals(ancestors=[SYSTEMD]) == []


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (UNCONFINED.replace("NoNewPrivs:\t0", "NoNewPrivs:\t1"), ["NoNewPrivs is 1"]),
        (UNCONFINED.replace("Seccomp:\t0", "Seccomp:\t2"), ["Seccomp is 2"]),
        (UNCONFINED.replace("Seccomp:\t0", "Seccomp:\t1"), ["Seccomp is 1"]),
        (
            "",
            [
                "/proc/self/status gives no NoNewPrivs",
                "/proc/self/status gives no Seccomp",
            ],
        ),
    ],
)
def test_a_confined_process_is_refused(status: str, expected: list[str]) -> None:
    assert refusals(status=status) == expected


def test_codex_variables_are_refused_by_name_and_never_by_value() -> None:
    environment = {
        "CODEX_THREAD_ID": "private",
        "CODEX_SANDBOX_NETWORK_DISABLED": "1",
        "CODEX_SANDBOX": "private",
        "CODEX_HOME": "/home/example/.codex",
    }

    assert refusals(environment=environment) == [
        "CODEX_SANDBOX is set",
        "CODEX_SANDBOX_NETWORK_DISABLED is set",
        "CODEX_THREAD_ID is set",
    ]


@pytest.mark.parametrize(
    ("comm", "cmdline"),
    [
        ("codex", "codex resume"),
        ("claude", "claude"),
        ("opencode2", "opencode2 serve"),
        ("2.1.358", "/home/example/.local/share/claude/versions/2.1.358 -p"),
    ],
)
def test_a_harness_above_is_refused(comm: str, cmdline: str) -> None:
    harness: dict[str, object] = {"pid": 30, "comm": comm, "cmdline": cmdline}

    assert refusals(ancestors=[SHELL, harness, SYSTEMD]) == [
        f"pid 30 above it is {comm}"
    ]


def test_a_path_that_only_mentions_a_harness_is_not_one() -> None:
    editor: dict[str, object] = {
        "pid": 30,
        "comm": "vim",
        "cmdline": "vim /home/example/.local/share/claude/versions/notes",
    }

    assert refusals(ancestors=[editor]) == []


def run_detached(*prefix: str, **variables: str) -> subprocess.CompletedProcess[str]:
    """Run the guard as a script, launched as AGENTS.md has a runner launched.

    ``setsid -f`` returns at once, but the pipes stay open until the guard
    itself exits, so its whole output is read.
    """
    assigned = [f"{name}={value}" for name, value in variables.items()]
    return subprocess.run(
        ["env", "-i", *assigned, "setsid", "-f", *prefix, str(NODE), str(GUARD)],
        capture_output=True,
        text=True,
        check=True,
    )


def confined() -> bool:
    """Whether this test run is itself in a sandbox, or a container's filter."""
    try:
        status = Path("/proc/self/status").read_text()
    except OSError:
        return True
    return re.findall(r"^(?:NoNewPrivs|Seccomp):\s*(\d+)$", status, re.M) != ["0", "0"]


detaches = pytest.mark.skipif(
    sys.platform != "linux" or shutil.which("setsid") is None,
    reason="needs Linux's setsid",
)


@detaches
@pytest.mark.skipif(confined(), reason="this test run is itself confined")
def test_the_guard_passes_a_real_detached_launch() -> None:
    result = run_detached()

    assert (result.stdout, result.stderr) == ("clear to start\n", "")


@detaches
def test_the_guard_refuses_a_real_detached_launch_that_kept_a_codex_variable() -> None:
    result = run_detached(CODEX_THREAD_ID="private")

    assert result.stdout == ""
    assert "CODEX_THREAD_ID is set" in result.stderr
    assert "private" not in result.stderr
    assert "env -i <the variables it needs> setsid -f <runner>" in result.stderr


@detaches
@pytest.mark.skipif(shutil.which("setpriv") is None, reason="needs setpriv")
def test_the_guard_refuses_a_real_process_under_no_new_privileges() -> None:
    result = run_detached("setpriv", "--no-new-privs")

    assert result.stdout == ""
    assert "NoNewPrivs is 1" in result.stderr


@pytest.mark.skipif(sys.platform != "linux", reason="needs Linux's /proc")
def test_the_guard_refuses_a_real_launch_below_a_harness(tmp_path: Path) -> None:
    # A script's process is named after the script. It waits for the guard
    # rather than becoming it, so it is still there when the guard looks.
    harness = tmp_path / "codex"
    harness.write_text('#!/bin/sh\n"$@"\nexit $?\n')
    harness.chmod(0o755)

    result = subprocess.run(
        [str(harness), str(NODE), str(GUARD)],
        env={},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert re.search(r"pid \d+ above it is codex\b", result.stderr)


def test_the_guard_exits_1_when_it_refuses() -> None:
    result = subprocess.run(
        [str(NODE), str(GUARD)],
        env={**os.environ, "CODEX_THREAD_ID": "private"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 1
    assert "CODEX_THREAD_ID is set" in result.stderr


def verify(trace: Path) -> subprocess.CompletedProcess[str]:
    """Run the retained probe's verifier in its documented form."""
    return subprocess.run(
        [str(NODE), str(VERIFIER), str(trace)],
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_retained_probe_under_the_real_sandboxes_verifies() -> None:
    result = verify(TRACE)

    assert result.returncode == 0, result.stderr
    assert result.stdout.endswith("verified\n")


@pytest.mark.parametrize(
    ("place", "launch", "claim"),
    [
        ("codex-network", "detached", "the kernel's signals refuse every launch"),
        ("claude-sandbox", "attached", "a sandboxed Claude Code shell is refused"),
        ("codex-full", "attached", "below an unsandboxed harness"),
    ],
)
def test_the_verifier_rejects_a_probe_the_guard_let_through(
    place: str, launch: str, claim: str, tmp_path: Path
) -> None:
    records = [json.loads(line) for line in TRACE.read_text().splitlines()]
    (probe,) = [
        record
        for record in records
        if (record.get("place"), record.get("launch")) == (place, launch)
    ]
    probe["report"]["refusal"] = None
    trace = tmp_path / "trace.jsonl"
    trace.write_text("".join(json.dumps(record) + "\n" for record in records))

    result = verify(trace)

    assert result.returncode != 0
    assert claim in result.stderr

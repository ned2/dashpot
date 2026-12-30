"""``integrate`` and ``--status`` name the harness release on PATH.

The programs asked are stand-ins: no test starts a real harness, which
``conftest.py`` keeps off PATH.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from itertools import pairwise
from pathlib import Path

import pytest

from dashpot import cli
from dashpot.core.harness_names import HARNESS_DISPLAY, Harness
from dashpot.sessions.harnesses import ACCEPTED_RELEASES
from dashpot.sessions.integrate import (
    IntegrationEnvironment,
    install_integration,
    integration,
    integration_status,
    integrations_status,
    releases,
)
from dashpot.sessions.integrate.releases import (
    VersionUnreadable,
    harness_version,
    release_status,
)
from helpers import accepted_version, gone

ROOT = Path(__file__).parents[1]
PROGRAMS: dict[Harness, str] = {
    "codex": "codex",
    "claude-code": "claude",
    "opencode": "opencode",
}
HOOKS_FILE_HARNESSES: tuple[Harness, ...] = ("codex", "claude-code")
ELSEWHERE = "; a running session may use another"
REGISTERED = ("SessionStart", "Interrupt")


@pytest.fixture
def user_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    for harness in HOOKS_FILE_HARNESSES:
        (home / integration(harness).home_name).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "state"))
    return home


@pytest.fixture
def programs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty directory first on PATH, for a test's stand-in harnesses."""
    directory = tmp_path / "programs"
    directory.mkdir()
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")
    return directory


def stand_in(programs: Path, harness: Harness, script: str) -> Path:
    program = programs / PROGRAMS[harness]
    program.write_text(f"#!/bin/sh\n{script}\n")
    program.chmod(0o755)
    return program


def publisher(tmp_path: Path, harness: Harness) -> Path:
    command = tmp_path / "bin" / integration(harness).command_name
    command.parent.mkdir(exist_ok=True)
    command.write_text("#!/bin/sh\n")
    command.chmod(0o755)
    return command


def release_lines(messages: list[str]) -> list[str]:
    """Each line naming a release on PATH, and a warning about it straight after."""
    found: list[str] = []
    for line, following in pairwise([*messages, ""]):
        if "release on PATH" in line:
            found.append(line)
            if following.startswith("warning: "):
                found.append(following)
    return found


# --- What a report says of a release


@pytest.mark.parametrize(
    ("harness", "reported", "said"),
    [
        ("codex", "codex-cli 0.180.0", "0.180.0, the last verified release"),
        (
            "codex",
            "codex-cli 0.180.1",
            "0.180.1, newer than the last verified release, 0.180.0",
        ),
        # Numbers, not text, are compared.
        (
            "codex",
            "codex-cli 0.99.0",
            "0.99.0, older than the last verified release, 0.180.0",
        ),
        (
            "codex",
            "codex-cli 0.180.0-alpha.3",
            "0.180.0-alpha.3, older than the last verified release, 0.180.0",
        ),
        (
            "codex",
            "codex-cli 0.181.0-alpha.3",
            "0.181.0-alpha.3, newer than the last verified release, 0.180.0",
        ),
        (
            "claude-code",
            "2.1.358 (Claude Code)",
            "2.1.358, the last verified release",
        ),
        (
            "claude-code",
            "2.2.0 (Claude Code)",
            "2.2.0, newer than the last verified release, 2.1.358",
        ),
        (
            "claude-code",
            "2.1.335 (Claude Code)",
            "2.1.335, older than the last verified release, 2.1.358",
        ),
    ],
)
def test_a_release_is_compared_with_the_last_verified_one_in_one_line(
    harness: Harness, reported: str, said: str
) -> None:
    assert release_status(harness, reported, REGISTERED) == [
        f"{HARNESS_DISPLAY[harness]} release on PATH: {said}{ELSEWHERE}"
    ]


@pytest.mark.parametrize("release", ["2.1.334", "2.1.317", "2.0.999", "1.9.400"])
def test_a_claude_code_that_does_not_know_interrupt_is_warned_about(
    release: str,
) -> None:
    named, warning = release_status(
        "claude-code", f"{release} (Claude Code)", REGISTERED
    )

    assert named == (
        f"Claude Code release on PATH: {release}, older than the last verified "
        f"release, 2.1.358{ELSEWHERE}"
    )
    assert warning == (
        f"warning: Claude Code {release} does not know the Interrupt event Dashpot "
        "registered, which 2.1.335 added: each interactive start opens a Settings "
        "Warning, and no hook runs until it is answered; update Claude Code"
    )


def test_a_harness_that_is_absent_or_silent_is_reported_as_such() -> None:
    assert release_status("codex", None, REGISTERED) == [
        "Codex release on PATH: none found"
    ]
    assert release_status(
        "claude-code", VersionUnreadable("no answer"), REGISTERED
    ) == ["Claude Code release on PATH: unreadable: no answer"]


@pytest.mark.parametrize(
    ("harness", "reported"),
    [
        ("codex", "0.180.0"),
        ("codex", "codex-cli 0.180"),
        ("codex", "codex-cli nightly"),
        ("codex", f"codex-cli {'9' * 5000}.0.0"),
        ("claude-code", "2.1.358"),
        ("claude-code", "2.1.358 (Claude Code)\nupdate available"),
        ("claude-code", "2.1.358-\x1b[31m (Claude Code)"),
    ],
)
def test_output_that_names_no_release_is_quoted_short_on_one_line(
    harness: Harness, reported: str
) -> None:
    [line] = release_status(harness, reported, REGISTERED)

    assert line.startswith(
        f"{HARNESS_DISPLAY[harness]} release on PATH: unreadable: "
        f"'{PROGRAMS[harness]} --version' printed "
    )
    assert reported[:7] in line
    assert line.isprintable()
    assert len(line) < 200


# --- What is asked of the harness on PATH


@pytest.mark.parametrize("harness", PROGRAMS)
def test_the_suite_keeps_every_real_harness_off_path(
    harness: Harness, harness_stubs: Path
) -> None:
    assert shutil.which(PROGRAMS[harness]) == str(harness_stubs / PROGRAMS[harness])


@pytest.mark.parametrize("harness", PROGRAMS)
def test_the_harness_on_path_is_asked_for_its_version_alone(
    programs: Path, harness: Harness
) -> None:
    stand_in(programs, harness, 'echo "  asked $*"; echo "a warning" >&2')

    assert harness_version(harness) == "asked --version"


@pytest.mark.parametrize("harness", PROGRAMS)
def test_a_harness_that_is_not_on_path_has_no_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, harness: Harness
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))

    assert harness_version(harness) is None


@pytest.mark.parametrize(
    ("script", "reason"),
    [
        ("echo 'codex-cli 0.180.0'; exit 3", "'codex --version' exited with status 3"),
        ("exit 0", "'codex --version' printed nothing"),
        ("kill -9 $$", "'codex --version' exited with status -9"),
    ],
)
def test_a_harness_that_does_not_answer_is_unreadable(
    programs: Path, script: str, reason: str
) -> None:
    stand_in(programs, "codex", script)

    assert harness_version("codex") == VersionUnreadable(reason)


def test_a_harness_that_cannot_be_run_is_unreadable(programs: Path) -> None:
    program = programs / "claude"
    program.write_bytes(b"\x00not a program")
    program.chmod(0o755)

    unreadable = harness_version("claude-code")

    assert isinstance(unreadable, VersionUnreadable)
    assert "Exec format error" in unreadable.reason


def test_output_that_is_not_text_is_no_release(programs: Path) -> None:
    stand_in(programs, "claude-code", r"printf '2.1.358\377 (Claude Code)'")

    [line] = release_status("claude-code", harness_version("claude-code"), ())

    assert line.startswith("Claude Code release on PATH: unreadable: ")


def test_a_harness_that_hangs_is_stopped_with_what_it_started(
    tmp_path: Path, programs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A launcher's child holds the output open after the launcher is gone.
    monkeypatch.setattr(releases, "VERSION_TIMEOUT_SECONDS", 0.5)
    child = tmp_path / "child"
    program = stand_in(programs, "codex", f"sleep 60 & echo $! > '{child}'; wait")
    started = time.monotonic()

    assert harness_version("codex") == VersionUnreadable(
        f"command timed out after 0.5s: {program}"
    )

    assert time.monotonic() - started < 30
    # Killed, it may take a moment to end.
    while not gone(int(child.read_text())) and time.monotonic() - started < 30:
        time.sleep(0.01)
    assert gone(int(child.read_text()))


def test_codex_is_asked_with_a_home_it_cannot_create_and_no_other_change(
    tmp_path: Path, programs: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mine = tmp_path / "codex-home"
    monkeypatch.setenv("CODEX_HOME", str(mine))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for harness in PROGRAMS:
        stand_in(programs, harness, 'echo "$CODEX_HOME|$HOME"')

    asked = harness_version("codex")

    assert asked == f"{os.devnull}/codex-home|{tmp_path / 'home'}"
    with pytest.raises(NotADirectoryError):
        Path(f"{os.devnull}/codex-home").mkdir(parents=True)
    # The variable is the probe's own, and Codex's alone.
    assert os.environ["CODEX_HOME"] == str(mine)
    assert harness_version("claude-code") == f"{mine}|{tmp_path / 'home'}"


def test_a_codex_that_refuses_that_home_is_not_asked_with_the_real_one(
    tmp_path: Path, programs: Path
) -> None:
    calls = tmp_path / "calls"
    stand_in(
        programs,
        "codex",
        f"echo \"$CODEX_HOME\" >> '{calls}'\necho 'Error: no CODEX_HOME' >&2\nexit 1",
    )

    assert harness_version("codex") == VersionUnreadable(
        "'codex --version' exited with status 1"
    )
    assert calls.read_text().splitlines() == [f"{os.devnull}/codex-home"]


# --- What the commands print


@pytest.mark.parametrize("harness", HOOKS_FILE_HARNESSES)
def test_integrate_and_status_each_name_the_release_once(
    tmp_path: Path, user_home: Path, harness: Harness
) -> None:
    environment = IntegrationEnvironment(environ={}, version_probe=accepted_version)
    expected = release_status(harness, accepted_version(harness), REGISTERED)

    installed = install_integration(
        harness,
        command_path=publisher(tmp_path, harness),
        environment=environment,
    )
    reported = integration_status(harness, current=tmp_path, environment=environment)

    assert release_lines(installed) == expected
    assert release_lines(reported) == expected


def test_a_claude_code_below_the_bound_is_warned_about_and_still_integrated(
    tmp_path: Path, user_home: Path
) -> None:
    environment = IntegrationEnvironment(
        environ={}, version_probe=lambda _harness: "2.1.317 (Claude Code)"
    )

    installed = install_integration(
        "claude-code",
        command_path=publisher(tmp_path, "claude-code"),
        environment=environment,
    )

    assert (user_home / ".claude" / "settings.json").is_file()
    expected = release_status("claude-code", "2.1.317 (Claude Code)", REGISTERED)
    assert len(expected) == 2
    assert release_lines(installed) == expected
    assert (
        release_lines(
            integration_status("claude-code", current=tmp_path, environment=environment)
        )
        == expected
    )


def test_an_old_claude_code_without_the_interrupt_hook_gets_no_warning(
    tmp_path: Path, user_home: Path
) -> None:
    environment = IntegrationEnvironment(
        environ={}, version_probe=lambda _harness: "2.1.317 (Claude Code)"
    )
    settings = user_home / ".claude" / "settings.json"
    named = [
        "Claude Code release on PATH: 2.1.317, older than the last verified "
        f"release, 2.1.358{ELSEWHERE}"
    ]

    def reported() -> list[str]:
        return integration_status(
            "claude-code", current=tmp_path, environment=environment
        )

    nothing_installed = reported()
    assert nothing_installed[0] == f"not installed: no {settings}"
    assert not any(line.startswith("warning: ") for line in nothing_installed)
    assert release_lines(nothing_installed) == named

    # As an installation from before Dashpot subscribed the event left it.
    install_integration(
        "claude-code",
        command_path=publisher(tmp_path, "claude-code"),
        environment=environment,
    )
    document = json.loads(settings.read_text())
    del document["hooks"]["Interrupt"]
    settings.write_text(json.dumps(document))
    assert release_lines(reported()) == named


def test_a_report_across_harnesses_gives_each_integrated_one_its_release(
    tmp_path: Path, user_home: Path
) -> None:
    environment = IntegrationEnvironment(environ={}, version_probe=accepted_version)
    install_integration(
        "codex", command_path=publisher(tmp_path, "codex"), environment=environment
    )

    combined = integrations_status(current=tmp_path, environment=environment)

    named = {
        report.harness: release_lines(list(report.messages))
        for report in combined.harnesses
    }
    # One not integrated keeps its single line, and is not asked.
    assert named == {
        "claude-code": [],
        "codex": release_status("codex", accepted_version("codex"), REGISTERED),
        "opencode": [],
    }


@pytest.mark.parametrize("harness", HOOKS_FILE_HARNESSES)
@pytest.mark.parametrize("script", ["exit 1", "echo nonsense", "printf '\\377'"])
def test_no_answer_of_a_harness_changes_the_exit_status(
    tmp_path: Path,
    user_home: Path,
    programs: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    harness: Harness,
    script: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "dashpot.sessions.integrate.harness.resolve_hook_command",
        lambda spec: publisher(tmp_path, spec.harness),
    )
    stand_in(programs, harness, script)
    unreadable = f"{HARNESS_DISPLAY[harness]} release on PATH: unreadable: "

    for arguments in ([harness], [harness, "--status"], ["--installed", "--status"]):
        assert cli.main(["integrate", *arguments]) == 0
        printed = capsys.readouterr()
        assert printed.err == ""
        assert printed.out.count(unreadable) == 1


# --- One home for the accepted releases


def supported_releases(document: Path, heading: str) -> dict[str, str]:
    """The release each harness's row of a support table opens a cell with."""
    section = document.read_text().split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]
    names = "|".join(re.escape(name) for name in HARNESS_DISPLAY.values())
    row = re.compile(
        rf"^\| \[?(?P<name>{names})\b.*?\| (?:`codex-cli` )?(?P<release>\d+\.\d+\.\d+)\b",
        re.MULTILINE,
    )
    return {match["name"]: match["release"] for match in row.finditer(section)}


@pytest.mark.parametrize(
    ("document", "heading"),
    [
        ("README.md", "Supported harnesses"),
        ("docs/installation.md", "Supported environments"),
    ],
)
def test_the_support_tables_name_the_accepted_releases(
    document: str, heading: str
) -> None:
    assert supported_releases(ROOT / document, heading) == {
        HARNESS_DISPLAY[harness]: release
        for harness, release in ACCEPTED_RELEASES.items()
    }

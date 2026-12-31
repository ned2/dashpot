"""What ``integrate codex --status`` says of Codex's shell snapshots (ADR 0261).

Every snapshot here is synthetic, and ``SECRET_VALUE`` is in each value: no
report, error or Event Log may hold it.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
import subprocess
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dashpot import cli
from dashpot.core.event_log import EventLogDestination
from dashpot.event_logs import LEVEL_VARIABLE
from dashpot.sessions.integrate import (
    IntegrationEnvironment,
    codex_snapshots,
    integration_status,
    integrations_status,
)
from dashpot.sessions.processes import (
    OwnProcess,
    OwnProcesses,
    OwnProcessesUnobservable,
)
from helpers import written_text

SECRET_VALUE = "hunter2-synthetic"
HEAD = "# Snapshot file\n# Functions\n\n# setopts 0\n\n# aliases 0\n\n"
EXPORTS = f"{HEAD}# exports (native declarations)\n"
TOKEN = f'declare -x GH_TOKEN="{SECRET_VALUE}"\n'
NOW = datetime.now(UTC).replace(microsecond=0)
OTHERS = "other users of this machine can read"
LEFT = "no running Codex process seen here could have written"
UNKNOWN = "could not tell"


def running(*processes: tuple[str, timedelta]) -> Callable[[], OwnProcesses]:
    """This user's processes, each by name and how long before now it started."""
    return lambda: OwnProcesses(
        tuple(
            OwnProcess(number, command, NOW - age)
            for number, (command, age) in enumerate(processes, 100)
        )
    )


CODEX_FOR_AN_HOUR = running(("codex", timedelta(hours=1)), ("bash", timedelta(days=9)))


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A Codex home whose parents any user may search, as those of ``/home`` can be.

    pytest makes its own temporary directory private, so the directories above
    the test's are only reported as searchable.
    """
    above = frozenset(tmp_path.resolve().parents)
    read = Path.stat

    def searchable(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        status = read(path, follow_symlinks=follow_symlinks)
        if path not in above:
            return status
        return os.stat_result((status.st_mode | stat.S_IXOTH, *status[1:]))

    monkeypatch.setattr(Path, "stat", searchable)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("DASHPOT_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.chdir(tmp_path)
    tmp_path.chmod(0o755)
    directory = tmp_path / ".codex"
    (directory / "shell_snapshots").mkdir(parents=True)
    directory.chmod(0o755)
    (directory / "shell_snapshots").chmod(0o755)
    return directory


def snapshot(
    home: Path,
    content: str | bytes = EXPORTS + TOKEN,
    *,
    name: str = "thread.1.sh",
    mode: int = 0o644,
    age: timedelta = timedelta(minutes=5),
) -> Path:
    path = home / "shell_snapshots" / name
    path.write_bytes(content.encode() if isinstance(content, str) else content)
    path.chmod(mode)
    written = (NOW - age).timestamp()
    os.utime(path, (written, written))
    return path


def report(
    home: Path,
    processes: Callable[
        [], OwnProcesses | OwnProcessesUnobservable
    ] = CODEX_FOR_AN_HOUR,
) -> list[str]:
    """The lines of the status that concern snapshots, none of which holds a value."""
    messages = integration_status(
        "codex", home, environment=IntegrationEnvironment(own_processes=processes)
    )
    assert SECRET_VALUE not in "\n".join(messages)
    return [line for line in messages if "shell snapshot" in line]


def test_a_token_other_users_can_read_is_named_with_the_mode_and_the_remedy(
    home: Path,
) -> None:
    snapshot(home)
    snapshot(home, name="other.2.sh", mode=0o664)

    [line] = report(home)

    directory = home / "shell_snapshots"
    assert line == (
        f"2 Codex shell snapshots in {directory} hold GH_TOKEN (mode 0644, 0664), "
        "and other users of this machine can read them: run "
        f"'chmod 700 {directory}'; {codex_snapshots.SNAPSHOT_ADVICE}"
    )


def test_the_advice_names_a_heading_of_the_installation_guide() -> None:
    guide = Path(__file__).parents[1] / "docs" / "installation.md"
    assert "\n#### Risks in each harness\n" in guide.read_text()


@pytest.mark.parametrize(
    "private",
    ["shell_snapshots/thread.1.sh", "shell_snapshots", ".", ".."],
    ids=["file", "directory", "codex-home", "above-it"],
)
def test_one_private_step_on_the_way_keeps_other_users_out(
    home: Path, private: str
) -> None:
    path = snapshot(home)
    (home / private).chmod(0o600 if (home / private) == path else 0o700)

    assert report(home) == []


def test_the_directories_a_linked_codex_home_leads_through_decide(home: Path) -> None:
    snapshot(home)
    private = home.parent / "private"
    private.mkdir(mode=0o700)
    home.rename(private / "codex")
    home.symlink_to(private / "codex")

    assert report(home) == []


def test_a_private_snapshot_of_a_running_codex_is_never_opened(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot(home, mode=0o600)
    opened: list[object] = []
    monkeypatch.setattr(codex_snapshots, "_content", lambda *args: opened.append(args))

    assert report(home) == []
    assert opened == []


def test_a_private_snapshot_older_than_every_codex_process_is_left_behind(
    home: Path,
) -> None:
    snapshot(home, mode=0o600, age=timedelta(hours=3))
    snapshot(home, name="live.2.sh", mode=0o600)

    [line] = report(
        home, running(("codex", timedelta(hours=1)), ("codex-tui", timedelta(hours=2)))
    )

    assert line.startswith(
        f"1 Codex shell snapshot in {home / 'shell_snapshots'} holds GH_TOKEN "
        f"(mode 0600), and {LEFT} it: delete it unless"
    )
    assert line.endswith(codex_snapshots.SNAPSHOT_ADVICE)


@pytest.mark.parametrize(
    ("processes", "said"),
    [
        (running(("/opt/bin/codex", timedelta(hours=4))), False),
        # Within what ``ps`` can be wrong by.
        (running(("codex", timedelta(hours=3, seconds=-2))), False),
        (running(("codex", timedelta(hours=2))), True),
        (running(("bash", timedelta(days=9))), True),
        (running(), True),
    ],
    ids=["older-process", "same-moment", "younger-process", "no-codex", "none"],
)
def test_a_snapshot_is_left_behind_only_if_no_running_codex_is_as_old(
    home: Path, processes: Callable[[], OwnProcesses], said: bool
) -> None:
    snapshot(home, mode=0o600, age=timedelta(hours=3))

    assert [LEFT in line for line in report(home, processes)] == [True] * said


def test_a_snapshot_can_be_both_readable_and_left_behind(home: Path) -> None:
    snapshot(home, age=timedelta(hours=3))

    first, second = report(home)

    assert OTHERS in first
    assert LEFT in second


def test_unlisted_processes_leave_it_unknown_and_the_rest_is_still_told(
    home: Path,
) -> None:
    snapshot(home, age=timedelta(days=3))

    readable, unknown = report(home, lambda: OwnProcessesUnobservable("ps-failed"))

    assert OTHERS in readable
    assert unknown.startswith(UNKNOWN)
    assert unknown.endswith("(ps-failed)")


@pytest.mark.parametrize("missing", [True, False], ids=["absent", "empty"])
def test_without_a_snapshot_nothing_is_said_and_no_process_listed(
    home: Path, missing: bool
) -> None:
    if missing:
        (home / "shell_snapshots").rmdir()

    assert report(home, lambda: pytest.fail("listed the processes")) == []


@pytest.mark.parametrize(
    ("exports", "names"),
    [
        pytest.param(
            "export DEPLOY_KEY=SECRET_VALUE\ntypeset -x api_secret='it'\\''s SECRET_VALUE'\n",
            "DEPLOY_KEY, api_secret",
            id="zsh",
        ),
        pytest.param(
            "typeset -xT TOKEN_PATH token_path=( /SECRET_VALUE '/a b' )\n",
            "TOKEN_PATH",
            id="zsh-tied-array",
        ),
        pytest.param(
            "declare -x A=$'SECRET_VALUE\\'\\n\ndeclare -x NOT_A_TOKEN=\"'\n"
            'declare -ix B_KEY="1SECRET_VALUE"\n',
            "B_KEY",
            id="escaped-quote-before-a-newline",
        ),
        pytest.param(
            'declare -x A="\ndeclare -x SECRET_VALUE_TOKEN=\\"x\\"\n$\'"\n'
            "export B_KEY=a\\\nSECRET_VALUE\n",
            "B_KEY",
            id="a-value-that-reads-as-a-declaration",
        ),
        pytest.param(
            "declare -x GH_TOKEN\ndeclare -x A_KEY=\"\"\nexport B_KEY=''\n"
            "export C_KEY=\nexport PLAIN=SECRET_VALUE",
            None,
            id="no-value-or-no-credential",
        ),
        pytest.param(
            'declare -x GH_TOKEN="${GH_TOKEN-}"\n'
            'declare -x B_KEY="\\${GH_TOKEN-}SECRET_VALUE"\n',
            "B_KEY",
            id="reference",
        ),
    ],
)
def test_only_the_names_of_declarations_are_read(
    home: Path, exports: str, names: str | None
) -> None:
    snapshot(home, EXPORTS + exports.replace("SECRET_VALUE", SECRET_VALUE))

    lines = report(home)

    if names is None:
        assert lines == []
    else:
        [line] = lines
        assert f"holds {names} (mode 0644)" in line


def test_what_bash_itself_writes_is_read(home: Path) -> None:
    # As Codex 0.180.0 captures each export: ``declare -xp`` of its name.
    awkward = {
        "A_LINES": f'{SECRET_VALUE}\ndeclare -x {SECRET_VALUE[:7]}_TOKEN="x"\n\'',
        "B_QUOTES": f"\"'`$({SECRET_VALUE})\\",
        "C_CONTROL": f"\x1b[0m\t\n'\\{SECRET_VALUE}\u00e9",
        "D_BYTES": f"\udcff{SECRET_VALUE}",
        "E_ACCESS_KEY": SECRET_VALUE,
        "F_EMPTY_KEY": "",
    }
    bash = shutil.which("bash")
    assert bash is not None
    written = subprocess.run(
        [bash, "--norc", "-c", 'for n in $(compgen -e); do declare -xp "$n"; done'],
        env={**awkward, "PATH": os.environ["PATH"]},
        capture_output=True,
        check=True,
    ).stdout
    snapshot(home, EXPORTS.encode() + written)

    [line] = report(home)

    assert "holds E_ACCESS_KEY (mode 0644)" in line


def test_a_function_or_alias_that_names_a_token_is_no_export(home: Path) -> None:
    body = f"login () \n{{ \n    cat <<X\n{TOKEN}X\n}}\n"
    snapshot(
        home, body + HEAD + f"# exports (native declarations)\nexport A={SECRET_VALUE}"
    )

    assert report(home) == []


@pytest.mark.parametrize(
    ("content", "found"),
    [
        (HEAD + TOKEN, False),
        (EXPORTS + TOKEN + f"{SECRET_VALUE}\n", True),
        (EXPORTS + TOKEN + f'declare -x A="{SECRET_VALUE}', True),
        (EXPORTS + f"declare -x GH_TOKEN=$'{SECRET_VALUE}", True),
        (b"\x00\xff" + SECRET_VALUE.encode(), False),
        ("", False),
    ],
    ids=["no-exports", "not-a-declaration", "cut", "cut-token", "binary", "empty"],
)
def test_a_file_dashpot_cannot_read_to_its_end_is_said_to_be_so(
    home: Path, content: str | bytes, found: bool
) -> None:
    snapshot(home, content)

    *findings, unknown = report(home)

    assert [OTHERS in line for line in findings] == [True] * found
    assert unknown == (
        "could not tell which variables some Codex shell snapshots in "
        f"{home / 'shell_snapshots'} hold: 1 not in a form Dashpot can read"
    )


def test_the_files_and_bytes_read_are_bounded(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    size = len(EXPORTS + TOKEN)
    monkeypatch.setattr(codex_snapshots, "FILE_BYTES", size)
    monkeypatch.setattr(codex_snapshots, "TOTAL_BYTES", 3 * size)
    snapshot(home, name="exact.1.sh")
    snapshot(home, EXPORTS + TOKEN + "\n", name="large.2.sh", age=timedelta(minutes=6))
    snapshot(home, name="beyond.3.sh", age=timedelta(minutes=7))

    [found, unknown] = report(home)
    assert found.startswith("1 Codex shell snapshot in")
    assert unknown.endswith("hold: 2 past the size Dashpot reads")

    monkeypatch.setattr(codex_snapshots, "FILES_EXAMINED", 2)
    assert "1 or more past the first 2 files" in report(home)[-1]


def test_many_names_are_cut_short(home: Path) -> None:
    exports = "".join(f"export KEY_{n}={SECRET_VALUE}\n" for n in range(10))
    snapshot(home, EXPORTS + exports)

    [line] = report(home)

    assert "KEY_6, KEY_7 and 2 more (mode 0644)" in line


def test_a_snapshot_that_goes_while_it_is_read_is_passed_over(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot(home)
    snapshot(home, name="gone.2.sh", mode=0o604)
    read = codex_snapshots._content

    def going(path: Path, size: int) -> bytes:
        if path.name == "gone.2.sh":
            path.unlink()
        return read(path, size)

    monkeypatch.setattr(codex_snapshots, "_content", going)

    [line] = report(home)
    assert "(mode 0644)" in line


def test_a_snapshot_that_goes_while_the_directory_is_listed_is_passed_over(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gone = snapshot(home, name="gone.1.sh")
    snapshot(home, name="kept.2.sh", mode=0o604)
    scan = os.scandir

    def going(path: Path) -> contextlib.AbstractContextManager[Iterator[object]]:
        with scan(path) as entries:
            listed = list(entries)
        gone.unlink()
        return contextlib.nullcontext(iter(listed))

    monkeypatch.setattr(codex_snapshots.os, "scandir", going)

    [line] = report(home)
    assert line.startswith("1 Codex shell snapshot in")
    assert "(mode 0604)" in line


def test_a_file_replaced_by_a_pipe_is_not_read(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot(home)
    read = codex_snapshots._content
    writers: list[int] = []

    def replaced(path: Path, size: int) -> bytes:
        path.unlink()
        os.mkfifo(path, 0o644)
        # A writer that has sent nothing: a read would find no data yet.
        writers.append(os.open(path, os.O_RDWR))
        return read(path, size)

    monkeypatch.setattr(codex_snapshots, "_content", replaced)

    [line] = report(home)
    os.close(writers.pop())
    assert line.endswith("hold: 1 that cannot be opened")


def test_a_file_replaced_by_a_link_is_not_followed(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = home / "elsewhere"
    target.write_text(EXPORTS + TOKEN)
    path = snapshot(home)
    read = codex_snapshots._content

    def replaced(path: Path, size: int) -> bytes:
        path.unlink()
        path.symlink_to(target)
        return read(path, size)

    monkeypatch.setattr(codex_snapshots, "_content", replaced)

    [line] = report(home)
    assert line.endswith("hold: 1 that cannot be opened")
    # A link that was there all along is no file Codex wrote.
    assert path.is_symlink()
    assert report(home) == []


def test_what_codex_would_not_write_is_left_alone(home: Path) -> None:
    snapshot(home, name="notes.txt")
    (home / "shell_snapshots" / "directory.1.sh").mkdir()
    os.mkfifo(home / "shell_snapshots" / "pipe.1.sh", 0o644)

    assert report(home) == []

    snapshot(home, name="thread.tmp-17")
    assert len(report(home)) == 1


def test_a_directory_that_cannot_be_listed_leaves_it_unknown(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(path: Path) -> object:
        raise PermissionError(13, "Permission denied", str(path))

    monkeypatch.setattr(codex_snapshots.os, "scandir", refuse)

    assert report(home) == [
        "could not tell whether a Codex shell snapshot exposes a credential: "
        f"cannot list {home / 'shell_snapshots'}: Permission denied"
    ]


def test_a_directory_above_that_cannot_be_inspected_leaves_it_unknown(
    home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    snapshot(home)
    read = Path.stat

    def refuse(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
        if path == home.parent:
            raise PermissionError(13, "Permission denied", str(path))
        return read(path, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(Path, "stat", refuse)

    [line] = codex_snapshots.shell_snapshot_status(
        home / "shell_snapshots", CODEX_FOR_AN_HOUR
    )
    assert line.startswith("could not tell whether other users can read")


def test_it_is_told_whatever_the_state_of_the_integration(home: Path) -> None:
    snapshot(home)
    (home / "hooks.json").write_text("{")
    assert len(report(home)) == 1

    environment = IntegrationEnvironment(
        own_processes=CODEX_FOR_AN_HOUR, environ={"CODEX_HOME": str(home)}
    )
    combined = integrations_status(["codex"], environment=environment)
    [codex] = combined.harnesses
    assert sum(OTHERS in line for line in codex.messages) == 1


def test_the_command_neither_prints_nor_records_a_value_and_changes_nothing(
    home: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv(LEVEL_VARIABLE, "full")
    path = snapshot(home, EXPORTS + TOKEN + f"{SECRET_VALUE}\n", age=timedelta(days=30))
    before = path.stat()
    events = tmp_path / "events"

    # The real list of processes: this test's start is after the file's.
    code = cli.main(
        ["integrate", "codex", "--status"], event_log=EventLogDestination(events)
    )

    printed = capsys.readouterr()
    assert code == 0
    assert "holds GH_TOKEN (mode 0644)" in printed.out
    recorded = written_text(events)
    assert '"command.outcome"' in recorded
    for text in (printed.out, printed.err, recorded):
        assert SECRET_VALUE not in text
    # Nor is a name recorded.
    assert "GH_TOKEN" not in recorded
    after = path.stat()
    assert (after.st_mode, after.st_mtime_ns, after.st_size) == (
        before.st_mode,
        before.st_mtime_ns,
        before.st_size,
    )


def test_a_large_awkward_snapshot_is_read_in_time(home: Path) -> None:
    value = "\\\\" * (codex_snapshots.FILE_BYTES // 4)
    snapshot(home, EXPORTS + f'declare -x A_KEY="{value}"\n')

    started = time.monotonic()
    [line] = report(home)

    assert "holds A_KEY" in line
    assert time.monotonic() - started < 10

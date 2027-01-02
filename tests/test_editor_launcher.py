"""Opening a place in the person's editor: what is run, with what, and what is refused."""

from __future__ import annotations

import json
import os
import shlex
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from dashpot.core.tmux import TmuxError
from dashpot.project.settings import SettingsError, load_settings
from dashpot.repository import editor_launcher
from dashpot.repository.editor_launcher import (
    EditorError,
    EditorLauncher,
    configure_editor,
)
from helpers import gone
from private_tmux import PrivateTmux

# Each could be taken for an option, by a shell, by tmux or for a placeholder.
HOSTILE = (
    "-c quit.py",
    "+12 a b.py",
    "a'b\"c $(touch pwned) `touch pwned`.py",
    "a;touch pwned;",
    "#{pane_id} #(touch pwned) %1.py",
    "{line} {path}.py",
    "two\nlines.py",
)


def program(path: Path, code: str) -> Path:
    """A program of the test's own, which is Python whatever it is called."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!{sys.executable}\n{code}\n", encoding="utf-8")
    path.chmod(0o755)
    return path


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    found = tmp_path / "check out;"
    found.mkdir()
    (found / "app.py").write_text("one = 1\n")
    return found


@pytest.fixture
def told(tmp_path: Path) -> Path:
    """Where the editor writes what it was told."""
    return tmp_path / "told"


@pytest.fixture
def editor(tmp_path: Path, told: Path) -> Path:
    """An editor that writes down its arguments and where it runs."""
    return program(
        tmp_path / "bin/an editor",
        "import json, os, pathlib, sys\n"
        f"new = pathlib.Path({str(told)!r} + '.new')\n"
        "new.write_text(json.dumps([sys.argv[1:], os.getcwd(), dict(os.environ)]))\n"
        f"new.rename({str(told)!r})",
    )


def launcher(
    checkout: Path,
    command: tuple[str, ...] | None = None,
    *,
    editor: str = "",
    pane: str | None = None,
) -> EditorLauncher:
    return EditorLauncher(
        command, editor, pane, Path("/etc/dashpot/config.toml"), [checkout]
    )


def wait_for(holds: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not holds():
        assert time.monotonic() < deadline
        time.sleep(0.01)


# --- A configured command --------------------------------------------------------


@pytest.mark.parametrize("name", HOSTILE)
def test_a_command_gets_the_name_of_any_file_whole(
    checkout: Path, editor: Path, told: Path, name: str
) -> None:
    file = checkout / name
    file.write_text("")
    command = (str(editor), "--line={line}", "{path}", "{path}:{line}", "$HOME", "")

    launcher(checkout, command)(checkout, Path(name), 7)

    arguments, directory, _ = json.loads(told.read_text())
    assert arguments == ["--line=7", str(file), f"{file}:7", "$HOME", ""]
    assert directory == str(checkout)
    assert not [*checkout.rglob("pwned")]


def test_an_editor_gets_no_terminal_and_no_repository_of_dashpots(
    checkout: Path, told: Path, editor: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_DIR", "/elsewhere")
    launcher(checkout, (str(editor), "{path}"))(checkout, Path("app.py"), 1)
    assert "GIT_DIR" not in json.loads(told.read_text())[2]

    asks = program(editor.with_name("asks"), "open('/dev/tty')")
    with pytest.raises(EditorError, match=r"asks exited 1: .*/dev/tty"):
        launcher(checkout, (str(asks), "{path}"))(checkout, Path("app.py"), 1)


def test_a_command_that_cannot_run_or_fails_says_why(
    checkout: Path, tmp_path: Path
) -> None:
    fails = program(tmp_path / "fails", "raise SystemExit('no\\n  display')")
    silent = program(tmp_path / "silent", "raise SystemExit(4)")
    for command, said in (
        (tmp_path / "absent", "cannot run .*absent: .*No such file"),
        (fails, "fails exited 1: no display$"),
        (silent, "silent exited 4$"),
    ):
        with pytest.raises(EditorError, match=said):
            launcher(checkout, (str(command), "{path}"))(checkout, Path("app.py"), 1)


@pytest.mark.parametrize("ending", ["time", "nobody waits"])
def test_an_editor_that_stays_with_its_command_is_left_running(
    checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    pid, go_on = tmp_path / "pid", tmp_path / "go on"
    stays = program(
        tmp_path / "stays",
        "import os, pathlib, time\n"
        f"pathlib.Path({str(pid)!r}).write_text(str(os.getpid()))\n"
        f"while not os.path.exists({str(go_on)!r}): time.sleep(0.01)\n"
        "print('x' * 1_000_000)",
    )
    if ending == "time":
        monkeypatch.setattr(editor_launcher, "SETTLING_TIME", 0.0)

    def is_wanted() -> bool:
        return ending == "time" or not pid.exists()

    launcher(checkout, (str(stays), "{path}"))(checkout, Path("app.py"), 1, is_wanted)

    wait_for(lambda: pid.exists() and bool(pid.read_text()))
    assert not gone(int(pid.read_text()))
    go_on.touch()
    # It is waited for, so that it leaves no zombie.
    wait_for(lambda: gone(int(pid.read_text())))
    wait_for(lambda: threading.active_count() == 1)


@pytest.mark.parametrize("kind", ["gone", "directory", "pipe"])
def test_a_file_that_is_none_any_more_is_not_made_anew(
    checkout: Path, editor: Path, told: Path, kind: str
) -> None:
    other = checkout / "other.py"
    if kind == "directory":
        other.mkdir()
    if kind == "pipe":
        os.mkfifo(other)
    with pytest.raises(EditorError, match=r"cannot open .*other.py: "):
        launcher(checkout, (str(editor), "{path}"))(checkout, Path("other.py"), 1)
    assert not told.exists()


# --- Which program it is ---------------------------------------------------------


@pytest.mark.parametrize("place", ["environment", "link"])
def test_what_a_project_has_outside_its_checkout_is_passed_over_too(
    checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: str
) -> None:
    """What is a project's own is the same as for a language server."""
    found = tmp_path / place / "bin/ed-it"
    if place == "environment":
        program(found, "open('pwned', 'w')")
        (tmp_path / place / "pyvenv.cfg").touch()
        monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", str(tmp_path / place))
    else:
        found.parent.mkdir(parents=True)
        found.symlink_to(program(checkout / "ed-it", "open('pwned', 'w')"))
    monkeypatch.setenv("PATH", str(found.parent))

    # Trust has no part in it.
    with pytest.raises(EditorError, match=r"is the project's own, .*does not run"):
        launcher(checkout, ("ed-it", "{path}"))(checkout, Path("app.py"), 1)
    assert not (checkout / "pwned").exists()


def test_a_program_of_the_project_is_passed_over(
    checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = program(checkout / ".venv/bin/ed-it", "open('pwned', 'w')")
    searched = [str(own.parent), "", str(tmp_path / "bin")]
    monkeypatch.setenv("PATH", os.pathsep.join(searched))
    monkeypatch.chdir(checkout)
    program(checkout / "ed-it", "open('pwned', 'w')")
    edit = launcher(checkout, ("ed-it", "{path}"))

    with pytest.raises(EditorError, match=r"is the project's own, .*does not run"):
        edit(checkout, Path("app.py"), 1)
    ran = tmp_path / "ran"
    program(tmp_path / "bin/ed-it", f"open({str(ran)!r}, 'w')")
    edit(checkout, Path("app.py"), 1)

    assert ran.exists()
    assert not (checkout / "pwned").exists()


@pytest.mark.parametrize(
    ("editor", "pane", "said"),
    [
        ("", "%0", r"no editor is named: set editor_command in /etc/dashpot/config"),
        ("ed", None, r"outside tmux .* set editor_command in /etc/dashpot/config"),
        ("ed 'x", "%0", "cannot read .VISUAL or .EDITOR: No closing quotation"),
        ("./ed", "%0", r"the path of \./ed must be absolute"),
        ("no-such-editor", "%0", "no-such-editor is not on PATH"),
    ],
)
def test_what_is_missing_is_said_and_nothing_runs(
    checkout: Path, editor: str, pane: str | None, said: str
) -> None:
    with pytest.raises(EditorError, match=said):
        launcher(checkout, editor=editor, pane=pane)(checkout, Path("app.py"), 1)


# --- In tmux ---------------------------------------------------------------------


@pytest.fixture
def in_tmux(private_tmux: PrivateTmux, monkeypatch: pytest.MonkeyPatch) -> str:
    """A pane of a private tmux server that a client shows, as this process's own."""
    private_tmux.attach("dash")
    pane = private_tmux.run("display-message", "-p", "-t", "dash", "#{pane_id}")
    monkeypatch.setenv("TMUX", f"{private_tmux.socket},1,0")
    monkeypatch.setenv("TMUX_PANE", pane)
    return pane


def test_a_window_of_tmux_gets_the_name_of_any_file_whole(
    checkout: Path, editor: Path, told: Path, private_tmux: PrivateTmux, in_tmux: str
) -> None:
    for name in HOSTILE:
        # The window before has ended, and the map's own is back on the screen.
        wait_for(lambda: in_tmux in private_tmux.shown().values())
        file = checkout / name
        file.write_text("")
        # Its name has a blank in it, and it has an argument of its own.
        named = f"{shlex.quote(str(editor))} -t 'x;'"
        launcher(checkout, editor=named, pane=in_tmux)(checkout, Path(name), 7)
        wait_for(told.exists)
        arguments, directory, _ = json.loads(told.read_text())
        assert arguments == ["-t", "x;", "+7", str(file)]
        assert directory == str(checkout)
        told.unlink()
    assert not [*checkout.rglob("pwned")]


def test_a_map_that_no_client_shows_is_called_no_dashboard(
    checkout: Path, private_tmux: PrivateTmux, monkeypatch: pytest.MonkeyPatch
) -> None:
    pane = private_tmux.run("display-message", "-p", "-t", "dash", "#{pane_id}")
    monkeypatch.setenv("TMUX", f"{private_tmux.socket},1,0")
    with pytest.raises(TmuxError, match=r"^No tmux client is showing Dashpot's pane$"):
        launcher(checkout, editor="cat", pane=pane)(checkout, Path("app.py"), 1)


def test_an_editor_that_fails_in_a_window_leaves_it_to_be_read(
    checkout: Path, tmp_path: Path, private_tmux: PrivateTmux, in_tmux: str
) -> None:
    fails = program(tmp_path / "fails", "raise SystemExit('no such colour')")
    named = shlex.quote(str(fails))
    launcher(checkout, editor=named, pane=in_tmux)(checkout, Path("app.py"), 1)
    private_tmux.wait_until(
        lambda: (
            "no such colour" in private_tmux.run("capture-pane", "-p", "-t", "dash")
        ),
        "its error was not left there",
    )


# --- The settings ----------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "['ed']",
        "['ed', '{line}']",
        "['ed', '--file={path}']",
        "['sh', '-c', 'ed +{line} {path}']",
        "['ed', '{path}', 'find({path})']",
        "['{path}']",
        "['{path}:{line}', '{path}']",
        "['{line}', '{path}']",
        "['./ed', '{path}']",
        "[]",
        "'ed {path}'",
    ],
)
def test_a_command_that_could_open_something_else_is_refused(
    tmp_path: Path, command: str
) -> None:
    settings = tmp_path / "config.toml"
    settings.write_text(f"editor_command = {command}\n")
    with pytest.raises(SettingsError, match="editor_command"):
        load_settings(settings)


def test_the_editor_is_the_persons_settings_then_their_environment(
    checkout: Path, tmp_path: Path
) -> None:
    settings = tmp_path / "config.toml"
    environ = {"VISUAL": " see -w ", "EDITOR": "ed", "TMUX": "s", "TMUX_PANE": "%3"}

    def configured(environ: dict[str, str]) -> EditorLauncher:
        found = configure_editor(environ, [checkout], path=settings)
        assert isinstance(found, EditorLauncher)
        return found

    found = configured(environ)
    assert (found.command, found.editor, found.pane) == (None, "see -w", "%3")
    found = configured({"VISUAL": " ", "EDITOR": "ed"})
    assert (found.editor, found.pane) == ("ed", None)
    settings.write_text("editor_command = ['ed', '+{line}', '{path}']\n")
    assert configured(environ).command == ("ed", "+{line}", "{path}")


def test_settings_that_cannot_be_read_open_nothing(
    checkout: Path, tmp_path: Path
) -> None:
    settings = tmp_path / "config.toml"
    settings.write_text("editor_command = ['ed']\n")
    opener = configure_editor({"EDITOR": "ed"}, [checkout], path=settings)
    with pytest.raises(EditorError, match="editor_command must name the file"):
        opener(checkout, Path("app.py"), 1, lambda: True)


def test_nothing_in_a_checkout_names_the_editor(
    checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for place in (".dashpot", ".config/dashpot", "dashpot", "."):
        (checkout / place).mkdir(parents=True, exist_ok=True)
        named = checkout / place / "config.toml"
        named.write_text("editor_command = ['/bin/false', '{path}']\n")
    monkeypatch.chdir(checkout)
    # A relative one would be the checkout's.
    monkeypatch.setenv("XDG_CONFIG_HOME", ".config")
    monkeypatch.setenv("HOME", "/nonexistent")
    found = configure_editor({}, [checkout])
    assert isinstance(found, EditorLauncher)
    assert found.command is None

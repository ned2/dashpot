"""The language server of the dashboard's Code Map: when it runs, and that it ends."""

from __future__ import annotations

import asyncio
import os
import pty
import select
import signal
import subprocess
import sys
import termios
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from textual import events

from app_harness import await_screen
from code_server import CodeServer, wait_for
from dashpot.codeflow import channel
from dashpot.codeflow.channel import send_place
from dashpot.codeflow.model import CodeMapError
from dashpot.repository.cleanup import (
    CleanupConfirmation,
    CleanupReport,
    WorktreeCleanupRequest,
    inspect_cleanup,
    perform_cleanup,
)
from dashpot.ui import code_map as code_map_module
from dashpot.ui.app import current_screen
from dashpot.ui.file_functions import FileFunctionsView
from dashpot.ui.function_map import FunctionMapView
from dashpot.ui.information_screen import InformationScreen
from dashpot.ui.legend import LegendScreen
from factories import git, write_project_config
from helpers import gone, required, wait_until
from test_code_map_screen import Finder, Shown, dashboard
from test_ui_function_map import shown_text

pytestmark = pytest.mark.usefixtures("runtime_directory")

DASHPOT = str(Path(sys.executable).parent / "dashpot")


@pytest.fixture
def server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> CodeServer:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return CodeServer(tmp_path, monkeypatch)


@pytest.fixture
def finder(server: CodeServer) -> Finder:
    return Finder(server.root)


async def to_function(shown: Shown, name: str = "main") -> None:
    """Show the map, and select a function in the list of ``app.py``."""
    await shown.read()
    for _ in range(20):
        if shown.map.step.selected_path == Path("app.py"):
            break
        await shown.press("left")
    await shown.press("enter")
    await shown.until(lambda: isinstance(shown.map.step, FileFunctionsView))
    for _ in range(20):
        if f"[{name}]" in shown.text:
            return
        await shown.press("down")
    raise AssertionError(shown.status)


def selected(shown: Shown) -> str:
    """What is selected in the map of a function, once it is read."""
    step = shown.map.step
    assert isinstance(step, FunctionMapView)
    node = step._node()
    if node is None or node.entry is None:
        return "" if node is None else "its focus"
    return "" if node.entry.symbol is None else node.entry.symbol.name


async def into_function(shown: Shown, name: str = "main") -> None:
    """Go into the map of a function."""
    await to_function(shown, name)
    await shown.press("enter")
    await shown.until(lambda: isinstance(shown.map.step, FunctionMapView))


def linked_worktree(server: CodeServer, name: str = "linked") -> Path:
    """A Worktree of the project on a Branch of its own, with the same files."""
    who = ("-c", "user.name=a", "-c", "user.email=a@example.com")
    if not git(server.root, "branch", "--list"):
        git(server.root, "add", ".")
        git(server.root, *who, "commit", "-qm", "All")
    path = server.root.parent / name
    git(server.root, "worktree", "add", "-q", "-b", name, str(path))
    return path.resolve()


def removed(
    path: Path,
    vacated: Callable[[Path], object],
    *,
    fingerprint: str | None = None,
) -> CleanupReport:
    """Perform a Cleanup of a Worktree as the dashboard does."""
    request = WorktreeCleanupRequest(path, path)
    preview = inspect_cleanup(request)
    (target,) = (one for one in preview.targets if one.kind == "worktree")
    return perform_cleanup(
        CleanupConfirmation(
            request, fingerprint or preview.fingerprint, (target.identity,)
        ),
        vacated=vacated,  # ty: ignore[invalid-argument-type]
    )


# --- When it starts ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_it_starts_as_the_first_function_is_gone_into(
    finder: Finder, server: CodeServer
) -> None:
    async with dashboard(finder) as shown:
        await to_function(shown)
        assert server.starts == 0
        await shown.press("enter")
        await shown.until(lambda: isinstance(shown.map.step, FunctionMapView))
        assert server.starts == 1
        # Out and into another: the same one answers.
        await shown.press("backspace", "down", "enter")
        await shown.until(lambda: isinstance(shown.map.step, FunctionMapView))
        assert server.starts == 1
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_going_in_and_out_quickly_starts_one(
    finder: Finder, server: CodeServer
) -> None:
    server.behave("silent start")
    async with dashboard(finder) as shown:
        await to_function(shown)
        for _ in range(3):
            await shown.pilot.press("enter", "backspace", "enter")
        await wait_until(lambda: server.has_met, timeout=15)
        # Past when a read stops waiting for the one before it, and starts another.
        ends = time.monotonic() + 30
        while server.starts < 2:
            assert time.monotonic() < ends
            assert len([one for one in server.pids if not gone(one)]) <= 2
            await asyncio.sleep(0.01)
        assert len([one for one in server.pids if not gone(one)]) <= 2
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_a_projects_own_server_waits_for_trust_given_elsewhere(
    finder: Finder, server: CodeServer
) -> None:
    server.give_project(is_trusted=False)
    server.trust(None)
    server.program.unlink()
    async with dashboard(finder, size=(80, 24)) as shown:
        await to_function(shown)
        await shown.press("enter")
        await shown.until(lambda: "dashpot trust add" in shown.message)
        assert isinstance(shown.map.step, FileFunctionsView)
        assert server.starts == 0

        server.trust(True)
        await shown.press("enter")
        await shown.until(lambda: isinstance(shown.map.step, FunctionMapView))
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_v_opens_the_selection_of_a_functions_map(
    finder: Finder, server: CodeServer
) -> None:
    async with dashboard(finder) as shown:
        await into_function(shown)
        await shown.press("v")
        await shown.until(lambda: bool(finder.opened))
        assert finder.opened == [(server.root, Path("app.py"), 4)]


# --- When it stops ----------------------------------------------------------------


@pytest.mark.parametrize("mode", ["", "silent start", "silent"])
@pytest.mark.asyncio
async def test_another_worktree_is_mapped_once_the_server_has_ended(
    finder: Finder, server: CodeServer, mode: str
) -> None:
    linked = linked_worktree(server)
    async with dashboard(finder) as shown:
        await to_function(shown)
        server.behave(mode)
        await shown.press("enter")
        await wait_until(lambda: bool(server.pids), timeout=15)
        former = set(server.pids)
        await shown.screen.show_checkout(linked)
        assert all(gone(one) for one in former)
        server.behave("")
        await into_function(shown)
        assert shown.map.root == linked
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_no_other_map_opens_while_the_server_is_being_stopped(
    finder: Finder, server: CodeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    linked = linked_worktree(server)
    may_end = threading.Event()
    async with dashboard(finder) as shown:
        await into_function(shown)
        former = shown.map
        close = former.close

        def slowly() -> None:
            assert may_end.wait(10)
            close()

        monkeypatch.setattr(former, "close", slowly)
        # As from a row of the dashboard, and the Code Map shown meanwhile.
        await shown.leave()
        changing = shown.app.run_worker(shown.screen.show_checkout(linked))
        await wait_until(lambda: shown.screen._former is former)
        shown.app.action_show_code_map()
        await asyncio.sleep(0.3)
        assert shown.is_shown
        assert finder.asked == [None]
        may_end.set()
        await changing.wait()
        await shown.until(lambda: finder.asked == [None, linked])
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_an_idle_server_is_stopped_and_the_next_question_starts_another(
    finder: Finder, server: CodeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(code_map_module, "IDLE_CHECK", 0.1)
    async with dashboard(finder) as shown:
        await into_function(shown)
        step = shown.map.step
        await shown.pilot.pause(0.5)
        assert not all(gone(one) for one in server.pids)
        monkeypatch.setattr(code_map_module, "IDLE_TIME", 0.5)
        await wait_until(lambda: all(gone(one) for one in server.pids), timeout=15)
        # The place, and what was read, are as they were.
        assert shown.map.step is step
        assert server.starts == 1
        server.write("lib.py", (server.root / "lib.py").read_text() + "\n")
        await shown.press("r")
        await wait_until(lambda: server.starts == 2, timeout=15)
    server.assert_nothing_is_left()


# --- Before a Cleanup -------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_cleanup_stops_it_before_git_removes_its_worktree(
    finder: Finder, server: CodeServer
) -> None:
    linked = linked_worktree(server)
    async with dashboard(finder) as shown:
        await shown.screen.show_checkout(linked)
        await into_function(shown)
        await shown.leave()
        running = set(server.pids)

        report = await shown.app.off_loop(lambda: removed(linked, shown.app.vacated))
        assert report.succeeded
        assert not linked.exists()
        assert all(gone(one) for one in running)

        await shown.show()
        await shown.until(lambda: shown.strip["In doubt"] == "checkout is gone")
        # What was read can still be looked at, and nothing starts where it was.
        assert isinstance(shown.map.step, FunctionMapView)
        await shown.press("r")
        await shown.until(lambda: "the checkout is gone" in shown.message)
        assert set(server.pids) == running

        # A Cleanup elsewhere that Git refuses changes nothing of that.
        with shown.app.vacated(server.root):
            pass
        await shown.leave()
        await shown.show()
        await shown.pilot.pause(0.3)
        # That it could not be read was said until the next key.
        await shown.press("up")
        assert "a Cleanup removed this checkout" in shown.map.heading.standing
        assert "checkout is gone" in shown.strip["In doubt"]
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_a_cleanup_that_is_refused_or_of_another_worktree_leaves_it(
    finder: Finder, server: CodeServer
) -> None:
    linked, other = linked_worktree(server), linked_worktree(server, "other")
    async with dashboard(finder) as shown:
        await shown.screen.show_checkout(linked)
        await into_function(shown)
        vacated = shown.app.vacated

        stale = await shown.app.off_loop(
            lambda: removed(linked, vacated, fingerprint="0" * 16)
        )
        assert stale.changed
        assert (await shown.app.off_loop(lambda: removed(other, vacated))).succeeded
        assert not any(gone(one) for one in server.pids)
        assert server.starts == 1
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_where_git_keeps_the_worktree_the_next_question_starts_one(
    finder: Finder, server: CodeServer
) -> None:
    async with dashboard(finder) as shown:
        await into_function(shown)

        def kept() -> None:
            with shown.app.vacated(server.root):
                assert all(gone(one) for one in server.pids)
                # Nothing starts meanwhile, whatever is asked.
                with pytest.raises(CodeMapError, match="is being removed"):
                    shown.map.reader_for(Path("app.py")).at(Path("app.py"), 10)

        await shown.app.off_loop(kept)
        assert server.starts == 1
        server.write("lib.py", (server.root / "lib.py").read_text() + "\n")
        await shown.press("r")
        await wait_until(lambda: server.starts == 2, timeout=15)
        # What removes it later is no Cleanup of this dashboard's.
        server.root.rename(server.root.with_name("kept"))
        await shown.leave()
        await shown.show()
        await shown.until(lambda: "checkout is gone" in shown.strip["In doubt"])
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_a_first_function_waits_for_a_cleanup_to_end(
    finder: Finder, server: CodeServer
) -> None:
    async with dashboard(finder) as shown:
        await to_function(shown)
        with shown.app.vacated(server.root):
            await shown.press("enter")
            await shown.until(lambda: "is being removed" in shown.message)
        assert server.starts == 0
        await shown.press("enter")
        await shown.until(lambda: isinstance(shown.map.step, FunctionMapView))


@pytest.mark.asyncio
async def test_none_is_left_in_a_checkout_that_something_else_removed(
    finder: Finder, server: CodeServer
) -> None:
    async with dashboard(finder) as shown:
        await into_function(shown)
        await shown.leave()
        server.root.rename(server.root.with_name("kept"))
        await shown.show()
        await shown.until(lambda: "checkout is gone" in shown.strip["In doubt"])
        await wait_until(lambda: all(gone(one) for one in server.pids), timeout=15)


@pytest.mark.parametrize("mode", ["wait", "silent"])
def test_none_is_left_where_the_checkout_goes_during_a_read(
    server: CodeServer, mode: str
) -> None:
    reader = server.reader(timeout=3)
    server.behave(mode)
    problems: list[BaseException] = []

    def read() -> None:
        try:
            reader.at(Path("app.py"), 10)
        except CodeMapError as exc:
            problems.append(exc)

    thread = threading.Thread(target=read)
    thread.start()
    wait_for(lambda: server.has_met, "it was never asked")
    server.root.rename(server.root.with_name("kept"))
    # As the map does when it sees that its checkout is gone.
    reader.stop_if_idle(0)
    server.behave("")
    thread.join(20)
    assert problems
    server.assert_nothing_is_left()


def test_an_idle_check_stops_a_server_whose_checkout_is_gone(
    server: CodeServer,
) -> None:
    reader = server.reader()
    reader.at(Path("app.py"), 10)
    reader.stop_if_idle(600)
    assert not any(gone(one) for one in server.pids)
    server.root.rename(server.root.with_name("kept"))
    reader.stop_if_idle(600)
    server.assert_nothing_is_left()


# --- What runs while it is out of sight -------------------------------------------


@pytest.mark.asyncio
async def test_nothing_is_read_ahead_while_another_screen_is_shown(
    finder: Finder, server: CodeServer
) -> None:
    server.behave("wait")
    async with dashboard(finder) as shown:
        await to_function(shown)
        await shown.pilot.press("enter")
        await wait_until(lambda: server.has_met, timeout=15)
        await shown.leave()
        server.behave("")
        # What was asked for is read to its end.
        await shown.until(lambda: isinstance(shown.map.step, FunctionMapView))
        step = shown.map.step
        assert isinstance(step, FunctionMapView)
        await wait_until(lambda: step._position is not None, timeout=15)
        await shown.pilot.pause(0.5)
        assert required(step._position).ahead == {}
        await shown.show()
        await wait_until(lambda: bool(required(step._position).ahead), timeout=15)


# --- Places that are sent ---------------------------------------------------------


@pytest.mark.asyncio
async def test_goto_reaches_the_map_from_any_peer_screen(
    finder: Finder, server: CodeServer
) -> None:
    async with dashboard(finder) as shown:

        async def send(line: int) -> bool:
            return await shown.app.off_loop(
                lambda: send_place(server.root, Path("app.py"), line)
            )

        # Nothing of it exists before it is first shown.
        assert not await send(4)
        await shown.read()
        await wait_until(
            lambda: bool(list((channel._directory()).glob("*.sock"))), timeout=10
        )
        await shown.leave()
        assert await send(4)
        await shown.until(lambda: shown.is_shown)
        await shown.until(lambda: isinstance(shown.map.step, FunctionMapView))

        # What a person has open over it stays.
        await shown.pilot.press("question_mark")
        information = await await_screen(shown.app, InformationScreen)
        with pytest.raises(CodeMapError, match="shows something else over the map"):
            await send(9)
        assert current_screen(shown.app) is information
        await shown.pilot.press("escape")
        await shown.until(lambda: shown.is_shown)

        # One whose checkout is gone has nothing to go to.
        shown.screen._is_gone = True
        with pytest.raises(CodeMapError, match="its checkout is gone"):
            await send(9)
        shown.screen._is_gone = False

        linked = linked_worktree(server)
        await shown.screen.show_checkout(linked)
        assert not await send(4)
    assert not list(channel._directory().glob("*.sock"))


@pytest.mark.parametrize("from_key", ["1", "2", "3"])
@pytest.mark.asyncio
async def test_a_place_sent_from_another_terminal_has_the_keys_as_this_is_gone_back_to(
    finder: Finder, server: CodeServer, from_key: str
) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        imports = shown.map.step
        await wait_until(
            lambda: bool(list(channel._directory().glob("*.sock"))), timeout=10
        )
        await shown.press(from_key)
        if from_key != "3":
            # Not the one that Textual would take by itself.
            await shown.press("tab")
        left = shown.app.focused
        assert left is not None
        shown.app.post_message(events.AppBlur())
        await shown.until(lambda: shown.app.focused is None)
        assert await asyncio.to_thread(send_place, server.root, Path("app.py"), 10)
        await shown.until(lambda: isinstance(shown.map.step, FunctionMapView))
        await shown.until(lambda: selected(shown) == "its focus")

        # No key can come between the two that is for the step before.
        shown.app.post_message(events.AppFocus())
        shown.app.post_message(events.Key("right", None))
        await shown.until(lambda: selected(shown) == "load")
        assert shown.app.focused is shown.map.step.keys
        await shown.press("backspace")
        await shown.until(lambda: shown.map.step is imports)
        assert shown.app.focused is imports.keys

        await shown.press(from_key)
        assert shown.app.focused is left


@pytest.mark.asyncio
async def test_a_list_that_is_hidden_meanwhile_does_not_get_the_keys_back(
    finder: Finder,
) -> None:
    async with dashboard(finder) as shown:
        await shown.read()
        await shown.press("2")
        issues = shown.app.query_screen.query_one("#issues")
        issues.focus()
        await shown.until(lambda: shown.app.focused is issues)
        shown.app.post_message(events.AppBlur())
        await shown.until(lambda: shown.app.focused is None)
        # Too short for both lists.
        await shown.pilot.resize_terminal(120, 9)
        await shown.until(
            lambda: not all(one.display for one in issues.ancestors_with_self)
        )
        shown.app.show_peer("code-map")
        await shown.until(lambda: shown.is_shown)
        shown.app.post_message(events.AppFocus())
        await shown.until(lambda: shown.app.app_focus)
        await shown.press("2")
        assert shown.app.focused is not issues


@pytest.mark.parametrize("comes_back", ["before it closes", "after it closed"])
@pytest.mark.asyncio
async def test_a_function_read_under_a_temporary_screen_has_the_keys_after_it(
    finder: Finder, server: CodeServer, comes_back: str
) -> None:
    server.behave("wait")
    async with dashboard(finder) as shown:
        await to_function(shown)
        listed = shown.map.step
        await shown.press("enter")
        await wait_until(lambda: server.has_met, timeout=15)
        shown.app.post_message(events.AppBlur())
        await shown.until(lambda: shown.app.focused is None)
        # As one that had to be read first comes while the terminal is left.
        legend = LegendScreen(())
        await shown.app.push_screen(legend)
        with pytest.raises(CodeMapError, match="shows something else over the map"):
            await asyncio.to_thread(send_place, server.root, Path("lib.py"), 1)

        server.behave("")
        await wait_until(
            lambda: isinstance(shown.map.step, FunctionMapView), timeout=15
        )
        assert current_screen(shown.app) is legend
        if comes_back == "before it closes":
            shown.app.post_message(events.AppFocus())
            await wait_until(lambda: shown.app.app_focus)
        await shown.app.pop_screen()
        await shown.until(lambda: shown.is_shown)
        if comes_back == "after it closed":
            shown.app.post_message(events.AppFocus())
        shown.app.post_message(events.Key("right", None))
        await shown.until(lambda: selected(shown) == "save")
        assert shown.app.focused is shown.map.step.keys
        await shown.press("backspace")
        await shown.until(lambda: shown.map.step is listed)
        assert shown.app.focused is listed.keys


@pytest.mark.parametrize("from_key", ["1", "3"])
@pytest.mark.asyncio
async def test_goto_finds_no_map_in_a_dashboard_that_is_closing(
    finder: Finder,
    server: CodeServer,
    monkeypatch: pytest.MonkeyPatch,
    from_key: str,
) -> None:
    may_end = threading.Event()
    async with dashboard(finder) as shown:
        await into_function(shown)
        close = shown.map.close

        def slowly() -> None:
            assert may_end.wait(10)
            close()

        monkeypatch.setattr(shown.map, "close", slowly)
        await shown.pilot.press(from_key)
        shown.app.exit()
        sent = await asyncio.to_thread(send_place, server.root, Path("app.py"), 4)
        assert not sent
        may_end.set()
    server.assert_nothing_is_left()


@pytest.mark.asyncio
async def test_an_exit_as_the_map_begins_to_listen_leaves_no_socket(
    finder: Finder,
    server: CodeServer,
    runtime_directory: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    begun, may_go_on = asyncio.Event(), asyncio.Event()
    opens = channel.PlaceListener.open

    async def slowly(self: channel.PlaceListener) -> None:
        begun.set()
        await may_go_on.wait()
        await opens(self)

    monkeypatch.setattr(channel.PlaceListener, "open", slowly)
    async with dashboard(finder) as shown:
        shown.app.action_show_code_map()
        await asyncio.wait_for(begun.wait(), 15)
        # As the exit does, before the app has come to close.
        shown.screen.stop_listening()
        may_go_on.set()
        await shown.pilot.pause(0.3)
        assert not list((runtime_directory / "dashpot-map").glob("*.sock"))


@pytest.mark.asyncio
async def test_goto_that_cannot_listen_is_told_of(
    finder: Finder, server: CodeServer, runtime_directory: Path
) -> None:
    (runtime_directory / "dashpot-map").write_text("")
    async with dashboard(finder) as shown:
        await shown.read()
        await shown.until(
            lambda: any(
                one.message.startswith("--goto cannot reach this map")
                for one in shown.app._notifications
            )
        )


# --- As Dashpot ends --------------------------------------------------------------


@pytest.mark.parametrize("ending", ["q", "SIGTERM", "SIGINT", "SIGHUP", "hang-up"])
@pytest.mark.parametrize("mode", ["", "silent start", "silent"])
def test_however_the_dashboard_ends_the_server_ends_with_it(
    server: CodeServer, tmp_path: Path, ending: str, mode: str
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    beside = str(Path(sys.executable).parent)
    environment = {
        **server.environment,
        "PATH": f"{server.environment['PATH']}{os.pathsep}{beside}",
        "HOME": str(home),
        "TERM": "xterm-256color",
        "XDG_RUNTIME_DIR": os.environ["XDG_RUNTIME_DIR"],
    }
    write_project_config(server.root)
    (server.root / "issues").mkdir()
    terminal, command_side = pty.openpty()
    termios.tcsetwinsize(command_side, (30, 100))
    process = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import fcntl, os, sys, termios; fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
            "os.execv(sys.argv[1], sys.argv[1:])",
            DASHPOT,
        ],
        cwd=server.root,
        env=environment,
        stdin=command_side,
        stdout=command_side,
        stderr=command_side,
        start_new_session=True,
    )
    is_open = True
    output = b""
    deadline = time.monotonic() + 40

    def read() -> None:
        nonlocal output
        if select.select([terminal], [], [], 0.05)[0]:
            output += os.read(terminal, 65536)

    def until(holds: Callable[[], bool]) -> None:
        while not holds():
            assert process.poll() is None, shown_text(output)
            assert time.monotonic() < deadline, shown_text(output)
            read()

    try:
        until(lambda: "WORKTREES" in shown_text(output))
        os.write(terminal, b"3")
        until(lambda: "app.py" in shown_text(output))
        server.behave(mode)
        # As an editor goes into the function at its cursor.
        until(lambda: send_place(server.root, Path("app.py"), 10))
        if mode:
            until(lambda: server.has_met)
        else:
            until(lambda: "[start]" in shown_text(output))
        if ending == "hang-up":
            os.close(terminal)
            is_open = False
        elif ending == "q":
            os.write(terminal, b"q")
        else:
            process.send_signal(signal.Signals[ending])
        while process.poll() is None:
            assert time.monotonic() < deadline, "it did not end"
            if is_open:
                read()
            else:
                time.sleep(0.05)
        if is_open:
            wanted = 0 if ending == "q" else 128 + signal.Signals[ending]
            assert process.returncode == wanted
        assert b"Traceback" not in output
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        os.close(command_side)
        if is_open:
            os.close(terminal)
    server.assert_nothing_is_left()


def test_a_server_ends_by_itself_where_dashpot_was_killed(server: CodeServer) -> None:
    script = (
        "import sys; from pathlib import Path\n"
        "from dashpot.codeflow.languages import language_of\n"
        "from dashpot.codeflow.reader import LinkReader\n"
        "one = Path('app.py')\n"
        "LinkReader(Path(sys.argv[1]), language_of(one), timeout=10).at(one, 10)\n"
        "print('read', flush=True); sys.stdin.read()\n"
    )
    with subprocess.Popen(
        [sys.executable, "-c", script, str(server.root)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as process:
        assert required(process.stdout).readline() == "read\n"
        serving, child = server.pids
        process.kill()
    wait_for(lambda: gone(serving), "the server was left")
    if not gone(child):
        os.kill(child, signal.SIGKILL)


@pytest.mark.parametrize("when", ["before", "during"])
def test_closing_waits_for_a_server_that_is_just_starting(
    server: CodeServer, when: str
) -> None:
    server.behave("silent start")
    reader = server.reader()
    problems: list[BaseException] = []

    def read() -> None:
        try:
            reader.at(Path("app.py"), 10)
        except CodeMapError as exc:
            problems.append(exc)

    thread = threading.Thread(target=read)
    if when == "before":
        reader.close()
        thread.start()
    else:
        thread.start()
        wait_for(lambda: bool(server.pids), "it did not start")
        reader.close()
    assert all(gone(one) for one in server.pids)
    thread.join(10)
    assert [str(one) for one in problems] == ["the map was closed"]
    assert server.starts == (0 if when == "before" else 1)

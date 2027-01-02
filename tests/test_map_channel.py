"""Sending a place to an open map: which one it reaches, and what it refuses."""

from __future__ import annotations

import asyncio
import os
import socket
import stat
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from dashpot.codeflow import channel
from dashpot.codeflow.channel import Answer, PlaceListener, send_place
from dashpot.codeflow.model import CodeMapError


@pytest.fixture
def checkout(tmp_path: Path, runtime_directory: Path) -> Path:
    found = tmp_path.resolve() / "checkout"
    (found / "src").mkdir(parents=True)
    (found / "src/app.py").write_text("one = 1\n")
    return found


APP = Path("src/app.py")
Got = list[tuple[Path, int]]


@asynccontextmanager
async def listening(root: Path) -> AsyncGenerator[tuple[PlaceListener, Got]]:
    got: Got = []
    listener = PlaceListener(root, lambda path, line: got.append((path, line)))
    await listener.open()
    try:
        yield listener, got
    finally:
        listener.close()


async def send(root: Path, path: Path = APP, line: int = 3) -> bool:
    return await asyncio.to_thread(send_place, root, path, line)


def sockets(runtime_directory: Path) -> list[Path]:
    return sorted(runtime_directory.glob("dashpot-map/*"))


def leave_dead_socket(path: Path) -> None:
    """What a map that was killed leaves behind."""
    with socket.socket(socket.AF_UNIX) as one:
        one.bind(str(path))
        one.listen()


async def say(path: Path, message: bytes) -> bytes:
    reader, writer = await asyncio.open_unix_connection(path)
    writer.write(message)
    writer.write_eof()
    try:
        return await reader.read()
    finally:
        writer.close()


@pytest.mark.asyncio
async def test_a_place_reaches_the_map_of_its_checkout_alone(
    checkout: Path, runtime_directory: Path
) -> None:
    assert not await send(checkout)
    async with listening(checkout) as (_, got):
        assert await send(checkout)
        assert not await send(checkout.parent)
    assert got == [(APP, 3)]
    assert sockets(runtime_directory) == []
    assert not await send(checkout)


@pytest.mark.asyncio
async def test_of_several_maps_the_one_used_last_answers(
    checkout: Path, runtime_directory: Path
) -> None:
    def a_while_later() -> None:
        for one in sockets(runtime_directory):
            os.utime(one, ns=(0, one.stat().st_mtime_ns - 10**9))

    async with listening(checkout) as (first, got_first):
        a_while_later()
        async with listening(checkout) as (second, got_second):
            # To open one is to use it.
            assert await send(checkout, line=1)
            assert (got_first, got_second) == ([], [(APP, 1)])
            for turn, (listener, got) in enumerate(
                [(first, got_first), (second, got_second), (first, got_first)], 2
            ):
                a_while_later()
                listener.used()
                assert await send(checkout, line=turn)
                assert got[-1] == (APP, turn)
        # With the last one gone, another is there.
        assert await send(checkout, line=9)
        assert got_first[-1] == (APP, 9)
        assert len(got_second) == 2


@pytest.mark.asyncio
async def test_a_map_that_ends_as_it_is_asked_gives_way_to_another(
    checkout: Path, runtime_directory: Path
) -> None:
    async with listening(checkout) as (_, got):
        (alive,) = sockets(runtime_directory)
        os.utime(alive, (1, 1))
        ending = alive.with_name(alive.name.replace(".sock", "0.sock"))

        def end(_: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            ending.unlink()
            writer.close()

        async with await asyncio.start_unix_server(end, ending):
            assert await send(checkout)
        assert got == [(APP, 3)]


@pytest.mark.asyncio
async def test_a_map_listens_only_where_it_can_be_reached(
    checkout: Path, runtime_directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outcomes: list[bool] = []
    # A system allows the path of a socket 103 or 107 bytes.
    for length in range(55, 75):
        held = runtime_directory / ("x" * (length - len(str(runtime_directory)) - 1))
        held.mkdir()
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(held))
        try:
            async with listening(checkout) as (_, got):
                assert await send(checkout)
                assert got == [(APP, 3)]
        except CodeMapError as exc:
            assert "cannot listen for a place" in str(exc)
            outcomes.append(False)
        else:
            outcomes.append(True)
    assert outcomes == sorted(outcomes, reverse=True)
    assert set(outcomes) == {True, False}


@pytest.mark.asyncio
async def test_what_a_map_killed_as_it_started_left_goes_in_time(
    checkout: Path, runtime_directory: Path
) -> None:
    async with listening(checkout):
        (alive,) = sockets(runtime_directory)
        starting, old = alive.with_suffix(".init"), alive.with_name("0-0.init")
        for one in (starting, old):
            leave_dead_socket(one)
        os.utime(old, (1, 1))
        async with listening(checkout.parent):
            assert starting.exists()
            assert not old.exists()


@pytest.mark.asyncio
async def test_what_a_killed_map_left_is_passed_over_and_removed(
    checkout: Path, runtime_directory: Path
) -> None:
    async with listening(checkout) as (listener, got):
        (alive,) = sockets(runtime_directory)
        name = alive.name.partition("-")[0]
        dead = alive.with_name(f"{name}-00000000.sock")
        leave_dead_socket(dead)
        os.utime(alive, (0, 0))
        assert await send(checkout)
        assert got == [(APP, 3)]
        assert sockets(runtime_directory) == [alive]

        # Another map that opens clears them too, whatever their checkout was.
        leave_dead_socket(alive.with_name("0123456789ab-00000000.sock"))
        async with listening(checkout.parent):
            assert len(sockets(runtime_directory)) == 2
        listener.close()
        leave_dead_socket(dead)
        assert not await send(checkout)
        assert sockets(runtime_directory) == []


@pytest.mark.parametrize(
    "message",
    [
        b"quit\n",
        b"{}\n",
        b'{"path": "src/app.py"}\n',
        b'{"path": "src/app.py", "line": 0}\n',
        b'{"path": "src/app.py", "line": "3"}\n',
        b'{"path": "src/app.py", "line": 3, "run": "ls"}\n',
        b'{"path": "src/app.py\\u0000", "line": 3}\n',
        b'{"path": "../outside.py", "line": 3}\n',
        b'{"path": "src/../../outside.py", "line": 3}\n',
        b'{"path": "/etc/passwd", "line": 3}\n',
        b'{"path": "link.py", "line": 3}\n',
        b'{"path": "src", "line": 3}\n',
        b'{"path": "gone.py", "line": 3}\n',
    ],
)
@pytest.mark.asyncio
async def test_only_a_place_in_the_checkout_is_taken(
    checkout: Path, runtime_directory: Path, message: bytes
) -> None:
    (checkout.parent / "outside.py").write_text("")
    (checkout / "link.py").symlink_to(checkout.parent / "outside.py")
    async with listening(checkout) as (_, got):
        (path,) = sockets(runtime_directory)
        answer = Answer.model_validate_json(await say(path, message))
        assert answer.problem is not None
        assert got == []


@pytest.mark.asyncio
async def test_one_that_says_nothing_or_too_much_keeps_no_other_waiting(
    checkout: Path, runtime_directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with listening(checkout) as (_, got):
        (path,) = sockets(runtime_directory)
        assert await say(path, b"") == b""
        assert await say(path, b"x" * (2 * channel.MAX_MESSAGE) + b"\n") == b""
        monkeypatch.setattr(channel, "PATIENCE", 0.05)
        reader, writer = await asyncio.open_unix_connection(path)
        writer.write(b'{"path"')
        monkeypatch.setattr(channel, "PATIENCE", 5.0)
        assert await send(checkout)
        writer.close()
        assert await reader.read() == b""
        assert got == [(APP, 3)]


@pytest.mark.asyncio
async def test_what_the_map_refuses_is_said(checkout: Path) -> None:
    async with listening(checkout):
        with pytest.raises(CodeMapError, match=r"refused the place: gone\.py is not a"):
            await send(checkout, Path("gone.py"))
        with pytest.raises(CodeMapError, match="which is not UTF-8"):
            await send(checkout, Path(os.fsdecode(b"\xff.py")))


@pytest.mark.asyncio
async def test_a_map_that_does_not_answer_is_not_said_to_be_none(
    checkout: Path, runtime_directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with listening(checkout):
        (path,) = sockets(runtime_directory)
    monkeypatch.setattr(channel, "PATIENCE", 0.05)
    with socket.socket(socket.AF_UNIX) as stuck:
        stuck.bind(str(path))
        stuck.listen()
        with pytest.raises(CodeMapError, match="the open map did not answer"):
            send_place(checkout, APP, 3)


def _open_to_all(directory: Path) -> None:
    directory.mkdir()
    directory.chmod(0o755)


def _a_link(directory: Path) -> None:
    (directory.parent / "other").mkdir(mode=0o700)
    directory.symlink_to("other")


def _a_file(directory: Path) -> None:
    directory.touch(mode=0o600)


@pytest.mark.parametrize("make", [_open_to_all, _a_link, _a_file])
@pytest.mark.asyncio
async def test_a_directory_that_others_could_use_is_not_used(
    checkout: Path, runtime_directory: Path, make: Callable[[Path], None]
) -> None:
    make(runtime_directory / "dashpot-map")
    with pytest.raises(CodeMapError, match="not a private directory of yours"):
        await send(checkout)
    with pytest.raises(CodeMapError, match=r"not a private directory|cannot listen"):
        async with listening(checkout):
            pass


@pytest.mark.asyncio
async def test_the_directory_is_private_and_outside_the_checkout(
    checkout: Path, runtime_directory: Path
) -> None:
    async with listening(checkout):
        directory = runtime_directory / "dashpot-map"
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        assert sorted(one.name for one in checkout.rglob("*")) == ["app.py", "src"]


@pytest.mark.asyncio
async def test_a_socket_that_cannot_be_made_is_told_of(
    checkout: Path, runtime_directory: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    deep = runtime_directory / ("d" * 120)
    deep.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(deep))
    with pytest.raises(CodeMapError, match="cannot listen for a place: "):
        async with listening(checkout):
            pass
    assert [*deep.glob("*/*")] == []


def test_both_sides_look_in_one_place_whatever_their_variables_say(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    usual = Path(f"/run/user/{os.getuid()}")
    otherwise = (
        usual / "dashpot-map"
        if usual.is_dir()
        else Path(f"/tmp/dashpot-map-{os.getuid()}")
    )
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    assert channel._directory() == otherwise
    for unusable in ("", "relative", str(tmp_path / "absent")):
        monkeypatch.setenv("XDG_RUNTIME_DIR", unusable)
        assert channel._directory() == otherwise
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert channel._directory() == tmp_path / "dashpot-map"

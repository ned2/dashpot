"""Send a place to the map open on a checkout, over a socket of the same user.

A map is known by its checkout alone, since an editor may have neither a
terminal nor a pane. Each open map has one socket, in a directory that only its
user can enter, and the map that was used last answers
([ADR 0301](../../../docs/adr/0301-open-a-place-in-the-persons-editor-and-let-it-move-an-open-map.md)).
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import secrets
import socket
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import suppress
from pathlib import Path

from pydantic import ConfigDict, Field, ValidationError

from ..core.pydantic import PublishedModel
from .model import CodeMapError

# The most bytes of one message. A path has at most a few thousand.
MAX_MESSAGE = 32768
# How long, in seconds, either side waits for the other.
PATIENCE = 5.0
# How long, in seconds, a socket may be without its name before its map is taken
# to have been killed as it started.
_STARTING_TIME = 60.0


class SentPlace(PublishedModel):
    """A line of a file of the checkout: all that an open map takes."""

    model_config = ConfigDict(extra="forbid")

    path: str
    line: int = Field(ge=1)


class Answer(PublishedModel):
    """Whether the map took a place, or why it did not."""

    # The map may be a later Dashpot's than the command.
    model_config = ConfigDict(extra="ignore")

    problem: str | None = None


class PlaceListener:
    """Hand on each place that is sent to one open map, on its event loop.

    ``receive`` takes one, or says by a ``CodeMapError`` why it does not.
    """

    def __init__(self, root: Path, receive: Callable[[Path, int], None]) -> None:
        self._root = root
        self._receive = receive
        self._server: asyncio.Server | None = None
        self._path: Path | None = None

    async def open(self) -> None:
        """Listen from here on, or say why no place can reach this map."""
        name = f"{_name(self._root)}-{secrets.token_hex(4)}"
        try:
            directory = _directory()
            directory.mkdir(mode=0o700, exist_ok=True)
            _require_private(directory)
            _clear(directory)
            # It gets its name once it listens: one that refuses is taken for
            # what a killed map left.
            # Both names are as long, so that what can listen can be reached.
            unready = directory / f"{name}.init"
            listening = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                listening.bind(str(unready))
                self._server = await asyncio.start_unix_server(
                    self._answer,
                    sock=listening,
                    limit=MAX_MESSAGE,
                    cleanup_socket=False,
                )
                self._path = unready.rename(directory / f"{name}.sock")
            except BaseException:
                listening.close()
                unready.unlink(missing_ok=True)
                raise
        except OSError as exc:
            raise CodeMapError(f"cannot listen for a place: {exc}") from exc

    def used(self) -> None:
        """Mark this map as the one used last."""
        if self._path is not None:
            with suppress(OSError):
                os.utime(self._path)

    def close(self) -> None:
        """Stop listening, and remove the socket."""
        if self._path is not None:
            with suppress(OSError):
                self._path.unlink()
            self._path = None
        if self._server is not None:
            self._server.close()
            self._server.close_clients()
            self._server = None

    async def _answer(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        # One that is slow, sends too much or has gone is not answered.
        with suppress(OSError, ValueError, TimeoutError):
            async with asyncio.timeout(PATIENCE):
                if message := await reader.readline():
                    answer = Answer(problem=self._take(message))
                    writer.write(answer.model_dump_json().encode() + b"\n")
                    await writer.drain()
        writer.close()

    def _take(self, message: bytes) -> str | None:
        """Hand on one place, or say why not."""
        try:
            place = SentPlace.model_validate_json(message)
            file = self._root / place.path
            is_own = file.resolve() == file and file.is_relative_to(self._root)
        except (ValidationError, ValueError, OSError):
            return "that is no place"
        if not is_own or not file.is_file():
            return f"{place.path} is not a file of this checkout"
        try:
            self._receive(file.relative_to(self._root), place.line)
        except CodeMapError as exc:
            return str(exc)
        self.used()
        return None


def send_place(root: Path, path: Path, line: int) -> bool:
    """Show a place in the map of ``root`` that was used last; False if none is open."""
    directory = _directory()
    try:
        _require_private(directory)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise CodeMapError(f"cannot look for an open map: {exc}") from exc
    try:
        message = SentPlace(path=path.as_posix(), line=line).model_dump_json().encode()
    except ValueError as exc:
        raise CodeMapError(f"cannot send {path!r}, which is not UTF-8") from exc
    for one in _last_used_first(directory, _name(root)):
        try:
            with _connected(one) as open_map:
                open_map.sendall(message + b"\n")
                with open_map.makefile("rb") as answered:
                    answer = Answer.model_validate_json(answered.readline(MAX_MESSAGE))
        except (ConnectionRefusedError, FileNotFoundError):
            # Its map was killed, or has just ended.
            one.unlink(missing_ok=True)
            continue
        except (OSError, ValidationError) as exc:
            if not one.exists():
                # It ended as it was asked.
                continue
            raise CodeMapError("the open map did not answer") from exc
        if answer.problem is not None:
            raise CodeMapError(f"the open map refused the place: {answer.problem}")
        return True
    return False


def _last_used_first(directory: Path, name: str) -> Iterator[Path]:
    used: dict[Path, int] = {}
    for one in directory.glob(f"{name}-*.sock"):
        with suppress(OSError):
            used[one] = one.stat().st_mtime_ns
    yield from sorted(used, key=lambda one: used[one], reverse=True)


def _clear(directory: Path) -> None:
    """Remove the sockets of maps that were killed, whatever their checkout."""
    for one in directory.glob("*.sock"):
        try:
            _connected(one).close()
        except ConnectionRefusedError:
            one.unlink(missing_ok=True)
        except OSError:
            # It is there, but busy, or went by itself.
            continue
    for one in directory.glob("*.init"):
        with suppress(OSError):
            # A map that starts has one only for a moment.
            if time.time() - one.stat().st_mtime > _STARTING_TIME:
                one.unlink()


def _connected(path: Path) -> socket.socket:
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connection.settimeout(PATIENCE)
    try:
        connection.connect(str(path))
    except BaseException:
        connection.close()
        raise
    return connection


def _name(root: Path) -> str:
    # Short, as a system allows the whole path of a socket about 100 bytes.
    return hashlib.sha256(os.fsencode(root)).hexdigest()[:12]


def _directory() -> Path:
    """Where the sockets of a person's open maps are, whoever asks for it.

    An editor and a terminal can be started with different variables, so the
    usual directory is looked for also where none names it.
    """
    user = os.getuid()
    given = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
    for held in (given, Path(f"/run/user/{user}")):
        if held.is_absolute() and held.is_dir():
            return held / "dashpot-map"
    return Path(f"/tmp/dashpot-map-{user}")


def _require_private(directory: Path) -> None:
    """Refuse a directory that is another user's, or that another can enter.

    In one that anyone can write to, another user could have made it first.
    """
    found = directory.lstat()
    if (
        not stat.S_ISDIR(found.st_mode)
        or found.st_uid != os.getuid()
        or found.st_mode & 0o077
    ):
        raise CodeMapError(f"{directory} is not a private directory of yours")
